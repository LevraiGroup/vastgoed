"""
VA-73: maandrun.py bouwt uit een nieuwere GeoPackage de snapshot, de werklijst en het dashboard,
of stopt bij de eerste stap die faalt. Alleen standaardbibliotheek (plus pyyaml, al een afhankelijkheid).

- Keten: een kopie van het project in een tijdelijke map (zonder data/), met een kleine
  zelfgemaakte GeoPackage; de echte scripts draaien als eigen proces in die kopie. De bronmap en
  de datamap staan buiten de kopie (zoals een volume), zodat ook de instelling getest wordt.
- Beslissingen: maandrun() met een nep-draaier, zodat elke tak snel en zonder proces te testen is.
Het echte data/, output/, register/ en design/ worden nooit aangeraakt.
"""
import contextlib
import copy
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

import yaml

PROJECT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import maandrun  # noqa: E402
import nederland  # noqa: E402
import snapshots  # noqa: E402
from selectie import load_config  # noqa: E402
from test_ep_online import ZIPNAAM, csv_tekst, maak_zip  # noqa: E402
from test_ingest_gpkg import geom, maak_gpkg  # noqa: E402

DATUM = "2026-12-01"
LAST_CHANGE = "2026-11-30T23:00:12.563Z"  # 1 december in Nederlandse tijd (wintertijd)
PLAATS = {s["gemeentecode"]: s["woonplaats"] for s in nederland.steden(load_config())}   # de 21 steden van Levrai
STEDEN = list(PLAATS)
NEGEER = shutil.ignore_patterns(".git", "data", "tests", "__pycache__", "*.pyc", ".claude")
DEKKINGSREGEL = ("LET OP: 9 van 10 verblijfsobjecten geschreven; 1 ontbreken. "
                 "De snapshot is toch geschreven.")


def rijen_gpkg(codes, slechte_geom=True):
    """
    Per stad één pand met een winkel en een woning, 220 m² uit 1900, buiten gebruik: locatie 25 of 19, leegstand 20,
    oppervlakte 3, bouwjaar 5, ontwikkeling 5 = 58 in een stad met de hoogste prioriteit, 52 in een secundaire.
    """
    rijen = []
    for n, code in enumerate(codes):
        pand = f"{code}10000{n:07d}"
        for k, (doel, opp) in enumerate((("winkelfunctie", 100), ("woonfunctie", 120))):
            ident = f"{code}01000{n:06d}{k}"
            g = b"" if (slechte_geom and n == 0 and k == 0) else geom(84000.0 + n, 447000.0 + k)
            rijen.append((ident, f"http://bag/{ident}", opp, "Verblijfsobject in gebruik", doel, "Markt", 1 + k,
                          None, None, f"{1000 + n}AA", PLAATS.get(code, f"Plaats {code}"), 1900, pand, "Pand buiten gebruik",
                          f"9{n:03d}", code, g))
    return rijen


def sha(pad: Path) -> str:
    return hashlib.sha256(pad.read_bytes()).hexdigest()


def alle_bestanden(map_: Path) -> set[str]:
    return {str(p.relative_to(map_)) for p in map_.rglob("*") if p.is_file()}


class Keten(unittest.TestCase):
    """Criteria 1 t/m 6: de echte scripts op een kopie van het project, data en bron buiten de kopie."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.project = self.tmp / "project"
        shutil.copytree(PROJECT, self.project, ignore=NEGEER)
        self.terug_naar_november()
        self.bron = self.tmp / "volume" / "bron"
        self.data = self.tmp / "volume" / "data"
        self.bron.mkdir(parents=True)
        self.resultaat = self.tmp / "volume" / "maandrun.json"

    def terug_naar_november(self):
        """
        Deze tests bouwen december. Staat die maand (of een latere) al in git, dan is hij voor de kopie weg: de nachtrun
        zet een nieuwe maand neer en draait daarna deze tests.
        """
        maand = DATUM[:7]
        for p in (self.project / "output").glob("werklijst_nederland_*.csv"):
            if p.stem[-7:] >= maand:
                p.unlink()
        register = self.project / "register" / "geleverde_panden.csv"
        kop, *regels = register.read_bytes().splitlines(keepends=True)
        register.write_bytes(kop + b"".join(r for r in regels if not (
            b"werklijst_nederland_" in r and re.search(rb"werklijst_nederland_(\d{4}-\d{2})", r).group(1).decode() >= maand)))

    def label_uit(self):
        """Het energielabel uit in de kopie: dan is er geen labelbestand per snapshot nodig (VA-58)."""
        pad = self.project / "config.yaml"
        cfg = yaml.safe_load(pad.read_text(encoding="utf-8"))
        cfg["bronnen"]["energielabel"]["actief"] = False
        cfg["bronnen"]["leegstandvergunning"]["actief"] = False   # nooit het netwerk
        pad.write_text(yaml.safe_dump(cfg, allow_unicode=True, sort_keys=False), encoding="utf-8")

    def vergunning_uit(self):
        """De config zoals in git, maar zonder de bekendmakingen: deze test gaat nooit het netwerk op."""
        pad = self.project / "config.yaml"
        cfg = yaml.safe_load(pad.read_text(encoding="utf-8"))
        cfg["bronnen"]["leegstandvergunning"]["actief"] = False
        pad.write_text(yaml.safe_dump(cfg, allow_unicode=True, sort_keys=False), encoding="utf-8")

    def gpkg(self, codes):
        maak_gpkg(self.bron / f"bag-light_{DATUM}.gpkg", rijen_gpkg(codes), last_change=LAST_CHANGE)

    def draai(self):
        omgeving = {k: v for k, v in os.environ.items()
                    if k not in ("VASTGOED_REGISTER", snapshots.VAR_TMP, snapshots.VAR_DATA,
                                 "EP_ONLINE_API_KEY")}  # nooit het echte, nooit het netwerk
        omgeving["PYTHONIOENCODING"] = "utf-8"
        begin = time.monotonic()
        p = subprocess.run([sys.executable, str(self.project / "maandrun.py"), "--bron", str(self.bron),
                            "--data", str(self.data), "--resultaat", str(self.resultaat)],
                           cwd=self.project, env=omgeving, capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=600)
        self.duur = time.monotonic() - begin
        uitvoer = p.stdout + p.stderr
        return p.returncode, uitvoer, json.loads(self.resultaat.read_text(encoding="utf-8"))

    def test_keten_bouwt_de_nieuwe_maand_en_daarna_is_er_niets_te_doen(self):
        self.label_uit()
        self.gpkg(STEDEN + ["1234"])
        uit = self.project / "output"
        vorige = uit / "werklijst_nederland_2026-11.csv"
        self.assertTrue(vorige.is_file(), "de vorige maand staat in git en hoort mee te komen")
        voor = {"vorige": sha(vorige), "proef": sha(uit / "proefresultaat_20_nederland.csv"),
                "pagina": sha(self.project / "design" / "index.html")}
        register = self.project / "register" / "geleverde_panden.csv"
        regels_register = register.read_text(encoding="utf-8-sig").splitlines()
        bestanden_voor = alle_bestanden(self.project) | {f"bron/{p}" for p in alle_bestanden(self.bron)}

        code, uitvoer, r = self.draai()
        self.assertEqual(code, 0, uitvoer)
        self.assertEqual(r["uitkomst"], "gebouwd")
        self.assertEqual([(s["stap"], s["exitcode"]) for s in r["stappen"]],
                         [("ingest_gpkg.py", 0), ("run_proef.py", 0), ("build_dashboard.py", 0)])
        nieuw = uit / "werklijst_nederland_2026-12.csv"
        self.assertTrue(nieuw.is_file())
        with open(nieuw, encoding="utf-8-sig") as fh:
            # Alleen de 10 steden met de hoogste prioriteit halen de 55 (rijen_gpkg); 1234 is geen stad van Levrai.
            self.assertEqual(len(fh.read().splitlines()) - 1, 10)
        self.assertEqual(sha(vorige), voor["vorige"], "de vorige werklijst moet byte-gelijk blijven")
        self.assertNotEqual(sha(uit / "proefresultaat_20_nederland.csv"), voor["proef"])
        self.assertNotEqual(sha(self.project / "design" / "index.html"), voor["pagina"])
        self.assertIn("bag_nl_2026-12-01.sqlite", (self.project / "design" / "index.html").read_text(encoding="utf-8"))
        # Ook het dedup-register (in git) groeit: wie publiceert (VA-74), moet het meenemen.
        nu_register = register.read_text(encoding="utf-8-sig").splitlines()
        self.assertEqual(nu_register[:len(regels_register)], regels_register)
        self.assertEqual(len(nu_register) - len(regels_register), 10)
        # De datamap is een instelling: snapshot en panden_nederland.json staan daar, niet in het project.
        self.assertIn("bag_nl_2026-12-01.sqlite", os.listdir(self.data))
        self.assertTrue((self.data / "panden_nederland.json").is_file())
        self.assertFalse((self.project / "data").exists())
        # Warn and write: de waarschuwing van de ingest stopt niets en staat in het resultaat.
        self.assertTrue(any(w["stap"] == "ingest_gpkg.py" and "geometrieën niet leesbaar" in w["tekst"]
                            for w in r["waarschuwingen"]), r["waarschuwingen"])
        self.assertEqual({k: r["dekking"][k] for k in ("snapshot", "verwacht", "geschreven", "ontbreekt", "tekst")},
                         {"snapshot": "bag_nl_2026-12-01.sqlite", "verwacht": 44, "geschreven": 44,
                          "ontbreekt": 0, "tekst": None})
        # Criterium 6: alles wat er was, is er nog.
        self.assertLessEqual(bestanden_voor,
                             alle_bestanden(self.project) | {f"bron/{p}" for p in alle_bestanden(self.bron)})

        # Een tweede run: niets nieuwers, dus geen enkele stap, binnen een minuut.
        bestanden_na = alle_bestanden(self.tmp)
        pagina = sha(self.project / "design" / "index.html")
        code, uitvoer, r = self.draai()
        self.assertEqual(code, 0, uitvoer)
        self.assertEqual((r["uitkomst"], r["stappen"]), ("niets_te_doen", []))
        self.assertLess(self.duur, 60)
        self.assertEqual(alle_bestanden(self.tmp), bestanden_na)
        self.assertEqual(sha(self.project / "design" / "index.html"), pagina)

    def test_ontbrekende_stad_stopt_voor_het_dashboard_en_de_volgende_nacht_ingest_niet_opnieuw(self):
        self.label_uit()
        self.gpkg(STEDEN[1:] + ["1234"])  # Amsterdam ontbreekt: NederlandFout
        pagina = sha(self.project / "design" / "index.html")
        code, uitvoer, r = self.draai()
        self.assertEqual(code, 1, uitvoer)
        self.assertEqual(r["uitkomst"], "stap_mislukt")
        self.assertEqual(r["mislukte_stap"], "run_proef.py")
        self.assertEqual([(s["stap"], s["exitcode"]) for s in r["stappen"]],
                         [("ingest_gpkg.py", 0), ("run_proef.py", 1)])
        self.assertIn("FOUT: stap run_proef.py stopte met exitcode 1", uitvoer)
        self.assertIn("ontbreken", r["reden"])
        self.assertEqual(sha(self.project / "design" / "index.html"), pagina)
        self.assertFalse((self.project / "output" / "werklijst_nederland_2026-12.csv").exists())

        # De nacht daarna: de snapshot van die datum wordt gebruikt, niet opnieuw gemaakt.
        code, uitvoer, r = self.draai()
        self.assertEqual(code, 1, uitvoer)
        self.assertTrue(r["ingest_overgeslagen"])
        self.assertEqual([s["stap"] for s in r["stappen"]], ["run_proef.py"])
        self.assertEqual(sorted(p.name for p in self.data.glob("bag_nl_*")), ["bag_nl_2026-12-01.sqlite"])

    def test_energielabel_aan_zonder_sleutel_en_zonder_maandbestand_stopt_bij_ophalen(self):
        # De config zoals hij in git staat (label aan sinds VA-101). Sinds VA-74 haalt de keten het maandbestand
        # op en koppelt het; zonder EP_ONLINE_API_KEY en zonder maandbestand stopt hij bij het ophalen, met de
        # melding van ep_online.py, en draait run_proef.py niet (geen netwerk: zonder sleutel geen verzoek).
        self.assertTrue(load_config()["bronnen"]["energielabel"]["actief"], "deze test gaat over de config in git")
        self.gpkg(STEDEN + ["1234"])
        pagina = sha(self.project / "design" / "index.html")
        code, uitvoer, r = self.draai()
        self.assertEqual(code, 1, uitvoer)
        self.assertEqual([(s["stap"], s["exitcode"]) for s in r["stappen"]],
                         [("ingest_gpkg.py", 0), (maandrun.OPHALEN, 1)])
        self.assertIn("EP_ONLINE_API_KEY ontbreekt", r["reden"])
        self.assertEqual(sha(self.project / "design" / "index.html"), pagina)

    def test_energielabel_aan_met_maandbestand_koppelt_en_bouwt_de_maand(self):
        # Zonder sleutel, met een maandbestand in de labelmap van de datamap: ophalen wordt overgeslagen (LET OP),
        # koppel schrijft de labels van de nieuwe snapshot, en run_proef.py en het dashboard draaien.
        self.vergunning_uit()
        labelmap = self.data / "energielabel"
        labelmap.mkdir(parents=True)
        maak_zip(labelmap / ZIPNAAM, csv_tekst())
        self.gpkg(STEDEN + ["1234"])
        code, uitvoer, r = self.draai()
        self.assertEqual(code, 0, uitvoer)
        self.assertEqual(r["uitkomst"], "gebouwd")
        self.assertEqual([(s["stap"], s["exitcode"]) for s in r["stappen"]],
                         [("ingest_gpkg.py", 0), (maandrun.KOPPEL, 0), ("run_proef.py", 0),
                          ("build_dashboard.py", 0)])
        self.assertIn(maandrun.OPHALEN, r["overgeslagen"])
        self.assertTrue(any(w["stap"] == maandrun.OPHALEN and ZIPNAAM in w["tekst"] for w in r["waarschuwingen"]))
        self.assertTrue((labelmap / "energielabel_bag_nl_2026-12-01.sqlite.sqlite").is_file())
        self.assertFalse((self.project / "data").exists(), "de labels horen in de datamap, niet in het project")
        self.assertTrue((self.project / "output" / "werklijst_nederland_2026-12.csv").is_file())

    def test_dashboard_faalt_en_de_volgende_nacht_alleen_het_dashboard(self):
        self.label_uit()
        self.gpkg(STEDEN + ["1234"])
        pagina = self.project / "design" / "index.html"
        oud = pagina.read_bytes()
        pagina.unlink()
        pagina.mkdir()  # een map waar het dashboard een bestand wil schrijven: build_dashboard.py faalt
        code, uitvoer, r = self.draai()
        self.assertEqual(code, 1, uitvoer)
        self.assertEqual(r["mislukte_stap"], "build_dashboard.py")
        self.assertIn("FOUT: stap build_dashboard.py stopte met exitcode 1", r["melding"])
        werklijst = self.project / "output" / "werklijst_nederland_2026-12.csv"
        voor = (sha(werklijst), werklijst.stat().st_mtime_ns)

        pagina.rmdir()
        pagina.write_bytes(oud)
        code, uitvoer, r = self.draai()
        self.assertEqual(code, 0, uitvoer)
        self.assertEqual([s["stap"] for s in r["stappen"]], ["build_dashboard.py"])
        self.assertEqual((sha(werklijst), werklijst.stat().st_mtime_ns), voor, "run_proef.py draaide niet opnieuw")
        self.assertNotEqual(pagina.read_bytes(), oud)

        code, uitvoer, r = self.draai()
        self.assertEqual((code, r["uitkomst"], r["stappen"]), (0, "niets_te_doen", []))


class BeslissingenBasis(unittest.TestCase):
    """De opbouw voor maandrun() met een nep-draaier; de tests staan in de klassen hieronder."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        for map_ in ("data/bron", "output"):
            (self.base / map_).mkdir(parents=True)
        self.bron = self.base / "data" / "bron"
        self.data = self.base / "data"
        self.cfg = copy.deepcopy(load_config())
        self.cfg["doelgebied"]["nederland"] = True
        self.cfg["bronnen"]["energielabel"]["actief"] = False  # de EP-online-stappen: zie Energielabel hieronder
        self.cfg["bronnen"]["leegstandvergunning"]["actief"] = False  # zie Leegstandvergunning hieronder
        self.gedraaid: list[str] = []
        self.datamappen: list[Path] = []
        self.codes: dict[str, int] = {}
        self.uitvoer: dict[str, list[str]] = {}

    def gpkg(self, datum=DATUM):
        (self.bron / f"bag-light_{datum}.gpkg").write_bytes(b"")  # alleen de naam telt voor de keuze

    def snapshot(self, datum=DATUM, verwacht=None):
        moment = datetime.fromisoformat(datum).replace(tzinfo=timezone.utc)
        meta = {"referentie_aantal": verwacht} if verwacht is not None else None
        snapshots.schrijf_landelijk(iter([{"identificatie": "1"}]), self.data, moment, extra_meta=meta)

    def werklijst(self, maand=DATUM[:7], inhoud="x"):
        pad = maandrun.werklijst_pad(self.base, maand)
        pad.write_text(inhoud, encoding="utf-8")
        return pad

    def nep(self, argv, cwd, data):
        naam = Path(argv[0]).name
        self.gedraaid.append(naam)
        self.datamappen.append(data)
        code = self.codes.get(naam, 0)
        if code == 0 and naam == "ingest_gpkg.py":
            self.snapshot(verwacht=1)
        if code == 0 and naam == "run_proef.py":
            self.werklijst()
        return code, self.uitvoer.get(naam, [f"{naam} klaar"])

    def draai(self, vorige=None, draai=None):
        with contextlib.redirect_stdout(io.StringIO()):  # de voortgangsregels horen niet in de testuitvoer
            return maandrun.maandrun(self.bron, self.data, self.base, self.cfg, draai=draai or self.nep,
                                     vorige=vorige)


class Beslissingen(BeslissingenBasis):
    """maandrun() met een nep-draaier: welke stappen, in welke volgorde, en wat in het resultaat komt."""

    def test_hele_keten_in_volgorde(self):
        self.gpkg()
        r, code = self.draai()
        self.assertEqual((code, r["uitkomst"]), (0, "gebouwd"))
        self.assertEqual(self.gedraaid, ["ingest_gpkg.py", "run_proef.py", "build_dashboard.py"])
        self.assertFalse(r["ingest_overgeslagen"])
        self.assertEqual(r["dekking"]["ontbreekt"], 0)

    def test_datamap_elders_gaat_naar_elke_stap(self):
        # De bron en de datamap staan elders (een volume); de datamap bestaat nog niet en wordt gemaakt.
        self.bron = self.base / "volume" / "bron"
        self.bron.mkdir(parents=True)
        self.data = self.base / "volume" / "data"
        self.gpkg()
        r, code = self.draai()
        self.assertEqual((code, r["uitkomst"]), (0, "gebouwd"), r["melding"])
        self.assertEqual(self.datamappen, [self.data] * 3)
        self.assertEqual(r["data_map"], str(self.data))

    def test_stappen_krijgen_gpkg_datamap_en_datum(self):
        gpkg = self.bron / f"bag-light_{DATUM}.gpkg"
        keten = dict(maandrun.stappen(gpkg, DATUM, self.base, self.data))
        self.assertEqual(keten["ingest_gpkg.py"][1:], ["--gpkg", str(gpkg), "--data", str(self.data)])
        self.assertEqual(keten["run_proef.py"][1:], ["--snapshot", DATUM])
        self.assertEqual([n for n, _ in maandrun.stappen(gpkg, DATUM, self.base, self.data, 2)],
                         ["build_dashboard.py"])

    def test_draai_proces_zet_de_datamap(self):
        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp) / "toon.py"
            script.write_text("import os; print(os.environ['VASTGOED_DATA'])\n", encoding="utf-8")
            with mock.patch("builtins.print"):
                code, regels = maandrun.draai_proces([str(script)], Path(tmp), self.data)
        self.assertEqual((code, regels), (0, [str(self.data)]))

    def test_niets_nieuwers_draait_niets(self):
        self.gpkg()
        self.snapshot()
        self.werklijst()
        r, code = self.draai()
        self.assertEqual((code, r["uitkomst"], self.gedraaid), (0, "niets_te_doen", []))

    def test_snapshot_nieuwer_dan_de_geopackage_draait_niets(self):
        self.gpkg("2026-11-01")
        self.snapshot(DATUM)
        r, code = self.draai()
        self.assertEqual((code, r["uitkomst"], self.gedraaid), (0, "niets_te_doen", []))

    def test_geen_geopackage_draait_niets(self):
        r, code = self.draai()
        self.assertEqual((code, r["uitkomst"], self.gedraaid), (0, "niets_te_doen", []))

    def test_bestaande_snapshot_wordt_gebruikt_en_zijn_dekking_gaat_mee(self):
        self.gpkg()
        self.snapshot(verwacht=3)  # 1 van 3 geschreven: een tekort uit een eerdere ingest
        r, code = self.draai()
        self.assertEqual((code, r["uitkomst"]), (0, "gebouwd"))
        self.assertEqual(self.gedraaid, ["run_proef.py", "build_dashboard.py"])
        self.assertTrue(r["ingest_overgeslagen"])
        tekst = "LET OP: 1 van 3 verblijfsobjecten geschreven; 2 ontbreken. De snapshot is toch geschreven."
        self.assertEqual((r["dekking"]["ontbreekt"], r["dekking"]["tekst"]), (2, tekst))
        self.assertIn({"stap": "snapshot", "tekst": tekst}, r["waarschuwingen"])

    def test_vorige_run_faalde_bij_het_dashboard_dan_alleen_het_dashboard(self):
        self.gpkg()
        self.snapshot()
        self.werklijst()
        vorige = {"gpkg_datum": DATUM, "uitkomst": "stap_mislukt", "mislukte_stap": "build_dashboard.py"}
        r, code = self.draai(vorige)
        self.assertEqual((code, self.gedraaid, r["vanaf"]), (0, ["build_dashboard.py"], "build_dashboard.py"))

    def test_vorige_run_faalde_bij_run_proef_na_de_werklijst(self):
        self.gpkg()
        self.snapshot()
        self.werklijst()
        vorige = {"gpkg_datum": DATUM, "uitkomst": "stap_mislukt", "mislukte_stap": "run_proef.py"}
        r, code = self.draai(vorige)
        self.assertEqual((code, self.gedraaid), (0, ["run_proef.py", "build_dashboard.py"]))

    def test_vorige_mislukking_van_een_andere_maand_telt_niet(self):
        self.gpkg()
        self.snapshot()
        self.werklijst()
        for vorige in ({"gpkg_datum": "2026-11-01", "uitkomst": "stap_mislukt", "mislukte_stap": "build_dashboard.py"},
                       {"gpkg_datum": DATUM, "uitkomst": "gebouwd"}, None, "onzin"):
            with self.subTest(vorige=vorige):
                r, code = self.draai(vorige)
                self.assertEqual((code, r["uitkomst"], self.gedraaid), (0, "niets_te_doen", []))

    def test_eerste_stap_faalt_dan_draait_de_rest_niet(self):
        self.gpkg()
        self.codes["ingest_gpkg.py"] = 2
        self.uitvoer["ingest_gpkg.py"] = ["GeoPackage lezen ...", "FOUT: kapot"]
        r, code = self.draai()
        self.assertEqual(code, 1)
        self.assertEqual(self.gedraaid, ["ingest_gpkg.py"])
        self.assertEqual(r["mislukte_stap"], "ingest_gpkg.py")
        self.assertIn("stap ingest_gpkg.py stopte met exitcode 2 (FOUT: kapot)", r["melding"])

    def test_middelste_stap_faalt_dan_geen_dashboard(self):
        self.gpkg()
        self.codes["run_proef.py"] = 1
        r, code = self.draai()
        self.assertEqual(code, 1)
        self.assertEqual(self.gedraaid, ["ingest_gpkg.py", "run_proef.py"])
        self.assertIn("stap run_proef.py stopte met exitcode 1", r["melding"])

    def test_ingest_zonder_snapshot_is_een_fout(self):
        self.gpkg()
        r, code = self.draai(draai=lambda argv, cwd, data: (self.gedraaid.append(Path(argv[0]).name) or 0, []))
        self.assertEqual(code, 1)
        self.assertEqual(self.gedraaid, ["ingest_gpkg.py"])
        self.assertIn("geen complete landelijke snapshot", r["melding"])

    def test_dekkingswaarschuwing_stopt_niet_en_gaat_mee(self):
        self.gpkg()
        self.uitvoer["ingest_gpkg.py"] = ["Snapshot  -> bag_nl_2026-12-01.sqlite", DEKKINGSREGEL]
        r, code = self.draai()
        self.assertEqual((code, r["uitkomst"]), (0, "gebouwd"))
        self.assertEqual(self.gedraaid, ["ingest_gpkg.py", "run_proef.py", "build_dashboard.py"])
        self.assertIn({"stap": "ingest_gpkg.py", "tekst": DEKKINGSREGEL}, r["waarschuwingen"])

    def test_veranderde_vorige_werklijst_stopt_voor_het_dashboard(self):
        self.gpkg()
        vorige = self.werklijst("2026-11", "oud")

        def nep(argv, cwd, data):
            if Path(argv[0]).name == "run_proef.py":
                vorige.write_text("anders", encoding="utf-8")
            return self.nep(argv, cwd, data)

        r, code = self.draai(draai=nep)
        self.assertEqual(code, 1)
        self.assertEqual(self.gedraaid, ["ingest_gpkg.py", "run_proef.py"])
        self.assertIn("werklijst_nederland_2026-11.csv", r["melding"])

    def test_verdwenen_geopackage_is_een_fout(self):
        self.gpkg()
        self.gpkg("2026-11-01")

        def nep(argv, cwd, data):
            if Path(argv[0]).name == "build_dashboard.py":
                (self.bron / "bag-light_2026-11-01.gpkg").unlink()
            return self.nep(argv, cwd, data)

        r, code = self.draai(draai=nep)
        self.assertEqual((code, r["uitkomst"]), (1, "bestand_weg"))
        self.assertIn("bag-light_2026-11-01.gpkg", r["melding"])

    def test_niet_nederland_draait_niets(self):
        self.gpkg()
        self.cfg["doelgebied"]["nederland"] = False
        r, code = self.draai()
        self.assertEqual((code, r["uitkomst"], self.gedraaid), (1, "niet_nederland", []))

    def test_config_zonder_maandrun_instellingen(self):
        for sleutel in maandrun.SLEUTELS:
            with self.subTest(sleutel=sleutel):
                cfg = copy.deepcopy(self.cfg)
                del cfg["maandrun"][sleutel]
                with self.assertRaises(maandrun.MaandrunFout) as fout:
                    maandrun.instellingen(cfg)
                self.assertEqual(str(fout.exception), f"config.yaml mist maandrun.{sleutel}.")

    def test_instellingen_uit_config(self):
        ins = maandrun.instellingen(self.cfg)
        self.assertEqual((ins["data_map"], ins["resultaat"], ins["bron_map"]),
                         (PROJECT / "data", PROJECT / "data" / "maandrun.json", PROJECT / "data" / "bron"))

    def test_verwijdert_nooit_iets(self):
        bron = (PROJECT / "maandrun.py").read_text(encoding="utf-8")
        for verboden in ("unlink", "os.remove", "rmtree", "rmdir", "os.replace", "rename"):
            self.assertNotIn(verboden, bron)


class Leegstandvergunning(BeslissingenBasis):
    """Ayman 2027-01-02: met de bron aan worden de bekendmakingen opgehaald voor run_proef; mislukken mag."""

    def setUp(self):
        super().setUp()
        self.cfg["bronnen"]["leegstandvergunning"]["actief"] = True

    def test_staat_tussen_ingest_en_run_proef_en_krijgt_de_snapshotdatum(self):
        self.gpkg()
        r, code = self.draai()
        self.assertEqual((code, r["uitkomst"]), (0, "gebouwd"), r["melding"])
        self.assertEqual(self.gedraaid, ["ingest_gpkg.py", maandrun.VERGUNNING, "run_proef.py", "build_dashboard.py"])
        keten = dict(maandrun.stappen(self.bron / "x.gpkg", DATUM, self.base, self.data, vergunning=True))
        self.assertEqual(keten[maandrun.VERGUNNING][1:], ["ophalen", "--snapshot", DATUM])

    def test_niet_opgehaald_dan_toch_een_werklijst_met_let_op(self):
        self.gpkg()
        self.uitvoer[maandrun.VERGUNNING] = ["LET OP: leegstandvergunningen niet opgehaald: geen antwoord."]
        r, code = self.draai()
        self.assertEqual((code, r["uitkomst"]), (0, "gebouwd"), r["melding"])
        self.assertEqual([w["stap"] for w in r["waarschuwingen"]], [maandrun.VERGUNNING])

    def test_onvolledige_instelling_stopt_voor_de_eerste_stap(self):
        self.gpkg()
        self.cfg["bronnen"]["leegstandvergunning"]["maanden"] = 0
        r, code = self.draai()
        self.assertEqual((code, r["uitkomst"], self.gedraaid), (1, "config", []))


class Energielabel(BeslissingenBasis):
    """VA-74: met het energielabel aan staan ophalen en koppelen van EP-online tussen ingest en run_proef."""

    def setUp(self):
        super().setUp()
        self.cfg["bronnen"]["energielabel"]["actief"] = True
        self.cfg["bronnen"]["energielabel"]["map"] = "data/energielabel"
        self.labelmap = self.data / "energielabel"
        omgeving = mock.patch.dict(os.environ, {"EP_ONLINE_API_KEY": ""})
        omgeving.start()
        self.addCleanup(omgeving.stop)
        self.argv: dict[str, list[str]] = {}

    def nep(self, argv, cwd, data):
        naam = Path(argv[0]).name
        if naam == "ep_online.py":
            naam = f"ep_online.py {argv[1]}"
            self.argv[naam] = argv[1:]
            self.gedraaid.append(naam)
            return self.codes.get(naam, 0), [f"{naam} klaar"]
        return super().nep(argv, cwd, data)

    def zip(self):
        self.labelmap.mkdir(parents=True, exist_ok=True)
        (self.labelmap / ZIPNAAM).write_bytes(b"")  # alleen de naam telt voor de keuze

    def test_met_sleutel_de_hele_keten_met_ophalen_en_koppelen(self):
        self.gpkg()
        with mock.patch.dict(os.environ, {"EP_ONLINE_API_KEY": "NEPSLEUTEL-va74"}):
            r, code = self.draai()
        self.assertEqual((code, r["uitkomst"]), (0, "gebouwd"), r["melding"])
        self.assertEqual(self.gedraaid, ["ingest_gpkg.py", maandrun.OPHALEN, maandrun.KOPPEL, "run_proef.py",
                                         "build_dashboard.py"])
        self.assertEqual(self.argv[maandrun.KOPPEL], ["koppel", "--snapshot", DATUM])
        self.assertEqual((r["overgeslagen"], r["waarschuwingen"]), ({}, []))
        self.assertNotIn("NEPSLEUTEL", json.dumps(r))

    def test_zonder_sleutel_met_maandbestand_ophalen_overgeslagen_met_let_op(self):
        self.gpkg()
        self.zip()
        r, code = self.draai()
        self.assertEqual((code, r["uitkomst"]), (0, "gebouwd"), r["melding"])
        self.assertEqual(self.gedraaid, ["ingest_gpkg.py", maandrun.KOPPEL, "run_proef.py", "build_dashboard.py"])
        self.assertEqual(list(r["overgeslagen"]), [maandrun.OPHALEN])
        self.assertTrue(any(w["tekst"].startswith("LET OP: EP_ONLINE_API_KEY") for w in r["waarschuwingen"]))

    def test_zonder_sleutel_en_zonder_maandbestand_draait_ophalen_en_stopt(self):
        self.gpkg()
        self.codes[maandrun.OPHALEN] = 1
        r, code = self.draai()
        self.assertEqual((code, r["mislukte_stap"]), (1, maandrun.OPHALEN))
        self.assertEqual(self.gedraaid, ["ingest_gpkg.py", maandrun.OPHALEN])

    def test_koppel_faalt_dan_geen_run_proef(self):
        self.gpkg()
        self.zip()
        self.codes[maandrun.KOPPEL] = 1
        r, code = self.draai()
        self.assertEqual((code, r["mislukte_stap"]), (1, maandrun.KOPPEL))
        self.assertEqual(self.gedraaid, ["ingest_gpkg.py", maandrun.KOPPEL])

    def test_bestaand_labelbestand_koppel_overgeslagen_en_de_ingest_niet_opnieuw(self):
        # Een eerdere nacht stopte na het koppelen: snapshot en labels staan er, de werklijst nog niet.
        self.gpkg()
        self.snapshot()
        self.zip()
        (self.labelmap / f"energielabel_{snapshots.LANDELIJK_BASIS}_{DATUM}.sqlite.sqlite").write_bytes(b"")
        r, code = self.draai()
        self.assertEqual((code, r["uitkomst"]), (0, "gebouwd"), r["melding"])
        self.assertEqual(self.gedraaid, ["run_proef.py", "build_dashboard.py"])
        self.assertEqual(sorted(r["overgeslagen"]), [maandrun.KOPPEL, maandrun.OPHALEN])

    def test_vorige_run_faalde_bij_het_dashboard_dan_alleen_het_dashboard(self):
        self.gpkg()
        self.snapshot()
        self.werklijst()
        vorige = {"gpkg_datum": DATUM, "uitkomst": "stap_mislukt", "mislukte_stap": "build_dashboard.py"}
        r, code = self.draai(vorige)
        self.assertEqual((code, self.gedraaid, r["vanaf"]), (0, ["build_dashboard.py"], "build_dashboard.py"))

    def test_labelmap_volgt_de_datamap(self):
        import energielabels
        self.assertEqual(energielabels.map_voor("data/energielabel", Path("/volume/data")),
                         Path("/volume/data/energielabel"))
        absoluut = (self.base / "volume" / "energielabel").resolve()
        self.assertEqual(energielabels.map_voor(str(absoluut), Path("/elders")), absoluut)
        self.assertEqual(energielabels.map_voor("labels", Path("/elders")), PROJECT / "labels")
        with mock.patch.dict(os.environ, {snapshots.VAR_DATA: ""}):
            self.assertEqual(energielabels.instellingen(load_config())["map"], PROJECT / "data" / "energielabel")


class Datamap(unittest.TestCase):
    def test_variabele_of_project_data(self):
        with mock.patch.dict(os.environ, {snapshots.VAR_DATA: "/volume/data"}):
            self.assertEqual(snapshots.datamap(PROJECT), Path("/volume/data"))
        with mock.patch.dict(os.environ, {snapshots.VAR_DATA: ""}):
            self.assertEqual(snapshots.datamap(PROJECT), PROJECT / "data")


if __name__ == "__main__":
    unittest.main()
