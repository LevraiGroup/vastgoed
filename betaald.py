"""
De ene bewaker voor alle betaalde opzoekingen (VA-54): weekteller, prijzen, weigeren vóór de call.

Alles wat geld kost, gaat hierlangs; geen script en geen pipeline roept een betaalde bron zelf aan.

- **Plafond:** 8000 cent per ISO-week (maandag 00:00 tot zondag 24:00, Europe/Amsterdam), voor
  alle betaalde bronnen samen (Ayman, 2026-11-13: € 2; € 15 op 2026-12-08; € 50 op 2026-12-09; € 80 op 2026-12-10).
  VASTGOED_WEEKLIMIET_CENT mag het lager zetten; een hogere of ongeldige waarde wordt genegeerd
  en 8000 geldt.
- **Prijzen** staan in config.yaml (`betaalde_bronnen`), in hele centen; geen prijs = geen call.
- **Eerst reserveren:** de volledige kosten gaan in het grootboekbestand (en dat staat op
  schijf) vóór de eerste uitgaande call. Gaat het plafond erover, dan wordt niets aangeroepen.
- **Dicht bij twijfel:** geen pad (VASTGOED_GROOTBOEK), een onleesbaar of onschrijfbaar
  bestand, of geen te bepalen week: elke betaalde opzoeking wordt geweigerd.
- Kosten blijven staan zodra een vraag de server heeft verlaten, ook bij een fout of timeout
  (de bron kan toch rekenen). Alleen als er niets is verstuurd (`NietVerstuurd`) vervallen ze.
- **Opgezochte antwoorden blijven bewaard** (VA-84, Ayman 2026-12-08: "moet het wel de gegevens bewaren"):
  een geslaagd antwoord staat per bron en pand in opgezocht_betaald.json, naast het grootboek op het
  volume. Nog eens openen toont het met de datum, zonder call en zonder kosten, ook als de week op is;
  alleen "opnieuw" (`opnieuw=True`) betaalt voor een vers antwoord. Een fout of weigering wordt niet
  bewaard. Niet te lezen: de opzoeking wordt geweigerd (nooit blind opnieuw betaald). Niet te schrijven
  na een geslaagde call: het log zegt het, het antwoord komt toch.
  **Privacy (Ayman's besluit, 12-08):** in dat bestand staan dus ook namen en adressen van eigenaren uit
  Kadaster. Alleen op het volume (nooit in de app-map, nooit in git), nooit in het grootboek of het log.
  Een bron kan met `opslag` bepalen wat er van een antwoord in het bestand komt (Kadaster eigenaar laat
  geboortegegevens en overlijden weg tot Ayman beslist, 12-09).
- **Per adres** (Ayman 12-09, Kadaster eigenaar): een bron met `adressen` zoekt één adres van een pand per
  verzoek, nooit een reeks. Het adres moet bij het pand horen (de server zoekt het zelf op in output/*.csv);
  het kost één bevraging, en het antwoord wordt per pand én adres bewaard.

Bedragen zijn overal hele centen (int), nooit floats. Sleutels staan alleen in de omgeving;
deze module schrijft nooit een sleutelwaarde naar een antwoord, het log of een bestand.
"""
from __future__ import annotations

import csv
import json
import math
import os
import re
import secrets
import threading
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Callable

PLAFOND_CENT = 8000  # Ayman, 2026-12-10: "20 per dag, plafond €80" (was 5000 op 12-09, 1500 op 12-08, 200 op 11-13). Nooit hoger.
VAR_GROOTBOEK = "VASTGOED_GROOTBOEK"
VAR_VOLUME = "RAILWAY_VOLUME_MOUNT_PATH"  # zet Railway zelf zodra er een volume aan de dienst hangt
GROOTBOEK_BESTAND = "grootboek_betaald.json"
ANTWOORDEN_BESTAND = "opgezocht_betaald.json"  # naast het grootboek (VA-84); bevat namen van eigenaren
ANTWOORDEN_VERSIE = 1
VAR_WEEKLIMIET = "VASTGOED_WEEKLIMIET_CENT"
GROOTBOEK_VERSIE = 1

# Ayman's regel, woord voor woord (BACKLOG, "Rules for all six"); alleen het bedrag volgt het plafond (12-08).
WEEKLIMIET = "Weeklimiet van €80 voor betaalde opzoekingen bereikt, weer beschikbaar vanaf maandag"
GEEN_OPSLAG = ("Betaalde opzoekingen staan uit: de weekteller heeft geen vaste opslag. "
               "Er is niets opgevraagd.")
TELLER_ONLEESBAAR = ("Betaalde opzoekingen staan uit: de weekteller is niet te lezen. "
                     "Er is niets opgevraagd.")
TELLER_NIET_BIJGEWERKT = ("Betaalde opzoekingen staan uit: de weekteller kon niet worden bijgewerkt. "
                          "Er is niets opgevraagd.")
ANTWOORDEN_ONLEESBAAR = ("Betaalde opzoekingen staan uit: de bewaarde antwoorden zijn niet te lezen. "
                         "Er is niets opgevraagd.")
WEEK_ONBEKEND = ("Betaalde opzoekingen staan uit: de server kan niet bepalen welke week het is. "
                 "Er is niets opgevraagd.")
ONBEKENDE_BRON = "Deze bron kennen we niet. Er is niets opgevraagd."
GEEN_PRIJS = "{naam} heeft geen geldige prijs. Er is niets opgevraagd."
NIET_GEKOPPELD = "{naam} is nog niet gekoppeld. Er is niets opgevraagd."
NIET_INGESTELD = "{naam} is niet ingesteld. Er is niets opgevraagd."
ONBEKEND_PAND = "Dit pand staat niet in de selectie. Er is niets opgevraagd."
KIES_ADRES = "Kies een adres van dit pand. Er is niets opgevraagd."
ONBEKEND_ADRES = "Dit adres hoort niet bij dit pand. Er is niets opgevraagd."
GEEN_PER_ADRES = "{naam} zoekt per pand, niet per adres. Er is niets opgevraagd."
GEEN_ADRES = "Dit pand heeft geen adres dat {naam} kan opzoeken. Er is niets opgevraagd."
LOOPT_AL = "Dit pand wordt al opgezocht bij {naam}. Wacht op dat antwoord."
BRON_FOUT = ("{naam} gaf geen bruikbaar antwoord. De kosten blijven geteld, "
             "omdat de vraag wel is verstuurd.")
NIET_VERSTUURD = "{naam} is niet bereikt. Er is niets gerekend."


# ------------------------------------------------------------------------------ tijd
def _laatste_zondag(jaar: int, maand: int) -> date:
    eind = date(jaar, maand, 31)
    return eind - timedelta(days=(eind.weekday() + 1) % 7)


def amsterdam(moment: float) -> datetime:
    """
    De Amsterdamse kloktijd bij een Unix-tijd. Wintertijd UTC+1, zomertijd UTC+2, van de laatste
    zondag van maart tot de laatste zondag van oktober, telkens om 01:00 UTC (EU-richtlijn
    2000/84/EG). Zelf gerekend, zodat de server geen tijdzonedatabase nodig heeft die op Railway
    misschien ontbreekt; een test vergelijkt het uur voor uur met zoneinfo.
    """
    if not isinstance(moment, (int, float)) or isinstance(moment, bool) or not math.isfinite(moment):
        raise ValueError(f"geen bruikbare tijd: {moment!r}")
    utc = datetime.fromtimestamp(moment, tz=timezone.utc)
    zomer_van = datetime.combine(_laatste_zondag(utc.year, 3), datetime.min.time(), timezone.utc) + timedelta(hours=1)
    zomer_tot = datetime.combine(_laatste_zondag(utc.year, 10), datetime.min.time(), timezone.utc) + timedelta(hours=1)
    uren = 2 if zomer_van <= utc < zomer_tot else 1
    return utc.astimezone(timezone(timedelta(hours=uren)))


def iso_week(moment: float) -> str:
    """'2026-W47': de ISO-week van dit moment in Amsterdam. ValueError als dat niet lukt."""
    try:
        jaar, week, _ = amsterdam(moment).isocalendar()
    except (OverflowError, OSError) as fout:
        raise ValueError(f"geen bruikbare tijd: {moment!r}") from fout
    return f"{jaar}-W{week:02d}"


# ------------------------------------------------------------------------------ prijzen
@dataclass(frozen=True)
class Prijs:
    naam: str              # wat de gebruiker ziet, bijvoorbeeld "KVK"
    cent: int              # per bevraging, hele centen
    sleutel_variabele: str  # naam van de omgevingsvariabele; de waarde staat nooit in een bestand


def lees_prijzen(blok) -> tuple[dict[str, Prijs], dict[str, str]]:
    """
    `betaalde_bronnen` uit config.yaml -> (bruikbare prijzen, {bron: waarom niet}).
    Een prijs moet een heel getal van minstens 1 cent zijn; 2.0, "2", true of 0 telt niet. Een bron die niets per
    vraag kost, zegt dat twee keer: prijs_cent 0 én gratis true (KVK, sinds 2027-01-02).
    """
    goed: dict[str, Prijs] = {}
    fout: dict[str, str] = {}
    if not isinstance(blok, dict):
        return goed, fout
    for bron, velden in blok.items():
        bron = str(bron)
        if not isinstance(velden, dict):
            fout[bron] = "geen blok met prijs_cent, naam en sleutel_variabele"
            continue
        cent = velden.get("prijs_cent")
        gratis = velden.get("gratis") is True
        if isinstance(cent, bool) or not isinstance(cent, int) or (cent != 0 if gratis else cent < 1):
            fout[bron] = f"prijs_cent is {cent!r}, geen heel aantal centen van minstens 1" + (" (bij gratis: 0)" if gratis else "")
            continue
        naam = velden.get("naam")
        var = velden.get("sleutel_variabele")
        if not isinstance(naam, str) or not naam.strip():
            fout[bron] = "naam ontbreekt"
            continue
        if not isinstance(var, str) or not re.fullmatch(r"[A-Z][A-Z0-9_]*", var):
            fout[bron] = f"sleutel_variabele is {var!r}, geen naam van een omgevingsvariabele"
            continue
        goed[bron] = Prijs(naam.strip(), cent, var)
    return goed, fout


def lees_config(pad: Path) -> tuple[dict[str, Prijs], dict[str, str], str]:
    """(prijzen, afgekeurd, melding). Een config die niet te lezen is, geeft geen enkele prijs."""
    try:
        import yaml  # al een afhankelijkheid (requirements.txt); hier pas geladen zodat de server altijd opkomt
        with open(pad, encoding="utf-8") as f:
            cfg = yaml.safe_load(f)
    except Exception as fout:  # noqa: BLE001 - elke fout betekent: geen prijzen, dus geen calls
        return {}, {}, f"{pad.name} niet te lezen ({type(fout).__name__}); geen betaalde bron bruikbaar"
    blok = cfg.get("betaalde_bronnen") if isinstance(cfg, dict) else None
    if blok is None:
        return {}, {}, f"{pad.name} heeft geen blok betaalde_bronnen; geen betaalde bron bruikbaar"
    prijzen, afgekeurd = lees_prijzen(blok)
    return prijzen, afgekeurd, ""


def weeklimiet(omgeving: dict[str, str]) -> tuple[int, str]:
    """(plafond in cent, melding voor het log). Nooit meer dan PLAFOND_CENT."""
    ruw = omgeving.get(VAR_WEEKLIMIET, "").strip()
    if not ruw:
        return PLAFOND_CENT, ""
    try:
        waarde = int(ruw)
    except ValueError:
        return PLAFOND_CENT, f"{VAR_WEEKLIMIET} is geen heel getal; {PLAFOND_CENT} cent gebruikt"
    if waarde < 0:
        return PLAFOND_CENT, f"{VAR_WEEKLIMIET} is negatief; {PLAFOND_CENT} cent gebruikt"
    if waarde > PLAFOND_CENT:
        return PLAFOND_CENT, (f"{VAR_WEEKLIMIET}={waarde} is hoger dan Ayman's plafond en wordt "
                              f"genegeerd; {PLAFOND_CENT} cent gebruikt")
    return waarde, ""


# ------------------------------------------------------------------------------ panden
def lees_panden(output_map: Path) -> dict[str, dict]:
    """
    Alle panden uit de gecommitte output/*.csv, per bag_pand_id. Staat een pand in meer bestanden,
    dan geldt de rij met de nieuwste datapeildatum. Alleen lezen; er wordt niets geschreven.
    """
    panden: dict[str, dict] = {}
    for pad in sorted(output_map.glob("*.csv")):
        with open(pad, encoding="utf-8-sig", newline="") as f:
            for rij in csv.DictReader(f, delimiter=";"):
                pid = (rij.get("bag_pand_id") or "").strip()
                if not pid:
                    continue
                peil = rij.get("datapeildatum") or ""
                if pid in panden and panden[pid]["datapeildatum"] >= peil:
                    continue
                panden[pid] = {
                    "bag_pand_id": pid,
                    "hoofdadres": rij.get("hoofdadres") or "",
                    "gekoppelde_adressen": [a.strip() for a in (rij.get("gekoppelde_adressen") or "").split("|")
                                            if a.strip()],
                    "postcode": rij.get("postcode") or "",
                    "woonplaats": rij.get("woonplaats") or "",
                    "datapeildatum": peil,
                }
    return panden


# ------------------------------------------------------------------------------ bronnen
class NietVerstuurd(Exception):
    """
    Een bron gooit dit alleen als er zeker geen betaalde vraag de server heeft verlaten. `melding` is
    optioneel: een Nederlandse regel voor de pagina (bijv. "geen perceel onder het hoofdadres"); zonder
    melding ziet de gebruiker NIET_VERSTUURD.
    """

    def __init__(self, *args, melding: str = ""):
        super().__init__(*args)
        self.melding = melding


@dataclass(frozen=True)
class Bron:
    """
    Een betaalde bron in code. `aantal(pand)` telt de calls vóóraf; `zoek(pand, sleutel)` doet
    precies zoveel calls en geeft een JSON-baar antwoord, of gooit een fout.
    Met `adressen` zoekt de bron per adres (Ayman 12-09): `adressen(pand)` geeft de adressleutels van het pand,
    en `zoek(pand, sleutel, adres)` doet precies één call voor dat ene adres.
    `opslag(resultaat)` geeft wat er van een geslaagd antwoord bewaard mag worden; zonder: alles.
    """
    aantal: Callable[[dict], int]
    zoek: Callable[..., object]
    adressen: Callable[[dict], list[str]] | None = None
    opslag: Callable[[object], object] | None = None


# KVK is gekoppeld sinds VA-56 (Ayman 11-19: account en Railway-variabelen staan), Kadaster Koopsom sinds
# VA-59 (Ayman 12-03: "bouw dan de kadaster koopsom"; de sleutel staat sinds 11-13 in Railway), Kadaster
# eigenaar sinds 12-07 (Ayman: "bouw het in", Q40: "Levrai bevestigt"), per adres via Objectinformatie sinds 12-09.
from bronnen import eigenaar as _eigenaar  # noqa: E402
from bronnen import koopsom as _koopsom  # noqa: E402
from bronnen import kvk as _kvk  # noqa: E402

GEKOPPELD: dict[str, Bron] = {
    "kvk": Bron(aantal=_kvk.aantal_bevragingen, zoek=_kvk.zoek_voor_bewaker),
    "kadaster_koopsom": Bron(aantal=_koopsom.aantal_bevragingen, zoek=_koopsom.zoek_voor_bewaker),
    "kadaster_eigenaar": Bron(aantal=_eigenaar.aantal_bevragingen, zoek=_eigenaar.zoek_voor_bewaker,
                              adressen=_eigenaar.adres_sleutels, opslag=_eigenaar.voor_opslag),  # per adres, 12-09
}


# ------------------------------------------------------------------------------ grootboek
class Weigering(Exception):
    """Een opzoeking die niet doorgaat. Er is niets aangeroepen, tenzij `kosten_cent` > 0."""

    def __init__(self, status: int, melding: str, log: str = "", **extra):
        super().__init__(melding)
        self.status, self.melding, self.log, self.extra = status, melding, log, extra


class Grootboek:
    """
    Het weekgrootboek in één JSON-bestand. Elke reservering wordt gelezen, gecontroleerd en
    weggeschreven onder één slot, dus twee gelijktijdige verzoeken kunnen nooit allebei door.
    Het bestand wordt bij elke reservering opnieuw gelezen: een herstart verandert niets, en een
    bestand dat intussen kapot is, sluit meteen alles af.

        {"versie": 1, "weken": {"2026-W47": [{"id", "tijd", "bron", "bag_pand_id", "cent", "adres"?}, ...]}}
    """

    def __init__(self, pad: Path | None, plafond: int, klok):
        self.pad, self.plafond, self._klok = pad, plafond, klok
        self._slot = threading.Lock()
        self._bezig: set[tuple[str, str, str]] = set()

    # -- bestand
    def _lees(self) -> dict:
        if not self.pad.exists():
            if not self.pad.parent.is_dir():
                raise OSError(f"map {self.pad.parent} bestaat niet")
            return {"versie": GROOTBOEK_VERSIE, "weken": {}}
        data = json.loads(self.pad.read_text(encoding="utf-8"))
        if not isinstance(data, dict) or data.get("versie") != GROOTBOEK_VERSIE:
            raise ValueError("onbekende vorm of versie")
        weken = data.get("weken")
        if not isinstance(weken, dict):
            raise ValueError("geen weken")
        for week, posten in weken.items():
            if not isinstance(posten, list):
                raise ValueError(f"week {week} is geen lijst")
            for p in posten:
                if (not isinstance(p, dict) or isinstance(p.get("cent"), bool)
                        or not isinstance(p.get("cent"), int) or p["cent"] < 0):
                    raise ValueError(f"onleesbare post in {week}")
        return data

    def _schrijf(self, data: dict) -> None:
        tijdelijk = self.pad.with_name(self.pad.name + ".nieuw")
        with open(tijdelijk, "w", encoding="utf-8", newline="\n") as f:
            json.dump(data, f, ensure_ascii=False, indent=1)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tijdelijk, self.pad)

    @staticmethod
    def totaal(data: dict, week: str) -> int:
        return sum(p["cent"] for p in data["weken"].get(week, []))

    # -- gebruik
    def _week(self) -> tuple[str, float]:
        try:
            nu = self._klok()
            return iso_week(nu), nu
        except Exception as fout:  # noqa: BLE001 - elke klokfout: dicht
            raise Weigering(503, WEEK_ONBEKEND, f"week niet te bepalen ({type(fout).__name__})") from None

    def _lees_of_weiger(self) -> dict:
        try:
            return self._lees()
        except Exception as fout:  # noqa: BLE001 - elke leesfout: dicht
            raise Weigering(503, TELLER_ONLEESBAAR, f"grootboek niet te lezen ({type(fout).__name__})") from None

    def reserveer(self, bron: str, pand_id: str, naam: str, cent: int, adres: str = "") -> tuple[str, str, int]:
        """
        Zet `cent` op deze week, op schijf, en geeft (post-id, week, resterend). Weigert met 429
        als het plafond erover zou gaan, en met 409 als dit pand al bij deze bron loopt.
        Na een geslaagde reservering moet `klaar()` altijd volgen.
        """
        if self.pad is None:
            raise Weigering(503, GEEN_OPSLAG, f"{VAR_GROOTBOEK} niet gezet")
        week, nu = self._week()
        with self._slot:
            if (bron, pand_id, adres) in self._bezig:
                raise Weigering(409, LOOPT_AL.format(naam=naam), f"{bron} {pand_id} {adres} loopt al".strip())
            data = self._lees_of_weiger()
            uitgegeven = self.totaal(data, week)
            if uitgegeven + cent > self.plafond:
                raise Weigering(429, WEEKLIMIET, f"plafond: {uitgegeven}+{cent} > {self.plafond} in {week}",
                                resterend_cent=max(0, self.plafond - uitgegeven), week=week)
            post_id = secrets.token_hex(8)
            post = {"id": post_id, "tijd": datetime.fromtimestamp(nu, timezone.utc).isoformat(timespec="seconds"),
                    "bron": bron, "bag_pand_id": pand_id, "cent": cent}
            if adres:  # het adres van het pand (postcode en huisnummer), nooit een naam
                post["adres"] = adres
            data["weken"].setdefault(week, []).append(post)
            try:
                self._schrijf(data)
            except Exception as fout:  # noqa: BLE001 - niet op schijf = niet gereserveerd = geen call
                raise Weigering(503, TELLER_NIET_BIJGEWERKT,
                                f"grootboek niet te schrijven ({type(fout).__name__})") from None
            self._bezig.add((bron, pand_id, adres))
            return post_id, week, self.plafond - uitgegeven - cent

    def noteer(self, week: str, post_id: str, **velden) -> str:
        """Zet extra velden op een post (bijv. geleverd: true/false van Kadaster). '' of een logregel."""
        with self._slot:
            try:
                data = self._lees()
                for p in data["weken"].get(week, []):
                    if p.get("id") == post_id:
                        p.update(velden)
                self._schrijf(data)
            except Exception as fout:  # noqa: BLE001 - de kosten staan er al; alleen de notitie ontbreekt
                return f"post {post_id} niet aangevuld ({type(fout).__name__})"
        return ""

    def klaar(self, bron: str, pand_id: str, adres: str = "") -> None:
        with self._slot:
            self._bezig.discard((bron, pand_id, adres))

    def vrijgeven(self, week: str, post_id: str) -> str:
        """Haalt een reservering weg (alleen als er niets is verstuurd). '' of een logregel."""
        with self._slot:
            try:
                data = self._lees()
                data["weken"][week] = [p for p in data["weken"].get(week, []) if p.get("id") != post_id]
                self._schrijf(data)
            except Exception as fout:  # noqa: BLE001 - dan blijft het geteld: te veel tellen is veilig
                return f"reservering {post_id} niet vrijgegeven ({type(fout).__name__}); blijft geteld"
        return ""


class Antwoorden:
    """
    De bewaarde antwoorden (VA-84): per bron en pand het laatste geslaagde antwoord, met wanneer het is
    opgezocht. Eén JSON-bestand naast het grootboek; elke schrijfactie is heel of niet.

        {"versie": 1, "antwoorden": {"<bron>": {"<bag_pand_id>": {"opgezocht": "<iso>", "resultaat": {...}}}}}

    Een bron die per adres zoekt (Kadaster eigenaar, 12-09), bewaart per pand en adres:
        {"<bron>": {"<bag_pand_id>": {"adressen": {"<adressleutel>": {"opgezocht", "resultaat"}}}}}
    """

    def __init__(self, pad: Path | None):
        self.pad = pad
        self._slot = threading.Lock()

    def _lees(self) -> dict:
        if self.pad is None:
            raise OSError("geen opslag")
        if not self.pad.exists():
            if not self.pad.parent.is_dir():
                raise OSError(f"map {self.pad.parent} bestaat niet")
            return {}
        data = json.loads(self.pad.read_text(encoding="utf-8"))
        if not isinstance(data, dict) or data.get("versie") != ANTWOORDEN_VERSIE:
            raise ValueError("onbekende vorm of versie")
        alle = data.get("antwoorden")
        if not isinstance(alle, dict) or not all(isinstance(v, dict) for v in alle.values()):
            raise ValueError("geen antwoorden")
        return alle

    def _schrijf(self, alle: dict) -> None:
        tijdelijk = self.pad.with_name(self.pad.name + ".nieuw")
        with open(tijdelijk, "w", encoding="utf-8", newline="\n") as f:
            json.dump({"versie": ANTWOORDEN_VERSIE, "antwoorden": alle}, f, ensure_ascii=False, separators=(",", ":"))
            f.flush()
            os.fsync(f.fileno())
        os.replace(tijdelijk, self.pad)

    def haal(self, bron: str, pand_id: str, adres: str = "") -> dict | None:
        """{"opgezocht", "resultaat"} of None. Niet te lezen: exceptie (de bewaker weigert dan)."""
        with self._slot:
            x = self._lees().get(bron, {}).get(pand_id)
        if adres:
            per = x.get("adressen") if isinstance(x, dict) else None
            x = per.get(adres) if isinstance(per, dict) else None
        return x if isinstance(x, dict) and "resultaat" in x else None

    def van_pand(self, pand_id: str) -> dict:
        """Alle bewaarde antwoorden van één pand, per bron."""
        with self._slot:
            alle = self._lees()
        return {b: v[pand_id] for b, v in alle.items() if isinstance(v.get(pand_id), dict)}

    def zet(self, bron: str, pand_id: str, opgezocht: str, resultaat, adres: str = "") -> None:
        with self._slot:
            alle = self._lees()
            nieuw = {"opgezocht": opgezocht, "resultaat": resultaat}
            if adres:  # de andere adressen van het pand (en wat er verder staat) blijven staan
                pand = alle.setdefault(bron, {}).get(pand_id)
                pand = pand if isinstance(pand, dict) else {}
                if not isinstance(pand.get("adressen"), dict):
                    pand["adressen"] = {}
                pand["adressen"][adres] = nieuw
                alle[bron][pand_id] = pand
            else:
                alle.setdefault(bron, {})[pand_id] = nieuw
            self._schrijf(alle)


def grootboek_pad(omgeving: dict[str, str], verboden: Path) -> tuple[Path | None, str]:
    """
    Het pad uit VASTGOED_GROOTBOEK, anders grootboek_betaald.json in het Railway-volume
    (RAILWAY_VOLUME_MOUNT_PATH, dat Railway zelf zet; zelfde volume als bewaard.py), of None met de reden.
    Een pad binnen de app-map (`verboden`) telt niet: die wordt bij elke deploy vervangen, en design/
    wordt geserveerd.
    """
    ruw = omgeving.get(VAR_GROOTBOEK, "").strip()
    if not ruw:
        volume = omgeving.get(VAR_VOLUME, "").strip()
        if not volume:
            return None, (f"{VAR_GROOTBOEK} niet gezet en geen {VAR_VOLUME}; "
                          "elke betaalde opzoeking wordt geweigerd")
        ruw = str(Path(volume) / GROOTBOEK_BESTAND)
    pad = Path(ruw).resolve()
    if pad == verboden.resolve() or verboden.resolve() in pad.parents:
        return None, (f"{VAR_GROOTBOEK} wijst in de app-map, die bij elke deploy wordt vervangen; "
                      "elke betaalde opzoeking wordt geweigerd")
    return pad, ""


# ------------------------------------------------------------------------------ de opzoeking
class Bewaker:
    """Alles voor één betaalde opzoeking, in de volgorde waarin niets geld kan kosten tot het moet."""

    def __init__(self, omgeving: dict[str, str], config_pad: Path, output_map: Path, app_map: Path,
                 klok, bronnen: dict[str, Bron] | None = None, log=print):
        self._omgeving = omgeving
        self._log = log
        self.bronnen = GEKOPPELD if bronnen is None else bronnen
        self.prijzen, afgekeurd, melding = lees_config(config_pad)
        self.meldingen = [melding] if melding else []
        self.meldingen += [f"betaalde bron {b} afgekeurd: {r}" for b, r in afgekeurd.items()]
        self.afgekeurd = afgekeurd
        self.plafond, melding = weeklimiet(omgeving)
        if melding:
            self.meldingen.append(melding)
        pad, melding = grootboek_pad(omgeving, app_map)
        if melding:
            self.meldingen.append(melding)
        self.grootboek = Grootboek(pad, self.plafond, klok)
        self._output_map = output_map
        self._panden: dict[str, dict] | None = None
        self._panden_slot = threading.Lock()
        # Geslaagde opzoekingen, per (bron, pand), op het volume naast het grootboek (VA-84, Ayman 12-08): nog
        # eens openen kost niets, ook na een herstart of deploy en voor iedereen met de inlog.
        self.antwoorden = Antwoorden(pad.with_name(ANTWOORDEN_BESTAND) if pad else None)
        self._klok = klok

    def _pand(self, pand_id: str) -> dict | None:
        with self._panden_slot:
            if self._panden is None:
                try:
                    self._panden = lees_panden(self._output_map)
                except Exception as fout:  # noqa: BLE001 - dan is geen pand bekend
                    self._log(f"BETAALD: panden niet te lezen ({type(fout).__name__})")
                    return None
            return self._panden.get(pand_id)

    def zoek(self, bron: str, pand_id: str, opnieuw: bool = False, adres: str | None = None) -> tuple[int, dict]:
        """
        (HTTP-status, JSON-antwoord). Gooit nooit; elke weigering is een antwoord. Een bewaard antwoord komt
        gratis terug; alleen `opnieuw` betaalt voor een vers antwoord. `adres`: alleen voor een bron die per
        adres zoekt, en dan verplicht.
        """
        try:
            return self._zoek(bron, pand_id, opnieuw, adres)
        except Weigering as w:
            if w.log:
                self._log(f"BETAALD geweigerd: {bron} {pand_id}{' ' + adres if adres else ''}: {w.log}")
            return w.status, {"fout": w.melding, "kosten_cent": 0, **w.extra}

    def opgeslagen(self, pand_id: str) -> dict:
        """Alle bewaarde antwoorden van een pand (GET, nooit een call). Niet te lezen: exceptie."""
        return self.antwoorden.van_pand(pand_id)

    def _zoek(self, bron: str, pand_id: str, opnieuw: bool = False, adres: str | None = None) -> tuple[int, dict]:
        if self.grootboek.pad is None:  # dicht bij twijfel, vóór al het andere
            raise Weigering(503, GEEN_OPSLAG)
        prijs = self.prijzen.get(bron)
        if prijs is None:
            if bron in self.afgekeurd:
                raise Weigering(503, GEEN_PRIJS.format(naam=bron), f"prijs: {self.afgekeurd[bron]}")
            raise Weigering(404, ONBEKENDE_BRON)
        code = self.bronnen.get(bron)
        if code is None:
            raise Weigering(503, NIET_GEKOPPELD.format(naam=prijs.naam), "nog niet gekoppeld")
        pand = self._pand(pand_id)
        if pand is None:
            raise Weigering(404, ONBEKEND_PAND)
        if code.adressen is None:
            if adres is not None:
                raise Weigering(400, GEEN_PER_ADRES.format(naam=prijs.naam))
            adres = ""
        else:  # Ayman 12-09: één adres per klik, en alleen een adres van dit pand
            if not adres:
                raise Weigering(400, KIES_ADRES)
            try:
                van_pand = code.adressen(pand)
            except Exception as fout:  # noqa: BLE001
                raise Weigering(503, GEEN_ADRES.format(naam=prijs.naam),
                                f"adressen niet te lezen ({type(fout).__name__})") from None
            if adres not in van_pand:
                raise Weigering(404, ONBEKEND_ADRES, "adres hoort niet bij het pand")
        wie = f"{bron} {pand_id}" + (f" {adres}" if adres else "")
        extra = {"adres": adres} if adres else {}
        if not opnieuw:  # VA-84: eerst het bewaarde antwoord, vóór sleutel en plafond
            week_nu, _ = self.grootboek._week()
            with self.grootboek._slot:  # eerst de weekteller: is die weg of kapot, dan zegt de weigering dat
                uitgegeven = self.grootboek.totaal(self.grootboek._lees_of_weiger(), week_nu)
            try:
                eerder = self.antwoorden.haal(bron, pand_id, adres)
            except Exception as fout:  # noqa: BLE001 - onleesbaar: dicht, nooit blind opnieuw betalen
                raise Weigering(503, ANTWOORDEN_ONLEESBAAR,
                                f"bewaarde antwoorden niet te lezen ({type(fout).__name__})") from None
            if eerder is not None:
                return 200, {"bron": bron, "bag_pand_id": pand_id, **extra, "resultaat": eerder["resultaat"],
                             "kosten_cent": 0, "onthouden": True, "opgezocht": eerder.get("opgezocht", ""),
                             "resterend_cent": max(0, self.plafond - uitgegeven), "week": week_nu}
        sleutel = self._omgeving.get(prijs.sleutel_variabele, "").strip()
        if not sleutel:
            raise Weigering(503, NIET_INGESTELD.format(naam=prijs.naam), f"{prijs.sleutel_variabele} niet gezet")
        try:
            aantal = 1 if adres else code.aantal(pand)  # per adres: precies één call, nooit een reeks
        except Exception as fout:  # noqa: BLE001
            raise Weigering(503, GEEN_ADRES.format(naam=prijs.naam), f"aantal niet te tellen ({type(fout).__name__})") from None
        if isinstance(aantal, bool) or not isinstance(aantal, int) or aantal < 1:
            raise Weigering(422, GEEN_ADRES.format(naam=prijs.naam), f"aantal bevragingen {aantal!r}")
        kosten = aantal * prijs.cent

        post_id, week, resterend = self.grootboek.reserveer(bron, pand_id, prijs.naam, kosten, adres)
        self._log(f"BETAALD: {wie} {aantal} x {prijs.cent} = {kosten} cent gereserveerd; "
                  f"{week} nog {resterend} van {self.plafond}")
        try:
            resultaat = code.zoek(pand, sleutel, adres) if adres else code.zoek(pand, sleutel)
            json.dumps(resultaat)
        except NietVerstuurd as nv:
            regel = self.grootboek.vrijgeven(week, post_id)
            self._log(f"BETAALD: {wie} niet verstuurd; " + (regel or f"{kosten} cent vrijgegeven"))
            if regel:  # niet vrijgegeven: dan blijft het ook in het antwoord geteld
                return 502, {"fout": BRON_FOUT.format(naam=prijs.naam), "kosten_cent": kosten,
                             "resterend_cent": resterend, "week": week}
            return 502, {"fout": nv.melding or NIET_VERSTUURD.format(naam=prijs.naam), "kosten_cent": 0,
                         "resterend_cent": resterend + kosten, "week": week}
        except Exception as fout:  # noqa: BLE001 - verstuurd en mislukt: de kosten blijven staan
            self._log(f"BETAALD: {wie} fout na versturen ({type(fout).__name__}); "
                      f"{kosten} cent blijft geteld")
            return 502, {"fout": BRON_FOUT.format(naam=prijs.naam), "kosten_cent": kosten,
                         "resterend_cent": resterend, "week": week}
        finally:
            self.grootboek.klaar(bron, pand_id, adres)
        if isinstance(resultaat, dict) and isinstance(resultaat.get("geleverd"), bool):
            # VA-59: of de bron het product als geleverd meldde, zodat de week te vergelijken is met de factuur
            regel = self.grootboek.noteer(week, post_id, geleverd=resultaat["geleverd"])
            if regel:
                self._log(f"BETAALD: {wie}: {regel}")
        mislukt = isinstance(resultaat, dict) and bool(resultaat.get("fout"))  # Kadaster: één uitkomst per pand
        fouten = [resultaat["fout"]] if mislukt else [
            a["fout"] for a in (resultaat.get("adressen", []) if isinstance(resultaat, dict) else [])
            if isinstance(a, dict) and a.get("fout")]
        if fouten:  # één regel per mislukte betaalde call: bron, HTTP-status, foutregel van de bron; nooit namen
            self._log(f"BETAALD mislukt: {wie}: " + " | ".join(str(f)[:200] for f in fouten[:3]))
        try:
            opgezocht = amsterdam(self._klok()).isoformat(timespec="seconds")
        except Exception:  # noqa: BLE001 - de klok werkte net nog; zonder tijd geen datum
            opgezocht = ""
        if not fouten:  # VA-84: alleen een geslaagd antwoord wordt bewaard; een fout mag opnieuw
            try:
                bewaar = code.opslag(resultaat) if code.opslag else resultaat
                self.antwoorden.zet(bron, pand_id, opgezocht, bewaar, adres)
            except Exception as fout:  # noqa: BLE001 - het antwoord is betaald; het komt toch
                self._log(f"BETAALD: {wie}: antwoord niet bewaard ({type(fout).__name__}); "
                          "de volgende keer kost het opnieuw")
        return 200, {"bron": bron, "bag_pand_id": pand_id, **extra, "resultaat": resultaat, "opgezocht": opgezocht,
                     "kosten_cent": kosten, "resterend_cent": resterend, "week": week}

