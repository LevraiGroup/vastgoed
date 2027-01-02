"""
Leegstandvergunningen uit de officiële bekendmakingen (Ayman 2027-01-02: leegstand zonder handwerk, "wees creatief").

Wie een leegstaande woning tijdelijk wil verhuren, heeft een vergunning van de gemeente nodig (Leegstandwet, artikel
15: de woning staat leeg en wacht op verkoop, renovatie of sloop). Een deel van de gemeenten publiceert elke aanvraag en elk besluit
met het adres in het Gemeenteblad. Dat is open data van de overheid, gratis en zonder sleutel. Het is een aanwijzing
voor leegstand, geen bevestiging: na het besluit kan er een tijdelijke huurder in zitten.

    python leegstandvergunning.py ophalen --snapshot 2027-02-01

- Gezocht wordt op onderwerp over de maanden vóór de snapshot, voor het hele land; er gaat nooit een adres of pand
  van ons naar buiten. Van elke bekendmaking komt alleen het adres, de datum, de gemeente en het nummer in het bestand.
- Per adres telt de nieuwste bekendmaking. Is dat een weigering, een intrekking of een beëindiging, dan telt het
  adres niet. Van een besluit staat de uitkomst vaak alleen in de tekst ("Besluit: Geweigerd", Eindhoven en Tilburg);
  die tekst wordt dus gelezen. Is hij niet op te halen, dan telt het adres niet mee.
- Alleen een adres met postcode en huisnummer telt, en het moet precies gelijk zijn aan een BAG-adres van het pand
  (huisletter en toevoeging inbegrepen). Een reeks ("1 t/m 23") of een perceel wordt niet geraden.
- Het resultaat staat in <map>/leegstandvergunning_<snapshotdatum>.json, met <map> uit config.yaml
  (bronnen.leegstandvergunning.map). Zo houdt een maand zijn eigen stand; een bestaand bestand wordt niet overschreven.

Geen antwoord van de overheid mag de maandrun niet tegenhouden: 'ophalen' schrijft dan niets, zegt LET OP (dat komt in
output/nachtstatus.json) en stopt met exitcode 0. selectie.py zegt dan ook LET OP en rekent leegstand als onbekend.

Alleen de standaardbibliotheek.
"""
from __future__ import annotations

import argparse
import html
import json
import os
import re
import sys
import time
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timezone
from pathlib import Path

import energielabels   # map_voor(): een pad onder data/ volgt VASTGOED_DATA
import snapshots

BASE = Path(__file__).parent
BRON = "https://repository.overheid.nl/sru"
TEKST = "https://repository.overheid.nl/frbr/officielepublicaties/{serie}/{jaar}/{id}/1/xml/{id}.xml"
TEGELIJK = 4
TERMEN = ("Leegstandwet", "leegstandvergunning", "leegstandsvergunning", "tijdelijke verhuur")
PER_PAGINA = 500
MAX_PAGINAS = 40   # 20.000 stukken; er zijn er zo'n 50 per maand
TIMEOUT_SECONDEN = 60
POGINGEN = 3
VERSIE = 1
SLEUTELS = ("actief", "map", "maanden")

# De titel moet over de vergunning gaan; "voornemen tot tijdelijke verhuur" van een perceel of school is iets anders.
GAAT_OVER = re.compile(r"leegstand|leegstaan|vergunning.*tijdelijke verhuur|tijdelijke verhuur.*vergunning", re.I | re.S)
ANDERS = re.compile(r"omgevings(?:vergunning|plan)", re.I)
VOORBIJ = re.compile(r"weiger|afgewezen|afwijz|intrek|ingetrok|be[ëe]indig|buiten behandeling|niet in behandeling", re.I)
# In de titel; anders is het een aanvraag, ook "Ingekomen aanvraag: verlenging van verleende vergunning".
BESLUIT = re.compile(r"besluit|beschikking|\bverleend\b|status: verleende|toegekend", re.I)
# In de tekst van een besluit. "Bezwaar tegen verleend besluit" en "als de vergunning wordt verleend" zijn standaardzinnen.
NIET = re.compile(r"\b(?:geweigerd|afgewezen|ingetrokken|niet in behandeling|buiten behandeling)\b", re.I)
WEL = re.compile(r"\b(?:(?<!wordt )verleend(?! besluit)|toegekend|te verlenen)\b", re.I)
SOORTEN = ("verleend", "aangevraagd", "besluit")   # besluit: bekendgemaakt, maar de tekst noemt de uitkomst niet
ADRES = re.compile(r"(?<![\d-])(?P<nr>\d{1,5})\s?(?P<letter>[A-Za-z]{0,2})(?:[\s-]{0,2}(?P<toev>[A-Za-z0-9]{1,4}))?"
                   r"\s*,?\s*(?P<pc>\d{4})\s?(?P<pl>[A-Z]{2})\b")


class VergunningFout(RuntimeError):
    """De bekendmakingen zijn niet opgehaald of het bestand is onleesbaar; er is niets geschreven."""


def instellingen(cfg: dict) -> dict | None:
    """bronnen.leegstandvergunning.{actief, map, maanden}, of None als het blok ontbreekt of uit staat."""
    blok = (cfg.get("bronnen") or {}).get("leegstandvergunning")
    if blok is None or blok.get("actief") is False:
        return None
    if (blok.get("actief") is not True or not blok.get("map") or isinstance(blok.get("maanden"), bool)
            or not isinstance(blok.get("maanden"), int) or blok["maanden"] < 1):
        raise VergunningFout(f"config.yaml bronnen.leegstandvergunning heeft {', '.join(SLEUTELS)} nodig "
                             "(actief: true of false, maanden: minstens 1).")
    return {"map": energielabels.map_voor(blok["map"], snapshots.datamap(BASE)), "maanden": blok["maanden"]}


def bestand(map_: Path, datum: str) -> Path:
    return map_ / f"leegstandvergunning_{datum}.json"


def maanden_terug(datum: str, maanden: int) -> str:
    d = date.fromisoformat(datum)
    n = d.year * 12 + d.month - 1 - maanden
    jaar, maand = n // 12, n % 12 + 1
    for dag in (d.day, 30, 29, 28):
        try:
            return date(jaar, maand, dag).isoformat()
        except ValueError:
            continue
    raise ValueError(datum)


# ------------------------------------------------------------------------------ adressen
def sleutel(postcode: str, huisnummer, letter: str = "", toevoeging: str = "") -> str:
    """'5021JD 158A': postcode, huisnummer, en huisletter met toevoeging zonder tekens ertussen."""
    return (re.sub(r"\s", "", postcode).upper() + f" {int(huisnummer)}"
            + re.sub(r"[^A-Z0-9]", "", f"{letter}{toevoeging}".upper()))


def sleutels(tekst: str) -> list[str]:
    """Elk adres met postcode in een tekst, zoals 'Piusstraat 158a, 5021 JD Tilburg'."""
    return [sleutel(m["pc"] + m["pl"], m["nr"], m["letter"] or "", m["toev"] or "") for m in ADRES.finditer(tekst or "")]


# ------------------------------------------------------------------------------ ophalen
def _get(url: str) -> str:
    fout: Exception | None = None
    for poging in range(POGINGEN):
        try:
            with urllib.request.urlopen(url, timeout=TIMEOUT_SECONDEN) as r:
                return r.read().decode("utf-8")
        except (OSError, UnicodeDecodeError) as e:   # URLError en TimeoutError zijn een OSError
            fout = e
            if poging + 1 < POGINGEN:
                time.sleep(2 * (poging + 1))
    raise VergunningFout(f"{urllib.parse.urlsplit(url).netloc} gaf geen bruikbaar antwoord ({type(fout).__name__})")


def _veld(stuk: str, naam: str) -> str:
    m = re.search(rf"<(?:\w+:)?{naam}(?:\s[^>]*)?>(.*?)</(?:\w+:)?{naam}>", stuk, re.S)
    return html.unescape(m[1]).strip() if m else ""


def lees_antwoord(xml: str) -> tuple[int, list[dict]]:
    """(totaal aantal, de stukken op deze pagina). Geen telling in het antwoord: VergunningFout, nooit 'nul'."""
    m = re.search(r"numberOfRecords>(\d+)<", xml)
    if not m:
        raise VergunningFout("het antwoord van de bekendmakingen heeft geen telling")
    uit = []
    for stuk in re.findall(r"<(?:\w+:)?recordData>.*?</(?:\w+:)?recordData>", xml, re.S):
        uit.append({"id": _veld(stuk, "identifier"), "titel": _veld(stuk, "title"), "plaats": _veld(stuk, "geometrielabel"),
                    "gemeente": _veld(stuk, "creator"), "datum": (_veld(stuk, "available") or _veld(stuk, "date"))[:10]})
    return int(m[1]), uit


def zoekvraag(vanaf: str, tot: str) -> str:
    termen = " OR ".join(f'dt.title="{t}"' for t in TERMEN)
    return f'c.product-area==officielepublicaties AND dt.date>="{vanaf}" AND dt.date<="{tot}" AND ({termen})'


def haal(vanaf: str, tot: str, get=_get) -> list[dict]:
    """Alle stukken over het onderwerp in deze periode. Onvolledig is fout: dan is er niets."""
    alle: dict[str, dict] = {}
    for pagina in range(MAX_PAGINAS):
        vraag = urllib.parse.urlencode({"operation": "searchRetrieve", "version": "2.0", "x-connection": "officielepublicaties",
                                        "query": zoekvraag(vanaf, tot), "maximumRecords": PER_PAGINA,
                                        "startRecord": 1 + pagina * PER_PAGINA})
        totaal, stukken = lees_antwoord(get(f"{BRON}?{vraag}"))
        alle.update((s["id"], s) for s in stukken if s["id"])
        if 1 + (pagina + 1) * PER_PAGINA > totaal:
            if len(alle) < totaal:
                raise VergunningFout(f"{len(alle)} van {totaal} bekendmakingen gelezen")
            return list(alle.values())
        if not stukken:
            break
    raise VergunningFout("de bekendmakingen zijn niet volledig te lezen")


def per_adres(stukken: list[dict]) -> tuple[dict[str, dict], dict[str, int]]:
    """{adressleutel: {"datum", "id", "gemeente", "soort"}} volgens de nieuwste bekendmaking per adres, en de tellingen."""
    tel = {"gelezen": len(stukken), "over_leegstand": 0, "zonder_adres": 0}
    laatste: dict[str, dict] = {}
    for s in sorted(stukken, key=lambda s: (s["datum"], s["id"])):
        if not GAAT_OVER.search(s["titel"]) or ANDERS.search(s["titel"]) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", s["datum"]):
            continue
        tel["over_leegstand"] += 1
        adressen = sleutels(s["titel"]) or sleutels(s["plaats"])
        if not adressen:
            tel["zonder_adres"] += 1
        for a in adressen:
            laatste[a] = {"datum": s["datum"], "id": s["id"], "gemeente": s["gemeente"],
                          "soort": "voorbij" if VOORBIJ.search(s["titel"]) else
                                   "besluit" if BESLUIT.search(s["titel"]) else "aangevraagd"}
    return dict(sorted(laatste.items())), tel


def uitkomst(xml: str) -> str:
    """'voorbij', 'verleend' of 'besluit' (de tekst noemt geen uitkomst) uit de tekst van een besluit."""
    tekst = re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", xml)))
    return "voorbij" if NIET.search(tekst) else "verleend" if WEL.search(tekst) else "besluit"


def met_uitkomst(adressen: dict[str, dict], tel: dict[str, int], get=_get) -> dict[str, dict]:
    """Lees van elk besluit de tekst en laat alleen over wat meetelt. Niet te lezen: telt niet, en staat in de tellingen."""
    def lees_een(id_: str) -> str:
        m = re.fullmatch(r"([a-z]+)-(\d{4})-\d+", id_)
        try:
            return uitkomst(get(TEKST.format(serie=m[1], jaar=m[2], id=id_))) if m else "onleesbaar"
        except VergunningFout:
            return "onleesbaar"
    ids = sorted({v["id"] for v in adressen.values() if v["soort"] == "besluit"})
    with ThreadPoolExecutor(TEGELIJK) as draden:
        gelezen = dict(zip(ids, draden.map(lees_een, ids)))
    uit = {a: {**v, "soort": gelezen[v["id"]] if v["soort"] == "besluit" else v["soort"]} for a, v in adressen.items()}
    for s in ("voorbij", "onleesbaar"):
        tel[s] = sum(v["soort"] == s for v in uit.values())
    return {a: v for a, v in uit.items() if v["soort"] in SOORTEN}


def schrijf(pad: Path, datum: str, vanaf: str, adressen: dict, tel: dict) -> None:
    pad.parent.mkdir(parents=True, exist_ok=True)
    tijdelijk = pad.with_name(pad.name + ".nieuw")
    with open(tijdelijk, "w", encoding="utf-8", newline="\n") as f:
        json.dump({"versie": VERSIE, "snapshot": datum, "vanaf": vanaf, "bron": BRON,
                   "opgehaald": datetime.now(timezone.utc).isoformat(timespec="seconds"), **tel, "adressen": adressen},
                  f, ensure_ascii=False, indent=1)
    os.replace(tijdelijk, pad)


# ------------------------------------------------------------------------------ in de selectie
class Vergunningen:
    """De adressen van één snapshot; `voor(pand)` geeft de nieuwste vergunning op een adres van het pand, of {}."""

    def __init__(self, adressen: dict[str, dict]):
        self.adressen = adressen

    def voor(self, pand: dict) -> dict:
        raak = [self.adressen[s] for a in pand.get("gekoppelde_adressen") or [] for s in sleutels(a) if s in self.adressen]
        return {"leegstandvergunning": max(raak, key=lambda v: (v["datum"], v["id"]))} if raak else {}


def lees(pad: Path) -> Vergunningen:
    try:
        data = json.loads(pad.read_text(encoding="utf-8"))
        adressen = data["adressen"]
        if data["versie"] != VERSIE or not all(re.fullmatch(r"\d{4}-\d{2}-\d{2}", v["datum"]) and v["soort"] in SOORTEN
                                               for v in adressen.values()):
            raise ValueError("onbekende vorm")
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as fout:
        raise VergunningFout(f"{pad.name} is niet te lezen ({type(fout).__name__})") from None
    return Vergunningen(adressen)


def voor_datum(datum: str, cfg: dict) -> Vergunningen | None:
    """De vergunningen bij een snapshot. None als de bron uit staat of het bestand er niet is (met LET OP)."""
    ins = instellingen(cfg)
    if ins is None:
        return None
    pad = bestand(ins["map"], datum)
    if not pad.is_file():
        print(f"LET OP: {pad.name} ontbreekt; leegstandvergunningen tellen deze keer niet mee.", flush=True)
        return None
    return lees(pad)


def ophalen(datum: str, cfg: dict, get=_get) -> int:
    ins = instellingen(cfg)
    if ins is None:
        print("bronnen.leegstandvergunning staat uit; niets opgehaald.")
        return 0
    pad = bestand(ins["map"], datum)
    if pad.is_file():
        print(f"{pad.name} bestaat al en blijft zoals het is.")
        return 0
    vanaf = maanden_terug(datum, ins["maanden"])
    try:
        adressen, tel = per_adres(haal(vanaf, datum, get))
        if not tel["over_leegstand"]:
            raise VergunningFout(f"geen enkele leegstandvergunning sinds {vanaf}; dat kan niet kloppen")
        adressen = met_uitkomst(adressen, tel, get)
        schrijf(pad, datum, vanaf, adressen, tel)
    except (VergunningFout, OSError) as fout:
        print(f"LET OP: leegstandvergunningen niet opgehaald: {fout}.", flush=True)
        return 0
    print(f"{pad.name}: {tel['gelezen']} bekendmakingen sinds {vanaf}, {tel['over_leegstand']} over leegstand, "
          f"{len(adressen)} adressen tellen mee ({tel['voorbij']} geweigerd of beëindigd, {tel['zonder_adres']} zonder los adres).")
    if tel["onleesbaar"]:
        print(f"LET OP: van {tel['onleesbaar']} adressen met een leegstandvergunning is het besluit niet te lezen; ze tellen niet mee.",
              flush=True)
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Leegstandvergunningen uit de officiële bekendmakingen.")
    parser.add_argument("opdracht", choices=["ophalen"])
    parser.add_argument("--snapshot", required=True, help="datum van de snapshot, JJJJ-MM-DD")
    args = parser.parse_args(argv)
    from selectie import load_config   # hier pas: selectie.py leest dit bestand ook
    try:
        date.fromisoformat(args.snapshot)
        return ophalen(args.snapshot, load_config())
    except (ValueError, VergunningFout) as fout:
        print(f"FOUT: {fout}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
