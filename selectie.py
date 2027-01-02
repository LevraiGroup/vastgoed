"""
Levrai Group - Pandenselectiesysteem
Stap 2: aggregatie per BAG-pand-ID, categorisering, uitsluitingen en leadscore.

Kern van de briefing (sectie 1): een winkel van 120 m2 plus drie woningen moet als
EEN acquisitielead verschijnen, niet als vier losse records. Daarom groeperen we
alle verblijfsobjecten op pandidentificatie.

Belangrijk detail uit de data: 'gebruiksdoel' is een meerwaardig veld. Waarden als
'winkelfunctie,woonfunctie' komen voor op een enkel VBO. Splitsen op komma is
essentieel, anders missen we juist de gemengde panden die deze opdracht zoekt.
"""

from __future__ import annotations

import hashlib
import heapq
import json
import re
from collections import defaultdict
from pathlib import Path

import yaml

import energielabels
from eigendom import LABEL as EIGENDOM_LABEL
import leegstand
import leegstandvergunning
import snapshots
from gebieden import slug

BASE = Path(__file__).parent
DATA = snapshots.datamap(BASE)  # VASTGOED_DATA of data/ (VA-73)

# Indeling van BAG-gebruiksdoelen naar de functiegroepen uit de briefing.
LOCATIERANGEN = ("hoogste", "secundair")   # de twee lijsten onder 'locaties' in config.yaml, in volgorde van voorrang
FUNCTIEGROEP = {
    "woonfunctie": "woon",
    "winkelfunctie": "winkel",
    "kantoorfunctie": "kantoor",
    "industriefunctie": "bedrijf",
    "bijeenkomstfunctie": "overig",
    "logiesfunctie": "overig",
    "onderwijsfunctie": "overig",
    "gezondheidszorgfunctie": "overig",
    "sportfunctie": "overig",
    "celfunctie": "overig",
    "overige gebruiksfunctie": "overig",
}


def load_config() -> dict:
    with open(BASE / "config.yaml", encoding="utf-8") as fh:
        return yaml.safe_load(fh)


def split_gebruiksdoel(waarde: str | None) -> list[str]:
    """'winkelfunctie,woonfunctie' -> ['winkelfunctie', 'woonfunctie']."""
    if not waarde:
        return []
    return [d.strip() for d in waarde.split(",") if d.strip()]


def _adres(rij: dict) -> str:
    """Bouw een leesbaar adres uit de losse BAG-velden."""
    straat = (rij.get("openbare_ruimte") or "").strip()
    nr = str(rij.get("huisnummer") or "").strip()
    letter = (rij.get("huisletter") or "").strip()
    toev = (rij.get("toevoeging") or "").strip()
    kern = f"{straat} {nr}{letter}"
    if toev:
        kern += f"-{toev}"
    pc = (rij.get("postcode") or "").strip()
    plaats = (rij.get("woonplaats") or "").strip()
    return ", ".join(p for p in (kern.strip(), f"{pc} {plaats}".strip()) if p)


def aggregeer(rows: list[dict]) -> list[dict]:
    """Groepeer verblijfsobjecten op BAG-pand-ID tot een record per pand."""
    per_pand: dict[str, list[dict]] = defaultdict(list)
    for rij in rows:
        pand_id = rij.get("pandidentificatie")
        if pand_id:
            per_pand[pand_id].append(rij)

    panden = []
    for pand_id, vbos in per_pand.items():
        opp_per_functie: dict[str, float] = defaultdict(float)
        aantal_per_functie: dict[str, int] = defaultdict(int)
        alle_doelen: set[str] = set()

        for vbo in vbos:
            doelen = split_gebruiksdoel(vbo.get("gebruiksdoel"))
            alle_doelen.update(doelen)
            opp = float(vbo.get("oppervlakte") or 0)
            groepen = {FUNCTIEGROEP.get(d, "overig") for d in doelen} or {"overig"}
            for groep in groepen:
                aantal_per_functie[groep] += 1
                # Bij meervoudig gebruiksdoel de oppervlakte evenredig verdelen,
                # zodat de som over functies gelijk blijft aan de totale oppervlakte.
                opp_per_functie[groep] += opp / len(groepen)

        adres_van = [(_adres(v), v) for v in vbos]
        adressen = sorted({a for a, _ in adres_van if a})
        hoofdadres = adressen[0] if adressen else ""
        eerste = vbos[0]
        # VA-78: postcode, huisnummer, huisletter, woonplaats, x,y en gemeentecode komen van de VBO
        # van het hoofdadres (bij gelijke adressen de laagste identificatie); zonder adres de eerste.
        adres_vbo = min(
            (v for a, v in adres_van if a == hoofdadres),
            key=lambda v: str(v.get("identificatie") or ""),
        ) if hoofdadres else eerste

        panden.append(
            {
                "bag_pand_id": pand_id,
                "hoofdadres": hoofdadres,
                "gekoppelde_adressen": adressen,
                "aantal_adressen": len(adressen),
                "woonplaats": adres_vbo.get("woonplaats") or "",
                "postcode": adres_vbo.get("postcode") or "",
                "huisnummer": adres_vbo.get("huisnummer"),
                "huisletter": adres_vbo.get("huisletter") or "",
                "bouwjaar": int(eerste.get("bouwjaar") or 0),
                "pandstatus": eerste.get("pandstatus") or "",
                "vbo_ids": sorted(v.get("identificatie", "") for v in vbos),
                "aantal_vbo": len(vbos),
                "gebruiksdoelen": sorted(alle_doelen),
                "opp_per_functie": {k: round(opp_per_functie[k], 1) for k in sorted(opp_per_functie)},
                "aantal_per_functie": {k: aantal_per_functie[k] for k in sorted(aantal_per_functie)},
                "totale_oppervlakte": round(sum(float(v.get("oppervlakte") or 0) for v in vbos), 1),
                "x": adres_vbo.get("_x"),
                "y": adres_vbo.get("_y"),
                "vbo_statussen": sorted({v.get("status", "") for v in vbos}),
            }
        )
        if "gemeentecode" in adres_vbo:
            # Landelijke snapshot (VA-34): de gemeente van dezelfde VBO als de woonplaats (VA-37, VA-78).
            panden[-1]["gemeentecode"] = adres_vbo.get("gemeentecode") or ""

    return panden


def _n(pand: dict, groep: str) -> int:
    return pand["aantal_per_functie"].get(groep, 0)


def categoriseer(pand: dict, cfg: dict) -> list[str]:
    """Bepaal alle categorieen (A-E) waar een pand technisch in valt."""
    c = cfg["categorieen"]
    opp = pand["totale_oppervlakte"]
    bj = pand["bouwjaar"]
    n_vbo = pand["aantal_vbo"]
    n_adres = pand["aantal_adressen"]
    woon, winkel, kantoor, bedrijf, overig = (
        _n(pand, "woon"), _n(pand, "winkel"), _n(pand, "kantoor"),
        _n(pand, "bedrijf"), _n(pand, "overig"),
    )
    cats: list[str] = []

    a = c["A_winkel_wonen"]
    if (winkel >= a["min_winkel"] and woon >= a["min_woon"] and n_vbo >= a["min_vbo"]
            and a["opp_min"] <= opp <= a["opp_max"] and 0 < bj < a["bouwjaar_voor"]):
        cats.append("A")

    b = c["B_bedrijf_kantoor_wonen"]
    # Alleen kantoor/bedrijf telt; 'overig' (vaak berging) is te zwak signaal,
    # tenzij het pand verder geen winkelfunctie heeft.
    b_bedrijfsmatig = kantoor + bedrijf + (overig if winkel == 0 else 0)
    if (woon >= b["min_woon"] and b_bedrijfsmatig >= b["min_overig_bedrijfsmatig"]
            and max(n_vbo, n_adres) >= b["min_vbo_of_adressen"]
            and b["opp_min"] <= opp <= b["opp_max"] and 0 < bj < b["bouwjaar_voor"]):
        cats.append("B")

    cc = c["C_klein_wooncomplex"]
    if (cc["woon_vbo_min"] <= woon <= cc["woon_vbo_max"]
            and cc["opp_min"] <= opp <= cc["opp_max"] and 0 < bj < cc["bouwjaar_voor"]):
        cats.append("C")

    d = c["D_groot_oud_pand"]
    if (0 < bj < d["bouwjaar_voor"] and opp >= d["opp_min"]
            and d["vbo_min"] <= n_vbo <= d["vbo_max"]):
        cats.append("D")

    e = c["E_afwijkend"]
    groot_weinig = (opp >= e["groot_opp_weinig_eenheden_opp"]
                    and n_vbo <= e["groot_opp_weinig_eenheden_vbo"])
    veel_adressen = n_adres >= e["min_adressen"]
    # Meerdere functiegroepen binnen een pand is een afwijkende combinatie.
    meerdere_functies = sum(
        1 for g in ("woon", "winkel", "kantoor", "bedrijf", "overig") if _n(pand, g) > 0
    ) >= 3
    if groot_weinig or (veel_adressen and meerdere_functies):
        cats.append("E")

    return cats


def locatieprioriteit(pand: dict, cfg: dict) -> str:
    """'hoogste' of 'secundair' (config.yaml 'locaties'), of '' als de woonplaats niet in de lijst van Levrai staat."""
    plaats, code = pand.get("woonplaats") or "", pand.get("gemeentecode") or ""
    for rang in LOCATIERANGEN:
        for l in cfg["locaties"][rang]:
            # De WFS-route (één stad) kent geen gemeentecode; dan beslist de woonplaats alleen.
            if l["woonplaats"] == plaats and (not code or l["gemeentecode"] == code):
                return rang
    return ""


def leegstaand(pand: dict) -> bool:
    """Buiten gebruik volgens de BAG: een aanwijzing voor leegstand, geen bevestiging."""
    return (pand.get("pandstatus") == "Pand buiten gebruik"
            or "Verblijfsobject buiten gebruik" in (pand.get("vbo_statussen") or []))


def bekende_oppervlakte(pand: dict, cfg: dict) -> float | None:
    """De gebruiksoppervlakte van het pand, of None als de BAG er geen echte waarde voor heeft."""
    opp = pand["totale_oppervlakte"]
    return opp if opp > cfg["uitsluitingen"]["opp_onbekend_tot"] else None


def uitsluiten(pand: dict, cfg: dict) -> list[str]:
    """Geef de redenen waarom een pand wordt uitgesloten (leeg = behouden)."""
    u = cfg["uitsluitingen"]
    redenen: list[str] = []
    opp = pand["totale_oppervlakte"]
    bj = pand["bouwjaar"]

    if not locatieprioriteit(pand, cfg):
        redenen.append("locatie: buiten de steden van Levrai")
    if pand["pandstatus"] in u["status_uitsluiten"]:
        redenen.append(f"pandstatus: {pand['pandstatus']}")
    if opp > u["opp_groter_dan"]:
        redenen.append(f"oppervlakte {opp:,.0f} m2 > {u['opp_groter_dan']:,} m2")
    # VA-108 (R6): geen uitsluiting alleen wegens ontbrekende data, dus ook niet bij onbekende oppervlakte.

    # Uitsluitend niet-interessante functie: alleen als er geen woon/winkel is.
    doelen = set(pand["gebruiksdoelen"])
    if doelen and doelen.issubset(set(u["enkel_gebruiksdoel_uitsluiten"])):
        redenen.append(f"uitsluitend {'/'.join(sorted(doelen))}")
    elif u["woonfunctie_vereist"] and doelen and "woonfunctie" not in doelen and not leegstaand(pand):
        redenen.append("geen woonfunctie en niet leegstaand")

    # Groot modern appartementencomplex.
    if (pand["aantal_vbo"] >= u["modern_complex_vbo_min"]
            and bj >= u["modern_complex_bouwjaar_vanaf"]):
        redenen.append(f"groot modern complex ({pand['aantal_vbo']} vbo, bouwjaar {bj})")

    return redenen


# ---------------------------------------------------------------------------
# Leadscore 0–100 volgens Levrai's aangescherpte acquisitiecriteria van december 2026, deel 3 t/m 7.
# criteria() geeft per criterium één regel; scoor() en score_opbouw() lezen dezelfde regels,
# zodat score en uitleg nooit uiteenlopen.
#   status:    "behaald" | "niet" | "inactief" (inactief = onbekend: 0 punten, wel vastgelegd)
#   zekerheid: "geverifieerd" | "indicatief" | "onbekend"
# ---------------------------------------------------------------------------

_MAANDEN = ("januari", "februari", "maart", "april", "mei", "juni", "juli", "augustus", "september",
            "oktober", "november", "december")


def telt_mee_vanaf(cfg: dict) -> str:
    """bronnen.energielabel.telt_mee_vanaf als 'JJJJ-MM', of '' als het label meteen meetelt."""
    w = cfg["bronnen"]["energielabel"].get("telt_mee_vanaf") or ""
    w = str(w).strip()
    if w and not re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", w):
        raise ValueError(f"config.yaml bronnen.energielabel.telt_mee_vanaf moet JJJJ-MM zijn, niet {w!r}.")
    return w


def _maandnaam(jjjj_mm: str) -> str:
    return f"{_MAANDEN[int(jjjj_mm[5:7]) - 1]} {jjjj_mm[:4]}"


def _regel(sleutel, label, maximum, punten, zekerheid, detail):
    """Eén criterium. Onbekend levert 0 punten en status 'inactief'; behaald toont de verdiende punten."""
    if zekerheid == "onbekend":
        status, getoond = "inactief", maximum
    elif punten > 0:
        status, getoond = "behaald", punten
    else:
        status, getoond = "niet", maximum
    return {"sleutel": sleutel, "label": label, "max": maximum, "verdiend": punten if zekerheid != "onbekend" else 0,
            "punten": getoond, "behaald": status == "behaald", "status": status, "zekerheid": zekerheid,
            "detail": detail}


def _bouwjaar_punten(bj: int, cfg: dict) -> int:
    for r in cfg["score"]["bouwjaar"]:
        if bj < r["tot"]:
            return r["punten"]
    return 0


def _oppervlakte_punten(opp: float, cfg: dict) -> int:
    for r in cfg["score"]["oppervlakte"]:
        if opp <= r["tot_en_met"]:
            return r["punten"]
    return 0


def hoogste_punten(trappen: list[dict]) -> int:
    """Het maximum van een onderdeel met trappen (eigendom, energielabel, oppervlakte, bouwjaar)."""
    return max(r["punten"] for r in trappen)


def _label_dat_telt(pand: dict, cfg: dict) -> tuple[str, str]:
    """
    (label, reden): het energielabel als het meetelt, anders '' met de reden. Geen geregistreerd label is
    onbekend: nader onderzoeken (Levrai, deel 6).
    """
    el = cfg["bronnen"]["energielabel"]
    st = pand.get("energielabel_status") or (
        ("gevonden" if pand["energielabel"] else "geen") if "energielabel" in pand else "onbekend")
    if st == "onbekend":
        return "", "bron nodig: RVO EP-online"
    label = pand.get("energielabel")
    if not el["telt_mee"]:
        return "", f"energielabel {label or 'geen'}; telt nog niet mee in de score"
    vanaf = telt_mee_vanaf(cfg)
    if vanaf and (pand.get("datapeildatum") or "")[:7] < vanaf:
        return "", f"energielabel {label or 'geen'}; telt mee vanaf {_maandnaam(vanaf)}"
    if st == "geen" or not label:
        return "", "geen energielabel geregistreerd: nader onderzoeken"
    return label.upper(), ""


def _energielabel(pand: dict, cfg: dict) -> tuple[int, str, str]:
    """(punten, zekerheid, detail) voor het energielabel."""
    label, reden = _label_dat_telt(pand, cfg)
    if not label:
        return 0, "onbekend", reden
    punten = next((r["punten"] for r in cfg["score"]["energielabel"] if label in r["labels"]), 0)
    return punten, "geverifieerd", f"energielabel {label}"


def _renovatie(pand: dict, cfg: dict) -> tuple[int, str, str]:
    """
    (punten, zekerheid, detail) voor de renovatiebehoefte. De onderhoudsstaat heeft geen bron; een slecht label in
    een oud pand is alleen een aanwijzing en staat er zo ook bij (Levrai, deel 8: nooit als vaststaand feit).
    """
    r = cfg["score"]["renovatie"]
    label, _ = _label_dat_telt(pand, cfg)
    bj = pand["bouwjaar"]
    if label in r["labels"] and 0 < bj < r["bouwjaar_voor"]:
        return r["aanwijzing"], "indicatief", (f"aanwijzing: energielabel {label} en bouwjaar {bj} "
                                               "(onderhoud niet bekeken)")
    return 0, "onbekend", "geen aanwijzing; onderhoud niet bekeken"


def _ontwikkeling(pand: dict, cfg: dict) -> tuple[int, str, str]:
    """(punten, zekerheid, detail) voor splitsings- en transformatiepotentie: alleen wat de BAG laat zien."""
    s = cfg["score"]["ontwikkeling"]
    woon = _n(pand, "woon")
    ander = [naam for groep, naam in (("winkel", "winkel"), ("kantoor", "kantoor"), ("bedrijf", "bedrijfsruimte"))
             if _n(pand, groep)]
    opp = bekende_oppervlakte(pand, cfg)
    if woon and ander:
        return s["punten"], "indicatief", f"wonen en {' en '.join(ander)} in één pand (indicatief)"
    if not woon and leegstaand(pand):
        return s["punten"], "indicatief", "leeg pand zonder woonfunctie: mogelijk om te zetten naar wonen (indicatief)"
    if woon == 1 and pand["aantal_vbo"] == 1 and opp and opp > s["splitsen_boven"]:
        return s["punten"], "indicatief", f"één woning van {_nl(opp)} m²: mogelijk te splitsen (indicatief)"
    return 0, "onbekend", "geen aanwijzing in de BAG"


def criteria(pand: dict, cfg: dict) -> list[dict]:
    """De acht onderdelen van Levrai's leadscore voor één pand, in de volgorde van Levrai."""
    s = cfg["score"]
    bj = pand["bouwjaar"]
    regels = []

    rang, max_loc = locatieprioriteit(pand, cfg), max(s["locatie"].values())
    plaats = (pand.get("woonplaats") or "").replace("'s-Gravenhage", "Den Haag")
    if not plaats:
        regels.append(_regel("locatie", "Locatie en verkoopbaarheid", max_loc, 0, "onbekend", "woonplaats onbekend"))
    else:
        regels.append(_regel("locatie", "Locatie en verkoopbaarheid", max_loc, s["locatie"].get(rang, 0), "geverifieerd",
                             {"hoogste": f"{plaats}: stad met de hoogste prioriteit",
                              "secundair": f"{plaats}: secundaire stad"}.get(rang, f"{plaats}: buiten de steden van Levrai")))

    vergunning = pand.get("leegstandvergunning")   # leegstandvergunning.py: de gemeente maakte haar bekend
    if leegstaand(pand) and s["leegstand_bag_telt"]:
        regels.append(_regel(leegstand.SLEUTEL, leegstand.LABEL, s["leegstand"], s["leegstand"], "indicatief",
                             leegstand.BAG_DETAIL))
    elif vergunning:
        regels.append(_regel(leegstand.SLEUTEL, leegstand.LABEL, s["leegstand"], s["leegstand"], "indicatief",
                             leegstand.VERGUNNING_DETAIL[vergunning["soort"]].format(
                                 datum=leegstand.voluit(vergunning["datum"]), gemeente=vergunning["gemeente"])))
    else:   # KVK komt er op de server bij, voor een winkel of kantoor (leegstand.py)
        regels.append(_regel(leegstand.SLEUTEL, leegstand.LABEL, s["leegstand"], 0, "onbekend", leegstand.GEEN_DETAIL))

    regels.append(_regel("eigendom", EIGENDOM_LABEL, hoogste_punten(s["eigendom"]), 0, "onbekend",
                         "bron nodig: Kadaster"))
    regels.append(_regel("renovatie", "Renovatiebehoefte", s["renovatie"]["maximum"], *_renovatie(pand, cfg)))
    regels.append(_regel("energielabel", "Energielabel", hoogste_punten(s["energielabel"]), *_energielabel(pand, cfg)))

    max_opp, opp = hoogste_punten(s["oppervlakte"]), bekende_oppervlakte(pand, cfg)
    if opp is None:
        regels.append(_regel("oppervlakte", "Gebruiksoppervlakte", max_opp, 0, "onbekend", "oppervlakte onbekend"))
    else:
        regels.append(_regel("oppervlakte", "Gebruiksoppervlakte", max_opp, _oppervlakte_punten(opp, cfg),
                             "geverifieerd", f"{_nl(opp)} m²"))

    max_bj = hoogste_punten(s["bouwjaar"])
    if bj > 0:
        regels.append(_regel("bouwjaar", "Bouwjaar", max_bj, _bouwjaar_punten(bj, cfg), "geverifieerd",
                             f"bouwjaar {bj}"))
    else:
        regels.append(_regel("bouwjaar", "Bouwjaar", max_bj, 0, "onbekend", "bouwjaar onbekend"))

    regels.append(_regel("ontwikkeling", "Ontwikkelpotentie", s["ontwikkeling"]["punten"], *_ontwikkeling(pand, cfg)))
    return regels


def scoor(pand: dict, cats: list[str] | None, cfg: dict) -> tuple[int, list[str]]:
    """De leadscore (0–100) en per behaald criterium de selectiereden. 'cats' telt niet meer mee (VA-108)."""
    regels = criteria(pand, cfg)
    return sum(r["verdiend"] for r in regels), [r["detail"] for r in regels if r["behaald"]]


def score_opbouw(pand: dict, cfg: dict) -> list[dict]:
    """De criteria-checklist per pand, voor het dashboard: elk criterium, zijn punten, status en zekerheid."""
    return criteria(pand, cfg)


def betrouwbaarheid(regels: list[dict]) -> int:
    """Som van de gewichten van de geverifieerde criteria, in procent van het totaal (briefing v1.1)."""
    totaal = sum(r["max"] for r in regels)
    return round(sum(r["max"] for r in regels if r["zekerheid"] == "geverifieerd") / totaal * 100) if totaal else 0


def klasse(score: int, cfg: dict) -> tuple[str, str]:
    """(klasse, actie) volgens config.yaml 'klassen'."""
    for r in sorted(cfg["klassen"], key=lambda r: -r["vanaf"]):
        if score >= r["vanaf"]:
            return r["klasse"], r["actie"]
    laatste = min(cfg["klassen"], key=lambda r: r["vanaf"])
    return laatste["klasse"], laatste["actie"]


def naar_100(score: int, cfg: dict) -> int:
    """De leadscore is al een 0–100 index (v1.1); begrensd tegen schaal_max."""
    budget = cfg["score"].get("schaal_max", 100)
    return max(0, min(100, round(score / budget * 100)))


def laad_verrijking(label: str) -> dict[str, dict]:
    """Lees de bron-verrijking (energielabel e.d.) van dit doelgebied uit, indien aanwezig."""
    f = DATA / f"verrijking_{slug(label)}.json"
    if f.exists():
        with open(f, encoding="utf-8") as fh:
            return json.load(fh)
    return {}


def kies_snapshots(
    woonplaatsen, cfg: dict, keuze: str | None = None
) -> list[snapshots.Snapshot]:
    """Kies per woonplaats de snapshot (standaard de nieuwste) en meld welke op scherm.

    'keuze' is None (nieuwste), een ophaaldatum 'JJJJ-MM-DD' of een bestandsnaam.
    """
    if isinstance(woonplaatsen, str):
        woonplaatsen = [woonplaatsen]
    gekozen = []
    for w in woonplaatsen:
        snap = snapshots.kies(w, slug(w), DATA, cfg, keuze)
        print(f"Snapshot {w}: {snap.omschrijving()}")
        gekozen.append(snap)
    return gekozen


def lees_snapshots(gekozen: list[snapshots.Snapshot]) -> list[dict]:
    rows: list[dict] = []
    for snap in gekozen:
        rows += snapshots.lees(snap)
    return rows


def eis_ophaaldatum(gekozen: list[snapshots.Snapshot]) -> None:
    """Stop als een snapshot geen vastgelegde ophaaldatum heeft.

    De datapeildatum van een lead is de ophaaldatum van zijn data. Zonder die datum
    valt er niets te stempelen, en de datum van vandaag is het juist niet.
    """
    for snap in gekozen:
        if not snap.ophaaldatum:
            raise snapshots.SnapshotFout(
                f"Snapshot {snap.pad.name} ({snap.woonplaats}) heeft geen vastgelegde "
                "ophaaldatum, dus de datapeildatum is onbekend. Leg de ophaaldatum vast in "
                f"config.yaml onder snapshots.ongedateerd (\"{snap.pad.name}: JJJJ-MM-DD\") "
                "of draai een nieuwe ingest: python ingest.py"
            )


def verwerk(
    woonplaatsen,
    cfg: dict,
    label: str | None = None,
    snapshot: str | None = None,
    gekozen: list[snapshots.Snapshot] | None = None,
) -> list[dict]:
    """Verwerk één of meer woonplaatsen tot gescoorde panden voor het doelgebied.

    'woonplaatsen' mag een enkele naam (str) of een lijst zijn. 'label' is de
    leesbare gebiedsnaam (stad of provincie) voor bestandsnamen en lead-id's.
    'snapshot' kiest welke ingest gelezen wordt (zie kies_snapshots); standaard de
    nieuwste. 'gekozen' geeft de snapshots direct mee als ze al gekozen zijn.
    """
    if isinstance(woonplaatsen, str):
        woonplaatsen = [woonplaatsen]
    if label is None:
        label = woonplaatsen[0]

    if gekozen is None:
        gekozen = kies_snapshots(woonplaatsen, cfg, snapshot)
    eis_ophaaldatum(gekozen)
    if all(s.soort == "sqlite" for s in gekozen):
        # VA-36: een SQLite-snapshot gaat pand voor pand; het geheugen houdt alleen de uitkomst.
        return list(stroom_panden(gekozen, cfg, label))
    rows: list[dict] = []
    peildatum: dict[str, str] = {}  # BAG-pand-ID -> ophaaldatum van zijn snapshot
    for snap in gekozen:
        snap_rows = snapshots.lees(snap)
        for rij in snap_rows:
            pand_id = rij.get("pandidentificatie")
            if pand_id:
                # Eerste VBO wint, net als bouwjaar en pandstatus in aggregeer().
                peildatum.setdefault(pand_id, snap.ophaaldatum)
        rows += snap_rows
    panden = aggregeer(rows)
    verrijking = laad_verrijking(label)
    kort = lead_kort(label)
    vergunningen = vergunningen_voor(gekozen, cfg)
    labels = labels_voor(gekozen, cfg)
    try:
        for pand in panden:
            verwerk_pand(pand, cfg, verrijking, kort, peildatum[pand["bag_pand_id"]], labels, vergunningen)
    finally:
        if labels:
            labels.sluit()
    return panden


def labels_voor(gekozen: list[snapshots.Snapshot], cfg: dict) -> energielabels.Labels | None:
    """De energielabels van deze snapshots (VA-58), of None als het signaal uit staat.

    Staat het aan en ontbreekt het labelbestand van een snapshot, dan stopt de run (fail closed).
    """
    try:
        return energielabels.voor_snapshots([s.pad for s in gekozen], cfg)
    except energielabels.LabelFout as fout:
        raise snapshots.SnapshotFout(str(fout)) from None


def vergunningen_voor(gekozen: list[snapshots.Snapshot], cfg: dict) -> leegstandvergunning.Vergunningen | None:
    """De leegstandvergunningen bij de nieuwste van deze snapshots. None als de bron uit staat of het bestand ontbreekt."""
    try:
        return leegstandvergunning.voor_datum(max(s.ophaaldatum for s in gekozen), cfg)
    except leegstandvergunning.VergunningFout as fout:
        raise snapshots.SnapshotFout(str(fout)) from None


def lead_kort(label: str) -> str:
    """De twee letters in het lead-ID: 'DE' voor Delft."""
    return ("".join(c for c in label if c.isalnum())[:2] or "NL").upper()


def verwerk_pand(pand: dict, cfg: dict, verrijking: dict, kort: str, datapeildatum: str,
                 labels: energielabels.Labels | None = None,
                 vergunningen: leegstandvergunning.Vergunningen | None = None) -> dict:
    """Uitsluiten, categoriseren en scoren van één geaggregeerd pand (beide routes, VA-36)."""
    v = verrijking.get(pand["bag_pand_id"])
    if v:
        pand.update(v)  # energielabel/koopsom/kvk-velden voor scoring
    pand["locatieprioriteit"] = locatieprioriteit(pand, cfg)
    if labels is not None and pand["locatieprioriteit"]:   # buiten de steden van Levrai valt een pand toch af
        pand.update(labels.voor(pand["bag_pand_id"]))  # VA-58: label en registratiedatum van de snapshot
    if vergunningen is not None and pand["locatieprioriteit"]:
        pand.update(vergunningen.voor(pand))
    pand["datapeildatum"] = datapeildatum  # vóór het scoren: telt_mee_vanaf kijkt naar de maand
    pand["uitsluitredenen"] = uitsluiten(pand, cfg)
    pand["uitgesloten"] = bool(pand["uitsluitredenen"])
    pand["categorieen"] = categoriseer(pand, cfg)
    pand["pandcategorie"] = pand["categorieen"][0] if pand["categorieen"] else ""
    regels = criteria(pand, cfg)
    score = sum(r["verdiend"] for r in regels)
    pand["leadscore"] = score
    pand["score100"] = naar_100(score, cfg)
    pand["score_opbouw"] = regels
    pand["klasse"], pand["klasse_actie"] = klasse(score, cfg)
    pand["betrouwbaarheid"] = betrouwbaarheid(regels)
    b = cfg["betrouwbaarheid"]
    pand["handmatige_controle"] = (pand["klasse"] in b["handmatig_bij_klassen"]
                                   and pand["betrouwbaarheid"] < b["handmatig_onder"])
    redenen = [r["detail"] for r in regels if r["behaald"]]
    pand["selectiereden"] = "; ".join(redenen)
    pand["lead_id"] = f"LEV-{kort}-{pand['bag_pand_id'][-8:]}"
    pand["bron"] = "PDOK BAG WFS v2_0"
    pand["datapeildatum"] = datapeildatum
    pand["visuele_controle"] = False
    pand["beoordeling"] = ""
    pand["eerder_geselecteerd"] = False
    pand["laatst_beoordeeld"] = ""
    return pand


def stroom_panden(
    gekozen: list[snapshots.Snapshot],
    cfg: dict,
    label: str,
    woonplaats_id: str | None = None,
    kort: str | None = None,
):
    """
    Gescoorde panden uit SQLite-snapshots, één voor één (VA-36). Er staat nooit meer dan één
    pand aan VBO's in het geheugen; de uitkomst is per pand dezelfde als bij verwerk() op JSON.
    De panden komen op volgorde van hun BAG-ID.

    Bij meer snapshots (een provincie, of de landelijke snapshot per woonplaats) kan één pand
    in meer snapshots VBO's hebben. Die worden samengevoegd in de volgorde van 'gekozen', net
    als de JSON-route de rijen achter elkaar zet: de eerste VBO en de datapeildatum komen uit de
    eerste snapshot waarin het pand voorkomt.
    """
    eis_ophaaldatum(gekozen)
    verrijking = laad_verrijking(label)
    kort = kort or lead_kort(label)
    vergunningen = vergunningen_voor(gekozen, cfg)
    labels = labels_voor(gekozen, cfg)
    try:
        yield from _stroom(gekozen, cfg, verrijking, kort, woonplaats_id, labels, vergunningen)
    finally:
        if labels:
            labels.sluit()


def _stroom(gekozen, cfg, verrijking, kort, woonplaats_id, labels, vergunningen):
    def per_snapshot(i: int, snap: snapshots.Snapshot):
        for vbos in snapshots.stroom_per_pand(snap, woonplaats_id=woonplaats_id):
            yield vbos[0]["pandidentificatie"], i, vbos

    stromen = [per_snapshot(i, s) for i, s in enumerate(gekozen)]
    huidig, eerste_i, vbos = None, None, []
    # Gesorteerd op (pand-ID, snapshotnummer): gelijke panden komen achter elkaar, eerste snapshot eerst.
    for pand_id, i, rijen in heapq.merge(*stromen, key=lambda x: (x[0], x[1])):
        if pand_id != huidig and vbos:
            yield verwerk_pand(aggregeer(vbos)[0], cfg, verrijking, kort, gekozen[eerste_i].ophaaldatum, labels,
                               vergunningen)
            vbos = []
        if pand_id != huidig:
            huidig, eerste_i = pand_id, i
        vbos.extend(rijen)
    if vbos:
        yield verwerk_pand(aggregeer(vbos)[0], cfg, verrijking, kort, gekozen[eerste_i].ophaaldatum, labels,
                           vergunningen)


def in_voorraad(pand: dict, cfg: dict) -> bool:
    """In de mastervoorraad: niet uitgesloten, en in een categorie A-E of met een leadscore die de werklijst haalt.

    Sinds VA-108 is de categorie geen poort meer voor de werklijst; zonder de tweede helft zou de voorraad
    het hele land aan woningen bevatten.
    """
    drempel = (cfg.get("drempels") or {}).get("score_min_voor_werklijst")
    return not pand["uitgesloten"] and (
        bool(pand["categorieen"]) or (drempel is not None and pand["leadscore"] >= drempel))


def mastervolgorde(pand: dict) -> tuple[int, str]:
    """Sorteersleutel van mastervoorraad en proef: hoogste leadscore eerst, dan BAG-pand-ID."""
    return (-pand["leadscore"], pand["bag_pand_id"])


def maandloting(maand: str, pand_id: str) -> str:
    """Lotnummer van een pand voor de werklijst van een maand (VA-32).

    De SHA-256 (hex) van "<JJJJ-MM>:<bag_pand_id>". Het hangt alleen af van de maand en
    het BAG-pand-ID, dus niet van PYTHONHASHSEED, de invoervolgorde of het aantal panden,
    en iedereen kan het narekenen.
    """
    return hashlib.sha256(f"{maand}:{pand_id}".encode("utf-8")).hexdigest()


def werklijstvolgorde(maand: str):
    """Sorteersleutel van de werklijst van een maand (VA-32).

    Hoogste leadscore eerst; bij gelijke score beslist het lotnummer van de maand
    (maandloting), en het BAG-pand-ID alleen als twee lotnummers gelijk zouden zijn.
    """
    if not re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", maand or ""):
        raise ValueError(f"werklijstmaand moet JJJJ-MM zijn, niet {maand!r}")

    def sleutel(pand: dict) -> tuple[int, str, str]:
        return (-pand["leadscore"], maandloting(maand, pand["bag_pand_id"]), pand["bag_pand_id"])

    return sleutel


def werklijst(
    panden: list[dict], cfg: dict, maand: str, geleverd: set[str] | frozenset[str] = frozenset()
) -> tuple[list[dict], int]:
    """Kies de maandelijkse werklijst uit de gescoorde panden (VA-5, VA-32, VA-6).

    In aanmerking komt een pand dat niet is uitgesloten (een categorie A-E is sinds VA-108
    niet meer nodig), een leadscore heeft van minstens drempels.score_min_voor_werklijst en niet in
    'geleverd' staat (de BAG-pand-ID's die het dedup-register al in een andere werklijst
    heeft, VA-6). Die panden staan op leadscore, hoogste eerst; panden met dezelfde score
    staan in een volgorde die vastligt voor de maand (JJJJ-MM, zie werklijstvolgorde). De
    werklijst is het begin daarvan, hoogstens drempels.werklijst_max panden. Wie op de
    grensscore meedoet, hangt dus af van de maand, niet van het BAG-pand-ID.

    Geeft (werklijst, aantal panden dat in aanmerking kwam) terug.
    """
    drempels = cfg["drempels"]
    score_min = drempels["score_min_voor_werklijst"]
    maximum = drempels["werklijst_max"]
    geschikt = sorted(
        (
            p for p in panden
            if not p["uitgesloten"] and p["leadscore"] >= score_min
            and p["bag_pand_id"] not in geleverd
        ),
        key=werklijstvolgorde(maand),
    )
    return geschikt[:maximum], len(geschikt)


def werklijst_waarschuwing(aantal_geschikt: int, cfg: dict) -> str | None:
    """Nederlandse waarschuwing als er minder dan drempels.werklijst_min panden in aanmerking komen."""
    drempels = cfg["drempels"]
    minimum = drempels["werklijst_min"]
    if aantal_geschikt >= minimum:
        return None
    return (
        f"WAARSCHUWING: slechts {_nl(aantal_geschikt)} panden komen in aanmerking voor de "
        f"werklijst (leadscore >= {drempels['score_min_voor_werklijst']}), minder dan het "
        f"minimum van {_nl(minimum)} (drempels.werklijst_min). De werklijst is toch geschreven."
    )


def _heel_getal(waarde) -> bool:
    return isinstance(waarde, int) and not isinstance(waarde, bool)


def controleer_drempels(cfg: dict) -> list[str]:
    """
    Fouten in drempels.* die een lege of onzinnige werklijst zouden geven (VA-41).
    Een lege lijst betekent: in orde. Elke melding noemt de sleutel en zijn waarde.
    """
    drempels = cfg.get("drempels") or {}
    schaal = (cfg.get("score") or {}).get("schaal_max")
    mn, mx = drempels.get("werklijst_min"), drempels.get("werklijst_max")
    score = drempels.get("score_min_voor_werklijst")
    fouten = []
    if not _heel_getal(mn):
        fouten.append(f"drempels.werklijst_min = {mn!r} is geen heel getal")
    elif mn < 0:
        fouten.append(f"drempels.werklijst_min = {mn} is kleiner dan 0")
    if not _heel_getal(mx):
        fouten.append(f"drempels.werklijst_max = {mx!r} is geen heel getal")
    elif mx < 1:
        fouten.append(f"drempels.werklijst_max = {mx} is kleiner dan 1")
    if _heel_getal(mn) and _heel_getal(mx) and mn > mx:
        fouten.append(f"drempels.werklijst_min = {mn} is groter dan drempels.werklijst_max = {mx}")
    if isinstance(score, bool) or not isinstance(score, (int, float)) or score != score:  # NaN != NaN
        fouten.append(f"drempels.score_min_voor_werklijst = {score!r} is geen getal")
    elif isinstance(schaal, (int, float)) and not isinstance(schaal, bool) and score > schaal:
        fouten.append(f"drempels.score_min_voor_werklijst = {score} is hoger dan score.schaal_max = "
                      f"{schaal}: geen pand kan die score halen")
    lever = drempels.get("score_min_aanleveren")
    if isinstance(lever, bool) or not isinstance(lever, (int, float)) or lever != lever:
        fouten.append(f"drempels.score_min_aanleveren = {lever!r} is geen getal")
    else:
        if isinstance(schaal, (int, float)) and not isinstance(schaal, bool) and lever > schaal:
            fouten.append(f"drempels.score_min_aanleveren = {lever} is hoger dan score.schaal_max = "
                          f"{schaal}: geen pand kan die score halen")
        if isinstance(score, (int, float)) and not isinstance(score, bool) and lever < score <= (schaal or score):
            fouten.append(f"drempels.score_min_voor_werklijst = {score} is hoger dan drempels.score_min_aanleveren = "
                          f"{lever}: dan vallen leads af die aangeleverd mogen worden")
    locaties = cfg.get("locaties") or {}
    for rang in LOCATIERANGEN:
        lijst = locaties.get(rang)
        if not isinstance(lijst, list) or not lijst or not all(
                isinstance(l, dict) and isinstance(l.get("woonplaats"), str) and l["woonplaats"]
                and isinstance(l.get("gemeentecode"), str) and re.fullmatch(r"\d{4}", l["gemeentecode"]) for l in lijst):
            fouten.append(f"locaties.{rang} is geen lijst van {{woonplaats, gemeentecode}} (code: vier cijfers als tekst)")
    return fouten


# Ja/nee-kolommen in de CSV's (VA-79): de CSV zegt 'ja'/'nee'; JSON houdt true/false.
JANEE_KOLOMMEN = ("visuele_controle", "eerder_geselecteerd")
_JANEE_TEKST = {"ja": True, "nee": False, "true": True, "false": False}


def lees_janee(waarde) -> bool:
    """
    Een ja/nee-cel terug als bool. Leest 'ja'/'nee' en ook het 'True'/'False' van de CSV's van
    vóór VA-79 (de augustusbestanden van Delft). Iets anders is een fout, nooit stil 'nee'.
    """
    if isinstance(waarde, bool):
        return waarde
    tekst = str(waarde).strip().lower()
    if tekst not in _JANEE_TEKST:
        raise ValueError(f"{waarde!r} is geen ja/nee-waarde (verwacht ja, nee, True of False)")
    return _JANEE_TEKST[tekst]


def janee(waarde) -> str:
    """De CSV-tekst van een ja/nee-waarde: 'ja' of 'nee' (VA-79)."""
    return "ja" if lees_janee(waarde) else "nee"


def nl_tal(n: float) -> str:
    """Getal met punt als duizendtalscheiding, afgerond op een heel getal: 1668 -> '1.668'."""
    return f"{round(n):,}".replace(",", ".")


_nl = nl_tal  # oude naam, blijft werken


def werklijst_maand(gekozen: list[snapshots.Snapshot]) -> str:
    """De maand (JJJJ-MM) van de werklijst: die van de nieuwste ophaaldatum, niet van vandaag.

    Bij één woonplaats is dat de maand van zijn snapshot. verwerk() heeft al gestopt
    als een snapshot geen ophaaldatum heeft.
    """
    eis_ophaaldatum(gekozen)
    return max(s.ophaaldatum for s in gekozen)[:7]
