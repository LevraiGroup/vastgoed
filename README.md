# Pandenselectiesysteem — Levrai Group

Herhaalbaar systeem dat via BAG/PDOK een mastervoorraad samenstelt en maandelijks
200-500 nog niet behandelde, kansrijke panden oplevert.

**Status:** proefresultaat van 20 panden (Delft) opgeleverd — de controlevraag uit de
briefing. Het volledige systeem wordt pas na inhoudelijke goedkeuring uitgebouwd.

---

## Belangrijkste technische keuze: PDOK WFS, niet de BAG API

De BAG API Individuele Bevragingen (waarvoor de API-key is aangevraagd) is
**niet geschikt** voor deze opdracht. Kadaster stelt expliciet:

> "De API is expliciet niet bedoeld voor bulkbevragingen waarmee veel gegevens in
> 1 keer worden opgevraagd en in een database worden verwerkt. Hiervoor zijn andere
> BAG producten beschikbaar zoals het BAG Extract en de BAG GeoPackage."

Deze opdracht ís bulkverwerking: mastervoorraad, categorie-tellingen over de hele
voorraad, maandelijkse cyclus. Daarom gebruiken we de **PDOK BAG WFS**.

| Bron | Rol in dit systeem |
|---|---|
| **PDOK BAG WFS v2_0** | Primaire bulkbron. Geen key nodig, geen limieten, levert alle benodigde velden. |
| PDOK BAG GeoPackage (7,8 GB) | Reserveroute voor zeer grote steden (Rotterdam/Amsterdam) als partitionering tekortschiet. Maandelijks ververst. |
| BAG API Individuele Bevragingen | Alleen voor **verificatie van losse panden** — waarvoor de API wél bedoeld is. Gebruikt om leads tegen de bronregistratie te controleren. |

De API-key blijft dus nuttig, maar voor steekproefcontrole, niet voor de ingest.

## Twee valkuilen in de PDOK WFS

Beide zijn ontdekt tijdens de bouw en afgevangen in code:

1. **`cql_filter` wordt stilzwijgend genegeerd.** Een query met
   `cql_filter=woonplaats='Delft'` levert géén foutmelding maar `numberMatched=9.978.773`
   — heel Nederland. Alleen **OGC Filter XML** (parameter `filter`) werkt.
   `ingest.py` valideert daarom altijd de hit-count vóór het pagineren.

2. **Paginatieplafond bij `startIndex + count > 51.000`** (harde HTTP 400).
   Delft heeft 61.993 verblijfsobjecten en loopt hier dus tegenaan. Opgelost door
   **partitionering per postcodeprefix**, recursief gesplitst tot elke partitie
   onder het plafond past. Objecten zonder postcode (1.649 in Delft) worden apart
   opgehaald met `PropertyIsNull` — `Not(PropertyIsLike *)` matcht ze niet.

Resultaat: **100,0% dekking** (61.993 van 61.993), gededupliceerd op VBO-ID.

## Koppelsleutels

- **`pandidentificatie`** — primaire sleutel; alle verblijfsobjecten worden hierop
  gegroepeerd tot één acquisitielead (briefing sectie 1).
- **`identificatie`** (VBO) — deduplicatie over partitiegrenzen.

> **Let op:** `gebruiksdoel` is een **meerwaardig veld**. Waarden als
> `'winkelfunctie,woonfunctie'` komen voor op één VBO (87x in Delft). Zonder splitsen
> op komma missen we juist de gemengde panden die deze opdracht zoekt.

## Doelgebied kiezen: stad of provincie

Het doelgebied staat op één plek bovenaan `config.yaml`:

```yaml
doelgebied:
  steden: ["Delft"]        # één of meer woonplaatsen
  provincies: []           # bv. ["Zuid-Holland"] — alle woonplaatsen worden opgehaald
```

- **Stad(en):** vul `steden` met woonplaatsnamen.
- **Provincie(s):** vul `provincies`; de woonplaatsen worden automatisch opgehaald via
  de PDOK Locatieserver (gepagineerd; exacte match zodat "Zuid-Holland" niet ook
  "Noord-Holland" pakt). Let op: een hele provincie is zeer groot.

## Gebruik

Het doelgebied staat in `config.yaml`. Standaard is dat **heel Nederland**
(`doelgebied.nederland: true`): de werklijst van hoogstens 500 kandidaten komt uit de landelijke
BAG-GeoPackage, en alleen uit de 21 steden van Levrai (`locaties` in `config.yaml`). Elke maand:

```bash
pip install -r requirements.txt
python ingest_gpkg.py       # leest data/bron/bag-light_<datum>.gpkg -> data/bag_nl_<datum>.sqlite
python run_proef.py         # selectie voor Nederland -> output/werklijst_nederland_<JJJJ-MM>.csv
                            #   + data/panden_nederland.json (ca. 15-20 min, < 200 MB geheugen)
python build_dashboard.py   # bouwt het dashboard voor het gekozen gebied
```

### De maandrun in één opdracht (VA-73)

```bash
python maandrun.py                                   # instellingen uit config.yaml (maandrun, geopackage.bron_map)
python maandrun.py --bron <map> --data <map> --resultaat <pad>
```

Kijkt of het nieuwste `bag-light_<datum>.gpkg` in `geopackage.bron_map` (dezelfde map als
`gpkg_ophalen.py`) nieuwer is dan de nieuwste landelijke snapshot, en draait dan de drie stappen
hierboven na elkaar, met `run_proef.py --snapshot <datum>`. Alleen voor `doelgebied.nederland: true`;
anders stopt hij zonder iets te draaien.

Staat het energielabel aan (`bronnen.energielabel.actief: true`, zo staat het sinds VA-101), dan draaien
tussen de ingest en `run_proef.py` ook `python ep_online.py ophalen` (het maandbestand van EP-online, met de
sleutel uit `EP_ONLINE_API_KEY`, alleen op Railway) en `python ep_online.py koppel --snapshot <datum>`
(VA-74). Zonder sleutel in de omgeving wordt `ophalen` overgeslagen als er al een maandbestand in de
labelmap staat (er komt dan een `LET OP` in het resultaat); staat er geen, dan stopt de keten bij
`ophalen` met de melding dat de sleutel ontbreekt. Bestaat het labelbestand van de snapshot al (een
eerdere nacht kwam zo ver), dan wordt `koppel` overgeslagen. De labelmap `data/energielabel` volgt de
datamap: met `VASTGOED_DATA=/data` is het `/data/energielabel`.

- **Niets nieuwers** (de snapshot van die datum en de werklijst van die maand bestaan al): hij doet
  niets en stopt met exitcode 0, binnen enkele seconden.
- **Een stap faalt:** hij noemt de stap en zijn exitcode (en de laatste `FOUT`-regel), de volgende
  stappen draaien niet, en de exitcode is 1. Bijvoorbeeld als een grote gemeente in de snapshot
  ontbreekt, of als het maandbestand van EP-online niet op te halen of te koppelen is.
- **Na een mislukte nacht:** bestaat de snapshot van die datum al, dan wordt die gebruikt en niet
  opnieuw gemaakt (een tweede ingest zou stil een tweede snapshot van 2,9 GB schrijven). Faalde de
  vorige keer `run_proef.py` of `build_dashboard.py`, dan gaat hij verder vanaf die stap.
- **Dekking (VA-14):** een tekort stopt de run niet; de tekst staat in het resultaat, ook bij een
  hergebruikte snapshot (uit de meta van de snapshot).
- Hij **verwijdert nooit** een GeoPackage of snapshot, en controleert na `run_proef.py` dat elke
  eerdere `werklijst_nederland_*.csv` byte-gelijk is gebleven.

De datamap is een instelling (`maandrun.data_map`, of `--data`): daar schrijft de ingest de snapshot,
en `run_proef.py` en `build_dashboard.py` krijgen hem mee als de omgevingsvariabele `VASTGOED_DATA`.
Die variabele werkt ook los: zonder is de datamap `data/` in deze map. Let op: `output/`, `design/`
en `register/` blijven in de projectmap, en de paden onder `geopackage` en `nachtcontrole` zijn eigen
instellingen. `bronnen.energielabel.map` volgt de datamap als hij met `data/` begint (VA-74).

De uitkomst, met elke stap, zijn exitcode en tijd, de dekking en de waarschuwingen, staat in
`data/maandrun.json` (`maandrun.resultaat`), voor de nachtelijke run (VA-74) en het dashboard
(VA-76). Na een geslaagde maandrun veranderen in git: de nieuwe
`output/werklijst_nederland_<JJJJ-MM>.csv`, `output/proefresultaat_20_nederland.csv`,
`design/index.html`, `design/brein.html` en `register/geleverde_panden.csv`.

### De nachtrun (VA-74)

Eén opdracht voor elke nacht: de GeoPackage-controle (`gpkg_ophalen.py`, VA-72), de maandrun
(`maandrun.py`, VA-73, doet alleen iets bij een nieuwere GeoPackage) en de controle van de werklijst
(`werklijst_controle.py`, VA-75), en daarna publiceren. Hij draait elke nacht vanzelf op GitHub Actions
(VA-77, hieronder).

**Ingepland op GitHub Actions (VA-77).** `.github/workflows/nachtrun.yml` start `python nacht.py` elke
nacht om 01:00 UTC (02:00 Amsterdam in de winter, 03:00 in de zomer; GitHub kan wat later starten). Ayman
koos op 2026-12-09 voor GitHub Actions in plaats van Railway: de repository is openbaar, dus het kost
niets, een runner heeft ruimte voor de GeoPackage (7,8 GB) en een job mag 6 uur duren. Het hangt niet van
de laptop af. Railway serveert alleen het dashboard; de push van de nacht deployt daar vanzelf.

- **Tijd veranderen:** de `cron`-regel in die workflow, de enige plek. Zet ook `planning.dagcontrole.tijd`
  in `config.yaml` bij, dat is de tekst op het dashboard.
- **Uitzetten:** GitHub → Actions → *Nachtrun* → ⋯ → *Disable workflow*. Weer aan: *Enable workflow*.
  Met de hand starten: *Run workflow* op dezelfde pagina.
- **Een mislukte nacht zien:** de volgende ochtend een rood kruis bij *Nachtrun* onder GitHub → Actions,
  en GitHub mailt wie de workflow het laatst wijzigde. Het logboek (`nacht.log` en de JSON-uitkomsten)
  hangt 30 dagen als artifact *nacht-log* aan de run. Er is dan niets gepubliceerd, dus het dashboard
  toont nog de nachtstatus van de laatste geslaagde nacht.
- **Geheimen:** alleen `EP_ONLINE_API_KEY`, als *repository secret* (Settings → Secrets and variables →
  Actions), voor het energielabel in de maandrun. Is er een nieuwe GeoPackage, dan kijkt de nacht vóór de
  download of die sleutel er is en of EP-online hem accepteert (`gpkg_ophalen.py --labelsleutel`); zo niet, dan
  stopt hij binnen een paar minuten met `FOUT stap gpkg_ophalen.py ... EP_ONLINE_API_KEY ontbreekt`. De nachten
  zonder nieuwe GeoPackage slagen ook zonder sleutel. Pushen gaat met het ingebouwde
  `GITHUB_TOKEN` van de run (`permissions: contents: write`), dat de workflow in `VASTGOED_GITHUB_TOKEN`
  zet; er is geen eigen token nodig.
- **Schijf:** de runner begint elke nacht leeg. `nacht.py` leest uit de gecommitte
  `output/proefresultaat_20_nederland.csv` (kolom `bron`) van welke GeoPackage de werklijst al gebouwd is
  en geeft die als `--gebouwd` aan `gpkg_ophalen.py`; zo komt er alleen iets binnen als PDOK een nieuwere
  heeft. Na de run verdwijnt alles (GeoPackage, snapshot, labels); alleen de kleine basis van de
  werklijstcontrole (`data/controle`) gaat via de cache van GitHub mee naar de volgende nacht. Een
  mislukte maandrun begint de volgende nacht dus opnieuw met downloaden. Breekt de download zelf af, dan gaat hij
  dezelfde nacht verder waar hij was, hoogstens `geopackage.pogingen` keer (`config.yaml`).

**Met de hand draaien:**

```bash
python nacht.py                                      # instellingen uit config.yaml (nacht)
python nacht.py --checkout <map> --data <datamap> --remote <git-url>
```

- `nacht.checkout` (standaard `../VASTGOED-nacht`, naast deze map) is een **eigen checkout**. De nachtrun
  werkt nooit in deze werkmap en nooit in een worktree; bestaat de map niet, dan kloont hij hem. Elke
  nacht begint met die checkout precies op `origin/main` te zetten (fetch, `reset --hard`, `clean`), zodat
  niets van een mislukte nacht ooit wordt gepubliceerd.
- `nacht.data_map` (standaard `data` in deze map) is de datamap: daar staan `bron/` met de GeoPackages,
  de snapshots, de energielabels, de resultaten van de drie stappen, en het slot `nacht.lock` en het
  logboek `nacht.log`. Elke stap krijgt hem als `VASTGOED_DATA`.
- Draait er al een nachtrun, dan stopt een tweede start meteen met *"Er draait al een nachtrun"* en
  exitcode 2, en raakt niets aan. Het slot is een slot van het besturingssysteem: na een crash is het
  vanzelf vrij.
- Hij publiceert alleen als elke stap slaagde **en** `py_compile` en `python -m unittest discover tests`
  in de checkout groen zijn. Dan staged hij alleen deze bestanden, bij naam: de nieuwe
  `output/werklijst_nederland_<JJJJ-MM>.csv`, `output/proefresultaat_20_nederland.csv`,
  `output/controle/wijzigingen_nederland_<JJJJ-MM>.csv`, `output/nachtstatus.json`, `design/index.html`,
  `design/brein.html` en `register/geleverde_panden.csv` (het dedup-register, VA-6). Nooit `data/` en
  nooit `mastervoorraad_nederland.csv`. Eén commit, *"Nachtrun <datum>: controle GeoPackage en
  werklijst"*, en een push naar `origin main`, nooit geforceerd. Elke push deployt.
- Weigert GitHub de push omdat `main` intussen verschoven is, dan begint de nacht één keer opnieuw vanaf
  de nieuwe `origin/main` (alles opnieuw bouwen en testen). Weigert hij weer, dan is er die nacht niets
  gepubliceerd.
- De tests in de checkout draaien zonder `data/` (de Delft-regressie wordt daar overgeslagen) en duren
  enkele minuten.

**Inloggen bij GitHub.** Op de laptop: de gewone git-inlog. Op GitHub Actions: het ingebouwde token van
de run, in de variabele die `nacht.token_variabele` noemt (`VASTGOED_GITHUB_TOKEN`). Het token gaat alleen via de
omgeving van het git-proces mee (een `http.extraheader` via `GIT_CONFIG_COUNT`, git 2.31 of nieuwer); het
komt nooit in een bestand, de git-config op schijf, het logboek, de uitvoer of een URL, en de stappen
krijgen het niet.

**Het statusbestand** `output/nachtstatus.json` (gecommit; het dashboard leest het in VA-76): wanneer de
GeoPackage-controle en de controle van de werklijst het laatst slaagden en wat ze vonden, de uitkomst
van de maandrun, de dekking (VA-14) van de laatst gebouwde maand, en de waarschuwingen van de nacht.

**Het logboek lezen.** `nacht.log` in de datamap, één regel per gebeurtenis, met datum en tijd (Nederlandse
tijd) vooraan:

```text
2026-12-08 03:41:12 OK gepubliceerd 1a2b3c4: GeoPackage geen_nieuwere, maandrun niets_te_doen, werklijst 500 van 500 panden gecontroleerd; 1534 s.
2026-12-09 03:02:40 FOUT stap gpkg_ophalen.py: exitcode 1: FOUT: De Atom-feed ... is niet bereikbaar ... Niets gepubliceerd.
2026-12-10 03:39:55 LET OP gpkg_ophalen.py: bag-light.gpkg.2026-12-01.deel in ... is compleet binnen, maar ...
```

- `OK` — gepubliceerd; de korte SHA is de commit op `main`.
- `FOUT stap <stap>: <reden>` — die nacht is niets gepubliceerd en de pagina is gebleven zoals hij was. De
  stap is `checkout`, `gpkg_ophalen.py`, `maandrun.py`, `werklijst_controle.py`, `py_compile`, `tests`,
  `commit` of `push`. De volledige uitvoer staat in de log van de dienst (of op het scherm); de uitkomst
  van elke stap ook in zijn eigen JSON in de datamap (`bron/controle_geopackage.json`, `maandrun.json`,
  `controle_werklijst.json`).
- `LET OP` — de nacht is wel gepubliceerd, maar er is iets om naar te kijken (een dekkingstekort, een
  overgeslagen stap, een push die één keer opnieuw moest).

**Dezelfde GeoPackage nooit twee keer.** De datum in de feed kan later zijn dan die in het bestand zelf (een
voorzorg; in december 2026 waren ze gelijk). Het statusbestand onthoudt daarom datum en lengte uit de feed van de laatste gepubliceerde
nacht (`feed_datum`, `feed_lengte`), en `nacht.py` geeft die als `--gezien` mee. Zijn beide gelijk, dan is het
hetzelfde bestand en wordt er niets opgehaald.

**Een vastgelopen `.deel` (LET OP `gpkg_ophalen.py`).** Een GeoPackage die volledig binnenkwam, maar
waarvan de eigen `last_change` niet nieuwer is dan het nieuwste bestand op schijf, blijft als
`bag-light.gpkg.<datum>.deel` in `bron/` staan en wordt niet opnieuw gedownload. Dan slaat de nachtrun de
maandrun over, controleert de werklijst wel en publiceert die; het statusbestand en het logboek noemen
het `.deel`. Wat te doen: kijk in `bron/controle_geopackage.json` wat de feed meldt (`feed_datum`) en wat
het bestand zelf zegt. Meestal heeft PDOK de feed bijgewerkt vóór het bestand; zodra de feed een nieuwe
datum of een andere lengte noemt, komt er een nieuwe download en lost het zich op. De LET OP staat er één nacht;
daarna is hetzelfde bestand "al verwerkt". De nachtrun verwijdert het `.deel` nooit; opruimen is Ayman's keuze (Q14).

Wat een nachtelijke commit aan de repository toevoegt: het statusbestand en, als er iets veranderde,
het wijzigingenbestand van de maand; samen enkele KB. In een maand met een nieuwe GeoPackage komen de
nieuwe werklijst, `proefresultaat_20_nederland.csv`, `design/index.html` en het register erbij.

Voor één stad, zoals Delft (de regressiebasis): zet `doelgebied.nederland: false` met
`steden: ["Delft"]`, en haal de VBO's op met `python ingest.py` (PDOK WFS) in plaats van
`ingest_gpkg.py`. De Delft-cijfers en -CSV's veranderen daar niet door.

Online staat alleen het dashboard (`design/index.html`): Railway bouwt elke push naar `main`
met Railpack (`railpack.json`) en start `serve.py`, dat alleen `design/` serveert met de
standaardbibliotheek van Python, op de poort uit de variabele `PORT`. Lokaal hetzelfde:
`python serve.py`, dan http://localhost:8000/. De pipeline zelf draait niet op Railway.

Het dashboard is alleen te zien na inloggen met het ene gedeelde Levrai-account; zonder
sessie geeft de server alleen de inlogpagina (`web/login.html`). Alles komt uit
Railway-variabelen, die Ayman zet; er staat nooit een waarde in git:

| Variabele | Betekenis | Standaard |
| --- | --- | --- |
| `VASTGOED_GEBRUIKER` | gebruikersnaam van het gedeelde account | geen: zonder deze blijft het dicht |
| `VASTGOED_WACHTWOORD` | wachtwoord van het gedeelde account; alleen spaties telt als leeg | geen: zonder deze blijft het dicht |
| `VASTGOED_SESSIESLEUTEL` | willekeurige tekst van minstens 32 tekens waarmee sessies worden ondertekend | geen: zonder deze, of korter, blijft het dicht |
| `VASTGOED_BLIJVEN_DAGEN` | dagen dat "Ingelogd blijven" geldt | 30 |
| `VASTGOED_POGINGEN` | mislukte inlogs per adres voordat het dichtgaat | 5 |
| `VASTGOED_VENSTER_MIN` | binnen hoeveel minuten die mislukte inlogs tellen | 15 |
| `VASTGOED_BLOKKADE_MIN` | hoeveel minuten een adres daarna dicht is | 15 |
| `VASTGOED_GROOTBOEK` | pad naar het weekgrootboek van betaalde opzoekingen (VA-54), op een Railway-volume; nooit binnen de app-map, want die wordt bij elke deploy vervangen. In dezelfde map staat `opgezocht_betaald.json`: elk geslaagd betaald antwoord per bron en pand (VA-84, Ayman 12-08), zodat een pand dat al is opgezocht het antwoord met datum gratis weer toont; alleen "Opnieuw opzoeken" betaalt. **Privacy (Ayman's besluit, 12-08): dat bestand bevat namen en adressen van eigenaren uit Kadaster.** Het staat alleen op het volume, nooit in git of de app-map, en namen komen nooit in het grootboek of het log | `grootboek_betaald.json` in `RAILWAY_VOLUME_MOUNT_PATH` (VA-56); zonder beide wordt elke betaalde opzoeking geweigerd |
| `KVK_API_KEY` | sleutel voor de KVK-knop per pand (VA-56) en de automatische controle op leegstand; zoeken kost niets per vraag | geen: zonder sleutel zegt de knop dat KVK niet is ingesteld |
| `KVK_BASIS` | `https://api.kvk.nl/api/v2` voor echte gegevens | leeg = de gratis testomgeving van KVK (verzonnen bedrijven) |
| `VASTGOED_WEEKLIMIET_CENT` | lager weekplafond voor alle betaalde bronnen samen, in centen; hoger dan 8000 wordt genegeerd | 8000 |
| `KVK_API_KEY` | sleutel van KVK (naam staat in `config.yaml`, `betaalde_bronnen`) | geen: dan is KVK "niet ingesteld" |
| `KADASTER_KOOPSOM_KEY` | sleutel van Kadaster Koopsom (idem); de Kadaster-knop per pand (VA-59/83), 45 cent per pand, alleen het hoofdadres, binnen de €80 per week. Gaat alleen mee in de kop `X-API-KEY`, nooit in een URL | geen: dan is Kadaster "niet ingesteld" |
| `KADASTER_EIGENAAR_KEY` | Kadata-sleutel (Mijn Kadaster) voor Kadaster **Objectinformatie**, de eigenaar-knop (Ayman 12-07; per adres sinds 12-09). "Zoek eigenaar op" toont eerst gratis de adressen van het pand; per adres koopt één klik één keer product `rechten` (312 cent sinds 2027, was 296) via `POST /api/v1/report` met postcode en huisnummer, binnen de €80 per week. Kadaster's productlijst (`GET /api/v1/products`, gratis) wordt eerst gevraagd; kost Rechten daar meer dan `prijs_cent`, dan wordt niets gekocht. Het antwoord wordt per pand én adres bewaard in `opgezocht_betaald.json` (namen en adressen; geboortedatum, geboorteplaats en overlijden alleen als `bewaar_geboortegegevens: true` in `config.yaml`, standaard false). Namen komen niet in het grootboek of het log. Objectinformatie moet in Mijn Kadaster aan de sleutel gekoppeld zijn | geen: dan is Kadaster eigenaar "niet ingesteld" |
| `KADASTER_OBJECTINFO_URL` | basis-URL van Kadaster Objectinformatie | `https://kadatawebservice.kadaster.nl/objectinformatieapi` (geen testomgeving: elke opzoeking kost geld) |
| `KADASTER_KOOPSOM_URL` | basis-URL van Kadaster Koopsom | `https://kadatawebservice.kadaster.nl/kadastercheck` (er is geen testomgeving: elke opzoeking kost geld) |

Het adres dat telt, is de kop `X-Real-IP`, die Railway zet; `X-Forwarded-For` wordt genegeerd.
Waarom: `X-Real-IP` is de enige kop die Railway documenteert voor het adres van de bezoeker
(docs.railway.com, "Specs & Limits"). Dat Railway's proxy een zelf meegestuurde `X-Real-IP`
overschrijft, staat niet in die documentatie maar alleen op Railway's forum, met een meting.
Over `X-Forwarded-For` spreken Railway's eigen antwoorden elkaar tegen (links of rechts te
vertrouwen), en via een CDN staat rechts het CDN-adres in plaats van de bezoeker. Staan er
toch meerdere `X-Real-IP`-regels of een lijst, dan telt de laatste; zonder geldig adres telt
de verbinding zelf. Na de eerste deploy controleren: vijf foute inlogs met een zelfgekozen
`X-Real-IP` en `X-Forwarded-For` moeten het eigen adres dichtzetten (15 minuten), niet het
zelfgekozen adres.

Sessies staan in het geheugen van de server: na elke deploy (dus elke push) moet iedereen
opnieuw inloggen. Lokaal testen: zet de drie eerste variabelen in je eigen shell, nooit in een
bestand in deze map.

Elke maand, na `run_proef.py`: draai `build_dashboard.py` en commit `design/index.html` in
dezelfde commit als de nieuwe `output/*.csv`. Railway bouwt de pagina niet zelf (daar is geen
`data/`), dus alleen zo toont de online versie dezelfde cijfers als de geleverde CSV's. Elke
commit die `build_dashboard.py` of `output/*.csv` wijzigt, neemt de herbouwde
`design/index.html` mee.

Elke ingest bewaart een eigen, gedateerde snapshot en overschrijft nooit een eerdere;
twee keer op één dag geeft `..._<datum>_2.json`. De ophaaldatum staat in de bestandsnaam
en in het bijbehorende `.meta.json`. `run_proef.py` en `verrijk.py` lezen standaard de
nieuwste snapshot en melden op scherm welke; een eerdere kies je met
`python run_proef.py --snapshot 2026-08-04`. Het oude `data/vbo_delft.json` (augustus
2026) blijft ongewijzigd staan; de ophaaldatum ervan staat in `config.yaml` onder
`snapshots.ongedateerd`.

De kolom `datapeildatum` in de CSV's is de ophaaldatum van de snapshot waaruit het pand
komt, niet de datum waarop `run_proef.py` draaide. Combineert een gebied meerdere
woonplaatsen, dan draagt elk pand de datum van zijn eigen woonplaats. Heeft een snapshot
geen vastgelegde ophaaldatum, dan stopt `run_proef.py` met een melding die het bestand
noemt; het valt nooit terug op de datum van vandaag.

Naast het proefresultaat en de mastervoorraad schrijft `run_proef.py` de maandelijkse
werklijst: `output/werklijst_<gebied>_<JJJJ-MM>.csv`, met dezelfde kolommen en hetzelfde
formaat als de mastervoorraad. Daarin staan de panden die niet zijn uitgesloten en een
leadscore hebben van minstens `drempels.score_min_voor_werklijst` (sinds VA-108 is een
categorie A-E geen voorwaarde meer), hoogste score eerst, hoogstens
`drempels.werklijst_max` stuks. De maand in de naam is die van de ophaaldatum van de
snapshot (bij meerdere woonplaatsen de nieuwste), niet die van vandaag. Panden met dezelfde
score staan op hun lotnummer van die maand, de SHA-256 (hexadecimaal, oplopend) van de
tekst `<JJJJ-MM>:<bag_pand_id>`, bijvoorbeeld `2026-08:0503100000000001`, zodat dezelfde
maand altijd dezelfde lijst geeft en een andere maand op de grensscore andere panden kiest.
Komen er minder dan `drempels.werklijst_min` panden in aanmerking, dan meldt
`run_proef.py` hoeveel het er zijn en schrijft het bestand toch.

### Wat afvalt (Levrai, aangescherpte acquisitiecriteria, sinds 2026-12-22)

- Alles buiten de 21 steden: 10 met de hoogste prioriteit en 11 secundaire. De woonplaats telt, niet de
  gemeente: een dorp in de gemeente Haarlem of Groningen valt dus af.
- Panden zonder woonfunctie, tenzij ze volgens de BAG buiten gebruik zijn.
- Panden boven 300 m² gebruiksoppervlakte (hele pand), en wat al afviel: gesloopt, niet gebouwd, uitsluitend
  industrie, school, zorg enzovoort, en grote moderne complexen.

### Leadscore 0–100 (Levrai, aangescherpte acquisitiecriteria, sinds 2026-12-22)

De acht onderdelen en hun maximum komen van Levrai. De punten per trap zijn onze vertaling: "zeer hoog" is het
maximum, "hoog" ongeveer 75%, "middelhoog" ongeveer 50%, "laag" 0.

| Onderdeel | Max. | Punten |
|---|---|---|
| Locatie en verkoopbaarheid | 25 | hoogste prioriteit 25, secundair 19 |
| Leegstand | 20 | automatisch, altijd een aanwijzing: BAG "buiten gebruik" 20; leegstandvergunning van de gemeente 20; winkel of kantoor zonder ingeschreven bedrijf (KVK) 10; anders onbekend |
| Eigendomsduur | 15 | langer dan 30 jaar 15, 20–30 jaar 11, 15–20 jaar 8, korter 0; onbekend tot het Kadaster antwoordt |
| Renovatiebehoefte | 15 | geen bron voor de onderhoudsstaat; label F of G én bouwjaar vóór 1970 is een aanwijzing: 11 |
| Energielabel | 10 | F of G 10, D of E 8, beter 0; geen label is onbekend |
| Gebruiksoppervlakte | 5 | tot en met 150 m² 5, tot en met 200 m² 4, tot en met 250 m² 3, tot en met 300 m² 0 |
| Bouwjaar | 5 | vóór 1945 5, 1945–1969 4, 1970–1990 3, later 0 |
| Ontwikkelpotentie | 5 | aanwijzing uit de BAG: wonen met winkel, kantoor of bedrijf, leeg zonder woonfunctie, of één woning boven 150 m² |

Onbekend levert 0 punten op en staat per pand in de score-opbouw en in de kolom `onbekende_criteria`. Een aanwijzing
heet overal "indicatief" of "aanwijzing", nooit een feit. Bronnen die Levrai noemt en die er nog niet zijn: WOZ,
marktwaarden, straatbeeld of onderhoudsstaat, het monumentenregister, bevestigde leegstand en of een pand te koop staat.

**Leegstand, zonder handwerk** (Ayman 2027-01-02). Geen openbare bron zegt van elke woning of hij leegstaat; dit zijn de
tekens die er wel zijn. Er is niets in te vullen of te bevestigen.

- `leegstandvergunning.py`, in de maandrun: wie een leegstaande woning tijdelijk wil verhuren, heeft een vergunning nodig
  (Leegstandwet). Gemeenten die dat met adres bekendmaken (vooral Eindhoven, Tilburg en Nijmegen), staan op overheid.nl:
  open data, gratis, zonder sleutel. De run haalt de laatste `maanden` op (`config.yaml`,
  `bronnen.leegstandvergunning`), houdt per adres de nieuwste bekendmaking over en leest van een besluit ook de
  tekst, want een weigering of intrekking staat vaak niet in de titel en telt niet. Daarna legt hij ze op postcode,
  huisnummer en toevoeging naast de BAG. Het bestand `leegstandvergunning_<snapshotdatum>.json` staat in de datamap en
  wordt nooit overschreven. Lukt het ophalen niet, dan gaat de maandrun door met een LET OP.
- `kvk_controle.py`, op de server: elk pand op de werklijst met een winkel- of kantoorfunctie wordt vanzelf bij KVK
  opgezocht, en na 30 dagen opnieuw. Staat er op geen enkel adres een bedrijf, dan geeft `leegstand.py`
  `score.leegstand_kvk` punten. Zoeken bij KVK kost niets per vraag. De controle staat stil zonder sleutel, in de
  testomgeving van KVK (verzonnen bedrijven) en zodra `betaalde_bronnen.kvk` niet meer gratis is. Het serverlog zegt bij
  het opstarten of hij aan staat.

**Kandidaat en lead.** De werklijst bevat kandidaten vanaf `drempels.score_min_voor_werklijst` (55). Levrai krijgt
alleen leads vanaf `drempels.score_min_aanleveren` (70). Zonder eigendomsduur haalt bijna geen pand de 70, dus:

- De top 20 (VA-112, `top20.py`, `GET /api/top`) neemt de beste kandidaten op als "in onderzoek" en koopt voor elk één
  keer vanzelf Kadaster Koopsom voor het hoofdadres (VA-114, `topverrijking.py`; Ayman 12-10: "20 per dag, plafond
  €80"): in een achtergronddraad, één tegelijk, door `betaald.py` heen, en het antwoord wordt bewaard.
- Vanaf 70 punten verschijnt de kandidaat als lead op de pagina. Eronder valt hij af, komt hij niet terug en is zijn
  plaats voor de volgende, met hoogstens `werklijst.top_per_dag` nieuwe per dag. Het zoeken gaat dus elke dag door
  tot er 20 leads staan; dat kost hoogstens 20 × €0,45 = €9,00 per dag.
- Een pand staat maar in één werklijst (het register). Is de nieuwste werklijst op, dan volgen daarom de kandidaten
  van eerdere maanden die nog niet zijn onderzocht, terug tot `score.formule_vanaf`. Zo'n lead krijgt een eenvoudige
  kaart ("Staat niet meer op de werklijst van deze maand"), zonder *Open pand*.
- Is de week vol, geeft het Kadaster een fout, of staat de sleutel niet op de server, dan zegt de pagina dat.
- Een andere puntentelling (`score.formule`) begint de top opnieuw. Wat bewaard of verborgen is, blijft dat.

De eigendomsduur komt uit `eigendom.py` (VA-111): de laatste verkoop, of "geen verkoop bekend" (het register begint
in 1993, dus dan is het meer dan 30 jaar: 15 punten). De server telt dat op bij de score uit de CSV (`/api/top`,
`/api/eigendom`).

Naast de score: `klasse` (A+ 85+, A 70+, B 55+, C 40+, D), `klasse_actie`, `betrouwbaarheid` (de gewichten van de
geverifieerde criteria, in procent) en `handmatige_controle` (A of A+ onder 50%). Alles staat in `config.yaml` onder
`locaties`, `score`, `klassen` en `betrouwbaarheid`.

Alle grenswaarden en scoregewichten staan ook in `config.yaml` en zijn configureerbaar,
zoals de briefing vereist. Bestandsnamen en dashboard-titel volgen automatisch het
gekozen gebied.

## Nachtelijke controle van de werklijst (VA-75)

```bash
python werklijst_controle.py    # nieuwste output/werklijst_nederland_<JJJJ-MM>.csv tegen de PDOK BAG WFS
```

Vraagt voor elk pand van de werklijst bij de PDOK BAG WFS (`bron.wfs_url`, open, geen sleutel)
de huidige pandstatus en de verblijfsobjecten met hun status op: één verzoek per pand, met
OGC Filter XML, één pand tegelijk. De controle **toont alleen**: hij wijzigt geen score, de
werklijst niet, de mastervoorraad niet en `panden_*.json` niet.

Vergeleken wordt met de waarden waaruit de werklijst is gebouwd: `pandstatus` en `vbo_ids` uit de
werklijst, en de status per verblijfsobject uit de snapshot die in de kolom `bron` staat
(`data/bag_nl_<datum>.sqlite`). Die statussen worden één keer per maand uit de snapshot gelezen
(enkele minuten) en bewaard in `data/controle/basis_nederland_<JJJJ-MM>.json`; daarna is de
snapshot voor de controle niet meer nodig. Is er geen snapshot en geen bewaarde basis, dan worden
de statussen van verblijfsobjecten niet vergeleken en zegt de controle dat (`LET OP:`).

Het resultaat is `output/controle/wijzigingen_nederland_<JJJJ-MM>.csv` (gecommit, `;`, UTF-8 met
BOM), één bestand per werklijstmaand, één rij per verschil:

| Kolom | Betekenis |
| --- | --- |
| `bag_pand_id` | het pand |
| `soort` | vaste soort, zie hieronder |
| `wijziging` | wat er veranderd is, in gewone tekst |
| `vbo_id` | het verblijfsobject, bij een wijziging van een verblijfsobject |
| `waarde_werklijst` | de waarde waaruit de werklijst is gebouwd |
| `waarde_nu` | de waarde vannacht bij PDOK |
| `eerst_gezien` | de datum (Nederlandse tijd) van de nacht waarin dit verschil het eerst gezien is |

Soorten: `pand_gesloopt`, `pand_buiten_gebruik`, `pand_niet_gevonden`, `pandstatus` (een andere
pandstatus), `vbo_erbij`, `vbo_weg`, `vbo_status`, en `niet_gecontroleerd`. Let op: de WFS bevat
geen panden met de status "Pand gesloopt" (0 op 2026-11-17); een gesloopt pand verdwijnt uit de
WFS en verschijnt dus als `pand_niet_gevonden`.

Een verschil dat een eerdere nacht al gezien is, houdt zijn `eerst_gezien`; is het pand weer zoals
in de werklijst, dan verdwijnt de rij. Bij `pandstatus`, `pand_*` en `vbo_status` is een andere waarde nu
(bijvoorbeeld eerst buiten gebruik, dan weg) een nieuw verschil met een nieuwe datum. Bij
`vbo_erbij` en `vbo_weg` is het erbij komen of weggaan zelf het verschil: krijgt zo'n
verblijfsobject later een andere status (eerst gevormd, dan in gebruik), dan wordt `waarde_nu`
bijgewerkt en blijft `eerst_gezien` staan. Een pand waarvan het verzoek ook na de herhaling
met wachttijd mislukt, krijgt die nacht een rij `niet_gecontroleerd` (datum = die nacht) en houdt
zijn eerder geziene verschillen. Mislukken `nachtcontrole.stop_na_mislukt` panden achter elkaar,
dan worden de overige niet meer gevraagd en ook `niet_gecontroleerd`. Lukt geen enkel pand (PDOK
plat), dan schrijft de controle niets, blijft het vorige bestand staan en is de exitcode 1.

De uitkomst van de laatste controle (tijdstip, panden gecontroleerd en niet gecontroleerd,
verschillen per soort, aantal verzoeken) staat in `data/controle_werklijst.json`, voor de
nachtelijke run (VA-74). Instellingen staan in `config.yaml` onder `nachtcontrole`; alle paden
zijn ook als argument te geven (`--werklijst`, `--uitvoer`, `--resultaat`, `--basis`,
`--snapshots`).

## Dedup-register: een geleverd pand komt nooit terug

Elke werklijstrun legt zijn panden vast in `register/geleverde_panden.csv`, buiten `output/`
en `data/`, zodat het opnieuw maken van de uitvoer het register nooit wist. Het bestand staat
in git. Per pand één regel met drie kolommen, gescheiden door `;`:

    bag_pand_id;maand;werklijst
    0503100000026198;2026-08;werklijst_delft_2026-08.csv

Er is één register voor alle gebieden (Delft, een provincie, heel Nederland): een pand dat in
een werklijst is geleverd, komt in geen enkele andere werklijst meer, en de lijst vult aan met
de volgende hoogste scores. In de mastervoorraad, het proefresultaat en `panden_<gebied>.json`
zegt `eerder_geselecteerd` `ja` bij elk pand dat in een *andere* werklijst is geleverd; in de
werklijst zelf staat dus altijd `nee`.

Dezelfde maand nog eens draaien geeft hetzelfde bestand en registreert niets dubbel. Staat de
werklijst van die maand al in het register en zou een nieuwe run een andere lijst geven
(bijvoorbeeld omdat `werklijst_max` in `config.yaml` is veranderd), dan stopt `run_proef.py`
met een melding en verandert hij niets: niet het werklijstbestand, niet het register. Een
geleverde lijst verandert nooit stil.

**Met de hand verbeteren.** Open het register in Kladblok (niet in Excel: Excel haalt de `0`
vooraan het BAG-pand-ID weg, en dan stopt de volgende run met een melding over die regel).
- *Een pand per ongeluk geleverd?* Verwijder zijn regel en sla op. Vanaf de volgende maand
  kan het weer op een werklijst komen. De werklijst van de maand waarin het stond, kan daarna
  niet meer opnieuw gemaakt worden; het bestand dat Levrai kreeg, blijft zoals het was.
- *Een pand buiten het systeem om geleverd?* Voeg een regel toe met zijn BAG-pand-ID (16
  cijfers), de maand (`JJJJ-MM`) en een naam voor de levering, bijvoorbeeld `handmatig`.
- Een extra kolom (bijvoorbeeld `opmerking`) en lege regels mogen. Een regel die niet klopt,
  stopt de run met het regelnummer; het register wordt nooit stil als leeg gelezen.

Tests en proefruns op een kopie kunnen een ander register aanwijzen met de omgevingsvariabele
`VASTGOED_REGISTER`.

## De 25 grootste gemeenten (CBS)

De selectie gebruikt deze lijst sinds 2026-12-22 niet meer (die kijkt naar `locaties` in `config.yaml`); de
gemeentenamen in de werklijst en op de kaart komen er nog uit.

Welke gemeenten "de 25 grootste" zijn, staat in `referentie/gemeenten_cbs_<peiljaar>.csv`: alle
gemeenten met hun inwonertal op 1 januari en hun rang, uit CBS-tabel `03759ned` ("Bevolking op 1
januari en gemiddeld; geslacht, leeftijd en regio", open data). Naast het bestand staat
`gemeenten_cbs_<peiljaar>.bron.json` met tabel, titel, peiljaar en ophaaldatum. De gemeentecode is
dezelfde als `bronhouder_identificatie` in de BAG-GeoPackage.

Eens per jaar vernieuwen, nadat CBS de cijfers van 1 januari heeft toegevoegd (in het tweede
kwartaal):

```bash
python cbs_gemeenten.py
```

Dat schrijft een nieuw bestand naast het oude en overschrijft nooit iets. De pipeline gebruikt
het nieuwste peiljaar dat er staat; `run_proef.py` haalt zelf niets op bij CBS en blijft offline.
Is CBS onbereikbaar, of heeft de nieuwste periode geen gemeentecijfers, dan schrijft het script
niets en meldt het waarom.

## Resultaat Delft (peildatum augustus 2026)

| | Aantal |
|---|---|
| Verblijfsobjecten ingelezen | 61.993 |
| Unieke BAG-panden | 24.008 |
| Uitgesloten (sinds 2026-12-22; daarvoor 1.314) | 4.090 |
| **Binnen categorie A-E** (daarvoor 2.346) | **975** |
| Werklijst (score ≥ 8, het model van vóór VA-108) | 1.655 |
| Werklijst (score ≥ 55, zonder energielabels en Kadaster, sinds 2026-12-22) | 0 |

### Technische voorraad per categorie

| Cat. | Aantal | Omschrijving |
|---|---|---|
| A | 196 | Winkel + wonen |
| B | 118 | Bedrijf/kantoor + wonen |
| C | 532 | Klein wooncomplex (3-15 woningen) |
| D | 216 | Groot oud pand (<1940, 1-2 eenheden) |
| E | 11 | Afwijkende combinatie |

Een pand kan in meerdere categorieën vallen; de kolom `categorieen` toont alle.

Deze tabel is de Delftse proef zonder energielabels; daarmee haalt een pand hooguit 40 punten. Met labels
(de landelijke route) komt Delft wel op de werklijst.

## Scoring: bewuste afwijking van de eerste briefing (vervallen sinds VA-108)

De briefing kent +5 voor "winkel + wonen" en +4 voor "bedrijf/kantoor + wonen".
Letterlijk toegepast stapelen deze: een winkelpand met woningen én één bergingsobject
(`overige gebruiksfunctie`) krijgt beide bonussen. In de eerste versie scoorden
daardoor 23 panden exact 22 punten, waardoor de top-20 willekeurig werd.

Twee aanpassingen:
- De bonussen sluiten elkaar uit (A of B, niet beide) — het zijn onderscheidende
  categorieën in de briefing.
- `overige gebruiksfunctie` telt alleen als bedrijfsmatig wanneer er géén
  winkelfunctie is; in de praktijk is dit vaak een berging.

Beide zijn terug te draaien in `config.yaml`/`selectie.py` als u de letterlijke
briefingregels prefereert.

## Wat automatisch gaat en wat handmatig blijft

**Automatisch:** ingest, aggregatie per pand-ID, categorisering A-E, uitsluitingen,
leadscore, selectiereden, deduplicatie, CSV-export.

**Handmatig (briefing sectie 6):** visuele controle van de hoogst scorende panden via
kaart, luchtfoto en Street View. Elke lead bevat een `bag_viewer_url` als startpunt.
De velden `visuele_controle`, `beoordeling` en `laatst_beoordeeld` staan klaar.

## Nog niet geïmplementeerd

## Kwalificatie-signalen: staat, leegstand, verkoophistorie

Naast de structuur-signalen kwalificeert het systeem panden op **staat, leegstand en
verkoophistorie** via pluggable bronmodules in `bronnen/`. Elke module voedt één
scoresignaal. Draai `python verrijk.py` om ze op te halen (schrijft
`data/verrijking_<plaats>.json`; `run_proef.py` leest dat automatisch).

| Signaal | Score | Bron | Toegang | Status |
|---|---|---|---|---|
| Buiten gebruik / leegstaand | +4 | BAG-status | **gratis, in data** | **actief** — 2 panden in Delft |
| In verbouwing | +2 | BAG-status | **gratis, in data** | **actief** — 328 panden in Delft |
| Slecht/ontbrekend energielabel | +2 | RVO EP-online (maandbestand) | gratis, sleutel in Railway | **actief** — label per pand sinds de snapshot van november; de +2 telt vanaf de werklijst van december (`telt_mee_vanaf`) |

Belangrijke ontwerpkeuze: **leegstand is een kans, geen uitsluiting.** Een pand "buiten
gebruik" wordt daarom niet meer uitgesloten maar krijgt juist punten. Buiten gebruik
(leegstaand) en verbouwing zijn bewust APARTE signalen: het eerste is een duidelijke
kans, het tweede kan al in ontwikkeling zijn.

EP-online-contract (zie module-docstring): `https://public.ep-online.nl/api/v5`, header
`Authorization`, endpoints `/PandEnergielabel/Adres` en `/AdresseerbaarObject/{bag-id}`.
Het signaal staat **aan** (`bronnen.energielabel.actief: true`, `telt_mee: true`), met
`telt_mee_vanaf: "2026-12"`: de geleverde werklijst van november blijft zoals hij is (Ayman,
2026-11-19), en vanaf de snapshot van december telt de +2 mee.

### Energielabel per pand (VA-58)

Twee stappen, beide met `ep_online.py`, en een map die een instelling is
(`bronnen.energielabel.map`, standaard `data/energielabel`, of `--map`):

    railway run -- python ep_online.py ophalen   # het CSV-totaalbestand van de maand -> <map>/v<JJJJMMDD>_v4_csv.zip
    python ep_online.py koppel       # labels voor de snapshot van het doelgebied -> <map>/energielabel_<snapshot>.sqlite

- **De sleutel staat alleen in Railway.** De berekening draait op de laptop, dus `ophalen` loopt via
  `railway run` (Railway CLI, gekoppeld aan de dienst `vastgoed`): die zet `EP_ONLINE_API_KEY` alleen in
  de omgeving van dat ene commando. `koppel` heeft geen sleutel nodig. Eerste koppeling (2026-11-19):
  3.467.008 van de 6.568.913 panden hebben een label (52,8%), 73 minuten.
- **Op Railway** hoort de map op het volume, onder `/data` (daar hangt het volume `vastgoed-volume`),
  bijvoorbeeld `/data/energielabel`: zet `bronnen.energielabel.map` op dat absolute pad, of geef
  `--map /data/energielabel` mee. Buiten het volume is de map na een nieuwe deploy weg, en daarmee de
  maand-zip (ongeveer 230 MB) en de labels per snapshot. `koppel` maakt zijn tijdelijke werkbestand in
  dezelfde map. De standaardwaarde `data/energielabel` is voor de laptop.

- **De sleutel** komt alleen uit de omgevingsvariabele `EP_ONLINE_API_KEY` (op Railway), gaat alleen
  mee in de `Authorization`-header van `GET <api_url>/Mutatiebestand/DownloadInfo?fileType=csv`, en
  wordt nergens geschreven of getoond. De tijdelijke downloadlink uit het antwoord ook niet. Zonder de
  variabele stopt `ophalen` met exitcode 1.
- **Compleet of niet:** de zip komt binnen als `.deel` en krijgt pas zijn naam na de bytecontrole, de
  zipcontrole en de kolomcontrole. Een bestaand bestand wordt nooit overschreven.
- **Kolomcontrole (fail closed):** de kopregel moet precies de kolommen hebben van het echte
  totaalbestand (`KOLOMMEN` in `ep_online.py`, gelezen uit `v20261101_v4_csv.zip` op 2026-11-19). Die
  wijken af van RVO's *Handleiding EP-online.nl Opvragen van bestanden* (januari 2025): het bestand
  noemt ze `Energieklasse`, `BAGVerblijfsobjectID`, `Registratiedatum`, zonder `Pand_`. Boven de kopregel
  staan `PublicatieDatum` en `LaatstVerwerkteMutatievolgnummer`; die worden overgeslagen en bewaard in de
  meta. Hoofdletters en spaties tellen niet. Een ontbrekende of onbekende kolom stopt het commando met
  een melding die haar noemt; er wordt dan niets gepubliceerd.
- **De regel per pand:** het **beste** label van zijn verblijfsobjecten (A+++++ het best, G het
  slechtst), met de registratiedatum van dat label; heeft een verblijfsobject twee registraties, dan
  telt de nieuwste. Een pand zonder verblijfsobject met een labelklasse heeft **geen label**. Regels
  zonder verblijfsobject-ID (ligplaats, standplaats, alleen een pand) en EI-certificaten zonder klasse
  koppelen niet; ze worden geteld. Een misvormde regel (verkeerd aantal velden, geen 16 cijfers,
  onbekende klasse, onleesbare datum) wordt geteld en met regelnummer gemeld. *Keuze van Rex:* het
  verhaal zegt "best known label"; dat is gelezen als het gunstigste label. Daarmee krijgt een pand
  de +2 van VA-101 alleen als geen enkel verblijfsobject beter dan E scoort.
- **Per snapshot:** elke snapshot krijgt een eigen `energielabel_<bestandsnaam van de snapshot>.sqlite`,
  dus een oudere maand houdt de labels die hij had.
- **In de run:** met `actief: true` krijgt elk pandrecord `energielabel` (letter, of leeg = geen label)
  en `energielabel_registratiedatum`; ontbreekt het labelbestand van de snapshot, dan stopt de run.
  Met `actief: false` heeft het record die velden niet. **`telt_mee: false`** houdt de score gelijk:
  de regel in de score-opbouw zegt dan "telt nog niet mee in de score". VA-101 zet hem aan.

**Uit [TOEKOMSTVERBETERINGEN.md](TOEKOMSTVERBETERINGEN.md):** leegstand via KVK is sinds 2027-01-02 gebouwd
(`kvk_controle.py`). Geparkeerd: verkoophistorie via Kadaster
Koopsom (betaald; sinds 2026-12-03 per pand op te zoeken met de Kadaster-knop, VA-59/83; telt sinds VA-111 mee als eigendomsduur). Sinds VA-108 is de leadscore zelf een 0–100-score (`schaal_max` 100).

Het **dedup-register** (briefing sectie 7 stap 4) is gebouwd: zie "Dedup-register" hierboven.
Verder nog te bouwen: de maandelijkse mutatiedetectie. Het veld `laatst_beoordeeld` staat al
in de CSV's.

## Beheerkosten per maand

| Post | Kosten |
|---|---|
| PDOK BAG WFS / GeoPackage | € 0 (open data) |
| BAG API Individuele Bevragingen | € 0 (gratis key, alleen verificatie) |
| Hosting/rekenkracht | € 0-25 (draait op een laptop of kleine VM) |
| RVO EP-online (optioneel) | € 0 (open data) |
| Kadaster koopsommen (optioneel) | vanaf ± € 250/mnd, afhankelijk van volume |

Zonder betaalde databronnen zijn de vaste lasten vrijwel nul; de maandelijkse inspanning
zit in de visuele controle (sectie 6), circa 4-8 uur per 200-500 leads.

## Slot op de werklijst (VA-96)

Zolang Levrai nog niet betaald heeft, laat het dashboard alleen de eerste panden van de werklijst zien. De rest
staat achter één slotblok met de tekst "Ik zal het openzetten, volgt na betaling." Het slot staat in
`config.yaml`:

    werklijst:
      vrij_zichtbaar: 5     # zoveel panden zijn te zien; null of weglaten = alles zichtbaar

**Open sinds 2026-12-08: Levrai heeft betaald (Ayman), `vrij_zichtbaar` staat op `null`.**

Het slot openen is Aymans besluit, gekoppeld aan de betaling. Dan: zet `vrij_zichtbaar` op `null`, draai
`python build_dashboard.py`, commit `design/index.html` en `config.yaml`, en push. Er is geen knop op de pagina
die iets openzet.

Wat het slot niet doet: het is een visueel slot. De gegevens van alle panden staan nog in de broncode van de
pagina, en wie de broncode bekijkt, ziet ze. Ayman koos daarvoor ("statisch afschermen is genoeg"). De
kerncijfers, de band met zijn 500 stippen en de tellingen per gemeente blijven kloppen: een telling noemt
geen pand.
