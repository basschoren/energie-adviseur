"""Detecteert cycli van een apparaat uit een vermogenssignaal (W)."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any

from . import DETAIL_S, SLOT_S


@dataclass
class DetectorConfig:
    start_w: float = 10.0
    stop_w: float = 5.0
    start_delay_s: float = 60.0
    stop_delay_s: float = 300.0
    min_duration_s: float = 600.0
    min_energy_kwh: float = 0.03
    # Begin en einde volgen een statussensor in plaats van het vermogen;
    # start_delay_s is dan de tijd die de status minimaal 'running' moet blijven.
    state_mode: bool = False


# Wat een statussensor kan melden, teruggebracht tot wat de detector nodig heeft
RUNNING = "running"
PAUSED = "paused"
OTHER = "other"


@dataclass
class Cycle:
    start: float
    end: float
    energy_kwh: float
    profile: list[float]  # gemiddeld vermogen (W) per blok van SLOT_S
    peak_w: float = 0.0
    program_id: str | None = None
    cycle_id: str = ""
    detail: list[float] = field(default_factory=list)  # W per blok van DETAIL_S; leeg bij cycli van voor 0.5
    paused_s: float = 0.0  # tijd tussen start en eind waarin het apparaat gepauzeerd was; telt niet mee

    @property
    def duration_s(self) -> float:
        """Actieve duur: de pauzes zitten niet in de duur en niet in het verloop."""
        return self.end - self.start - self.paused_s

    @property
    def step_s(self) -> int:
        """Resolutie van het fijnste bewaarde verloop."""
        return DETAIL_S if self.detail else SLOT_S

    @property
    def series(self) -> list[float]:
        """Het fijnste bewaarde verloop: W per blok van step_s."""
        return self.detail or self.profile

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Cycle:
        return cls(**data)


def _to_watts(wh_buckets: list[float], size: float, duration: float) -> list[float]:
    """Wh per blok -> gemiddeld vermogen per blok; het laatste blok kan korter zijn."""
    n = max(1, int(-(-duration // size)))
    out = []
    for i, wh in enumerate((wh_buckets + [0.0] * n)[:n]):
        length = min(size, duration - i * size)
        out.append(round(wh * 3600.0 / length, 1) if length > 0 else 0.0)
    return out


def _regroup(series: list[float], step: float, size: float, duration: float) -> list[float]:
    """Verloop in blokken van `step` omrekenen naar blokken van `size`."""
    wh: list[float] = []
    for i, watt in enumerate(series):
        length = max(0.0, min(step, duration - i * step))
        j = int(i * step // size)
        while len(wh) <= j:
            wh.append(0.0)
        wh[j] += watt * length / 3600.0
    return _to_watts(wh, size, duration)


def _part(cycle: Cycle, first: int, stop: int) -> Cycle | None:
    """Het deel van een cyclus dat de blokken [first, stop) van het fijnste verloop beslaat."""
    if stop <= first:
        return None
    step, series = cycle.step_s, cycle.series
    # het verloop loopt over de actieve tijd; een deel krijgt daarom geen pauze mee
    start = cycle.start + first * step
    duration = min(cycle.duration_s, stop * step) - first * step
    end = start + duration
    piece = list(series[first:stop])
    wh = sum(watt * max(0.0, min(step, duration - i * step)) / 3600.0 for i, watt in enumerate(piece))
    peak = cycle.peak_w if max(piece) >= max(series) else max(piece)
    return Cycle(
        start=start,
        end=end,
        energy_kwh=round(wh / 1000.0, 4),
        profile=_regroup(piece, step, SLOT_S, duration) if cycle.detail else piece,
        peak_w=round(peak, 1),
        cycle_id=str(int(start)),
        detail=piece if cycle.detail else [],
    )


def quiet_gap(cycle: Cycle, edge: int = 2) -> tuple[int, int] | None:
    """De langste rustige periode midden in een cyclus: (eerste blok, aantal blokken).

    Rustig is: hooguit 5 W of 10% van het gemiddelde boven het laagste blok.
    De eerste en laatste `edge` blokken tellen niet mee.
    """
    profile = cycle.profile
    last = len(profile) - edge
    if last - edge < 1:
        return None
    limit = min(profile[edge:last]) + max(5.0, 0.1 * sum(profile) / len(profile))
    best: tuple[int, int] | None = None
    run_start: int | None = None
    for i in range(edge, last + 1):
        quiet = i < last and profile[i] <= limit
        if quiet and run_start is None:
            run_start = i
        elif not quiet and run_start is not None:
            if best is None or i - run_start > best[1]:
                best = (run_start, i - run_start)
            run_start = None
    return best


def split_cycle(cycle: Cycle, at_s: float | None = None) -> tuple[Cycle | None, Cycle | None]:
    """Deel een cyclus in tweeën.

    Zonder `at_s` (seconden na de start) valt de rustigste periode ertussenuit;
    met `at_s` wordt geknipt op het dichtstbijzijnde blok van het fijnste verloop
    (30 seconden, of 5 minuten bij cycli zonder detail).
    """
    step = cycle.step_s
    blocks = len(cycle.series)
    if at_s is None:
        gap = quiet_gap(cycle)
        if gap is None:
            raise ValueError("cyclus is te kort om te splitsen")
        ratio = SLOT_S // step
        first_stop, second_start = gap[0] * ratio, (gap[0] + gap[1]) * ratio
    else:
        first_stop = second_start = round(at_s / step)
        if not 0 < first_stop < blocks:
            raise ValueError("splitspunt ligt buiten de cyclus")
    return _part(cycle, 0, first_stop), _part(cycle, second_start, blocks)


def trim_cycle(cycle: Cycle, start: float, end: float) -> Cycle:
    """Kort een cyclus in tot [start, end], uit het bewaarde verloop.

    Het begin valt op het dichtstbijzijnde blok van het fijnste verloop. Waar een
    pauze precies lag is niet bewaard: die blijft in zijn geheel meetellen.
    """
    step, series = cycle.step_s, cycle.series
    first = max(0, round((start - cycle.start) / step))
    active = cycle.duration_s - first * step - max(0.0, cycle.end - end)
    if first >= len(series) or active <= 0:
        raise ValueError("er blijft niets van de cyclus over")
    piece = list(series[first : first + int(-(-active // step))])
    wh = sum(watt * max(0.0, min(step, active - i * step)) / 3600.0 for i, watt in enumerate(piece))
    peak = cycle.peak_w if max(piece) >= max(series) else max(piece)
    new_start = cycle.start + first * step
    return Cycle(
        start=new_start,
        end=new_start + active + cycle.paused_s,
        energy_kwh=round(wh / 1000.0, 4),
        profile=_regroup(piece, step, SLOT_S, active) if cycle.detail else piece,
        peak_w=round(peak, 1),
        program_id=cycle.program_id,
        cycle_id=str(int(new_start)),
        detail=piece if cycle.detail else [],
        paused_s=cycle.paused_s,
    )


def measure_cycle(
    samples: list[tuple[float, float]], start: float, end: float, pauses: list[tuple[float, float]] | None = None
) -> Cycle:
    """Bouw een cyclus over precies [start, end] uit ruwe metingen [(tijd, W)].

    De laatste meting op of voor `start` geldt vanaf het begin, de laatste meting
    geldt tot `end`. Perioden in `pauses` [(van, tot)] tellen niet mee, net als bij
    een live gemeten cyclus. Zonder meting op of voor `start` is het begin onbekend.
    """
    samples = sorted(samples)
    if end <= start:
        raise ValueError("het einde ligt voor het begin")
    if not samples or samples[0][0] > start + 1:
        raise ValueError("er zijn geen metingen van het begin van deze periode")
    # (tijd, volgorde, soort, waarde): bij gelijke tijd eerst pauze uit, dan meting, dan pauze aan
    events: list[tuple[float, int, str, float]] = [(max(ts, start), 1, "w", watt) for ts, watt in samples if ts < end]
    for begin, stop in pauses or []:
        begin, stop = max(begin, start), min(stop, end)
        if stop > begin:
            events += [(begin, 2, "pause", 0.0), (stop, 0, "resume", 0.0)]
    detector = CycleDetector()
    detector._reset(start=start)
    detector.last_ts = start
    peak = 0.0

    def advance(ts: float) -> None:
        nonlocal peak
        if ts > detector.last_ts and detector.pause_since is None:
            peak = max(peak, detector.last_power)
        detector._advance(ts)

    for ts, _, kind, value in sorted(events, key=lambda e: e[:2]):
        advance(ts)
        if kind == "w":
            detector.last_power = max(0.0, value)
        elif kind == "pause":
            if detector.pause_since is None:
                detector.pause_since = ts
        elif detector.pause_since is not None:
            detector.paused_s += ts - detector.pause_since
            detector.pause_since = None
    advance(end)
    if detector.pause_since is not None:
        detector.paused_s += end - detector.pause_since
    duration = end - start - detector.paused_s
    if duration <= 0:
        raise ValueError("er blijft niets van de cyclus over")
    return Cycle(
        start=start,
        end=end,
        energy_kwh=round(detector.wh / 1000.0, 4),
        profile=_to_watts(detector.buckets, SLOT_S, duration),
        peak_w=round(peak, 1),
        cycle_id=str(int(start)),
        detail=_to_watts(detector.fine, DETAIL_S, duration),
        paused_s=round(detector.paused_s, 1),
    )


@dataclass
class CycleDetector:
    """Toestandsmachine: rust -> kandidaat -> actief -> rust.

    Het laatst gemelde vermogen geldt tot de volgende meting, zoals bij
    sensoren die alleen bij verandering rapporteren.
    """

    config: DetectorConfig = field(default_factory=DetectorConfig)
    running: bool = False
    start: float | None = None  # begin van (kandidaat-)cyclus
    last_ts: float | None = None
    last_power: float = 0.0
    low_since: float | None = None
    wh: float = 0.0
    wh_at_low: float = 0.0
    peak_w: float = 0.0
    buckets: list[float] = field(default_factory=list)  # Wh per blok van SLOT_S
    fine: list[float] = field(default_factory=list)  # Wh per blok van DETAIL_S
    phase: str = OTHER  # laatst gemelde status (alleen met een statussensor)
    pause_since: float | None = None
    paused_s: float = 0.0
    # Na een herstart sluit de detector de beurt die liep tot dit moment niet af op oude
    # gegevens: met vermogen niet zonder nieuwe meting, met een statussensor niet op een
    # status die even iets anders meldt (een integratie die nog verbinding maakt).
    hold_until: float | None = None
    other_since: float | None = None  # sinds wanneer de status tijdens het wachten iets anders meldt

    def update(self, ts: float, power: float | None = None) -> Cycle | None:
        """Verwerk een meting (of een tik zonder nieuwe meting).

        Geeft een Cycle terug op het moment dat een cyclus is afgerond.
        """
        self._advance(ts)
        if power is not None:
            self.last_power = max(0.0, power)
        if self.config.state_mode:
            return self._step_state(ts)
        if power is not None:
            self.hold_until = None  # er is weer gemeten: vanaf nu gaat alles weer gewoon
        p = self.last_power
        cfg = self.config

        if not self.running:
            if p >= cfg.start_w:
                if self.start is None:
                    self._reset(start=ts)
                self.peak_w = max(self.peak_w, p)
                if ts - self.start >= cfg.start_delay_s:
                    self.running = True
            elif self.start is not None:
                self._reset(start=None)
            return None

        self.peak_w = max(self.peak_w, p)
        if p >= cfg.stop_w:
            self.low_since = None
            return None
        if self.low_since is None:
            self.low_since = ts
            self.wh_at_low = self.wh
        if ts - self.low_since < cfg.stop_delay_s:
            return None
        if self.hold_until is not None and ts < self.hold_until:
            return None  # net herstart: eerst een nieuwe meting afwachten
        return self._finish()

    def update_state(self, ts: float, phase: str) -> Cycle | None:
        """Verwerk een statuswijziging van het apparaat: RUNNING, PAUSED of OTHER."""
        self._advance(ts)
        self.phase = phase
        return self._step_state(ts)

    def _advance(self, ts: float) -> None:
        """Tel het verbruik sinds de vorige aanroep mee; tijdens een pauze telt niets."""
        if self.last_ts is not None and ts > self.last_ts and self.start is not None and self.pause_since is None:
            self._integrate(self.last_ts, ts, self.last_power)
        self.last_ts = ts

    def _step_state(self, ts: float) -> Cycle | None:
        """Statussensor: start na start_delay_s onafgebroken RUNNING, einde zodra de status iets anders wordt.

        PAUSED (deur open) houdt de cyclus vast zonder dat de tijd doortelt.
        """
        if not self.running:
            if self.phase == RUNNING:
                if self.start is None:
                    self._reset(start=ts)
                self.peak_w = max(self.peak_w, self.last_power)
                if ts - self.start >= self.config.start_delay_s:
                    self.running = True
            elif self.start is not None:
                # te kort 'running' geweest, bijvoorbeeld vlak voor een uitgestelde start
                self._reset(start=None)
            return None

        self.peak_w = max(self.peak_w, self.last_power)
        if self.phase == RUNNING:
            self.other_since = None
            if self.pause_since is not None:
                self.paused_s += ts - self.pause_since
                self.pause_since = None
            return None
        if self.phase == PAUSED:
            self.other_since = None
            if self.pause_since is None:
                self.pause_since = ts
            return None
        if self.hold_until is not None and ts < self.hold_until:
            # net herstart: een status die even iets anders meldt, sluit de beurt nog niet af
            if self.other_since is None:
                self.other_since = ts
                self.wh_at_low = self.wh
            return None
        return self._finish_state(ts)

    def restored(self, now: float | None = None, fill_s: float = 0.0) -> None:
        """Aanroepen na herstart.

        Een kort gat in de meting (hooguit `fill_s` seconden tot `now`) telt mee met het
        laatst gemelde vermogen, net als de tijd tussen twee metingen. Een langer gat telt
        niet mee: wat het apparaat toen deed is onbekend.
        """
        if now is not None and self.last_ts is not None and 0 <= now - self.last_ts <= fill_s:
            self._advance(now)
        else:
            self.last_ts = None

    @property
    def energy_kwh(self) -> float:
        return self.wh / 1000.0

    def _reset(self, start: float | None) -> None:
        self.start = start
        self.running = False
        self.low_since = None
        self.pause_since = None
        self.paused_s = 0.0
        self.wh = self.wh_at_low = self.peak_w = 0.0
        self.buckets = []
        self.fine = []
        self.hold_until = None
        self.other_since = None

    def _integrate(self, t0: float, t1: float, power: float) -> None:
        assert self.start is not None
        self.wh += power * (t1 - t0) / 3600.0
        origin = self.start + self.paused_s  # pauzes schuiven het verloop op
        for buckets, size in ((self.buckets, SLOT_S), (self.fine, DETAIL_S)):
            t = t0
            while t < t1:
                idx = int((t - origin) // size)
                seg_end = min(t1, origin + (idx + 1) * size)
                while len(buckets) <= idx:
                    buckets.append(0.0)
                buckets[idx] += power * (seg_end - t) / 3600.0
                t = seg_end

    def _finish(self) -> Cycle | None:
        assert self.start is not None and self.low_since is not None
        start, end = self.start, self.low_since
        cycle = Cycle(
            start=start,
            end=end,
            energy_kwh=round(self.wh_at_low / 1000.0, 4),
            profile=_to_watts(self.buckets, SLOT_S, end - start),
            peak_w=round(self.peak_w, 1),
            cycle_id=str(int(start)),
            detail=_to_watts(self.fine, DETAIL_S, end - start),
        )
        self._reset(start=None)
        cfg = self.config
        if cycle.duration_s < cfg.min_duration_s or cycle.energy_kwh < cfg.min_energy_kwh:
            return None
        return cycle

    def _finish_state(self, ts: float) -> Cycle | None:
        assert self.start is not None
        start = self.start
        if self.pause_since is not None:
            end, wh = self.pause_since, self.wh  # gestopt vanuit pauze: einde is het begin van de pauze
        elif self.other_since is not None:
            end, wh = self.other_since, self.wh_at_low  # na een herstart gestopt: einde is de eerste andere status
        else:
            end, wh = ts, self.wh
        duration = end - start - self.paused_s
        cycle = Cycle(
            start=start,
            end=end,
            energy_kwh=round(wh / 1000.0, 4),
            profile=_to_watts(self.buckets, SLOT_S, duration),
            peak_w=round(self.peak_w, 1),
            cycle_id=str(int(start)),
            detail=_to_watts(self.fine, DETAIL_S, duration),
            paused_s=round(self.paused_s, 1),
        )
        self._reset(start=None)
        cfg = self.config
        if cycle.duration_s < cfg.min_duration_s or cycle.energy_kwh < cfg.min_energy_kwh:
            return None
        return cycle

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data.pop("config")
        return data

    def load(self, data: dict[str, Any], now: float | None = None, fill_s: float = 0.0) -> None:
        for key, value in data.items():
            if key != "config" and hasattr(self, key):
                setattr(self, key, value)
        self.restored(now, fill_s)
