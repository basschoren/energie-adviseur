"""Tests voor de rekenkern. Draaien: python -m unittest discover -s tests -v"""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "custom_components" / "energie_adviseur"))

from core import DETAIL_S, SLOT_S  # noqa: E402
from core.cycle_detector import (  # noqa: E402
    OTHER,
    PAUSED,
    RUNNING,
    CycleDetector,
    DetectorConfig,
    measure_cycle,
    quiet_gap,
    split_cycle,
    trim_cycle,
)
from core.heating_model import DayRecord, cop_at, fit, hourly_advice, implied_cop  # noqa: E402
from core.presence import is_away, merge  # noqa: E402
from core.price import parse_intervals, price_scale  # noqa: E402
from core.program_matcher import Program, match, rebuild  # noqa: E402
from core.live import Average  # noqa: E402
from core.scheduler import best_start, build_grid, day_mask, load_on_grid, plan_chain  # noqa: E402

T0 = 1_800_000_000.0 - (1_800_000_000 % 3600)  # heel uur


def run(detector, segments, t=T0, step=30):
    """segments: [(minuten, watt)]. Geeft (cycli, eindtijd)."""
    cycles = []
    for minutes, watt in segments:
        for _ in range(int(minutes * 60 / step)):
            c = detector.update(t, watt)
            if c:
                cycles.append(c)
            t += step
    return cycles, t


WASH_40 = [(15, 2000), (40, 150), (4, 2), (30, 300), (10, 500)]  # met pauze van 4 min
WASH_60 = [(30, 2100), (60, 150), (4, 2), (35, 300), (10, 500)]
IDLE = [(20, 1)]


class DetectorTest(unittest.TestCase):
    def test_cycle_with_pause_is_one_cycle(self):
        cycles, _ = run(CycleDetector(), IDLE + WASH_40 + IDLE)
        self.assertEqual(len(cycles), 1)
        c = cycles[0]
        self.assertAlmostEqual(c.duration_s, 99 * 60, delta=60)
        expected = (15 * 2000 + 40 * 150 + 4 * 2 + 30 * 300 + 10 * 500) / 60 / 1000
        self.assertAlmostEqual(c.energy_kwh, expected, delta=0.02)
        self.assertEqual(len(c.profile), 20)
        self.assertAlmostEqual(sum(c.profile) * SLOT_S / 3.6e6, c.energy_kwh, delta=0.02)

    def test_short_blip_is_ignored(self):
        cycles, _ = run(CycleDetector(), IDLE + [(3, 800)] + IDLE)
        self.assertEqual(cycles, [])

    def test_two_cycles_are_separated(self):
        cycles, _ = run(CycleDetector(), WASH_40 + IDLE + WASH_60 + IDLE)
        self.assertEqual(len(cycles), 2)

    def test_stop_detected_by_tick_without_new_measurement(self):
        d = CycleDetector()
        _, t = run(d, WASH_40)
        d.update(t, 0.0)
        self.assertTrue(d.running)
        self.assertIsNone(d.update(t + 120))
        self.assertIsNotNone(d.update(t + 400))
        self.assertFalse(d.running)

    def test_state_survives_restart(self):
        d = CycleDetector()
        _, t = run(d, WASH_40[:2])
        d2 = CycleDetector()
        d2.load(d.to_dict())
        self.assertTrue(d2.running)
        cycles, _ = run(d2, WASH_40[2:] + IDLE, t=t + 600)  # 10 minuten uit de lucht
        self.assertEqual(len(cycles), 1)
        self.assertAlmostEqual(cycles[0].duration_s, 109 * 60, delta=90)

    def test_short_restart_gap_counts_with_last_power(self):
        d = CycleDetector()
        run(d, [(20, 1000)])
        wh, t = d.wh, d.last_ts
        short = CycleDetector()
        short.load(d.to_dict(), now=t + 300, fill_s=900)  # 5 minuten uit de lucht: telt mee
        self.assertAlmostEqual(short.wh - wh, 1000 * 300 / 3600, delta=0.1)
        self.assertEqual(short.last_ts, t + 300)
        long = CycleDetector()
        long.load(d.to_dict(), now=t + 1800, fill_s=900)  # een half uur: onbekend, telt niet mee
        self.assertEqual(long.wh, wh)
        self.assertIsNone(long.last_ts)

    def test_restart_in_quiet_phase_waits_for_new_measurement(self):
        # herstart midden in een rustig stuk: de oude lage meting sluit de beurt niet af
        d = CycleDetector()
        _, t = run(d, [(20, 1800), (3, 2)])
        self.assertIsNotNone(d.low_since)
        d2 = CycleDetector()
        d2.load(d.to_dict(), now=t + 240)
        d2.hold_until = t + 240 + 600
        self.assertIsNone(d2.update(t + 300))  # tik zonder nieuwe meting
        self.assertTrue(d2.running)
        cycles, end = run(d2, [(20, 1800)] + IDLE, t=t + 330)  # het apparaat draait weer
        self.assertEqual(len(cycles), 1)
        self.assertEqual(cycles[0].start, T0)
        self.assertIsNone(d2.hold_until)
        # zonder nieuwe meting gaat het na het wachten weer gewoon
        d3 = CycleDetector()
        d3.load(d.to_dict(), now=t + 240)
        d3.hold_until = t + 240 + 600
        self.assertIsNone(d3.update(t + 600))
        cycle = d3.update(t + 840)
        self.assertIsNotNone(cycle)
        self.assertEqual(cycle.end, d.low_since)


def learned(name, segments, n=3):
    cycles = []
    for i in range(n):
        cs, _ = run(CycleDetector(), segments + IDLE, t=T0 + i * 86400)
        cs[0].program_id = name
        cycles += cs
    program = Program(name, name)
    rebuild(program, cycles)
    return program


class MatcherTest(unittest.TestCase):
    def setUp(self):
        self.programs = [learned("katoen40", WASH_40), learned("katoen60", WASH_60)]

    def test_rebuild_averages(self):
        p = self.programs[0]
        self.assertEqual(p.count, 3)
        self.assertAlmostEqual(sum(p.profile) * SLOT_S / 3.6e6, p.energy_kwh, delta=0.005)

    def test_recognises_known_program_with_variation(self):
        varied = [(16, 2050), (42, 150), (4, 2), (30, 300), (10, 480)]
        cycles, _ = run(CycleDetector(), varied + IDLE)
        m = match(cycles[0], self.programs)
        self.assertIsNotNone(m.program)
        self.assertEqual(m.program.name, "katoen40")

    def test_distinguishes_programs(self):
        cycles, _ = run(CycleDetector(), WASH_60 + IDLE)
        self.assertEqual(match(cycles[0], self.programs).program.name, "katoen60")

    def test_unknown_program(self):
        cycles, _ = run(CycleDetector(), [(5, 1800), (20, 100)] + IDLE)
        m = match(cycles[0], self.programs)
        self.assertIsNone(m.program)
        self.assertIsNotNone(m.distance)

    def test_no_programs(self):
        cycles, _ = run(CycleDetector(), WASH_40 + IDLE)
        self.assertIsNone(match(cycles[0], []).program)


def hourly(values, start=T0):
    return [(start + i * 3600, start + (i + 1) * 3600, v) for i, v in enumerate(values)]


class PriceTest(unittest.TestCase):
    def test_nordpool_style(self):
        attrs = {
            "raw_today": [
                {"start": "2026-11-13T00:00:00+01:00", "end": "2026-11-13T01:00:00+01:00", "value": 0.25},
                {"start": "2026-11-13T01:00:00+01:00", "end": "2026-11-13T02:00:00+01:00", "value": 0.20},
            ],
            "unit": "kWh",
            "current_price": 0.25,
        }
        out = parse_intervals(attrs)
        self.assertEqual(len(out), 2)
        self.assertEqual(out[0][1] - out[0][0], 3600)
        self.assertEqual(out[1][2], 0.20)

    def test_without_end_and_with_scale(self):
        attrs = {"prices": [{"time": "2026-11-13 00:00:00+01:00", "price": 250.0}, {"time": "2026-11-13 00:15:00+01:00", "price": 200.0}]}
        out = parse_intervals(attrs, scale=price_scale("EUR/MWh"))
        self.assertEqual(out[0][1] - out[0][0], 900)
        self.assertEqual(out[1][1] - out[1][0], 900)
        self.assertAlmostEqual(out[0][2], 0.25)

    def test_duplicates_across_attributes_are_merged(self):
        item = {"from": "2026-11-13T00:00:00+01:00", "till": "2026-11-13T01:00:00+01:00", "price": 0.3}
        self.assertEqual(len(parse_intervals({"a": [item], "b": [item]})), 1)

    def test_units(self):
        self.assertEqual(price_scale("ct/kWh"), 0.01)
        self.assertEqual(price_scale("€/kWh"), 1.0)


class SchedulerTest(unittest.TestCase):
    def test_picks_cheapest_window(self):
        prices = hourly([0.30] * 5 + [0.10] * 2 + [0.30] * 5)
        grid = build_grid(T0, prices)
        self.assertEqual(len(grid), 12 * 12)
        advice = best_start(grid, [1000.0] * 24)  # 2 uur, 1 kW
        self.assertEqual(advice.start, T0 + 5 * 3600)
        self.assertAlmostEqual(advice.cost, 0.20, places=3)
        self.assertAlmostEqual(advice.cost_now, 0.60, places=3)
        self.assertAlmostEqual(advice.saving, 0.40, places=3)

    def test_heavy_part_lands_in_cheap_hour(self):
        prices = hourly([0.30, 0.30, 0.05, 0.30, 0.30, 0.30])
        profile = [2000.0] * 6 + [100.0] * 18  # zwaar eerste half uur
        advice = best_start(build_grid(T0, prices), profile)
        self.assertGreaterEqual(advice.start, T0 + 2 * 3600)
        self.assertLessEqual(advice.start, T0 + 2.5 * 3600)

    def test_solar_surplus_only_counts_with_export_deduction(self):
        prices = hourly([0.25] * 8)
        solar = hourly([0, 0, 0, 0, 3000, 3000, 0, 0])
        flat = best_start(build_grid(T0, prices, solar, 300), [1500.0] * 12)
        self.assertEqual(flat.start, T0)  # alles even duur: zo vroeg mogelijk
        sunny = best_start(build_grid(T0, prices, solar, 300, export_deduction=0.15), [1500.0] * 12)
        self.assertEqual(sunny.start, T0 + 4 * 3600)
        self.assertAlmostEqual(sunny.cost, 1.5 * 0.10, places=3)

    def test_allowed_window_and_deadline(self):
        prices = hourly([0.05] + [0.30] * 7)
        grid = build_grid(T0, prices)
        allowed = [i >= 24 for i in range(len(grid))]  # pas na 2 uur
        advice = best_start(grid, [1000.0] * 12, allowed=allowed)
        self.assertEqual(advice.start, T0 + 2 * 3600)
        self.assertIsNone(best_start(grid, [1000.0] * 12, deadline=T0 + 1800))

    def test_grid_starts_at_next_slot_and_stops_at_gap(self):
        prices = hourly([0.2, 0.2]) + [(T0 + 3 * 3600, T0 + 4 * 3600, 0.2)]
        grid = build_grid(T0 + 61, prices)
        self.assertEqual(grid.t0, T0 + 300)
        self.assertEqual(len(grid), 23)

    def test_too_long_for_horizon(self):
        self.assertIsNone(best_start(build_grid(T0, hourly([0.2])), [1000.0] * 13))

    def test_grid_end_and_day_mask(self):
        grid = build_grid(T0, hourly([0.2] * 4))
        self.assertEqual(grid.end, T0 + 4 * 3600)
        mask = day_mask(grid, T0 + 3600, T0 + 2 * 3600)
        self.assertEqual(sum(mask), 12)
        self.assertTrue(mask[12])
        self.assertFalse(mask[11] or mask[24])
        allowed = [i % 2 == 0 for i in range(len(grid))]
        self.assertEqual(sum(day_mask(grid, T0, T0 + 3600, allowed)), 6)

    def test_best_start_per_day(self):
        # 'vandaag' zijn de eerste 6 uur, 'morgen' de 6 uur daarna
        prices = hourly([0.30, 0.30, 0.20, 0.20, 0.30, 0.30] + [0.30, 0.10, 0.10, 0.30, 0.30, 0.30])
        grid = build_grid(T0, prices)
        profile = [1000.0] * 24  # 2 uur, 1 kW
        today = best_start(grid, profile, day_mask(grid, T0, T0 + 6 * 3600))
        tomorrow = best_start(grid, profile, day_mask(grid, T0 + 6 * 3600, T0 + 12 * 3600))
        self.assertEqual(today.start, T0 + 2 * 3600)
        self.assertAlmostEqual(today.cost, 0.40, places=3)
        self.assertEqual(tomorrow.start, T0 + 7 * 3600)
        self.assertAlmostEqual(tomorrow.cost, 0.20, places=3)
        # een start vlak voor middernacht mag doorlopen in de nacht: 15 min à 0,30 + 60 min à 0,30 + 45 min à 0,10
        late = best_start(grid, profile, day_mask(grid, T0 + 5 * 3600, T0 + 6 * 3600))
        self.assertEqual(late.start, T0 + 5 * 3600 + 45 * 60)
        self.assertAlmostEqual(late.cost, 0.45, places=3)


class SolarShareTest(unittest.TestCase):
    """Wat een apparaat van het zonne-overschot kan gebruiken: metingen van nu en andere apparaten."""

    def test_measured_surplus_covers_part_of_the_load(self):
        # 1500 W opwek, 330 W huis: van de 1800 W van de vaatwasser komt 1170 W van het dak
        grid = build_grid(T0, hourly([0.50] * 4), None, 300, 0.129, measured_solar_w=1500, measured_house_w=330)
        self.assertAlmostEqual(grid.surplus[0], 1170.0, places=3)
        advice = best_start(grid, [1800.0] * 3)  # een kwartier verwarmen
        self.assertEqual(advice.start, T0)
        self.assertAlmostEqual(advice.energy_kwh, 0.45, places=3)
        self.assertAlmostEqual(advice.solar_kwh, 0.282, places=3)
        # 0,45 kWh tegen de netprijs, min de aftrek over het deel van het dak
        self.assertAlmostEqual(advice.cost, 0.45 * 0.50 - 0.129 * 0.2823, places=3)

    def test_without_deduction_solar_share_does_not_change_the_cost(self):
        grid = build_grid(T0, hourly([0.50] * 4), None, 300, 0.0, measured_solar_w=1500, measured_house_w=330)
        advice = best_start(grid, [1800.0] * 3)
        self.assertAlmostEqual(advice.cost, 0.225, places=4)
        self.assertGreater(advice.solar_kwh, 0.25)

    def test_measurement_scales_forecast_and_fades_out(self):
        solar = hourly([1000.0] * 8)
        plain = build_grid(T0, hourly([0.30] * 8), solar, 300)
        self.assertAlmostEqual(plain.surplus[0], 700.0)
        live = build_grid(T0, hourly([0.30] * 8), solar, 300, measured_solar_w=1500)
        self.assertAlmostEqual(live.surplus[0], 1200.0)  # nu: de meting
        self.assertAlmostEqual(live.surplus[18], 950.0)  # over anderhalf uur: halverwege
        self.assertAlmostEqual(live.surplus[36], 700.0)  # na drie uur: de verwachting
        self.assertAlmostEqual(live.surplus[60], 700.0)

    def test_measurement_is_capped_and_handles_missing_forecast(self):
        prices = hourly([0.30] * 4)
        # de verwachting zat er ver naast (561 W tegen 1500 W gemeten): nu telt de meting, min het huis
        off = build_grid(T0, prices, hourly([561.0] * 4), 300, measured_solar_w=1500, measured_house_w=330)
        self.assertAlmostEqual(off.surplus[0], 1170.0)
        # de verwachting stijgt van 100 naar 1000 W: de meting groeit hooguit drie keer mee
        rising = build_grid(T0, prices, hourly([100.0, 1000.0, 1000.0, 1000.0]), 0, measured_solar_w=200)
        self.assertAlmostEqual(rising.surplus[0], 200.0)
        weight = 1 - 3600 / (3 * 3600)
        self.assertAlmostEqual(rising.surplus[12], 1000.0 + weight * (600.0 - 1000.0))
        # geen (of bijna geen) verwachting: het verschil wordt opgeteld
        added = build_grid(T0, prices, hourly([50.0] * 4), 0, measured_solar_w=450)
        self.assertAlmostEqual(added.surplus[0], 450.0)
        # bewolkt: minder dan verwacht
        cloudy = build_grid(T0, prices, hourly([1000.0] * 4), 300, measured_solar_w=400)
        self.assertAlmostEqual(cloudy.surplus[0], 100.0)

    def test_measured_house_replaces_base_load_nearby(self):
        solar = hourly([2000.0] * 8)
        grid = build_grid(T0, hourly([0.30] * 8), solar, 300, measured_house_w=900)
        self.assertAlmostEqual(grid.surplus[0], 1100.0)
        self.assertAlmostEqual(grid.surplus[36], 1700.0)

    def test_load_on_grid_places_running_and_future_cycles(self):
        grid = build_grid(T0, hourly([0.30] * 2))
        running = load_on_grid(grid, T0 - 600, [1.0, 2.0, 3.0, 4.0])  # al tien minuten bezig
        self.assertEqual(running[:3], [3.0, 4.0, 0.0])
        future = load_on_grid(grid, T0 + 900, [5.0, 6.0])
        self.assertEqual(future[2:6], [0.0, 5.0, 6.0, 0.0])
        self.assertEqual(load_on_grid(grid, T0 - 3600, [9.0] * 6), [0.0] * len(grid))  # allang klaar

    def test_other_appliance_uses_the_surplus_first(self):
        prices = hourly([0.25] * 6)
        solar = hourly([0, 0, 3000, 3000, 0, 0])
        grid = build_grid(T0, prices, solar, 0, export_deduction=0.15)
        profile = [2000.0] * 12  # een uur, 2 kW
        alone = best_start(grid, profile)
        self.assertEqual(alone.start, T0 + 2 * 3600)
        self.assertAlmostEqual(alone.solar_kwh, 2.0, places=3)
        # de wasmachine staat gepland in het eerste zonnige uur: daar blijft nog 1 kW over
        washer = load_on_grid(grid, T0 + 2 * 3600, [2000.0] * 12)
        shared = best_start(grid, profile, base=washer)
        self.assertEqual(shared.start, T0 + 3 * 3600)
        self.assertAlmostEqual(shared.solar_kwh, 2.0, places=3)
        # is het overschot beide uren al grotendeels vergeven, dan komt nog maar de helft van het dak
        busy = load_on_grid(grid, T0 + 2 * 3600, [2000.0] * 24)
        rest = best_start(grid, profile, base=busy)
        self.assertAlmostEqual(rest.solar_kwh, 1.0, places=3)
        self.assertAlmostEqual(rest.cost, 2.0 * 0.25 - 1.0 * 0.15, places=3)
        self.assertAlmostEqual(rest.cost_now, 2.0 * 0.25, places=3)

    def test_chain_avoids_surplus_another_appliance_already_uses(self):
        prices = hourly([0.25] * 6 + [0.26] * 4)
        solar = hourly([0, 2500, 2500, 0, 0, 0, 2500, 2500, 0, 0])
        grid = build_grid(T0, prices, solar, 0, export_deduction=0.15)
        wash = dry = [2000.0] * 9  # drie kwartier
        free = plan_chain(grid, wash, dry, 1)
        self.assertLess(free.as_list()[0]["start"], T0 + 3 * 3600)
        # een ander apparaat draait van uur 1 tot 3 en gebruikt het overschot daar
        other = load_on_grid(grid, T0 + 3600, [2500.0] * 24)
        shared = plan_chain(grid, wash, dry, 1, base=other)
        self.assertGreaterEqual(shared.as_list()[0]["start"], T0 + 6 * 3600 - 45 * 60)
        self.assertLess(shared.cost, free.cost + 0.05)
        self.assertGreater(plan_chain(grid, wash, dry, 1, base=load_on_grid(grid, T0, [2500.0] * 120)).cost, shared.cost)

    def test_average_smooths_and_expires(self):
        avg = Average(tau_s=600, max_age_s=900)
        self.assertIsNone(avg.value(0))
        avg.update(0, 1000.0)
        avg.update(600, 2000.0)
        self.assertAlmostEqual(avg.value(600), 1632.1, places=1)
        avg.update(700, None)  # sensor even weg: het gemiddelde blijft staan
        self.assertAlmostEqual(avg.value(700), 1632.1, places=1)
        self.assertIsNone(avg.value(600 + 901))
        avg.update(5000, 300.0)  # na een lange stilte begint het opnieuw
        self.assertEqual(avg.value(5000), 300.0)


class ChainTest(unittest.TestCase):
    WASH = [2000.0] * 3 + [200.0] * 15  # 1,5 uur
    DRY = [900.0] * 24  # 2 uur
    GAP = 2  # blokken (10 minuten)

    def check(self, plan, loads, pending=0):
        washes = sorted((j for j in plan.jobs if j.kind == "wash"), key=lambda j: j.load)
        dries = [j for j in plan.jobs if j.kind == "dry"]
        self.assertEqual(len(washes), loads)
        self.assertEqual(len(dries), loads + pending)
        for a, b in zip(washes, washes[1:]):
            self.assertGreaterEqual(b.start, a.end + self.GAP)
        ordered = sorted(dries, key=lambda j: j.start)
        for a, b in zip(ordered, ordered[1:]):
            self.assertGreaterEqual(b.start, a.end)
        for w in washes:
            d = next(j for j in dries if j.load == w.load)
            self.assertGreaterEqual(d.start, w.end + self.GAP)
            self.assertLessEqual(d.start, w.end + 36)
        for j in plan.jobs:
            self.assertGreaterEqual(j.start, 0)

    def test_one_to_three_loads(self):
        prices = hourly([0.30, 0.28, 0.25, 0.10, 0.08, 0.09, 0.20, 0.30, 0.32, 0.15, 0.12, 0.25] * 2)
        grid = build_grid(T0, prices)
        previous = 0.0
        for loads in (1, 2, 3):
            plan = plan_chain(grid, self.WASH, self.DRY, loads)
            self.assertIsNotNone(plan)
            self.check(plan, loads)
            self.assertGreater(plan.cost, previous)
            previous = plan.cost

    def test_chain_beats_starting_now(self):
        prices = hourly([0.40] * 4 + [0.05] * 6 + [0.40] * 4)
        grid = build_grid(T0, prices)
        plan = plan_chain(grid, self.WASH, self.DRY, 1)
        wash = next(j for j in plan.jobs if j.kind == "wash")
        self.assertGreaterEqual(wash.start, 3 * 12)
        kwh = (sum(self.WASH) + sum(self.DRY)) * SLOT_S / 3.6e6
        self.assertLess(plan.cost, kwh * 0.10)

    def test_pending_dry_and_busy_machines(self):
        grid = build_grid(T0, hourly([0.2] * 16))
        plan = plan_chain(
            grid, self.WASH, self.DRY, 1, pending_dry=1,
            washer_free_at=T0 + 3600, dryer_free_at=T0 + 1800, pending_dry_ready_at=T0 + 4200,
        )
        self.check(plan, 1, pending=1)
        wash = next(j for j in plan.jobs if j.kind == "wash")
        loose = next(j for j in plan.jobs if j.kind == "dry" and j.load == 0)
        self.assertGreaterEqual(wash.start, 12)
        self.assertGreaterEqual(loose.start, 14)

    def test_allowed_window(self):
        grid = build_grid(T0, hourly([0.05] * 2 + [0.3] * 14))
        allowed = [i >= 36 for i in range(len(grid))]
        plan = plan_chain(grid, self.WASH, self.DRY, 2, allowed=allowed)
        self.check(plan, 2)
        self.assertTrue(all(j.start >= 36 for j in plan.jobs))

    def test_dryer_has_its_own_window(self):
        # raster van 12:00 tot middernacht; pas om 18:00 thuis. De wasmachine mag tot 20:00 starten,
        # de droger tot 22:00. Was van 2u25 en droogbeurt van 2u30, zoals Katoen 30 en Katoen zon droog.
        wash, dry = [500.0] * 29, [400.0] * 30
        grid = build_grid(T0, hourly([0.25] * 12))
        home, wash_end, dry_end = 6 * 12, 8 * 12, 10 * 12
        washer = [home <= i <= wash_end for i in range(len(grid))]
        dryer = [home <= i <= dry_end for i in range(len(grid))]
        # met het venster van de wasmachine voor allebei past de droogbeurt niet meer na de was
        self.assertIsNone(plan_chain(grid, wash, dry, 1, allowed=washer))
        plan = plan_chain(grid, wash, dry, 1, allowed=washer, dry_allowed=dryer)
        self.check(plan, 1)
        w = next(j for j in plan.jobs if j.kind == "wash")
        d = next(j for j in plan.jobs if j.kind == "dry")
        self.assertTrue(home <= w.start <= wash_end)
        self.assertTrue(wash_end < d.start <= dry_end)
        self.assertLessEqual(d.end, len(grid))

    def test_dry_window_does_not_apply_to_the_washer(self):
        # de droger mag de hele dag, de wasmachine pas vanaf 3 uur: de was schuift niet naar voren
        grid = build_grid(T0, hourly([0.05] * 3 + [0.3] * 9))
        washer = [i >= 36 for i in range(len(grid))]
        plan = plan_chain(grid, self.WASH, self.DRY, 1, allowed=washer, dry_allowed=[True] * len(grid))
        self.check(plan, 1)
        self.assertGreaterEqual(next(j for j in plan.jobs if j.kind == "wash").start, 36)

    def test_does_not_fit(self):
        self.assertIsNone(plan_chain(build_grid(T0, hourly([0.2] * 3)), self.WASH, self.DRY, 2))

    def test_programme_per_round(self):
        short_wash, short_dry = [1500.0] * 6, [800.0] * 10
        grid = build_grid(T0, hourly([0.30, 0.28, 0.25, 0.10, 0.08, 0.09, 0.20, 0.30, 0.32, 0.15, 0.12, 0.25] * 2))
        plan = plan_chain(grid, [self.WASH, short_wash, self.WASH], [self.DRY, short_dry, self.DRY], 3)
        washes = [j for j in plan.jobs if j.kind == "wash"]
        dries = [j for j in plan.jobs if j.kind == "dry"]
        self.assertEqual([len(j.profile) for j in washes], [len(self.WASH), 6, len(self.WASH)])
        self.assertEqual([len(j.profile) for j in dries], [len(self.DRY), 10, len(self.DRY)])
        for w, d in zip(washes, dries):
            self.assertGreaterEqual(d.start, w.end + self.GAP)
        for a, b in zip(washes, washes[1:]):
            self.assertGreaterEqual(b.start, a.end + self.GAP)
        for a, b in zip(dries, dries[1:]):
            self.assertGreaterEqual(b.start, a.end)
        # de wasmachine draait door terwijl de droger bezig is
        self.assertLess(washes[1].start, dries[0].end)
        # kosten per beurt tellen op tot het totaal; het plan is niet duurder dan alles zo vroeg mogelijk
        self.assertAlmostEqual(sum(j["cost"] for j in plan.as_list()), plan.cost, delta=0.001)
        self.assertLessEqual(plan.cost, plan.cost_asap)
        # een korter programma maakt de wasdag goedkoper dan drie keer het lange
        self.assertLess(plan.cost, plan_chain(grid, self.WASH, self.DRY, 3).cost)

    def test_programme_per_loose_dry_run(self):
        short_dry = [800.0] * 10
        grid = build_grid(T0, hourly([0.2] * 16))
        plan = plan_chain(grid, [self.WASH], [short_dry, self.DRY, self.DRY], 1, pending_dry=2, pending_dry_ready_at=T0 + 3600)
        loose = [j for j in plan.jobs if j.kind == "dry" and j.load == 0]
        self.assertEqual([len(j.profile) for j in loose], [10, len(self.DRY)])
        # alleen de laatste losse droogbeurt (de was die nog draait) moet wachten tot die klaar is
        self.assertGreaterEqual(loose[1].start, 12)
        with self.assertRaises(ValueError):
            plan_chain(grid, [self.WASH], [self.DRY], 1, pending_dry=2)

    def test_as_list_is_sorted(self):
        plan = plan_chain(build_grid(T0, hourly([0.2] * 12)), self.WASH, self.DRY, 2)
        starts = [j["start"] for j in plan.as_list()]
        self.assertEqual(starts, sorted(starts))

    # ---- drogen hoort bij de was: op dezelfde dag en hooguit 3 uur erna

    def test_loose_dry_run_does_not_wait_for_cheaper_prices_tomorrow(self):
        # de was is net klaar; over 10 uur is stroom bijna gratis, maar zo lang mag de was niet blijven liggen
        grid = build_grid(T0, hourly([0.30] * 10 + [0.01] * 14))
        plan = plan_chain(grid, [], [self.DRY], 0, pending_dry=1, pending_dry_washed_at=[T0 - 600])
        (loose,) = plan.jobs
        self.assertLessEqual(grid.time(loose.start), T0 - 600 + 3 * 3600)
        # zonder die grens zou de droogbeurt naar de goedkope uren schuiven
        free = plan_chain(grid, [], [self.DRY], 0, pending_dry=1)
        self.assertGreaterEqual(free.jobs[0].start, 10 * 12)

    def test_loose_dry_run_may_wait_up_to_three_hours_when_cheaper(self):
        grid = build_grid(T0, hourly([0.30, 0.30, 0.05, 0.05, 0.05, 0.05, 0.30, 0.30]))
        plan = plan_chain(grid, [], [self.DRY], 0, pending_dry=1, pending_dry_washed_at=[T0])
        self.assertEqual(plan.jobs[0].start, 2 * 12)  # 2 uur wachten: precies de goedkope uren
        # is het pas na 4 uur goedkoop, dan stopt het uitstel bij 3 uur
        grid = build_grid(T0, hourly([0.30] * 4 + [0.05] * 4))
        plan = plan_chain(grid, [], [self.DRY], 0, pending_dry=1, pending_dry_washed_at=[T0])
        self.assertEqual(plan.jobs[0].start, 3 * 12)

    def test_loose_dry_run_stays_on_the_day_of_the_wash(self):
        # was klaar om 22:00, middernacht om 00:00 (2 uur later): 3 uur wachten zou over middernacht gaan
        grid = build_grid(T0, hourly([0.30] * 2 + [0.01] * 6))
        plan = plan_chain(
            grid, [], [self.DRY], 0, pending_dry=1, pending_dry_washed_at=[T0], day_ends=[T0 + 2 * 3600]
        )
        self.assertLess(grid.time(plan.jobs[0].start), T0 + 2 * 3600)

    def test_loose_dry_run_starts_as_soon_as_possible_when_the_window_has_passed(self):
        grid = build_grid(T0, hourly([0.30] * 10 + [0.01] * 14))
        # de was is al 5 uur klaar
        plan = plan_chain(grid, [], [self.DRY], 0, pending_dry=1, pending_dry_washed_at=[T0 - 5 * 3600])
        self.assertEqual(plan.jobs[0].start, 0)
        # of je mag de eerste 4 uur niet starten (niet thuis): dan direct daarna, niet pas in de goedkope uren
        allowed = [i >= 48 for i in range(len(grid))]
        plan = plan_chain(grid, [], [self.DRY], 0, pending_dry=1, pending_dry_washed_at=[T0], allowed=allowed)
        self.assertEqual(plan.jobs[0].start, 48)

    def test_dry_run_of_running_wash_follows_within_three_hours(self):
        # de was draait nog een uur; daarna wordt het pas na 6 uur goedkoop
        grid = build_grid(T0, hourly([0.30] * 7 + [0.01] * 17))
        plan = plan_chain(
            grid, [], [self.DRY], 0, pending_dry=1,
            washer_free_at=T0 + 3600, pending_dry_ready_at=T0 + 4200, pending_dry_washed_at=[T0 + 3600],
        )
        start = grid.time(plan.jobs[0].start)
        self.assertGreaterEqual(start, T0 + 4200)
        self.assertLessEqual(start, T0 + 3600 + 3 * 3600)

    def test_planned_rounds_dry_on_the_day_of_their_wash(self):
        # zonder de regel wast het plan in de goedkope uren en droogt het daarna; leg middernacht
        # precies op de start van die droogbeurt, dan valt hij een dag later dan zijn was
        grid = build_grid(T0, hourly([0.30] * 4 + [0.02] * 4 + [0.30] * 16))
        free = plan_chain(grid, self.WASH, self.DRY, 1)
        wash, dry = free.jobs
        midnight = grid.time(dry.start)
        self.assertLess(grid.time(wash.end), midnight)
        for loads in (1, 2):
            plan = plan_chain(grid, self.WASH, self.DRY, loads, day_ends=[midnight, midnight + 86400])
            self.check(plan, loads)
            for wash in (j for j in plan.jobs if j.kind == "wash"):
                dry = next(j for j in plan.jobs if j.kind == "dry" and j.load == wash.load)
                same_day = (grid.time(wash.end) < midnight) == (grid.time(dry.start) < midnight)
                self.assertTrue(same_day, (grid.time(wash.end) - T0, grid.time(dry.start) - T0))

    def test_total_cost_decides_with_several_rounds(self):
        # losse droogbeurt plus een hele ronde: alles blijft binnen de regels en kost niet meer dan direct starten
        grid = build_grid(T0, hourly([0.30, 0.10, 0.05, 0.25, 0.30, 0.08, 0.06, 0.30, 0.30, 0.30, 0.30, 0.30]))
        plan = plan_chain(grid, self.WASH, self.DRY, 1, pending_dry=1, pending_dry_washed_at=[T0])
        self.check(plan, 1, pending=1)
        loose = next(j for j in plan.jobs if j.load == 0)
        self.assertLessEqual(loose.start, 36)
        self.assertLessEqual(plan.cost, plan.cost_asap + 1e-6)


class PresenceTest(unittest.TestCase):
    def test_merge_and_is_away(self):
        away = merge([(50.0, 60.0), (10.0, 20.0), (15.0, 30.0), (30.0, 35.0), (70.0, 70.0)])
        self.assertEqual(away, [(10.0, 35.0), (50.0, 60.0)])
        self.assertTrue(is_away(away, 10.0))
        self.assertTrue(is_away(away, 34.9))
        self.assertFalse(is_away(away, 35.0))  # het einde zelf telt als weer thuis
        self.assertFalse(is_away(away, 40.0))
        self.assertFalse(is_away([], 40.0))


class HeatingTest(unittest.TestCase):
    def records(self):
        out = []
        for i in range(30):
            dd = 4 + (i % 10)
            noise = 0.15 * ((i * 7) % 5 - 2)
            out.append(DayRecord(f"2026-01-{i + 1:02d}", 0.8 + 0.55 * dd + noise, dd))
        return out

    def test_fit_recovers_base_and_slope(self):
        model = fit(self.records())
        self.assertAlmostEqual(model.m3_per_degree_day, 0.55, delta=0.05)
        self.assertAlmostEqual(model.base_m3, 0.8, delta=0.4)
        self.assertGreater(model.r2, 0.9)

    def test_too_little_data(self):
        self.assertIsNone(fit(self.records()[:5]))

    def test_implied_cop(self):
        records = self.records()
        model = fit(records)
        # airco-dagen: 3 m3 gas minder, vervangen door 3*9.77*0.95/3.5 kWh stroom
        heat = 3 * 9.77 * 0.95
        airco_days = [DayRecord(f"2026-02-{i + 1:02d}", 0.8 + 0.55 * 8 - 3, 8, airco_kwh=heat / 3.5) for i in range(5)]
        cop = implied_cop(records + airco_days, model, 0.95)
        self.assertAlmostEqual(cop, 3.5, delta=0.4)
        self.assertEqual(fit(records + airco_days).days, 30)

    def test_cop_curve(self):
        self.assertAlmostEqual(cop_at(7, 4.0, 2.5), 4.0)
        self.assertAlmostEqual(cop_at(-7, 4.0, 2.5), 2.5)
        self.assertAlmostEqual(cop_at(0, 4.0, 2.5), 3.25)
        self.assertEqual(cop_at(-40, 4.0, 2.5), 1.0)

    def test_hourly_advice(self):
        model = fit(self.records())
        hours = [(T0, 0.20, 5.0), (T0 + 3600, 0.60, 5.0)]
        cheap, pricey = hourly_advice(hours, 1.30, 0.95, 4.0, 2.5, 20.0, model)
        self.assertAlmostEqual(cheap.gas_cost, 1.30 / (9.77 * 0.95), places=3)
        self.assertTrue(cheap.airco_cheaper)
        self.assertFalse(pricey.airco_cheaper)
        self.assertGreater(cheap.saving, 0)
        self.assertEqual(pricey.saving, 0)


class SplitTest(unittest.TestCase):
    """Twee beurten die als één cyclus zijn geteld, weer uit elkaar halen."""

    def merged(self):
        # 20 minuten stand-by van 8 W (boven de stopdrempel) tussen twee wasbeurten
        segments = [(15, 2000), (40, 150), (30, 300), (10, 500), (20, 8), (15, 2000), (40, 150), (30, 300), (10, 500)]
        cycles, _ = run(CycleDetector(), segments + IDLE)
        self.assertEqual(len(cycles), 1)
        return cycles[0]

    def test_quiet_gap_is_the_standby_period(self):
        first, blocks = quiet_gap(self.merged())
        self.assertEqual(first * SLOT_S, 95 * 60)
        self.assertEqual(blocks * SLOT_S, 20 * 60)

    def test_split_at_quiet_gap(self):
        cycle = self.merged()
        a, b = split_cycle(cycle)
        self.assertAlmostEqual(a.duration_s, 95 * 60, delta=1)
        self.assertAlmostEqual(b.duration_s, 95 * 60, delta=SLOT_S)
        self.assertAlmostEqual(a.energy_kwh, b.energy_kwh, delta=0.02)
        self.assertAlmostEqual(a.energy_kwh + b.energy_kwh, cycle.energy_kwh, delta=0.01)
        self.assertEqual(a.start, cycle.start)
        self.assertAlmostEqual(b.end, cycle.end, delta=1)
        self.assertNotEqual(a.cycle_id, b.cycle_id)

    def test_split_at_given_moment(self):
        cycle = self.merged()
        a, b = split_cycle(cycle, at_s=100 * 60)
        self.assertEqual(a.duration_s, 100 * 60)
        self.assertEqual(b.start, cycle.start + 100 * 60)
        self.assertAlmostEqual(a.energy_kwh + b.energy_kwh, cycle.energy_kwh, delta=0.001)

    def test_split_outside_cycle_fails(self):
        cycle = self.merged()
        for at in (0, cycle.duration_s + SLOT_S):
            with self.assertRaises(ValueError):
                split_cycle(cycle, at_s=at)

    def test_detail_is_kept_per_30_seconds(self):
        cycle = self.merged()
        self.assertEqual(cycle.step_s, DETAIL_S)
        self.assertEqual(len(cycle.detail), round(cycle.duration_s / DETAIL_S))
        self.assertEqual(len(cycle.profile), round(cycle.duration_s / SLOT_S))
        wh = sum(w * DETAIL_S / 3600 for w in cycle.detail)
        self.assertAlmostEqual(wh / 1000, cycle.energy_kwh, delta=0.001)

    def test_split_on_half_minute(self):
        cycle = self.merged()
        a, b = split_cycle(cycle, at_s=97.5 * 60)
        self.assertEqual(a.duration_s, 97.5 * 60)
        self.assertEqual(b.start, cycle.start + 97.5 * 60)
        self.assertEqual(len(a.detail), 195)
        self.assertEqual(len(a.profile), 20)  # 19 hele blokken en een half blok
        self.assertAlmostEqual(a.energy_kwh + b.energy_kwh, cycle.energy_kwh, delta=0.001)
        for part in (a, b):
            wh = sum(w * min(SLOT_S, part.duration_s - i * SLOT_S) / 3600 for i, w in enumerate(part.profile))
            self.assertAlmostEqual(wh / 1000, part.energy_kwh, delta=0.001)

    def test_old_cycle_without_detail_splits_per_five_minutes(self):
        cycle = self.merged()
        cycle.detail = []
        self.assertEqual(cycle.step_s, SLOT_S)
        a, b = split_cycle(cycle, at_s=97.5 * 60)  # afgerond op 100 minuten
        self.assertEqual(a.duration_s, 100 * 60)
        self.assertEqual(a.detail, [])
        self.assertAlmostEqual(a.energy_kwh + b.energy_kwh, cycle.energy_kwh, delta=0.001)

    def test_split_parts_match_learned_program(self):
        programs = [learned("Katoen 40", [(15, 2000), (40, 150), (30, 300), (10, 500)])]
        a, b = split_cycle(self.merged())
        self.assertIsNone(match(self.merged(), programs).program)
        self.assertEqual(match(a, programs).program.name, "Katoen 40")
        self.assertEqual(match(b, programs).program.name, "Katoen 40")


def run_states(detector, script, t=T0, step=10):
    """script: [(seconden, status, watt)]. Meldt elke status eenmaal en daarna elke `step` s het vermogen."""
    cycles = []
    for seconds, phase, watt in script:
        c = detector.update_state(t, phase)
        if c:
            cycles.append(c)
        for _ in range(int(seconds / step)):
            c = detector.update(t, watt)
            if c:
                cycles.append(c)
            t += step
    c = detector.update_state(t, OTHER)
    if c:
        cycles.append(c)
    return cycles, t


class StateSensorTest(unittest.TestCase):
    """Een slim apparaat meldt zelf wanneer het draait: idle, ready to start, running, paused, end of cycle."""

    def detector(self, min_running=60):
        return CycleDetector(DetectorConfig(state_mode=True, start_delay_s=min_running))

    def test_cycle_follows_state_not_power(self):
        # voor en na de cyclus trekt het apparaat ook stroom; alleen 'running' telt
        cycles, _ = run_states(
            self.detector(),
            [(600, OTHER, 40), (1800, RUNNING, 1800), (1800, RUNNING, 3), (900, RUNNING, 1500), (600, OTHER, 40)],
        )
        self.assertEqual(len(cycles), 1)
        cycle = cycles[0]
        self.assertEqual(cycle.start, T0 + 600)
        self.assertEqual(cycle.duration_s, 4500)  # ook de 30 minuten op 3 W horen erbij
        self.assertAlmostEqual(cycle.energy_kwh, 0.9 + 0.0015 + 0.375, delta=0.01)
        self.assertEqual(cycle.paused_s, 0)

    def test_short_running_before_delayed_start_does_not_start(self):
        # idle -> ready to start -> running (kort) -> delayed start -> running
        detector = self.detector(min_running=60)
        cycles, _ = run_states(
            detector,
            [(60, OTHER, 2), (20, RUNNING, 2), (3600, OTHER, 2), (2400, RUNNING, 1500), (300, OTHER, 2)],
        )
        self.assertEqual(len(cycles), 1)
        self.assertEqual(cycles[0].start, T0 + 60 + 20 + 3600)
        self.assertEqual(cycles[0].duration_s, 2400)

    def test_running_shorter_than_minimum_is_no_cycle(self):
        detector = self.detector(min_running=120)
        cycles, _ = run_states(detector, [(100, RUNNING, 1500), (600, OTHER, 2)])
        self.assertEqual(cycles, [])
        self.assertFalse(detector.running)
        self.assertIsNone(detector.start)

    def test_becomes_running_only_after_minimum(self):
        detector = self.detector(min_running=60)
        detector.update_state(T0, RUNNING)
        detector.update(T0 + 50, 1500)
        self.assertFalse(detector.running)
        detector.update(T0 + 60, 1500)
        self.assertTrue(detector.running)

    def test_pause_is_not_counted(self):
        # running -> paused (deur open, 10 minuten) -> running -> end of cycle
        cycles, end = run_states(
            self.detector(),
            [(1200, RUNNING, 1800), (600, PAUSED, 5), (1800, RUNNING, 900)],
        )
        cycle = cycles[0]
        self.assertEqual(cycle.paused_s, 600)
        self.assertEqual(cycle.duration_s, 3000)
        self.assertEqual(cycle.end, end)
        self.assertEqual(cycle.end - cycle.start, 3600)
        # het verbruik tijdens de pauze telt niet mee en het verloop sluit aan
        self.assertAlmostEqual(cycle.energy_kwh, 0.6 + 0.45, delta=0.01)
        self.assertEqual(len(cycle.detail), 100)
        self.assertEqual(len(cycle.profile), 10)
        self.assertEqual(cycle.detail[39], 1800)
        self.assertEqual(cycle.detail[41], 900)
        self.assertNotIn(5, cycle.detail)

    def test_stopped_while_paused_ends_at_pause(self):
        cycles, _ = run_states(self.detector(), [(1800, RUNNING, 1500), (900, PAUSED, 5), (60, OTHER, 2)])
        cycle = cycles[0]
        self.assertEqual(cycle.end, T0 + 1800)
        self.assertEqual(cycle.duration_s, 1800)
        self.assertEqual(cycle.paused_s, 0)

    def test_other_state_right_after_restart_does_not_end_cycle(self):
        # een integratie die na de herstart nog verbinding maakt, meldt even iets anders dan 'running'
        first = self.detector()
        first.update_state(T0, RUNNING)
        for i in range(1, 121):
            first.update(T0 + i * 10, 1500)
        second = self.detector()
        second.load(first.to_dict(), now=T0 + 1320, fill_s=900)
        second.hold_until = T0 + 1320 + 600
        self.assertIsNone(second.update_state(T0 + 1330, OTHER))
        self.assertTrue(second.running)
        self.assertIsNone(second.update_state(T0 + 1400, RUNNING))
        self.assertIsNone(second.other_since)
        for i in range(1, 121):
            second.update(T0 + 1400 + i * 10, 1500)
        cycle = second.update_state(T0 + 2600, OTHER)  # na het wachten: gewoon het einde
        self.assertEqual((cycle.start, cycle.end), (T0, T0 + 2600))
        self.assertAlmostEqual(cycle.energy_kwh, 1.5 * 2600 / 3600, delta=0.01)

    def test_program_ended_during_restart_ends_at_first_other_state(self):
        first = self.detector()
        first.update_state(T0, RUNNING)
        for i in range(1, 121):
            first.update(T0 + i * 10, 1500)
        second = self.detector()
        second.load(first.to_dict(), now=T0 + 1320, fill_s=900)
        second.hold_until = T0 + 1320 + 600
        second.update(T0 + 1320, 2)
        self.assertIsNone(second.update_state(T0 + 1320, OTHER))  # klaar tijdens de herstart
        self.assertIsNone(second.update(T0 + 1800))
        cycle = second.update(T0 + 1920)  # het wachten is voorbij
        self.assertEqual(cycle.end, T0 + 1320)
        self.assertAlmostEqual(cycle.energy_kwh, 1.5 * 1320 / 3600, delta=0.01)
        self.assertFalse(second.running)
        self.assertIsNone(second.hold_until)

    def test_state_survives_restart_during_pause(self):
        first = self.detector()
        first.update_state(T0, RUNNING)
        for i in range(1, 121):
            first.update(T0 + i * 10, 1500)
        first.update_state(T0 + 1200, PAUSED)
        second = self.detector()
        second.load(first.to_dict())
        second.update_state(T0 + 1500, RUNNING)
        for i in range(1, 121):
            second.update(T0 + 1500 + i * 10, 1500)
        cycle = second.update_state(T0 + 2700, OTHER)
        self.assertEqual(cycle.paused_s, 300)
        self.assertEqual(cycle.duration_s, 2400)

    def test_split_cycle_with_pause(self):
        cycles, _ = run_states(self.detector(), [(1200, RUNNING, 1800), (600, PAUSED, 5), (1800, RUNNING, 900)])
        a, b = split_cycle(cycles[0], at_s=1200)
        self.assertEqual((a.duration_s, b.duration_s), (1200, 1800))
        self.assertAlmostEqual(a.energy_kwh + b.energy_kwh, cycles[0].energy_kwh, delta=0.001)


class AdjustTest(unittest.TestCase):
    """Begin en einde van een cyclus verleggen: inkorten uit het verloop, verlengen uit ruwe metingen."""

    WASH = [(15, 2000), (40, 150), (30, 300), (10, 500)]

    def cycle(self):
        cycles, _ = run(CycleDetector(), self.WASH + IDLE)
        return cycles[0]

    def samples(self, before=30):
        """Dezelfde was als ruwe metingen per 30 seconden, met rust ervoor en erna."""
        out, t = [], T0 - before * 60
        for minutes, watt in [(before, 1)] + self.WASH + IDLE:
            for _ in range(minutes * 2):
                out.append((t, watt))
                t += 30
        return out

    def test_trim_start_and_end(self):
        cycle = self.cycle()
        cycle.program_id = "abc"
        short = trim_cycle(cycle, cycle.start + 15 * 60, cycle.end - 10 * 60)
        self.assertEqual((short.start, short.end), (cycle.start + 900, cycle.end - 600))
        self.assertEqual(short.duration_s, 70 * 60)
        self.assertAlmostEqual(short.energy_kwh, 0.25, delta=0.001)  # 40 min 150 W en 30 min 300 W
        self.assertEqual((len(short.detail), len(short.profile)), (140, 14))
        self.assertEqual(short.peak_w, 300)
        self.assertEqual(short.cycle_id, str(int(cycle.start + 900)))
        self.assertEqual(short.program_id, "abc")

    def test_trim_on_half_minute(self):
        cycle = self.cycle()
        short = trim_cycle(cycle, cycle.start, cycle.end - 150)
        self.assertEqual(short.duration_s, 95 * 60 - 150)
        self.assertEqual(len(short.detail), 185)
        self.assertEqual(len(short.profile), 19)  # 18 hele blokken en een half blok
        self.assertAlmostEqual(short.energy_kwh, cycle.energy_kwh - 500 * 150 / 3.6e6, delta=0.001)

    def test_trim_old_cycle_moves_start_per_five_minutes(self):
        cycle = self.cycle()
        cycle.detail = []
        short = trim_cycle(cycle, cycle.start + 7 * 60, cycle.end)  # afgerond op 5 minuten
        self.assertEqual(short.start, cycle.start + 300)
        self.assertEqual(short.detail, [])
        self.assertEqual(len(short.profile), 18)

    def test_trim_keeps_pause_and_end(self):
        cfg = DetectorConfig(state_mode=True, start_delay_s=60)
        cycles, _ = run_states(CycleDetector(cfg), [(1200, RUNNING, 1800), (600, PAUSED, 5), (1800, RUNNING, 900)])
        cycle = cycles[0]
        short = trim_cycle(cycle, cycle.start, cycle.end - 300)
        self.assertEqual(short.end, cycle.end - 300)
        self.assertEqual(short.paused_s, 600)
        self.assertEqual(short.duration_s, cycle.duration_s - 300)
        self.assertAlmostEqual(short.energy_kwh, cycle.energy_kwh - 900 * 300 / 3.6e6, delta=0.001)

    def test_trim_nothing_left_fails(self):
        cycle = self.cycle()
        for start, end in ((cycle.end, cycle.end), (cycle.start + 3600, cycle.start + 1800)):
            with self.assertRaises(ValueError):
                trim_cycle(cycle, start, end)

    def test_measure_equals_live_cycle(self):
        cycle = self.cycle()
        measured = measure_cycle(self.samples(), cycle.start, cycle.end)
        self.assertEqual((measured.start, measured.end, measured.paused_s), (cycle.start, cycle.end, 0))
        self.assertAlmostEqual(measured.energy_kwh, cycle.energy_kwh, delta=0.0001)
        self.assertEqual(measured.detail, cycle.detail)
        self.assertEqual(measured.profile, cycle.profile)
        self.assertEqual(measured.peak_w, cycle.peak_w)

    def test_measure_longer_period(self):
        cycle = self.cycle()
        measured = measure_cycle(self.samples(), cycle.start - 600, cycle.end + 300)
        self.assertEqual(measured.duration_s, cycle.duration_s + 900)
        self.assertEqual(measured.detail[:20], [1.0] * 20)
        self.assertEqual(measured.detail[20:-10], cycle.detail)
        self.assertAlmostEqual(measured.energy_kwh, cycle.energy_kwh + 900 / 3.6e6, delta=0.0001)
        self.assertEqual(measured.cycle_id, str(int(cycle.start - 600)))

    def test_measure_holds_last_value_before_start(self):
        # een sensor die alleen bij verandering meldt: de waarde van voor het begin geldt vanaf het begin
        measured = measure_cycle([(T0 - 500, 1000), (T0 + 1800, 0)], T0, T0 + 3600)
        self.assertAlmostEqual(measured.energy_kwh, 0.5, delta=0.0001)
        self.assertEqual(measured.peak_w, 1000)

    def test_measure_skips_pauses(self):
        samples = [(T0 - 60, 0), (T0, 1800), (T0 + 1200, 5), (T0 + 1800, 900), (T0 + 3600, 2)]
        measured = measure_cycle(samples, T0, T0 + 3600, [(T0 + 1200, T0 + 1800)])
        self.assertEqual(measured.paused_s, 600)
        self.assertEqual(measured.duration_s, 3000)
        self.assertAlmostEqual(measured.energy_kwh, 1.05, delta=0.0001)  # 20 min 1800 W en 30 min 900 W
        self.assertEqual(len(measured.detail), 100)
        self.assertEqual(measured.detail[39:41], [1800.0, 900.0])  # de pauze zit niet in het verloop

    def test_measure_without_data_fails(self):
        for samples in ([], [(T0 + 600, 100)]):
            with self.assertRaises(ValueError):
                measure_cycle(samples, T0, T0 + 3600)


if __name__ == "__main__":
    unittest.main()
