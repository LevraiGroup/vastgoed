"""
"Eigendom langer dan 15 jaar" uit een bewaard Kadaster-antwoord (VA-111, Ayman 2026-12-10: "+10 punten").

Het v1.1-criterium staat al in de score (selectie.criteria, `score.eigendom_lang` en `score.eigendom_jaren` in
config.yaml), maar de maandrun kent geen bron en zet het op onbekend, 0 punten (VA-108 R5). Zodra een betaald
antwoord met de datum van de laatste verkoop of overdracht is bewaard (VA-84, opgezocht_betaald.json), weet de
server het wel:

- laatste verkoop meer dan `eigendom_jaren` jaar vóór vandaag (Amsterdam): `eigendom_lang` punten, geverifieerd;
- `eigendom_jaren` jaar geleden of korter: 0 punten, geverifieerd;
- een bewaard Koopsom-antwoord "geen verkoop bekend" (status `geen`, geen gedateerde verkoop): `eigendom_lang`
  punten, geverifieerd (Ayman 2026-12-10, op "geen verkoop met koopsom bekend sinds 1993": *"Ja, +10"*). Kadaster's
  koopsomregister begint in 1993, dus "niets bekend" is meer dan 15 jaar;
- geen bewaard antwoord, of een ander antwoord zonder datum: 0 punten, onbekend, zoals nu.

Elk bewaard antwoord dat een datum draagt telt (criterium 3): vandaag het Koopsom-antwoord (`verkopen[].datum`,
JJJJ-MM-DD, bronnen/koopsom.py); een later product (VA-114) telt mee zodra het `verkopen` of `laatste_overdracht`
in dezelfde vorm bewaart. Een los jaartal is geen datum: daarmee is "15 jaar en een dag" niet te beslissen, dus
dat blijft onbekend.

De score van de werklijst-CSV is gerekend met eigendom onbekend. `pas_toe` telt de punten erbij en rekent klasse
en betrouwbaarheid opnieuw, met dezelfde regels als selectie.py (klasse(), betrouwbaarheid()). Alleen de
standaardbibliotheek.
"""
from __future__ import annotations

import re
from datetime import date

SLEUTEL = "eigendom"
DATUM = re.compile(r"\d{4}-\d{2}-\d{2}")
# Alleen deze bron zegt met "geen" dat er geen verkoop bekend is; "geen" van een andere bron (de eigenaar-knop: geen
# perceel) zegt niets over een verkoop. bronnen.koopsom.NAAM en .GEEN, hier als tekst: de server laadt de bron niet.
GEEN_VERKOOP_BRON, GEEN_VERKOOP_STATUS = "kadaster_koopsom", "geen"
GEEN_VERKOOP_DETAIL = "geen verkoop bekend sinds 1993 (Kadaster)"


def label(s: dict) -> str:
    """Het label van het criterium, precies zoals selectie.criteria() het schrijft (en de CSV het noemt)."""
    return f"Eigendom langer dan {s['eigendom_jaren']} jaar"


def _datum(w) -> date | None:
    if not isinstance(w, str) or not DATUM.fullmatch(w.strip()):
        return None
    try:
        return date.fromisoformat(w.strip())
    except ValueError:
        return None


def laatste_overdracht(antwoorden: dict) -> tuple[date | None, str]:
    """
    De nieuwste datum van een verkoop of overdracht in de bewaarde antwoorden van één pand ({bron: {"opgezocht",
    "resultaat"}}, betaald.Antwoorden.van_pand), en de bron die hem gaf. (None, "") als geen antwoord een datum draagt.
    """
    beste, bron_beste = None, ""
    for bron, x in sorted((antwoorden or {}).items()):
        r = x.get("resultaat") if isinstance(x, dict) else None
        if not isinstance(r, dict):
            continue
        kandidaten = [_datum(r.get("laatste_overdracht"))]
        verkopen = r.get("verkopen")
        if isinstance(verkopen, list):
            kandidaten += [_datum(v.get("datum")) for v in verkopen if isinstance(v, dict)]
        for d in kandidaten:
            if d is not None and (beste is None or d > beste):
                beste, bron_beste = d, bron
    return beste, bron_beste


def geen_verkoop_bekend(antwoorden: dict) -> bool:
    """
    True als het bewaarde Koopsom-antwoord van dit pand "geen verkoop bekend" zegt: status `geen`, zonder fout en
    zonder gedateerde verkoop (VA-84 bewaart zo'n antwoord, want het is een geleverd antwoord, geen fout).
    """
    x = (antwoorden or {}).get(GEEN_VERKOOP_BRON)
    r = x.get("resultaat") if isinstance(x, dict) else None
    if not isinstance(r, dict) or r.get("status") != GEEN_VERKOOP_STATUS or r.get("fout"):
        return False
    verkopen = r.get("verkopen")
    return not (isinstance(verkopen, list) and any(isinstance(v, dict) and _datum(v.get("datum")) for v in verkopen))


def jaren_terug(vandaag: date, jaren: int) -> date:
    """Dezelfde dag `jaren` jaar eerder; 29 februari wordt 28 februari."""
    try:
        return vandaag.replace(year=vandaag.year - jaren)
    except ValueError:
        return vandaag.replace(year=vandaag.year - jaren, day=28)


def regel(datum: date | None, vandaag: date, s: dict, geen_verkoop: bool = False) -> dict:
    """
    Het criterium als regel, in de vorm van selectie._regel(): sleutel, label, max, verdiend, punten, behaald,
    status, zekerheid, detail, plus 'datum' (JJJJ-MM-DD of None). `s` is het blok score uit config.yaml.
    `geen_verkoop`: Kadaster zei "geen verkoop bekend" (en er is geen datum): de punten, geverifieerd, datum None.
    """
    maximum, jaren = s["eigendom_lang"], s["eigendom_jaren"]
    if datum is None and geen_verkoop:   # Ayman 12-10: "Ja, +10"
        return {"sleutel": SLEUTEL, "label": label(s), "max": maximum, "verdiend": maximum, "punten": maximum,
                "behaald": True, "status": "behaald", "zekerheid": "geverifieerd", "detail": GEEN_VERKOOP_DETAIL,
                "datum": None}
    if datum is None:
        return {"sleutel": SLEUTEL, "label": label(s), "max": maximum, "verdiend": 0, "punten": maximum,
                "behaald": False, "status": "inactief", "zekerheid": "onbekend", "detail": "bron nodig: Kadaster",
                "datum": None}
    lang = datum < jaren_terug(vandaag, jaren)
    punten = maximum if lang else 0
    detail = f"laatst verkocht {datum.isoformat()} (Kadaster)"
    return {"sleutel": SLEUTEL, "label": label(s), "max": maximum, "verdiend": punten,
            "punten": punten if lang else maximum, "behaald": lang, "status": "behaald" if lang else "niet",
            "zekerheid": "geverifieerd", "detail": detail, "datum": datum.isoformat()}


def klasse(score: int, klassen: list[dict]) -> str:
    """Zoals selectie.klasse(): de eerste regel waarvan de score 'vanaf' haalt."""
    for r in sorted(klassen, key=lambda r: -r["vanaf"]):
        if score >= r["vanaf"]:
            return r["klasse"]
    return min(klassen, key=lambda r: r["vanaf"])["klasse"]


def pas_toe(lead: dict, r: dict, cfg: dict) -> dict:
    """
    Een werklijstlead (leadscore, klasse, betrouwbaarheid, onbekende_criteria uit de CSV) met de eigendomsregel
    erin. Alleen als de CSV het criterium als onbekend rekende; anders telt het al en verandert er niets.
    """
    s = cfg["score"]
    onbekend = [x.strip() for x in (lead.get("onbekende_criteria") or "").split("|") if x.strip()]
    if r["zekerheid"] != "geverifieerd" or label(s) not in onbekend:
        return dict(lead)
    schaal = s["schaal_max"]
    score = max(0, min(schaal, int(lead["leadscore"]) + r["verdiend"]))
    uit = dict(lead)
    uit["leadscore"] = score
    uit["klasse"] = klasse(score, cfg["klassen"])
    try:
        oud = int(lead.get("betrouwbaarheid"))
        uit["betrouwbaarheid"] = round((oud * schaal / 100 + r["max"]) / schaal * 100)
    except (TypeError, ValueError):
        pass   # geen getal in de CSV: niet raden
    uit["onbekende_criteria"] = " | ".join(x for x in onbekend if x != label(s))
    return uit


def alle_regels(antwoorden, dag: str, cfg: dict) -> dict[str, dict]:
    """
    {bag_pand_id: regel} voor elk pand met een gedateerd bewaard antwoord, of een Koopsom-antwoord "geen verkoop
    bekend". `antwoorden` is betaald.Antwoorden (VA-84): één keer gelezen onder zijn eigen slot. Onleesbaar:
    exceptie; de aanroeper zegt dat en raadt niets.
    """
    return regels_uit(per_pand(antwoorden), dag, cfg)


def per_pand(antwoorden) -> dict[str, dict]:
    """{bag_pand_id: {bron: {"opgezocht", "resultaat"}}}, één keer gelezen onder het slot. Onleesbaar: exceptie."""
    with antwoorden._slot:
        alle = antwoorden._lees()
    uit: dict[str, dict] = {}
    for bron, panden in alle.items():
        for pid, x in (panden or {}).items():
            uit.setdefault(pid, {})[bron] = x
    return uit


def regels_uit(panden: dict[str, dict], dag: str, cfg: dict) -> dict[str, dict]:
    """De regels van alle_regels(), uit wat per_pand() las."""
    vandaag = date.fromisoformat(dag)
    uit = {}
    for pid, a in panden.items():
        d, _ = laatste_overdracht(a)
        geen = d is None and geen_verkoop_bekend(a)
        if d is not None or geen:
            uit[pid] = regel(d, vandaag, cfg["score"], geen_verkoop=geen)
    return uit
