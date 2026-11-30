# Energie Adviseur

Zelflerende integratie voor Home Assistant. Hij leert de programma's van je wasmachine, droger en vaatwasser uit hun stroomverbruik en adviseert wanneer je ze het goedkoopst aanzet. Daarnaast leert hij de warmtevraag van je huis uit het gasverbruik en vergelijkt hij stoken op gas met stoken met de airco's.

De integratie geeft alleen advies; hij schakelt zelf niets.

## Installeren

### Via de Marketplace (Home Assistant 2026.11 of nieuwer)

1. Open [deze link](https://my.home-assistant.io/redirect/marketplace_repository/?owner=basschoren&repository=energie-adviseur&category=integration) op een apparaat waarop je bij Home Assistant bent ingelogd. De Marketplace biedt aan om de repository als aangepaste repository toe te voegen.
2. Installeer *Energie Adviseur* vanuit **Instellingen → Marketplace**.
3. Ga naar **Instellingen → Apparaten & diensten → Integratie toevoegen** en zoek op *Energie Adviseur*.

Op Home Assistant 2026.10 voeg je dezelfde repository in HACS toe als aangepaste repository van het type *Integratie*.

### Handmatig

1. Kopieer de map `custom_components/energie_adviseur` naar de map `config/custom_components/` van Home Assistant (bijvoorbeeld via de Samba- of File editor-app).
2. Herstart Home Assistant.
3. Ga naar **Instellingen → Apparaten & diensten → Integratie toevoegen** en zoek op *Energie Adviseur*.

## Instellen

Voeg de integratie meerdere keren toe; elke keer maak je één onderdeel aan.

| Volgorde | Onderdeel | Wat je invult |
|---|---|---|
| 1 | Algemene instellingen | Prijssensor, zonne-forecast, basisverbruik, aftrek op teruglevering, optioneel een lokale AI en agenda's voor aanwezigheid |
| 2 | Droger | Vermogenssensor en drempels |
| 3 | Wasmachine | Vermogenssensor, drempels en de gekoppelde droger |
| 4 | Vaatwasser en overige apparaten | Vermogenssensor en drempels |
| 5 | Verwarming | Gasmeter, binnen- en buitentemperatuur, verbruik van de airco's, gasprijs, COP |

Instellingen wijzig je later via **Configureren** bij het onderdeel.

### Prijssensor
De sensor moet de prijzen van vandaag en morgen als lijst in zijn attributen hebben. Dat is zo bij onder meer Nordpool, ENTSO-e, Frank Energie, Zonneplan en de Tibber-prijssensoren uit HACS. De sensor *Huidige stroomprijs* van Energie Adviseur toont in zijn attributen hoeveel prijsblokken er zijn gevonden; staat daar 0, dan past het formaat niet.

### Slim apparaat met een statussensor

Meldt je apparaat zelf zijn toestand (bijvoorbeeld een vaatwasser met de statussen *Idle*, *Ready To Start*, *Running*, *Paused* en *End Of Cycle*), vul dan bij het apparaat de **Statussensor** in. De status bepaalt dan wanneer een cyclus begint en eindigt; de vermogensdrempels gelden niet meer. Het vermogen blijft nodig voor het verbruik.

- **Statussen die 'actief' betekenen**: standaard `running`. Hoofdletters maken niet uit.
- **Statussen die 'gepauzeerd' betekenen**: standaard `paused`, bijvoorbeeld als de deur opengaat. De tijd in pauze telt niet mee in de duur en het verbruik tijdens de pauze ook niet.
- **Minimaal actief voor start**: zo lang moet de status onafgebroken actief zijn voordat een cyclus begint. Springt de status eerder naar iets anders, zoals *Delayed Start* bij een uitgestelde start, dan begint er niets.

Een cyclus eindigt zodra de status iets anders wordt dan actief of gepauzeerd. Meldt de sensor even niets (*unavailable* of *unknown*), dan blijft de laatste status gelden. Historie inlezen en *Opnieuw ophalen* gebruiken ook de historie van de statussensor.

### Herstart van Home Assistant tijdens een programma

Draait een apparaat terwijl Home Assistant herstart, dan loopt na de herstart dezelfde beurt verder: met hetzelfde begin, en met de naam die je de beurt al had gegeven. Het begin van een beurt wordt meteen bewaard, en bij het afsluiten van Home Assistant ook de stand van de meting. Een herstart van hooguit 15 minuten telt mee met het laatst gemeten vermogen.

De eerste 10 minuten na de herstart sluit oude of tijdelijk afwijkende informatie de beurt niet af: met alleen een vermogenssensor wacht de integratie op een nieuwe meting, en met een statussensor telt een status die even iets anders meldt (een integratie die nog verbinding maakt) niet als einde. Was het programma tijdens de herstart al klaar, dan eindigt de cyclus op het moment van de herstart.

### Aanwezigheid uit je agenda

Kies bij de algemene instellingen een of meer agenda's bij *Agenda's voor aanwezigheid*. Tijdens afspraken waarin je op **bezet** staat, ben je niet thuis: voor die tijd wordt geen start gepland, niet in de wasdag en niet in het advies per apparaat. Een afspraak die op **vrij** staat telt niet mee, en een afspraak die je hebt afgewezen ook niet. Een apparaat mag wel doordraaien terwijl je weg bent; het gaat om het moment van aanzetten.

Bezet of vrij wordt gelezen uit Google Agenda. Bij andere agenda's (bijvoorbeeld een lokale agenda *Afwezig* die je zelf bijhoudt) telt elke afspraak als bezet. De agenda's worden elke 5 minuten gelezen, 3 dagen vooruit. Het attribuut `afwezig` van **Wasplanning** en **Dagadvies** laat zien welke perioden zijn gevonden.

### Aftrek op teruglevering
Dit is hoeveel een teruggeleverde kWh minder oplevert dan een afgenomen kWh kost. Bij 0 maakt het voor de kosten niet uit of je eigen zonnestroom gebruikt, en telt de zonne-forecast dus niet mee. Vul hier het werkelijke verschil in zodra je voor teruglevering minder krijgt dan je voor afname betaalt.

### Zonne-overschot: wat een apparaat ervan kan gebruiken
Per blok van 5 minuten is het overschot de opwek min het verbruik van het huis. Een apparaat gebruikt daarvan wat het op dat moment nodig heeft; de rest komt van het net. Een vaatwasser die 1800 W trekt bij 1200 W overschot rekent dus 1200 W tegen de prijs van zonnestroom en 600 W tegen de netprijs. Het attribuut `waarvan_zonnestroom_kwh` van **Beste starttijd** laat zien hoeveel van de beurt uit eigen opwek komt.

**Andere apparaten tellen mee.** Overschot dat een ander apparaat al gebruikt, is er niet nog een keer:

- een beurt die nu draait telt mee met het resterende verloop van zijn programma;
- de beurten uit de **Wasplanning** tellen mee voor het advies van de andere apparaten;
- de wasplanning zelf houdt rekening met beurten van andere apparaten die al draaien.

Een advies telt niet mee als geplande beurt. Dat is er altijd, ook als je het apparaat vandaag niet gebruikt; anders zouden apparaten elkaar ontwijken voor beurten die nooit komen.

**Metingen van nu (optioneel).** De planning rekent met de zonne-forecast en het ingestelde basisverbruik. Kies je bij de algemene instellingen ook de sensoren hieronder, dan sturen de metingen de eerstkomende uren bij:

- **Sensor met de opwek van nu**: het vermogen van je omvormer. Wekt je dak nu meer of minder op dan verwacht, dan schuift de verwachting mee.
- **Sensor met het netvermogen van nu**: het vermogen op de slimme meter, positief bij afname en negatief bij teruglevering. Opwek plus netvermogen is wat het huis nu verbruikt; daar gaan de apparaten die apart worden gepland weer af.

De metingen worden over ongeveer 10 minuten gemiddeld, zodat een wolk het advies niet laat omslaan. Ze wegen nu volledig mee en steeds minder naarmate het verder vooruit is; na 3 uur gelden weer alleen de forecast en het basisverbruik. Is een sensor niet beschikbaar (een omvormer die 's nachts uit staat), dan valt de planning daarvoor terug op de forecast. De attributen `opwek_gemeten_w` en `huisverbruik_gemeten_w` van **Huidige stroomprijs** tonen waarmee wordt gerekend.

## Programma's leren

1. Draai een programma. Na afloop verschijnt de melding *onbekend programma*.
2. Typ een naam bij **Laatste cyclus benoemen**, of kies een bestaand programma bij **Laatste cyclus toewijzen**.
3. Vanaf dan herkent de integratie dat programma aan duur, verbruik en profielvorm. Elke herkende cyclus scherpt het gemiddelde aan.

Eerdere cycli inlezen kan met de dienst `energie_adviseur.import_history` (standaard de laatste 10 dagen; verder terug bewaart Home Assistant de ruwe metingen meestal niet). Onbekende cycli staan als attribuut bij de sensor *Laatste programma*; benoem er één per programma met `energie_adviseur.label_cycle` en de rest wordt automatisch meegenomen.

### De pagina Energie Adviseur

In de zijbalk van Home Assistant staat de pagina **Energie Adviseur** (alleen voor beheerders). Per apparaat kun je daar:

- **Historie inlezen**: kies het aantal dagen en klik op *Historie inlezen*.
- **Cycli een naam geven**: kies bij de cyclus een programma uit de lijst, of kies *Nieuw programma…* en typ een naam. Een nieuwe naam wordt als programma bewaard en staat de volgende keer in de lijst.
- **Een lopend programma alvast benoemen**: draait het apparaat, dan staat bovenaan de kaart *Draait nu*. Typ daar welk programma je hebt gestart; zodra de cyclus klaar is krijgt hij die naam, ook als de integratie het programma anders niet had herkend. Met *Naam wissen* laat je het weer aan de herkenning over. Zonder de pagina kan het met de actie `energie_adviseur.label_running_cycle`.
- **Programma's hernoemen of verwijderen**: klik bij *Geleerde programma's* op een programma. Geef je het de naam van een ander programma, dan vraagt de pagina of je ze wilt samenvoegen; de cycli komen dan bij elkaar. Verwijder je een programma, dan staan de cycli ervan weer bij *Zonder naam*.
- **Cycli splitsen**: klik in de grafiek op het moment waar geknipt moet worden. Je ziet de duur en het verbruik van beide delen voordat je bevestigt, en je kunt één deel laten vervallen. De oranje band is de rustigste periode; met *Rustigste periode gebruiken* knip je die er in één keer tussenuit.
- **Begin of einde aanpassen**: is het begin of het einde van een cyclus niet goed herkend, klik dan op *Begin/einde aanpassen*. De grafiek toont dan ook het gemeten vermogen tot een uur voor en na de cyclus. Klik in de grafiek om het begin of het einde te verleggen (de dichtstbijzijnde lijn verspringt), of vul in hoeveel minuten het begin of het einde moet verschuiven: negatief is eerder, positief is later. Je ziet de nieuwe tijden en duur voordat je bevestigt. De cyclus houdt zijn naam en het programma wordt opnieuw berekend, zodat het advies met de juiste duur en het juiste verbruik rekent.

- **Cycli verwijderen**: met *Verwijderen* haal je een cyclus weg, bijvoorbeeld als dezelfde beurt twee keer is herkend. Het programma wordt opnieuw berekend en historie inlezen haalt de cyclus niet terug.

- **Ongedaan maken**: bij elk deel van een gesplitste cyclus en bij een cyclus waarvan je het begin of einde hebt aangepast staat *Ongedaan maken*. Dat zet de cyclus van voor de splitsing of aanpassing terug. Bij meerdere wijzigingen ga je stap voor stap terug.
- **Opnieuw ophalen**: leest de periode van een cyclus opnieuw uit de historie van Home Assistant. Gebruik dit voor cycli die zijn ingelezen of gesplitst met een versie ouder dan 0.5: die zijn alleen per 5 minuten bewaard en hebben geen bewaarde cyclus van voor de splitsing. Dit kan zolang Home Assistant de ruwe metingen nog heeft (standaard ongeveer 10 dagen).

Splitsen gaat per 30 seconden. Na een klik in de grafiek stel je het moment fijn af met het minutenveld of met de pijltjestoetsen (Shift verspringt 5 minuten). Namen die je aan delen had gegeven, vervallen als je de splitsing ongedaan maakt.

Begin en einde aanpassen gaat ook per 30 seconden. Inkorten gebruikt het bewaarde verloop en kan altijd; bij een cyclus met een pauze (apparaat met statussensor) wordt ook dan opnieuw gemeten zolang de historie er is, zodat de pauze op de goede plek blijft. Voor verlengen wordt de nieuwe periode opnieuw gemeten uit de historie van Home Assistant; dat kan zolang de ruwe metingen er nog zijn (standaard ongeveer 10 dagen). Een cyclus kan niet over een andere cyclus heen worden verlengd.

Na een update van de integratie moet je Home Assistant herstarten voordat de pagina verschijnt.

### Cycli splitsen met een actie

Soms telt de integratie twee beurten als één cyclus, bijvoorbeeld als je direct na elkaar wast of als het apparaat na afloop blijft nadraaien (kreukbeveiliging). Bij elke onbekende cyclus staat daarom een `rustigste_periode`: het moment midden in de cyclus waarop het verbruik het laagst was.

Zonder de pagina kan het ook, met de actie `energie_adviseur.split_cycle`:

```yaml
action: energie_adviseur.split_cycle
data:
  appliance: Wasmachine
  cycle_id: "1794127739"
```

- Zonder `minutes` wordt geknipt op de rustigste periode; die periode zelf vervalt.
- Met `minutes` knip je op een zelf gekozen aantal minuten na de start, per halve minuut (bijvoorbeeld `97.5`).
- Met de actie `energie_adviseur.restore_cycle` maak je een splitsing ongedaan of haal je de cyclus opnieuw uit de historie.
- Met `keep: first` of `keep: second` bewaar je maar één deel, bijvoorbeeld om het nadraaien weg te gooien.

De delen worden daarna meteen vergeleken met de programma's die je al hebt geleerd. Bij `appliance` mag je de naam van het apparaat invullen.

### Begin en einde aanpassen met een actie

Met de actie `energie_adviseur.adjust_cycle` verschuif je het begin of het einde van een cyclus, in minuten per halve minuut:

```yaml
action: energie_adviseur.adjust_cycle
data:
  appliance: Vaatwasser
  cycle_id: "1794127739"
  start_shift: -10   # het begin 10 minuten eerder
  end_shift: 5       # het einde 5 minuten later
```

- Negatief is eerder, positief is later. Laat je `start_shift` of `end_shift` weg, dan blijft die kant staan.
- Zonder `cycle_id` geldt de laatste cyclus.
- Verschuift het begin, dan krijgt de cyclus een nieuw id; het antwoord van de actie bevat de aangepaste cyclus.
- Met `energie_adviseur.restore_cycle` zet je de cyclus van voor de aanpassing terug.

Wordt een programma niet herkend of verward met een ander, pas dan de *Tolerantie bij herkennen* aan. Programma's met sterk wisselende duur, zoals sensor-drogen, kun je het best per belading een eigen naam geven.

## Advies gebruiken

Per apparaat:

- **Programma voor advies**: kies wat je wilt draaien.
- **Beste starttijd**, **Verwachte kosten**, **Besparing t.o.v. nu starten**: het beste moment binnen alle bekende prijzen.
- **Beste starttijd vandaag**: het beste moment dat vandaag begint (het programma mag na middernacht doorlopen). Leeg als er vandaag binnen je tijdvenster geen start meer past.
- **Beste starttijd morgen** en **Besparing morgen t.o.v. vandaag**: zodra de prijzen van heel morgen bekend zijn (meestal 's middags). De besparing vergelijkt het beste moment morgen met het beste moment vandaag; is hij negatief, dan is vandaag goedkoper. De kosten van beide dagen staan als attributen bij de sensoren.
- **Nu gunstig om te starten**: aan als nu starten hooguit 2 cent of 5% duurder is dan het beste moment.

Het dagadvies wordt elke dag op het ingestelde tijdstip gemaakt en nog een keer zodra de prijzen van morgen binnen zijn. Dat tweede advies noemt per apparaat het beste moment vandaag en morgen, en wat je bespaart door tot morgen te wachten.

Wasdag (bij de wasmachine):

- Zet **Aantal wasjes vandaag** en kies het **Droogprogramma**.
- **Wasplanning** toont de eerstvolgende stap; het attribuut `planning` bevat alle start- en eindtijden.
- **Programma per ronde**: elke ronde volgt het *Programma voor advies* en het *Droogprogramma*, tot je voor die ronde iets anders kiest met de actie `energie_adviseur.set_round_program`:

  ```yaml
  action: energie_adviseur.set_round_program
  data:
    appliance: Wasmachine
    round: 2
    wash_program: Katoen 60
    dry_program: Strijkdroog
  ```

  Een lege naam laat de ronde weer het gekozen programma volgen. Is een was klaar, dan schuiven de rondes op en ligt de droogbeurt van die ronde klaar met zijn eigen programma. Draait de wasmachine terwijl er nog wasjes op de teller staan, dan is dat ronde 1.
- De planning rekent met de duur en het verbruik van het programma van elke ronde. De wasmachine draait door terwijl de droger bezig is; een droogbeurt begint minstens 10 minuten en hooguit 3 uur na de was van dezelfde ronde, en altijd op dezelfde dag als die was. Dat geldt ook voor een droogbeurt die klaarligt en voor de was die nu draait: is een later moment goedkoper voor de hele wasdag, dan schuift de droogbeurt hooguit 3 uur op, nooit naar morgen. Kan dat niet meer (buiten je tijdvenster, niet thuis of al langer dan 3 uur geleden gewassen), dan staat hij op het eerste moment dat wel kan. Elke beurt houdt zich aan het tijdvenster van zijn eigen apparaat: een droogbeurt mag dus later starten dan de wasmachine als je de droger een later venster hebt gegeven.
- Attributen van **Wasplanning**: `planning` (per stap ook `programma`, `ronde`, `soort` en `kosten`), `rondes`, `droogbeurten_die_klaarliggen`, `kosten`, `besparing` (ten opzichte van alles zo vroeg mogelijk achter elkaar draaien), `wasprogrammas` en `droogprogrammas`. Passen niet alle wasjes binnen de bekende prijzen, dan staan de laatste rondes niet in het plan: `niet_ingepland` telt ze en `toelichting` zegt tot wanneer de prijzen bekend zijn.
- De teller loopt af wanneer een was klaar is. Een was die klaar is maar nog niet gedroogd, blijft in de planning staan. Start je de droger nadat die was klaar was, dan geldt dat als zijn droogbeurt: die verdwijnt uit het plan zodra de droger draait (attribuut `droger_draait_droogbeurt`) en de rest wordt gepland vanaf het moment dat de droger weer vrij is.
- **Droogbeurt gedaan**: heeft de droger een droogbeurt niet apart gezien, bijvoorbeeld omdat je twee keer direct na elkaar droogde en hij dat als één beurt telde, dan blijft er een droogbeurt klaarliggen die er niet meer is. Druk dan op de knop **Droogbeurt gedaan** bij de wasmachine, op *Al gedroogd* in de dashboardkaart, of gebruik de actie `energie_adviseur.mark_dry_done` (met `appliance` de wasmachine of de droger, en eventueel `count`). De oudste droogbeurt die klaarligt verdwijnt uit het overzicht en de planning. Draait de droger nu een droogbeurt die klaarlag, dan blijft die staan zolang er nog andere klaarliggen: die verdwijnt vanzelf zodra de droger klaar is.

Verwarming:

- **Stookadvies** zegt of airco of gas nu goedkoper is; het attribuut `airco_voordeliger` geeft de perioden.
- **Warmtevraag per graaddag** verschijnt na minstens 7 dagen metingen. Bij de eerste start wordt tot 120 dagen historie ingelezen uit de statistieken.
- De COP van de airco's is een aanname die je zelf instelt. **Geschatte COP (indicatief)** is een ruwe schatting uit dagen waarop de airco's draaiden; zon, wind en stookgedrag beïnvloeden die.

## Lokale AI

De berekeningen gebruiken geen AI. Kies je bij de algemene instellingen een AI Task- of gespreksentiteit van Ollama, dan herschrijft die het dagadvies tot een lopende tekst. Lukt dat niet, dan blijft het advies op basis van de regels staan.

Voor een i5-6600T (4 kernen, geen grafische kaart) past een klein model van 3 à 4 miljard parameters:

```bash
ollama pull gemma3:4b
```

Met 8 GB werkgeheugen of minder is `llama3.2:3b` de veiligere keuze. Zet in de Ollama-integratie de besturing van Home Assistant (Assist) voor deze agent uit; dat scheelt veel rekentijd.

## Dashboard

Voorbeeld van een kaart per apparaat (pas de entiteitsnamen aan):

```yaml
type: entities
title: Wasmachine
entities:
  - entity: sensor.wasmachine_status
  - entity: select.wasmachine_programma_voor_advies
  - entity: sensor.wasmachine_beste_starttijd
  - entity: sensor.wasmachine_verwachte_kosten
  - entity: sensor.wasmachine_besparing_t_o_v_nu_starten
  - entity: sensor.wasmachine_beste_starttijd_vandaag
  - entity: sensor.wasmachine_beste_starttijd_morgen
  - entity: sensor.wasmachine_besparing_morgen_t_o_v_vandaag
  - entity: binary_sensor.wasmachine_nu_gunstig_om_te_starten
  - entity: number.wasmachine_aantal_wasjes_vandaag
  - entity: select.wasmachine_droogprogramma
  - entity: sensor.wasmachine_wasplanning
  - entity: text.wasmachine_laatste_cyclus_benoemen
```

Dagadvies als tekst:

```yaml
type: markdown
title: Energieadvies
content: "{{ state_attr('sensor.energie_adviseur_dagadvies', 'advies') }}"
```

### Kaart voor de wasdag en het advies

De integratie levert een dashboardkaart mee: een kaart met het aantal wasjes, het was- en droogprogramma per ronde, de planning als tijdlijn en per apparaat het programma en het beste startmoment. Voeg `/energie_adviseur_static/energie-adviseur-card.js` toe als dashboardbron (Instellingen > Dashboards > Bronnen, type JavaScript-module) en gebruik:

```yaml
type: custom:energie-adviseur-card
laundry:
  appliance: Wasmachine      # naam van de wasmachine in Energie Adviseur
  prefix: wasmachine         # begin van de entiteiten, zoals number.wasmachine_aantal_wasjes_vandaag
appliances:
  - { name: Wasmachine, prefix: wasmachine, icon: mdi:washing-machine }
  - { name: Droger, prefix: droger, icon: mdi:tumble-dryer, also_select: select.wasmachine_droogprogramma }
  - { name: Vaatwasser, prefix: vaatwasser, icon: mdi:dishwasher }
```

De kaart leest alleen entiteiten en schrijft via acties, dus werkt ook voor gebruikers die geen beheerder zijn. Met `also_select` zet de droger zijn programma ook als standaard droogprogramma van de wasdag.

## Automatiseren

Na elke cyclus vuurt de integratie de gebeurtenis `energie_adviseur_cycle_finished` af met `name`, `program`, `duration_min` en `energy_kwh`. Daarmee kun je bijvoorbeeld een melding op je telefoon sturen als de was klaar is.

## Ontwikkelen

- `python -m unittest discover -s tests` test de rekenkern (geen Home Assistant nodig).
- `pytest tests_ha` test de integratie tegen een Home Assistant-kern; hiervoor zijn `pytest-homeassistant-custom-component` en `home-assistant-frontend` nodig. Dit werkt alleen op Linux, macOS of WSL, niet op Windows zelf.
- Bij elke push controleert GitHub Actions de repository met de HACS-actie, hassfest en beide testsets.
