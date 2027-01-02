"""
De maandrun in één opdracht (VA-73): staat er een nieuwere BAG-GeoPackage op schijf, dan bouwt
deze opdracht de snapshot, de werklijst en het dashboard van de nieuwe maand, of stopt bij de
eerste stap die faalt.

    python maandrun.py
    python maandrun.py --bron <map met bag-light_<datum>.gpkg> --data <datamap> --resultaat <pad>

Wat hij doet, met D = de datum van het nieuwste bag-light_<D>.gpkg in de bronmap
(geopackage.bron_map, dezelfde map als gpkg_ophalen.py, VA-72):

- Is er nog geen landelijke snapshot van D en is D nieuwer dan de nieuwste landelijke snapshot: de
  hele keten, ingest_gpkg.py, run_proef.py --snapshot D (doelgebied Nederland) en build_dashboard.py.
  Staat het energielabel aan (bronnen.energielabel.actief), dan komen daar tussen de ingest en
  run_proef.py twee stappen bij (VA-74): ep_online.py ophalen (het maandbestand, met de sleutel uit
  EP_ONLINE_API_KEY) en ep_online.py koppel --snapshot D. Zonder die koppeling stopt run_proef.py
  (fail closed, VA-58). Zonder sleutel in de omgeving wordt 'ophalen' overgeslagen als er al een
  maandbestand in de labelmap staat (met een LET OP in het resultaat); staat er geen, dan draait
  'ophalen' en stopt de keten met zijn melding. Bestaat het labelbestand van de snapshot al, dan
  wordt 'koppel' overgeslagen (het wordt nooit overschreven).
  Staat bronnen.leegstandvergunning aan, dan haalt leegstandvergunning.py daarna de bekendmakingen van gemeenten op
  (Ayman 2027-01-02). Lukt dat niet, dan gaat de keten door met een LET OP: leegstand is dan voor die bron onbekend.
- Is er al een snapshot van D maar nog geen output/werklijst_nederland_<JJJJ-MM>.csv van die maand
  (een eerdere nacht stopte na de ingest, of de uitvoer is niet gepubliceerd): die snapshot wordt
  gebruikt en de ingest overgeslagen. Een tweede ingest zou geen fout geven maar een tweede
  snapshot van 2,9 GB (bag_nl_<D>_2.sqlite), want snapshots.py overschrijft nooit (VA-35).
- Staan de snapshot en de werklijst er al, maar zegt het resultaat van de vorige maandrun dat
  run_proef.py of build_dashboard.py voor D faalde: de keten gaat verder vanaf die stap.
- Anders is er niets te doen: exit 0, er draait geen enkele stap.

De datamap (maandrun.data_map, of --data) is een instelling: de ingest schrijft er de snapshot in, en
run_proef.py en build_dashboard.py krijgen hem als VASTGOED_DATA. Zo kan hij op een volume staan.

Elke stap draait als eigen proces met de scripts naast dit bestand. Faalt een stap (exitcode niet
0), dan noemt de opdracht de stap en de exitcode, draaien de volgende stappen niet, en is de
exitcode 1. Een NederlandFout (een grote gemeente ontbreekt) is zo'n fout: run_proef.py stopt dan
met exitcode 1. Een waarschuwing over de dekking (VA-14, "Warn and write") stopt de run niet; de
tekst gaat mee in het resultaat, ook als een bestaande snapshot wordt hergebruikt (uit zijn meta).

Na run_proef.py controleert de opdracht dat de werklijst van de nieuwe maand er is en dat elke
eerdere werklijst_nederland_*.csv byte-gelijk is gebleven. Er wordt nooit een bestand verwijderd:
geen GeoPackage, geen snapshot (Q14); aan het eind controleert hij dat ze er alle nog zijn.

Het resultaat (wat er gevonden is, elke stap met exitcode en tijd, dekking, waarschuwingen) gaat als
JSON naar maandrun.resultaat, zodat de nachtelijke run (VA-74) en het dashboard (VA-76) het lezen.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Callable

import energielabels
import ep_online
import gpkg_ophalen
import leegstandvergunning
import nederland
import snapshots
from selectie import load_config, nl_tal

BASE = Path(__file__).parent
SLEUTELS = ("data_map", "resultaat")  # beide verplicht in config.yaml maandrun
OPHALEN, KOPPEL = "ep_online.py ophalen", "ep_online.py koppel"  # alleen met het energielabel aan (VA-74)
VERGUNNING = "leegstandvergunning.py"  # alleen met bronnen.leegstandvergunning aan (Ayman 2027-01-02)
WAARSCHUWING_BEGIN = ("LET OP", "WAARSCHUWING")

# Een stap: (naam, argumenten na de Python-interpreter). De naam is het script, zo staat hij in elke melding.
Stap = tuple[str, list[str]]
# draai(argv, cwd, data) -> (exitcode, uitvoerregels). Standaard een eigen proces; de tests geven een nep.
Draaier = Callable[[list[str], Path, Path], tuple[int, list[str]]]


class MaandrunFout(RuntimeError):
    """De maandrun kan niet beginnen; er is geen stap gedraaid."""


def _pad(waarde) -> Path:
    pad = Path(waarde)
    return pad if pad.is_absolute() else BASE / pad


def instellingen(cfg: dict) -> dict:
    """De bronmap van VA-72, de datamap en het resultaatbestand, zonder stille standaardwaarden."""
    try:
        bron = gpkg_ophalen.instellingen(cfg)["bron_map"]
    except gpkg_ophalen.GpkgFout as fout:
        raise MaandrunFout(str(fout)) from None
    blok = cfg.get("maandrun") if isinstance(cfg, dict) else None
    ontbreekt = [f"maandrun.{k}" for k in SLEUTELS if not isinstance(blok, dict) or blok.get(k) in (None, "")]
    if ontbreekt:
        raise MaandrunFout(f"config.yaml mist {', '.join(ontbreekt)}.")
    return {"bron_map": bron, "data_map": _pad(blok["data_map"]), "resultaat": _pad(blok["resultaat"])}


def landelijke_snapshots(data: Path, cfg: dict) -> list[snapshots.Snapshot]:
    """De complete landelijke snapshots (bag_nl_<datum>.sqlite) in de datamap, van oud naar nieuw."""
    if not data.is_dir():
        return []
    alle = snapshots.lijst(snapshots.NEDERLAND, nederland.SLUG, data, cfg, landelijk=True)
    return [s for s in alle if s.landelijk]


def werklijst_pad(base: Path, maand: str) -> Path:
    return base / "output" / f"werklijst_{nederland.SLUG}_{maand}.csv"


def _sha256(pad: Path) -> str:
    h = hashlib.sha256()
    with open(pad, "rb") as fh:
        while blok := fh.read(1 << 20):
            h.update(blok)
    return h.hexdigest()


def eerdere_werklijsten(base: Path, behalve: Path) -> dict[str, str]:
    """Naam -> SHA-256 van elke werklijst_nederland_*.csv behalve die van de nieuwe maand."""
    return {p.name: _sha256(p) for p in sorted((base / "output").glob(f"werklijst_{nederland.SLUG}_*.csv"))
            if p.name != behalve.name}


def bewaakt(bron: Path, data: Path) -> set[Path]:
    """De bestanden die de maandrun nooit mag laten verdwijnen: elke GeoPackage en elke landelijke snapshot."""
    return set(bron.glob("bag-light_*.gpkg")) | set(data.glob(f"{snapshots.LANDELIJK_BASIS}_*.sqlite"))


def stappen(gpkg: Path, datum: str, base: Path, data: Path, vanaf: int = 0, label: bool = False,
            vergunning: bool = False) -> list[Stap]:
    """
    De keten, vanaf stap 'vanaf' (0 = ingest). De ingest schrijft in de datamap, waar de rest leest.
    Met 'label' (het energielabel aan) staan ophalen en koppelen van EP-online tussen ingest en run_proef, met
    'vergunning' ook het ophalen van de leegstandvergunningen; dat laatste houdt de keten nooit tegen.
    """
    keten: list[Stap] = [
        ("ingest_gpkg.py", [str(base / "ingest_gpkg.py"), "--gpkg", str(gpkg), "--data", str(data)])]
    if label:
        keten += [(OPHALEN, [str(base / "ep_online.py"), "ophalen"]),
                  (KOPPEL, [str(base / "ep_online.py"), "koppel", "--snapshot", datum])]
    if vergunning:
        keten += [(VERGUNNING, [str(base / "leegstandvergunning.py"), "ophalen", "--snapshot", datum])]
    keten += [("run_proef.py", [str(base / "run_proef.py"), "--snapshot", datum]),
              ("build_dashboard.py", [str(base / "build_dashboard.py")])]
    return keten[vanaf:]


def label_aan(cfg: dict) -> bool:
    """bronnen.energielabel.actief; een onvolledige instelling is een MaandrunFout, geen stille 'uit'."""
    try:
        return energielabels.instellingen(cfg)["actief"]
    except (KeyError, TypeError, energielabels.LabelFout) as fout:
        raise MaandrunFout(f"config.yaml bronnen.energielabel is onvolledig: {fout}") from None


def label_overslaan(cfg: dict, data: Path, snapshot_naam: str) -> tuple[dict[str, str], list[str]]:
    """
    Welke EP-online-stappen niet hoeven, met de reden, en de waarschuwingen. 'ophalen' zonder sleutel in de
    omgeving als er al een maandbestand staat; 'koppel' als het labelbestand van de snapshot al bestaat.
    """
    map_ = energielabels.map_voor(cfg["bronnen"]["energielabel"]["map"], data)
    overslaan: dict[str, str] = {}
    waarschuwingen: list[str] = []
    if not os.environ.get(ep_online.SLEUTEL_VAR, "").strip():
        try:
            zip_ = ep_online.nieuwste_zip(map_)
        except ep_online.EpFout:
            zip_ = None  # 'ophalen' draait en stopt met zijn eigen melding over de ontbrekende sleutel
        if zip_ is not None:
            overslaan[OPHALEN] = f"geen {ep_online.SLEUTEL_VAR} in de omgeving"
            waarschuwingen.append(f"LET OP: {ep_online.SLEUTEL_VAR} staat niet in de omgeving; het maandbestand "
                                  f"van EP-online is niet opgehaald en {zip_.name} uit {map_} wordt gekoppeld.")
    if energielabels.bestand_voor(Path(snapshot_naam), map_).is_file():
        overslaan[KOPPEL] = f"energielabel_{snapshot_naam}.sqlite bestaat al"
    return overslaan, waarschuwingen


def draai_proces(argv: list[str], cwd: Path, data: Path) -> tuple[int, list[str]]:
    """Draai een script met deze Python; elke regel gaat meteen naar het scherm en wordt bewaard."""
    omgeving = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUNBUFFERED="1")
    omgeving[snapshots.VAR_DATA] = str(data)
    regels: list[str] = []
    try:
        with subprocess.Popen([sys.executable, *argv], cwd=cwd, env=omgeving, stdout=subprocess.PIPE,
                              stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace") as proces:
            for regel in proces.stdout:
                regel = regel.rstrip("\r\n")
                print(f"    {regel}", flush=True)
                regels.append(regel)
    except OSError as fout:
        return -1, [f"FOUT: het proces kon niet starten: {fout}"]
    return proces.returncode, regels


def _reden(regels: list[str]) -> str:
    """De laatste FOUT-regel van een stap, anders de laatste regel; leeg als er geen uitvoer was."""
    for regel in reversed(regels):
        if regel.strip().startswith("FOUT"):
            return regel.strip()
    for regel in reversed(regels):
        if regel.strip():
            return regel.strip()
    return ""


def dekking(snap: snapshots.Snapshot) -> dict:
    """De dekking van een snapshot uit zijn eigen meta (VA-14): verwacht, geschreven, ontbreekt en de regel."""
    meta = snapshots._lees_meta(snap.pad) or {}
    d: dict = {"snapshot": snap.pad.name, "verwacht": None, "geschreven": None, "ontbreekt": None, "tekst": None}
    try:
        d["geschreven"] = int(meta["aantal_vbo"])
        d["verwacht"] = int(meta["referentie_aantal"])
    except (KeyError, TypeError, ValueError):
        return d  # een snapshot zonder telling uit de GeoPackage: dekking onbekend
    d["ontbreekt"] = max(d["verwacht"] - d["geschreven"], 0)
    if d["ontbreekt"]:
        # Dezelfde woorden als ingest_gpkg.py, zodat het dashboard (VA-76) één soort regel kent.
        d["tekst"] = (f"LET OP: {nl_tal(d['geschreven'])} van {nl_tal(d['verwacht'])} verblijfsobjecten "
                      f"geschreven; {nl_tal(d['ontbreekt'])} ontbreken. De snapshot is toch geschreven.")
    return d


def _vervolg(vorige: dict | None, datum: str, namen: list[str]) -> int | None:
    """De plaats in de keten waar de vorige maandrun voor deze datum faalde (minstens 1, na de ingest), of None."""
    if not isinstance(vorige, dict) or vorige.get("gpkg_datum") != datum or vorige.get("uitkomst") != "stap_mislukt":
        return None
    stap = vorige.get("mislukte_stap")
    return max(namen.index(stap), 1) if stap in namen else None


def maandrun(bron: Path, data: Path, base: Path, cfg: dict, draai: Draaier = draai_proces,
             vorige: dict | None = None) -> tuple[dict, int]:
    """
    Kies wat er te doen is en doe het. Geeft (resultaat, exitcode). Verwijdert nooit iets.
    'base' is de projectmap met de scripts en output/; 'data' de datamap; 'vorige' het vorige resultaat.
    """
    begin = time.monotonic()
    r: dict = {"gestart_om": datetime.now().astimezone().isoformat(timespec="seconds"), "bron_map": str(bron),
               "data_map": str(data), "stappen": [], "waarschuwingen": [], "dekking": None}

    def klaar(uitkomst: str, melding: str, code: int) -> tuple[dict, int]:
        r.update(uitkomst=uitkomst, melding=melding, exitcode=code,
                 klaar_om=datetime.now().astimezone().isoformat(timespec="seconds"),
                 seconden=round(time.monotonic() - begin, 1))
        return r, code

    datum = gpkg_ophalen.nieuwste_op_schijf(bron) if bron.is_dir() else None
    landelijk = landelijke_snapshots(data, cfg)
    nieuwste_snap = landelijk[-1].ophaaldatum if landelijk else None
    r.update(nieuwste_gpkg=f"bag-light_{datum}.gpkg" if datum else None, gpkg_datum=datum,
             nieuwste_snapshot=landelijk[-1].pad.name if landelijk else None, snapshot_datum=nieuwste_snap)
    if datum is None:
        return klaar("niets_te_doen", f"Geen bag-light_<datum>.gpkg in {bron}. Niets gedaan.", 0)

    maand = datum[:7]
    werklijst = werklijst_pad(base, maand)
    snap_van_datum = [s for s in landelijk if s.ophaaldatum == datum]
    r.update(maand=maand, werklijst=werklijst.name)
    try:
        label = label_aan(cfg)
        vergunning = leegstandvergunning.instellingen(cfg) is not None
    except (MaandrunFout, leegstandvergunning.VergunningFout) as fout:
        return klaar("config", f"FOUT: {fout} Geen stap gedraaid.", 1)
    gpkg = bron / f"bag-light_{datum}.gpkg"
    namen = [n for n, _ in stappen(gpkg, datum, base, data, label=label, vergunning=vergunning)]
    if not snap_van_datum:
        if nieuwste_snap and nieuwste_snap > datum:
            return klaar("niets_te_doen", f"Niets te doen: de nieuwste snapshot ({landelijk[-1].pad.name}) is "
                         f"nieuwer dan de nieuwste GeoPackage (bag-light_{datum}.gpkg).", 0)
        vanaf = 0
    elif not werklijst.is_file():
        vanaf = 1
    else:
        vanaf = _vervolg(vorige, datum, namen)
        if vanaf is None:
            return klaar("niets_te_doen", f"Niets te doen: bag-light_{datum}.gpkg heeft al een snapshot "
                         f"({snap_van_datum[-1].pad.name}) en {werklijst.name} bestaat.", 0)
    if not nederland.is_nederland(cfg):
        return klaar("niet_nederland", "FOUT: config.yaml kiest niet heel Nederland (doelgebied.nederland is "
                     "niet true); de maandrun bouwt alleen de landelijke werklijst. Geen stap gedraaid.", 1)

    r["ingest_overgeslagen"] = vanaf > 0
    r["vanaf"] = namen[vanaf]
    if vanaf:
        print(f"Snapshot {snap_van_datum[-1].pad.name} bestaat al en wordt gebruikt; de ingest wordt "
              f"overgeslagen. De maandrun begint bij {namen[vanaf]}.", flush=True)
        r["dekking"] = dekking(snap_van_datum[-1])
        if r["dekking"]["tekst"]:
            r["waarschuwingen"].append({"stap": "snapshot", "tekst": r["dekking"]["tekst"]})
    overslaan: dict[str, str] = {}
    if label:
        snap_naam = snap_van_datum[-1].pad.name if snap_van_datum else f"{snapshots.LANDELIJK_BASIS}_{datum}.sqlite"
        overslaan, teksten = label_overslaan(cfg, data, snap_naam)
        r["waarschuwingen"] += [{"stap": OPHALEN, "tekst": t} for t in teksten]
    r["overgeslagen"] = {n: reden for n, reden in overslaan.items() if n in namen[vanaf:]}
    eerder = eerdere_werklijsten(base, werklijst)
    voor = bewaakt(bron, data)
    # Een verse checkout of een nieuw volume heeft nog geen datamap; de ingest maakt hem niet zelf
    # en zou pas na het tellen van alle VBO's (minuten op het echte bestand) stoppen.
    data.mkdir(parents=True, exist_ok=True)

    for naam, argv in stappen(gpkg, datum, base, data, vanaf, label, vergunning):
        if naam in overslaan:
            print(f"\nStap {naam} overgeslagen: {overslaan[naam]}.", flush=True)
            continue
        print(f"\n=== Stap {naam} ===", flush=True)
        t0 = time.monotonic()
        code, regels = draai(argv, base, data)
        sec = round(time.monotonic() - t0, 1)
        r["stappen"].append({"stap": naam, "exitcode": code, "seconden": sec})
        for regel in regels:
            tekst = regel.strip()
            if tekst.startswith(WAARSCHUWING_BEGIN):
                r["waarschuwingen"].append({"stap": naam, "tekst": tekst})
        print(f"Stap {naam}: exitcode {code}, {_sec(sec)}", flush=True)
        if code != 0:
            reden = _reden(regels)
            r.update(mislukte_stap=naam, reden=reden)
            return klaar("stap_mislukt", f"FOUT: stap {naam} stopte met exitcode {code}"
                         + (f" ({reden})" if reden else "") + ". De volgende stappen zijn niet gedraaid.", 1)
        controle = _controle_na(naam, base, data, cfg, datum, werklijst, eerder, r)
        if controle:
            r["stappen"][-1]["controle"] = controle
            r.update(mislukte_stap=naam, reden=controle)
            return klaar("stap_mislukt", f"FOUT: stap {naam} gaf exitcode 0, maar {controle} "
                         "De volgende stappen zijn niet gedraaid.", 1)

    weg = sorted(p.name for p in voor if not p.is_file())
    if weg:
        return klaar("bestand_weg", f"FOUT: na de maandrun ontbreken bestanden die er voor de run waren: "
                     f"{', '.join(weg)}. De maandrun verwijdert nooit iets; zoek uit wat dat deed.", 1)
    r["gebouwd"] = [werklijst.name, f"proefresultaat_20_{nederland.SLUG}.csv", "design/index.html"]
    return klaar("gebouwd", f"Maandrun klaar: {werklijst.name}, proefresultaat_20_{nederland.SLUG}.csv en "
                 f"design/index.html gebouwd uit bag-light_{datum}.gpkg.", 0)


def _controle_na(naam: str, base: Path, data: Path, cfg: dict, datum: str, werklijst: Path,
                 eerder: dict[str, str], r: dict) -> str | None:
    """Wat een stap had moeten achterlaten; None als het klopt, anders de Nederlandse reden."""
    if naam == "ingest_gpkg.py":
        van_datum = [s for s in landelijke_snapshots(data, cfg) if s.ophaaldatum == datum]
        if not van_datum:
            return f"er is geen complete landelijke snapshot van {datum} in {data}."
        r["dekking"] = dekking(van_datum[-1])
    elif naam == "run_proef.py":
        if not werklijst.is_file():
            return f"{werklijst.name} is niet geschreven."
        nu = eerdere_werklijsten(base, werklijst)
        anders = sorted(n for n, h in eerder.items() if nu.get(n) != h)
        if anders:
            return f"een eerdere werklijst is veranderd of weg: {', '.join(anders)}."
    return None


def _sec(sec: float) -> str:
    return f"{sec:.1f} s".replace(".", ",")


def lees_vorige(pad: Path) -> dict | None:
    """Het resultaat van de vorige maandrun, of None als er geen (leesbaar) is."""
    try:
        return json.loads(pad.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def main(argv: list[str] | None = None) -> int:
    for stroom in (sys.stdout, sys.stderr):
        if hasattr(stroom, "reconfigure"):
            stroom.reconfigure(errors="replace")
    cfg = load_config()
    try:
        ins = instellingen(cfg)
    except MaandrunFout as fout:
        print(f"FOUT: {fout} Geen stap gedraaid.", file=sys.stderr)
        return 1
    parser = argparse.ArgumentParser(description="Bouw de maand uit een nieuwere BAG-GeoPackage (VA-73).")
    parser.add_argument("--bron", type=Path, default=ins["bron_map"], help="map met bag-light_<datum>.gpkg")
    parser.add_argument("--data", type=Path, default=ins["data_map"], help="datamap voor snapshots en panden_*.json")
    parser.add_argument("--resultaat", type=Path, default=ins["resultaat"], help="JSON met de uitkomst")
    args = parser.parse_args(argv)
    data = args.data.resolve()
    r, code = maandrun(args.bron.resolve(), data, BASE, cfg, vorige=lees_vorige(args.resultaat))
    gpkg_ophalen.schrijf_resultaat(args.resultaat, r)
    print(f"\n{r['melding']}", file=sys.stdout if code == 0 else sys.stderr)
    for stap in r["stappen"]:
        print(f"  {stap['stap']:<20} exitcode {stap['exitcode']:>3}   {_sec(stap['seconden'])}")
    if r["dekking"] and r["dekking"]["tekst"]:
        print(f"Dekking: {r['dekking']['tekst']}")
    print(f"Totaal {_sec(r['seconden'])}. Uitkomst -> {args.resultaat}")
    return code


if __name__ == "__main__":
    raise SystemExit(main())
