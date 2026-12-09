"""
Levrai Group - Pandenselectiesysteem
Stap 3: proefresultaat van 20 panden + totale technische voorraad per categorie
+ de maandelijkse werklijst (hoogstens drempels.werklijst_max panden).

Beantwoordt de controlevraag uit de briefing:
"Kun je eerst een proefresultaat van twintig panden laten zien, inclusief
BAG-koppelingen en selectiereden, voordat je het volledige systeem bouwt?"
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
from pathlib import Path

from gebieden import resolve, slug
from selectie import (
    DATA, kies_snapshots, load_config, mastervolgorde, verwerk, werklijst,
    werklijst_maand, werklijst_waarschuwing,
)
import nederland
import register
from selectie import JANEE_KOLOMMEN, controleer_drempels, in_voorraad, janee, nl_tal
from snapshots import SnapshotFout

BASE = Path(__file__).parent
UIT = BASE / "output"
UIT.mkdir(exist_ok=True)

BAG_VIEWER = "https://bagviewer.kadaster.nl/lvbag/bag-viewer/index.html#?searchQuery="

KOLOMMEN = [
    "lead_id", "bag_pand_id", "hoofdadres", "gekoppelde_adressen", "woonplaats",
    "postcode", "bouwjaar", "pandstatus", "vbo_ids", "aantal_vbo", "aantal_adressen",
    "gebruiksdoelen", "opp_per_functie", "totale_oppervlakte", "pandcategorie",
    "categorieen", "leadscore", "klasse", "klasse_actie", "betrouwbaarheid", "handmatige_controle",
    "onbekende_criteria", "selectiereden", "visuele_controle", "beoordeling",
    "eerder_geselecteerd", "laatst_beoordeeld", "bron", "datapeildatum",
]


def csv_rij(p: dict) -> dict:
    """Eén pand als CSV-rij: lijsten met ' | ', woordenboeken als 'a=b; c=d', ja/nee als 'ja'/'nee'."""
    r = {}
    for k in KOLOMMEN:
        v = p.get(k, "")
        if k == "onbekende_criteria":  # VA-108: onbekend levert 0 punten, maar wordt apart vastgelegd
            v = [r["label"] for r in p.get("score_opbouw", []) if r.get("zekerheid") == "onbekend"]
        if k in JANEE_KOLOMMEN or k == "handmatige_controle":
            v = janee(p.get(k, False))  # VA-79: nooit Pythons True/False in de CSV
        elif isinstance(v, list):
            v = " | ".join(str(x) for x in v)
        elif isinstance(v, dict):
            v = "; ".join(f"{a}={b}" for a, b in sorted(v.items()))
        r[k] = v
    r["bag_viewer_url"] = f"{BAG_VIEWER}{p['bag_pand_id']}"
    return r


def main() -> int:
    parser = argparse.ArgumentParser(description="Proefresultaat en mastervoorraad.")
    parser.add_argument(
        "--snapshot", default=None,
        help="welke ingest: ophaaldatum JJJJ-MM-DD of bestandsnaam (standaard de nieuwste)",
    )
    args = parser.parse_args()
    cfg = load_config()
    # VA-41: een onmogelijke drempel stopt de run voordat er iets wordt geschreven.
    fouten = controleer_drempels(cfg)
    if fouten:
        for fout in fouten:
            print(f"FOUT in config.yaml: {fout}", file=sys.stderr)
        return 2
    if nederland.is_nederland(cfg):
        # VA-37: heel Nederland uit de landelijke snapshot, pand voor pand.
        try:
            return nederland.draai(cfg, args.snapshot, KOLOMMEN, csv_rij, UIT, DATA,
                                   register_bestand=register.pad(BASE))
        except (SnapshotFout, nederland.NederlandFout, register.RegisterFout, FileNotFoundError) as fout:
            print(f"FOUT: {fout}", file=sys.stderr)
            return 1
    label, woonplaatsen = resolve(cfg)
    sl = slug(label)
    try:
        gekozen = kies_snapshots(woonplaatsen, cfg, args.snapshot)
        # Stopt ook als een snapshot geen ophaaldatum heeft (VA-4): de datapeildatum
        # komt uit de snapshot, nooit uit de datum van vandaag.
        panden = verwerk(woonplaatsen, cfg, label, gekozen=gekozen)
    except SnapshotFout as fout:
        print(f"FOUT: {fout}", file=sys.stderr)
        return 1

    # Maandelijkse werklijst (VA-5): de hoogst scorende panden boven de werklijstdrempel,
    # hoogstens drempels.werklijst_max. De maand in de naam is die van de snapshot; bij
    # gelijke score bepaalt die maand ook de volgorde (VA-32). Een pand dat in een andere
    # werklijst is geleverd, staat in het dedup-register en komt er niet meer in (VA-6).
    # Is deze werklijst al geleverd en geeft de run nu een andere lijst, dan stopt hij
    # hier, voordat er iets is geschreven (VA-6 crit. 8).
    maand = werklijst_maand(gekozen)
    werklijst_csv = UIT / f"werklijst_{sl}_{maand}.csv"
    try:
        reg = register.Register(register.pad(BASE))
        geleverd = reg.elders(werklijst_csv.name)
        lijst, n_geschikt = werklijst(panden, cfg, maand, geleverd)
        reg.controleer(werklijst_csv.name, maand, [p["bag_pand_id"] for p in lijst])
    except register.RegisterFout as fout:
        print(f"FOUT: {fout}", file=sys.stderr)
        return 1
    # eerder_geselecteerd: in een eerdere (andere) werklijst geleverd. Dus nooit in de werklijst zelf.
    for p in panden:
        p["eerder_geselecteerd"] = p["bag_pand_id"] in geleverd
    n_uitgesloten = sum(p["eerder_geselecteerd"] for p in panden)

    actief = [p for p in panden if not p["uitgesloten"]]
    in_cat = [p for p in actief if in_voorraad(p, cfg)]  # VA-108: A-E of genoeg punten

    print(f"\n{'=' * 78}")
    print(f"TECHNISCHE VOORRAAD - {label.upper()}")
    print(f"{'=' * 78}")
    print(f"Verblijfsobjecten ingelezen : {nl_tal(sum(p['aantal_vbo'] for p in panden))}")
    print(f"Unieke BAG-panden           : {nl_tal(len(panden))}")
    print(f"Uitgesloten                 : {nl_tal(len(panden) - len(actief))}")
    print(f"In de voorraad (A-E of score): {nl_tal(len(in_cat))}")

    print(f"\n{'Categorie':<12} {'Aantal':>8}   Omschrijving")
    print("-" * 78)
    labels = {
        "A": "Winkel + wonen",
        "B": "Bedrijf/kantoor + wonen",
        "C": "Klein wooncomplex (3-15 woningen)",
        "D": "Groot oud pand (<1940, 1-2 eenheden)",
        "E": "Afwijkende combinatie",
    }
    for cat, label in labels.items():
        n = sum(1 for p in actief if cat in p["categorieen"])
        print(f"{cat:<12} {nl_tal(n):>8}   {label}")

    print("\nUitsluitingen naar reden:")
    redenen: dict[str, int] = {}
    for p in panden:
        for r in p["uitsluitredenen"]:
            sleutel = r.split(":")[0].split("(")[0].strip()
            sleutel = " ".join(sleutel.split()[:4])
            redenen[sleutel] = redenen.get(sleutel, 0) + 1
    for r, n in sorted(redenen.items(), key=lambda kv: -kv[1]):
        print(f"  {nl_tal(n):>7}  {r}")

    # Proefresultaat: 20 hoogst scorende panden binnen een categorie.
    top = sorted(in_cat, key=mastervolgorde)[:20]

    print(f"\n{'=' * 78}")
    print("PROEFRESULTAAT - 20 PANDEN")
    print(f"{'=' * 78}")
    for i, p in enumerate(top, 1):
        print(f"\n{i:>2}. {p['hoofdadres']}   [score {p['leadscore']}, cat {'+'.join(p['categorieen'])}]")
        print(f"    BAG-pand-ID : {p['bag_pand_id']}   bouwjaar {p['bouwjaar']}   {p['pandstatus']}")
        print(f"    Omvang      : {p['aantal_vbo']} vbo, {p['aantal_adressen']} adressen, {nl_tal(p['totale_oppervlakte'])} m2")
        functies = ", ".join(
            f"{g}: {n}x {nl_tal(p['opp_per_functie'].get(g, 0))} m2"
            for g, n in sorted(p["aantal_per_functie"].items())
        )
        print(f"    Functies    : {functies}")
        print(f"    Selectiereden: {p['selectiereden']}")
        print(f"    BAG-viewer  : {BAG_VIEWER}{p['bag_pand_id']}")

    # Eerst het register, dan de bestanden: valt het schrijven daarna uit, dan geeft een
    # nieuwe run dezelfde lijst en registreert hij niets dubbel (VA-6 crit. 3).
    nieuw_geregistreerd = reg.leg_vast(werklijst_csv.name, maand, [p["bag_pand_id"] for p in lijst])

    # CSV-export van het proefresultaat.
    kolommen, _rij = KOLOMMEN, csv_rij

    proef_csv = UIT / f"proefresultaat_20_{sl}.csv"
    with open(proef_csv, "w", newline="", encoding="utf-8-sig") as fh:
        w = csv.DictWriter(fh, fieldnames=kolommen + ["bag_viewer_url"], delimiter=";")
        w.writeheader()
        for p in top:
            w.writerow(_rij(p))

    master_csv = UIT / f"mastervoorraad_{sl}.csv"
    with open(master_csv, "w", newline="", encoding="utf-8-sig") as fh:
        w = csv.DictWriter(fh, fieldnames=kolommen + ["bag_viewer_url"], delimiter=";")
        w.writeheader()
        for p in sorted(in_cat, key=mastervolgorde):
            w.writerow(_rij(p))

    with open(werklijst_csv, "w", newline="", encoding="utf-8-sig") as fh:
        w = csv.DictWriter(fh, fieldnames=kolommen + ["bag_viewer_url"], delimiter=";")
        w.writeheader()
        for p in lijst:
            w.writerow(_rij(p))

    with open(DATA / f"panden_{sl}.json", "w", encoding="utf-8") as fh:
        json.dump(panden, fh, ensure_ascii=False)
    # Welke snapshots dit resultaat voeden, zodat het dashboard het kan tonen.
    with open(DATA / f"panden_{sl}.bron.json", "w", encoding="utf-8") as fh:
        json.dump(
            [
                {"woonplaats": s.woonplaats, "bestand": s.pad.name, "ophaaldatum": s.ophaaldatum}
                for s in gekozen
            ],
            fh, ensure_ascii=False, indent=2,
        )

    print(f"\n{'=' * 78}")
    print(f"Proefresultaat  -> {proef_csv.relative_to(BASE)}  (20 panden)")
    print(f"Mastervoorraad  -> {master_csv.relative_to(BASE)}  ({nl_tal(len(in_cat))} panden)")
    print(
        f"Werklijst       -> {werklijst_csv.relative_to(BASE)}  ({nl_tal(len(lijst))} van "
        f"{nl_tal(n_geschikt)} nog niet geleverde panden met leadscore >= "
        f"{cfg['drempels']['score_min_voor_werklijst']})"
    )
    print(register.regel(reg, nieuw_geregistreerd, n_uitgesloten))
    for s in gekozen:
        print(f"Snapshot        -> {s.omschrijving()}")
    waarschuwing = werklijst_waarschuwing(n_geschikt, cfg)
    if waarschuwing:
        print(f"\n{waarschuwing}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
