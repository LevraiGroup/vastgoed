"""
Doelgebied Nederland (VA-37): mastervoorraad en maandelijkse werklijst uit de landelijke
snapshot (VA-34), pand voor pand (VA-36), alleen in de steden van Levrai (config.yaml 'locaties').

De werklijst telt hoogstens drempels.werklijst_max panden: de kandidaten met de hoogste score, met de
maandloting (VA-32) bij gelijke score. Er is geen vast deel per stad of per groep steden: de locatiepunten
geven de voorrang (Levrai, aangescherpte acquisitiecriteria, december 2026).

Het geheugen houdt nooit alle panden vast: tellingen, de 20 beste voor het proefresultaat, de
beste werklijst_max panden, en de mastervoorraad in een tijdelijke SQLite op D:.
"""
from __future__ import annotations

import csv
import heapq
import json
import os
import sqlite3
import sys
import tempfile
from collections import Counter
from contextlib import closing
from pathlib import Path

import cbs_gemeenten
import register
import selectie
import snapshots
from selectie import mastervolgorde, nl_tal, werklijstvolgorde

NAAM = "Nederland"
SLUG = "nederland"
PRIORITEIT = "locatieprioriteit"  # kolomnaam en veld van selectie.py: 'hoogste' of 'secundair'


class NederlandFout(RuntimeError):
    """De landelijke run kan niet verder; er is niets geschreven."""


def is_nederland(cfg: dict) -> bool:
    """config.yaml: doelgebied.nederland: true kiest heel Nederland (VA-37)."""
    return bool((cfg.get("doelgebied") or {}).get("nederland"))


def steden(cfg: dict) -> list[dict]:
    """De steden uit config.yaml 'locaties': [{woonplaats, gemeentecode, prioriteit}], hoogste prioriteit eerst."""
    return [{**l, "prioriteit": rang} for rang in selectie.LOCATIERANGEN for l in cfg["locaties"][rang]]


class Beste:
    """De n beste panden volgens een sorteersleutel (laag = beter), zonder alles vast te houden."""

    def __init__(self, n: int, sleutel):
        self.n, self.sleutel, self.heap, self.teller = n, sleutel, [], 0

    def voeg_toe(self, pand: dict) -> None:
        if self.n <= 0:
            return
        k = self.sleutel(pand)
        self.teller += 1
        item = (tuple(_omgekeerd(x) for x in k), self.teller, pand)  # max-heap op de sleutel
        if len(self.heap) < self.n:
            heapq.heappush(self.heap, item)
        elif item[0] > self.heap[0][0]:
            heapq.heapreplace(self.heap, item)

    def lijst(self) -> list[dict]:
        return sorted((p for _, _, p in self.heap), key=self.sleutel)


class _Omgekeerd:
    """Draait de volgorde van een waarde om, zodat heapq (min-heap) de slechtste bovenaan houdt."""
    __slots__ = ("w",)

    def __init__(self, w):
        self.w = w

    def __lt__(self, ander):
        return self.w > ander.w

    def __gt__(self, ander):
        return self.w < ander.w

    def __eq__(self, ander):
        return self.w == ander.w


def _omgekeerd(w):
    return _Omgekeerd(w)


def nieuwste_snapshot(cfg: dict, keuze: str | None) -> snapshots.Snapshot:
    snap = snapshots.kies(NAAM, SLUG, selectie.DATA, cfg, keuze, landelijk=True)
    if not snap.landelijk:
        raise NederlandFout(f"{snap.pad.name} is geen landelijke snapshot (verwacht bag_nl_<datum>.sqlite).")
    return snap


def draai(cfg: dict, keuze: str | None, kolommen: list[str], rij, uit: Path, data: Path, *,
          register_bestand: Path) -> int:
    """
    De landelijke run. 'kolommen' en 'rij' komen uit run_proef.py, zodat de CSV's gelijk lopen.
    'register_bestand' is het dedup-register (VA-6); verplicht, zodat een test nooit stil het
    echte register beschrijft.
    """
    snap = nieuwste_snapshot(cfg, keuze)
    print(f"Snapshot {NAAM}: {snap.omschrijving()}")
    gemeenten = cbs_gemeenten.lees()
    naam_van = {g["gemeentecode"]: g["gemeente"] for g in gemeenten}
    lijst_steden = steden(cfg)
    maand = snap.ophaaldatum[:7]
    werklijst_naam = f"werklijst_{SLUG}_{maand}.csv"
    # VA-6: panden die in een andere werklijst zijn geleverd, doen niet mee. Het register wordt
    # vóór de lange stroom gelezen, zodat een onleesbaar register meteen stopt.
    reg = register.Register(register_bestand)
    geleverd = reg.elders(werklijst_naam)
    score_min = cfg["drempels"]["score_min_voor_werklijst"]
    bron = f"PDOK BAG GeoPackage ({snap.pad.name})"

    def rij_nl(p: dict) -> dict:
        r = rij(p)
        r.update({"gemeentecode": p.get("gemeentecode", ""), "gemeente": p.get("gemeente", ""),
                  PRIORITEIT: p[PRIORITEIT]})
        return r

    tel = Counter()
    per_cat = Counter()
    gezien: set[tuple[str, str]] = set()   # (woonplaats, gemeentecode) van de steden die de snapshot kent
    proef = Beste(20, mastervolgorde)
    beste = Beste(cfg["drempels"]["werklijst_max"], werklijstvolgorde(maand))
    tmp = Path(os.environ.get(snapshots.VAR_TMP) or snap.pad.parent)
    with tempfile.TemporaryDirectory(dir=tmp) as werkmap, \
            closing(sqlite3.connect(Path(werkmap) / "master.sqlite")) as master:
        master.execute("CREATE TABLE m (score INTEGER, id TEXT, rij TEXT)")
        for p in selectie.stroom_panden([snap], cfg, NAAM, kort="NL"):
            code = p.get("gemeentecode") or ""
            if p[PRIORITEIT]:
                gezien.add((p["woonplaats"], code))
            p["lead_id"] = f"LEV-NL-{p['bag_pand_id']}"  # VA-37 crit. 7: uniek in heel Nederland
            p["bron"] = bron
            p["gemeente"] = naam_van.get(code, "")
            # In een eerdere (andere) werklijst geleverd; dus nooit waar voor de werklijst zelf.
            p["eerder_geselecteerd"] = p["bag_pand_id"] in geleverd
            tel["panden"] += 1
            tel["vbo"] += p["aantal_vbo"]
            if p["uitgesloten"]:
                tel["uitgesloten"] += 1
                continue
            for c in p["categorieen"]:
                per_cat[c] += 1
            if p["categorieen"]:
                tel["a_e"] += 1  # beschrijvend; sinds VA-108 geen poort meer voor de werklijst
            elif p["leadscore"] < score_min:
                continue  # niet in de voorraad: geen categorie en te weinig punten (selectie.in_voorraad)
            if p.get("energielabel"):
                tel["met_energielabel"] += 1  # Verrijking op het dashboard: panden A-E met een gekoppeld label
            master.execute("INSERT INTO m VALUES (?, ?, ?)",
                           (p["leadscore"], p["bag_pand_id"], json.dumps(rij_nl(p), ensure_ascii=False)))
            proef.voeg_toe(p)
            if p["leadscore"] >= score_min:
                tel["geschikt_" + p[PRIORITEIT]] += 1
                if p["eerder_geselecteerd"]:
                    tel["al_geleverd"] += 1  # telt mee als geschikt, maar komt niet meer op een werklijst
                else:
                    beste.voeg_toe(p)

        ontbreekt = [s for s in lijst_steden if (s["woonplaats"], s["gemeentecode"]) not in gezien]
        if ontbreekt:  # VA-37 crit. 3: nooit stil een kortere lijst
            namen = ", ".join(f"{s['woonplaats']} ({s['gemeentecode']})" for s in ontbreekt)
            raise NederlandFout(f"Deze steden uit config.yaml (locaties) ontbreken in {snap.pad.name}: {namen}. "
                                "Er is niets geschreven.")

        lijst = beste.lijst()
        # VA-6 crit. 8: een geleverde werklijst verandert niet stil. Stopt vóór het eerste bestand.
        lijst_ids = [p["bag_pand_id"] for p in lijst]
        reg.controleer(werklijst_naam, maand, lijst_ids)
        nieuw_geregistreerd = reg.leg_vast(werklijst_naam, maand, lijst_ids)
        velden = kolommen + ["gemeentecode", "gemeente", PRIORITEIT, "bag_viewer_url"]
        master_csv = uit / f"mastervoorraad_{SLUG}.csv"
        with open(master_csv, "w", newline="", encoding="utf-8-sig") as fh:
            w = csv.DictWriter(fh, fieldnames=velden, delimiter=";")
            w.writeheader()
            for (tekst,) in master.execute("SELECT rij FROM m ORDER BY score DESC, id"):
                w.writerow(json.loads(tekst))
    proef_csv = uit / f"proefresultaat_20_{SLUG}.csv"
    werklijst_csv = uit / werklijst_naam
    for pad, panden in ((proef_csv, proef.lijst()), (werklijst_csv, lijst)):
        with open(pad, "w", newline="", encoding="utf-8-sig") as fh:
            w = csv.DictWriter(fh, fieldnames=velden, delimiter=";")
            w.writeheader()
            for p in panden:
                w.writerow(rij_nl(p))

    per_rang = {r: sum(1 for p in lijst if p[PRIORITEIT] == r) for r in selectie.LOCATIERANGEN}
    aantal = {r: sum(1 for s in lijst_steden if s["prioriteit"] == r) for r in selectie.LOCATIERANGEN}
    totalen = {"vbo": tel["vbo"], "panden": tel["panden"], "uitgesloten": tel["uitgesloten"],
               "a_e": tel["a_e"], "categorieen": {c: per_cat[c] for c in "ABCDE"},
               "geschikt": tel["geschikt_hoogste"] + tel["geschikt_secundair"],
               "geschikt_hoogste": tel["geschikt_hoogste"], "geschikt_secundair": tel["geschikt_secundair"],
               "werklijst": len(lijst), "werklijst_hoogste": per_rang["hoogste"], "werklijst_secundair": per_rang["secundair"],
               "drempel": score_min, "aanleveren": cfg["drempels"]["score_min_aanleveren"], "maand": maand,
               "steden_hoogste": aantal["hoogste"], "steden_secundair": aantal["secundair"],
               # None als het label uit staat: dan is er niets verrijkt, en geen 0 die iets suggereert
               "verrijkt": tel["met_energielabel"] if cfg["bronnen"]["energielabel"]["actief"] else None}
    with open(data / f"panden_{SLUG}.json", "w", encoding="utf-8") as fh:
        json.dump({"gebied": NAAM, "totalen": totalen, "werklijst": lijst, "proef": proef.lijst()},
                  fh, ensure_ascii=False)
    with open(data / f"panden_{SLUG}.bron.json", "w", encoding="utf-8") as fh:
        json.dump([{"woonplaats": NAAM, "bestand": snap.pad.name, "ophaaldatum": snap.ophaaldatum}],
                  fh, ensure_ascii=False, indent=2)

    print(f"\n{'=' * 78}\nTECHNISCHE VOORRAAD - NEDERLAND\n{'=' * 78}")
    print(f"Verblijfsobjecten ingelezen : {nl_tal(tel['vbo'])}")
    print(f"Unieke BAG-panden           : {nl_tal(tel['panden'])}")
    print(f"Uitgesloten                 : {nl_tal(tel['uitgesloten'])}")
    print(f"Binnen categorie A-E        : {nl_tal(tel['a_e'])}")
    for c in "ABCDE":
        print(f"  {c} {nl_tal(per_cat[c]):>10}")
    print(f"Geschikt (score >= {score_min})     : {nl_tal(totalen['geschikt'])} "
          f"(hoogste prioriteit: {nl_tal(tel['geschikt_hoogste'])}, secundair: {nl_tal(tel['geschikt_secundair'])})")
    print(f"\nWerklijst       -> {werklijst_csv.name}  ({nl_tal(len(lijst))} panden: "
          f"{nl_tal(per_rang['hoogste'])} in steden met de hoogste prioriteit, {nl_tal(per_rang['secundair'])} secundair)")
    print(f"Mastervoorraad  -> {master_csv.name}  ({nl_tal(tel['a_e'])} panden, "
          f"{nl_tal(master_csv.stat().st_size)} bytes)")
    print(f"Proefresultaat  -> {proef_csv.name}  (20 panden)")
    print(register.regel(reg, nieuw_geregistreerd, tel["al_geleverd"]))
    waarschuwing = selectie.werklijst_waarschuwing(totalen["geschikt"] - tel["al_geleverd"], cfg)
    if waarschuwing:
        print(f"\n{waarschuwing}", file=sys.stderr)
    return 0
