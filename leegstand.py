"""
Het onderdeel Leegstand in de score (Levrai: 20 punten), helemaal automatisch (Ayman 2027-01-02: "haal de gehele
handmatigheid weg"). Er is geen bron die van elke woning zegt of hij leegstaat; dit zijn de aanwijzingen die er wel zijn:

1. de BAG noemt het pand of een verblijfsobject "buiten gebruik": alle punten (selectie.py, in de maandrun);
2. de gemeente maakte een leegstandvergunning voor een adres van het pand bekend: alle punten (leegstandvergunning.py,
   in de maandrun);
3. een pand met een winkel- of kantoorfunctie waar KVK op geen enkel adres een bedrijf kent: `score.leegstand_kvk`
   punten (dit bestand, op de server; kvk_controle.py zoekt het vanzelf op).

Alle drie zijn een aanwijzing ("indicatief"), nooit een bevestiging, en tellen dus niet mee in de betrouwbaarheid. Er
wordt nooit dubbel geteld: gaf de werklijst-CSV al punten voor leegstand, dan verandert KVK niets.

Bij KVK telt alleen een antwoord zonder fout uit de productieomgeving; de testomgeving geeft verzonnen bedrijven. Een
winkel of kantoor hoort op zijn adres ingeschreven te staan, een garagebox of loods niet altijd; daarom telt
bedrijfsruimte (industriefunctie) niet. Staat er wel een bedrijf, dan is dat 0 punten: er is gekeken, en niets gevonden.

Alleen de standaardbibliotheek.
"""
from __future__ import annotations

from datetime import date

import eigendom   # klasse(): dezelfde regel als selectie.klasse()

SLEUTEL = "leegstand"
LABEL = "Leegstand"   # het onderdeel in de score-opbouw en in onbekende_criteria van de CSV; selectie.py leest hem hier
GEEN_DETAIL = "automatisch gecontroleerd: geen teken van leegstand in de BAG of bij de gemeente"
BAG_DETAIL = "buiten gebruik volgens de BAG (indicatief)"
VERGUNNING_DETAIL = {   # per soort bekendmaking, leegstandvergunning.SOORTEN
    "verleend": "leegstandvergunning verleend, bekendgemaakt op {datum} door de gemeente {gemeente} (indicatief)",
    "aangevraagd": "leegstandvergunning aangevraagd, bekendgemaakt op {datum} door de gemeente {gemeente} (indicatief)",
    "besluit": "besluit over een leegstandvergunning, bekendgemaakt op {datum} door de gemeente {gemeente} (indicatief)",
}
KVK_LEEG_DETAIL = "winkel of kantoor zonder ingeschreven bedrijf volgens KVK, {datum} (indicatief)"
KVK_BEZET_DETAIL = "er staat een bedrijf ingeschreven volgens KVK, {datum}"

BRON_KVK = "kvk"   # bronnen.kvk.NAAM, hier als tekst: de server laadt de bron niet
RUIMTEN = ("winkelfunctie", "kantoorfunctie")
_MAANDEN = ("januari", "februari", "maart", "april", "mei", "juni", "juli", "augustus", "september",
            "oktober", "november", "december")


def voluit(datum: str) -> str:
    """'2026-06-18' -> '18 juni 2026'."""
    d = date.fromisoformat(datum[:10])
    return f"{d.day} {_MAANDEN[d.month - 1]} {d.year}"


def winkel_of_kantoor(gebruiksdoelen: str) -> bool:
    """Heeft het pand een winkel- of kantoorfunctie? Zoals in de CSV: 'winkelfunctie | woonfunctie'."""
    return any(x.strip() in RUIMTEN for x in (gebruiksdoelen or "").split("|"))


def kvk_regel(antwoord, s: dict) -> dict | None:
    """
    Het onderdeel uit een bewaard KVK-antwoord ({"opgezocht", "resultaat"}, betaald.Antwoorden), in de vorm van
    selectie._regel(). None als het antwoord niets zegt: testomgeving, een fout, geen adres, of onleesbaar.
    `s` is het blok score uit config.yaml.
    """
    r = antwoord.get("resultaat") if isinstance(antwoord, dict) else None
    if not isinstance(r, dict) or r.get("omgeving") != "productie" or not isinstance(r.get("adressen"), list) or not r["adressen"]:
        return None
    aantallen = [a.get("aantal") if isinstance(a, dict) and not a.get("fout") else None for a in r["adressen"]]
    if any(isinstance(n, bool) or not isinstance(n, int) for n in aantallen):
        return None
    try:
        datum = voluit(str(antwoord.get("opgezocht") or ""))
    except ValueError:
        return None
    leeg = not any(aantallen)
    punten = s["leegstand_kvk"]
    return {"sleutel": SLEUTEL, "label": LABEL, "max": s["leegstand"], "verdiend": punten if leeg else 0,
            "punten": punten if leeg else s["leegstand"], "behaald": leeg, "status": "behaald" if leeg else "niet",
            "zekerheid": "indicatief", "detail": (KVK_LEEG_DETAIL if leeg else KVK_BEZET_DETAIL).format(datum=datum)}


def kvk_regels(panden: dict[str, dict], ids: set[str], cfg: dict) -> dict[str, dict]:
    """{bag_pand_id: regel}. `panden` is eigendom.per_pand(); `ids`: de panden met een winkel of kantoor."""
    if not cfg["score"].get("leegstand_kvk"):
        return {}
    uit = {}
    for pid in ids & panden.keys():
        r = kvk_regel(panden[pid].get(BRON_KVK), cfg["score"])
        if r is not None:
            uit[pid] = r
    return uit


def telt(lead: dict) -> bool:
    """Rekende de werklijst-CSV Leegstand als onbekend? Alleen dan voegt KVK iets toe."""
    return LABEL in [x.strip() for x in (lead.get("onbekende_criteria") or "").split("|")]


def pas_toe(lead: dict, r: dict, cfg: dict) -> dict:
    """Een werklijstlead met de KVK-regel erin: score en klasse opnieuw, betrouwbaarheid gelijk (het is een aanwijzing)."""
    if not telt(lead):
        return dict(lead)
    uit = dict(lead)
    uit["leadscore"] = max(0, min(cfg["score"]["schaal_max"], int(lead["leadscore"]) + r["verdiend"]))
    uit["klasse"] = eigendom.klasse(uit["leadscore"], cfg["klassen"])
    uit["onbekende_criteria"] = " | ".join(x.strip() for x in lead["onbekende_criteria"].split("|")
                                           if x.strip() and x.strip() != LABEL)
    return uit
