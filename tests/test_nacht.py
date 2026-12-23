"""
VA-74: nacht.py draait VA-72, VA-73 en VA-75 in een eigen checkout en publiceert alleen een groen resultaat.
Alleen standaardbibliotheek en git. Geen netwerk, geen echte sleutel.

Opbouw: een lokale kale repository als origin in een tijdelijke map, met een klein nepproject: dezelfde
scriptnamen (gpkg_ophalen.py, maandrun.py, werklijst_controle.py), die doen wat een gedragsbestand zegt
(NEP_GEDRAG), en een eigen tests/-map die op bevel rood wordt. nacht.py zelf draait als eigen proces,
met --checkout, --data en --remote in de tijdelijke map. Het echte data/, de werkmap en GitHub worden
nooit aangeraakt.
"""
from __future__ import annotations

import base64
import json
import os
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

PROJECT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT))

import nacht  # noqa: E402

NEPTOKEN = "ghp_NEPTOKENva74xyzQ1w2e3r4t5y6u7i8o9p0"  # nooit een echt token
TOKENVAR = "VASTGOED_GITHUB_TOKEN"
DEEL = "bag-light.gpkg.2026-12-01.deel"
WIJZIGINGEN = "output/controle/wijzigingen_nederland_2026-11.csv"

NEPSTAP = r'''
import json, os, subprocess, sys
from datetime import datetime
from pathlib import Path


def main(bestand):
    naam = Path(bestand).name
    gedrag = json.loads(Path(os.environ["NEP_GEDRAG"]).read_text(encoding="utf-8"))
    g = gedrag.get(naam, {})
    args = dict(zip(sys.argv[1::2], sys.argv[2::2]))
    with open(gedrag["spoor"], "a", encoding="utf-8") as fh:
        fh.write(json.dumps({"stap": naam, "data": os.environ.get("VASTGOED_DATA"),
                             "token": os.environ.get("VASTGOED_GITHUB_TOKEN"),
                             "git_config": os.environ.get("GIT_CONFIG_COUNT"), "args": args}) + "\n")
    hier = Path(bestand).parent
    for rel, inhoud in g.get("schrijf", {}).items():
        doel = hier / rel
        doel.parent.mkdir(parents=True, exist_ok=True)
        doel.write_text(inhoud, encoding="utf-8")
    if "resultaat" in g:
        r = dict(g["resultaat"])
        r.setdefault("gecontroleerd_om", datetime.now().astimezone().isoformat(timespec="seconds"))
        if "bestand" in r:
            r["bestand"] = str(hier / r["bestand"])
        doel = Path(args["--resultaat"])
        doel.parent.mkdir(parents=True, exist_ok=True)
        doel.write_text(json.dumps(r), encoding="utf-8")
    v = g.get("verschuif")
    if v:
        teller = Path(v["teller"])
        n = int(teller.read_text()) if teller.exists() else 0
        if n < v["keer"]:
            teller.write_text(str(n + 1))
            k = v["kloon"]
            for cmd in (["fetch", "origin"], ["reset", "--hard", "origin/main"],
                        ["-c", "user.name=ander", "-c", "user.email=ander@x.invalid", "commit", "--allow-empty",
                         "-m", f"ander {n + 1}"], ["push", "origin", "HEAD:main"]):
                subprocess.run(["git", "-C", k, *cmd], check=True, capture_output=True)
    print(g.get("uitvoer", f"{naam} klaar"))
    sys.exit(g.get("code", 0))
'''

NEPTEST = r'''
import json, os, unittest
from pathlib import Path


class Nep(unittest.TestCase):
    def test_groen_tenzij_rood(self):
        gedrag = json.loads(Path(os.environ["NEP_GEDRAG"]).read_text(encoding="utf-8"))
        self.assertFalse(gedrag.get("rood"), "rood op bevel")
'''

VORIGE_STATUS = {"nacht": "2026-12-06", "geopackage": {"laatst_geslaagd_om": "2026-12-06T03:00:05+01:00"},
                 "dekking": {"snapshot": "bag_nl_2026-11-01.sqlite", "tekst": None}}


def git(*args, cwd=None) -> str:
    p = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, encoding="utf-8", check=True)
    return p.stdout.strip()


def alle_bestanden(*mappen: Path) -> list[Path]:
    return [p for m in mappen if m.exists() for p in m.rglob("*") if p.is_file()]


class Nacht(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.origin = self.tmp / "origin.git"
        self.checkout = self.tmp / "nacht-checkout"
        self.data = self.tmp / "volume"
        self.spoor = self.tmp / "spoor.jsonl"
        self.gedrag_pad = self.tmp / "gedrag.json"
        self.data.mkdir()
        git("init", "--bare", "-b", "main", str(self.origin))
        zaad = self.tmp / "zaad"
        git("init", "-b", "main", str(zaad))
        bestanden = {
            "nepstap.py": NEPSTAP,
            "tests/test_nep.py": NEPTEST,
            ".gitignore": "data/\n__pycache__/\n",
            "output/proefresultaat_20_nederland.csv": "oud\n",
            "output/werklijst_nederland_2026-11.csv": "november\n",
            "output/mastervoorraad_nederland.csv": "oud\n",
            "output/nachtstatus.json": json.dumps(VORIGE_STATUS),
            WIJZIGINGEN: "oud\n",
            "design/index.html": "<p>oud</p>\n",
            "register/geleverde_panden.csv": "id\n",
        }
        for script in (nacht.STAP_GPKG, nacht.STAP_MAAND, nacht.STAP_CONTROLE):
            bestanden[script] = "import nepstap\nnepstap.main(__file__)\n"
        for rel, inhoud in bestanden.items():
            (zaad / rel).parent.mkdir(parents=True, exist_ok=True)
            (zaad / rel).write_text(inhoud, encoding="utf-8")
        git("add", "-A", cwd=zaad)
        git("-c", "user.name=zaad", "-c", "user.email=zaad@x.invalid", "commit", "-m", "begin", cwd=zaad)
        git("remote", "add", "origin", str(self.origin), cwd=zaad)
        git("push", "origin", "main", cwd=zaad)
        self.begin = git("rev-parse", "HEAD", cwd=zaad)
        self.ander = self.tmp / "ander"
        git("clone", str(self.origin), str(self.ander))
        self.gedrag = {
            "spoor": str(self.spoor),
            nacht.STAP_GPKG: {"resultaat": {"uitkomst": "geen_nieuwere", "melding": "Geen nieuwere GeoPackage.",
                                            "feed_datum": "2026-11-01", "nieuwste_op_schijf": "2026-11-01"}},
            nacht.STAP_MAAND: {"resultaat": {"uitkomst": "niets_te_doen", "melding": "Niets te doen.",
                                             "waarschuwingen": []}},
            nacht.STAP_CONTROLE: {"schrijf": {WIJZIGINGEN: "nieuw\n"},
                                  "resultaat": {"uitkomst": "gecontroleerd", "melding": "Alle 500 panden.",
                                                "werklijst": "werklijst_nederland_2026-11.csv", "panden": 500,
                                                "gecontroleerd": 500, "niet_gecontroleerd": 0,
                                                "verschillen_per_soort": {"pand_gesloopt": 1},
                                                "bestand": WIJZIGINGEN}},
        }

    # ----------------------------------------------------------------------------------- helpers
    def draai(self, token: str | None = None, remote: str | None = None, extra_env: dict | None = None):
        self.gedrag_pad.write_text(json.dumps(self.gedrag), encoding="utf-8")
        omgeving = {k: v for k, v in os.environ.items()
                    if k != TOKENVAR and not k.startswith("GIT_CONFIG_") and not k.startswith("VASTGOED_")}
        omgeving.update(NEP_GEDRAG=str(self.gedrag_pad), PYTHONIOENCODING="utf-8", **(extra_env or {}))
        if token:
            omgeving[TOKENVAR] = token
        p = subprocess.run([sys.executable, str(PROJECT / "nacht.py"), "--checkout", str(self.checkout),
                            "--data", str(self.data), "--remote", remote or str(self.origin)],
                           cwd=PROJECT, env=omgeving, capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=600)
        self.uitvoer = p.stdout + p.stderr
        return p.returncode

    def origin_head(self) -> str:
        return git("--git-dir", str(self.origin), "rev-parse", "main")

    def nieuwe_commits(self) -> list[str]:
        return git("--git-dir", str(self.origin), "rev-list", f"{self.begin}..main").split()

    def bestanden_in(self, sha: str) -> set[str]:
        return set(git("--git-dir", str(self.origin), "diff-tree", "--no-commit-id", "--name-only", "-r",
                       sha).split())

    def gedraaid(self) -> list[str]:
        if not self.spoor.exists():
            return []
        return [json.loads(r)["stap"] for r in self.spoor.read_text(encoding="utf-8").splitlines()]

    def log(self) -> str:
        pad = self.data / "nacht.log"
        return pad.read_text(encoding="utf-8") if pad.exists() else ""

    def status(self, sha: str = "main") -> dict:
        return json.loads(git("--git-dir", str(self.origin), "show", f"{sha}:{nacht.STATUS}"))

    # ------------------------------------------------------------------------------------- tests
    def test_groen_pad_een_commit_met_alleen_de_genoemde_bestanden(self):
        maand = self.gedrag[nacht.STAP_MAAND]
        maand["resultaat"] = {"uitkomst": "gebouwd", "melding": "Maandrun klaar.",
                              "werklijst": "werklijst_nederland_2026-12.csv",
                              "dekking": {"snapshot": "bag_nl_2026-12-01.sqlite", "tekst": "LET OP: 9 van 10."},
                              "waarschuwingen": [{"stap": "ingest_gpkg.py", "tekst": "LET OP: 9 van 10."}]}
        maand["schrijf"] = {"output/werklijst_nederland_2026-12.csv": "december\n",
                            "output/proefresultaat_20_nederland.csv": "nieuw\n",
                            "design/index.html": "<p>nieuw</p>\n",
                            "register/geleverde_panden.csv": "id\n1\n",
                            "output/mastervoorraad_nederland.csv": "groot\n",  # nooit publiceren
                            "output/rommel.txt": "x\n",                          # niet genoemd
                            "data/iets.json": "{}\n"}                             # genegeerd, nooit
        code = self.draai()
        self.assertEqual(code, 0, self.uitvoer)
        nieuw = self.nieuwe_commits()
        self.assertEqual(len(nieuw), 1, "precies één commit")
        self.assertEqual(self.bestanden_in(nieuw[0]), {
            "output/werklijst_nederland_2026-12.csv", "output/proefresultaat_20_nederland.csv",
            "design/index.html", "register/geleverde_panden.csv", WIJZIGINGEN, nacht.STATUS})
        boodschap = git("--git-dir", str(self.origin), "log", "-1", "--format=%s|%an", "main")
        vandaag = nacht.naar_amsterdam(datetime.now().astimezone()).date().isoformat()
        self.assertEqual(boodschap, f"Nachtrun {vandaag}: controle GeoPackage en werklijst|VASTGOED nachtrun")
        self.assertEqual(self.gedraaid(), [nacht.STAP_GPKG, nacht.STAP_MAAND, nacht.STAP_CONTROLE])
        for r in map(json.loads, self.spoor.read_text(encoding="utf-8").splitlines()):
            self.assertEqual((r["data"], r["token"]), (str(self.data.resolve()), None))
            self.assertEqual(r["args"].get("--labelsleutel"),   # vóór de grote download: is de sleutel er?
                             str(self.data.resolve()) if r["stap"] == nacht.STAP_GPKG else None)
        st = self.status()
        self.assertEqual(st["nacht"], vandaag)
        self.assertEqual(st["geopackage"]["uitkomst"], "geen_nieuwere")
        self.assertIsNotNone(st["geopackage"]["laatst_geslaagd_om"])
        self.assertNotEqual(st["geopackage"]["laatst_geslaagd_om"], VORIGE_STATUS["geopackage"]["laatst_geslaagd_om"])
        self.assertEqual((st["werklijstcontrole"]["gecontroleerd"], st["werklijstcontrole"]["bestand"]),
                         (500, WIJZIGINGEN))
        self.assertEqual(st["maandrun"]["werklijst"], "werklijst_nederland_2026-12.csv")
        self.assertEqual(st["dekking"]["tekst"], "LET OP: 9 van 10.")
        self.assertIn("LET OP: 9 van 10.", [w["tekst"] for w in st["waarschuwingen"]])
        self.assertRegex(self.log(), r"OK gepubliceerd [0-9a-f]{7}")
        self.assertEqual(git("rev-parse", "HEAD", cwd=self.checkout), self.origin_head())

    def test_de_volgende_nacht_weet_welke_feed_al_verwerkt_is(self):
        self.gedrag[nacht.STAP_GPKG]["resultaat"].update(feed_datum="2026-12-08", feed_lengte=7834460160)
        self.assertEqual(self.draai(), 0, self.uitvoer)
        # Anders is het statusbestand gelijk als beide nachten in dezelfde seconde vallen, en is er niets te publiceren.
        self.gedrag[nacht.STAP_CONTROLE]["resultaat"]["waarschuwing"] = "tweede nacht"
        self.assertEqual(self.draai(), 0, self.uitvoer)
        eerste, tweede = (r["args"].get("--gezien") for r in map(json.loads, self.spoor.read_text(encoding="utf-8").splitlines())
                          if r["stap"] == nacht.STAP_GPKG)
        self.assertEqual((eerste, tweede), (None, "2026-12-08/7834460160"))   # het oude statusbestand kent geen lengte

    def test_nacht_zonder_maandrun_houdt_de_vorige_dekking(self):
        self.assertEqual(self.draai(), 0, self.uitvoer)
        (nieuw,) = self.nieuwe_commits()
        self.assertEqual(self.bestanden_in(nieuw), {WIJZIGINGEN, nacht.STATUS})
        self.assertEqual(self.status()["dekking"], VORIGE_STATUS["dekking"])

    def test_rode_test_publiceert_niets(self):
        self.gedrag["rood"] = True
        self.assertEqual(self.draai(), 1, self.uitvoer)
        self.assertEqual(self.origin_head(), self.begin)
        self.assertIn("FOUT stap tests: exitcode 1", self.log())
        self.assertIn("Niets gepubliceerd.", self.log())

    def test_kapotte_python_publiceert_niets(self):
        self.gedrag[nacht.STAP_CONTROLE]["schrijf"]["kapot.py"] = "def (:\n"
        self.assertEqual(self.draai(), 1, self.uitvoer)
        self.assertEqual(self.origin_head(), self.begin)
        self.assertIn("FOUT stap py_compile", self.log())

    def test_slot_tweede_start_doet_niets(self):
        slot = nacht.neem_slot(self.data / "nacht.lock")
        self.assertIsNotNone(slot)
        try:
            self.assertIsNone(nacht.neem_slot(self.data / "nacht.lock"), "het slot is per proces exclusief")
            voor = sorted(p.name for p in self.data.iterdir())
            self.assertEqual(self.draai(), 2, self.uitvoer)
        finally:
            nacht.geef_slot(slot)
        self.assertIn("Er draait al een nachtrun", self.uitvoer)
        self.assertFalse(self.checkout.exists())
        self.assertEqual(sorted(p.name for p in self.data.iterdir()), voor)
        self.assertEqual((self.gedraaid(), self.origin_head()), ([], self.begin))
        # Na het vrijgeven kan de volgende start wel.
        self.assertEqual(self.draai(), 0, self.uitvoer)

    def test_geweigerde_push_een_keer_opnieuw_vanaf_de_nieuwe_origin(self):
        self.gedrag[nacht.STAP_CONTROLE]["verschuif"] = {"kloon": str(self.ander), "keer": 1,
                                                        "teller": str(self.tmp / "teller")}
        self.assertEqual(self.draai(), 0, self.uitvoer)
        nieuw = self.nieuwe_commits()
        self.assertEqual(len(nieuw), 2, "de commit van de ander en de nachtrun erbovenop")
        self.assertEqual(git("--git-dir", str(self.origin), "log", "-1", "--format=%an", "main"), "VASTGOED nachtrun")
        self.assertEqual(self.gedraaid(), [nacht.STAP_GPKG, nacht.STAP_MAAND, nacht.STAP_CONTROLE] * 2)
        self.assertIn("LET OP stap push", self.log())

    def test_twee_keer_geweigerd_publiceert_niets(self):
        self.gedrag[nacht.STAP_CONTROLE]["verschuif"] = {"kloon": str(self.ander), "keer": 2,
                                                        "teller": str(self.tmp / "teller")}
        self.assertEqual(self.draai(), 1, self.uitvoer)
        self.assertEqual(git("--git-dir", str(self.origin), "log", "-1", "--format=%s", "main"), "ander 2")
        self.assertEqual(len(self.nieuwe_commits()), 2, "alleen de twee commits van de ander")
        self.assertIn("FOUT stap push: opnieuw geweigerd", self.log())

    def test_vast_deel_houdt_de_controle_van_de_werklijst_niet_tegen(self):
        # VA-74 criterium 11: VA-72 eindigt met 1 en 'niet_nieuwer' van deze nacht.
        self.gedrag[nacht.STAP_GPKG] = {"code": 1, "resultaat": {
            "uitkomst": "niet_nieuwer", "deelbestand": DEEL, "feed_datum": "2026-12-01",
            "nieuwste_op_schijf": "2026-11-01", "melding": "De feed meldt 2026-12-01, maar ..."}}
        self.assertEqual(self.draai(), 0, self.uitvoer)
        self.assertEqual(self.gedraaid(), [nacht.STAP_GPKG, nacht.STAP_CONTROLE], "de maandrun is overgeslagen")
        (nieuw,) = self.nieuwe_commits()
        self.assertEqual(self.bestanden_in(nieuw), {WIJZIGINGEN, nacht.STATUS})
        st = self.status()
        self.assertEqual(st["geopackage"]["uitkomst"], "niet_nieuwer")
        self.assertEqual(st["geopackage"]["laatst_geslaagd_om"], VORIGE_STATUS["geopackage"]["laatst_geslaagd_om"])
        self.assertEqual(st["maandrun"]["uitkomst"], "overgeslagen")
        self.assertTrue(any(DEEL in w["tekst"] and "README" in w["tekst"] for w in st["waarschuwingen"]))
        self.assertIn(f"LET OP {nacht.STAP_GPKG}: {DEEL}", self.log())

    def test_andere_fout_van_de_geopackage_controle_stopt_de_nacht(self):
        self.gedrag[nacht.STAP_GPKG] = {"code": 1, "uitvoer": "FOUT: De Atom-feed is niet bereikbaar."}
        self.assertEqual(self.draai(), 1, self.uitvoer)
        self.assertEqual((self.gedraaid(), self.origin_head()), ([nacht.STAP_GPKG], self.begin))
        self.assertIn("FOUT stap gpkg_ophalen.py: exitcode 1: FOUT: De Atom-feed is niet bereikbaar.", self.log())

    def test_niet_nieuwer_van_een_eerdere_nacht_telt_niet(self):
        oud = (datetime.now().astimezone() - timedelta(days=1)).isoformat(timespec="seconds")
        self.gedrag[nacht.STAP_GPKG] = {"code": 1, "resultaat": {"uitkomst": "niet_nieuwer", "deelbestand": DEEL,
                                                                 "gecontroleerd_om": oud}}
        self.assertEqual(self.draai(), 1, self.uitvoer)
        self.assertEqual((self.gedraaid(), self.origin_head()), ([nacht.STAP_GPKG], self.begin))

    def test_maandrun_faalt_dan_geen_controle_en_niets_gepubliceerd(self):
        self.gedrag[nacht.STAP_MAAND] = {"code": 1, "uitvoer": "FOUT: stap run_proef.py stopte met exitcode 1."}
        self.assertEqual(self.draai(), 1, self.uitvoer)
        self.assertEqual((self.gedraaid(), self.origin_head()), ([nacht.STAP_GPKG, nacht.STAP_MAAND], self.begin))
        self.assertIn("FOUT stap maandrun.py: exitcode 1: FOUT: stap run_proef.py stopte", self.log())

    def test_restjes_van_een_mislukte_nacht_worden_niet_gepubliceerd(self):
        self.gedrag["rood"] = True
        self.gedrag[nacht.STAP_MAAND]["schrijf"] = {"design/index.html": "<p>half</p>\n"}
        self.assertEqual(self.draai(), 1, self.uitvoer)
        (self.checkout / "los.txt").write_text("rest", encoding="utf-8")
        self.gedrag["rood"] = False
        self.gedrag[nacht.STAP_MAAND].pop("schrijf")
        self.assertEqual(self.draai(), 0, self.uitvoer)
        (nieuw,) = self.nieuwe_commits()
        self.assertEqual(self.bestanden_in(nieuw), {WIJZIGINGEN, nacht.STATUS})
        self.assertFalse((self.checkout / "los.txt").exists())
        self.assertEqual(git("--git-dir", str(self.origin), "show", "main:design/index.html"), "<p>oud</p>")

    def test_nep_token_komt_nergens_terecht(self):
        # VA-74 criterium 12. De remote is hier een lokaal pad, dus git gebruikt het token niet; wat getest wordt,
        # is dat het nergens wordt neergeschreven. Dat git het bij een https-remote wel krijgt: de test hieronder.
        maand = self.gedrag[nacht.STAP_MAAND]
        maand["uitvoer"] = f"een stap die het token zou herhalen: {NEPTOKEN}"
        self.assertEqual(self.draai(token=NEPTOKEN), 0, self.uitvoer)
        for r in map(json.loads, self.spoor.read_text(encoding="utf-8").splitlines()):
            self.assertEqual((r["token"], r["git_config"]), (None, None), "een stap krijgt het token nooit")
        self.geen_token()

    def test_mislukte_push_met_token_naar_https_lekt_niets(self):
        # Een https-remote die niet bestaat (poort 9 op localhost): git krijgt het token via de omgeving, de push
        # (al bij de clone) mislukt, en noch de log, noch de uitvoer, noch de checkout bevat het token.
        self.assertEqual(self.draai(token=NEPTOKEN, remote="https://127.0.0.1:9/vastgoed.git"), 1, self.uitvoer)
        self.assertIn("FOUT stap checkout", self.log())
        self.geen_token()

    def geen_token(self):
        b64 = base64.b64encode(f"x-access-token:{NEPTOKEN}".encode()).decode()
        for geheim in (NEPTOKEN, b64):
            self.assertNotIn(geheim, self.uitvoer)
            self.assertNotIn(geheim, self.log())
            for pad in alle_bestanden(self.checkout, self.data, self.origin):
                self.assertNotIn(geheim.encode(), pad.read_bytes(), pad)

    def test_git_krijgt_het_token_alleen_via_de_omgeving(self):
        ins = {"token_variabele": TOKENVAR, "remote_url": "https://github.com/LevraiGroup/vastgoed.git"}
        with mock.patch.dict(os.environ, {TOKENVAR: NEPTOKEN}):
            omgeving = nacht.git_omgeving(ins)
            code, uit = nacht.git(["config", "--get", "http.https://github.com/.extraheader"], self.tmp, ins)
            stap = nacht.stap_omgeving(ins, self.data)
        self.assertNotIn(TOKENVAR, omgeving)
        self.assertEqual(omgeving["GIT_CONFIG_KEY_0"], "http.https://github.com/.extraheader")
        self.assertEqual((code, uit), (0, "AUTHORIZATION: basic ***"), "git ziet de kop; de uitvoer niet het token")
        self.assertNotIn(TOKENVAR, stap)
        self.assertFalse(any(k.startswith("GIT_CONFIG_") for k in stap))
        with mock.patch.dict(os.environ, {TOKENVAR: ""}):
            self.assertNotIn("GIT_CONFIG_COUNT", nacht.git_omgeving(ins))
        with mock.patch.dict(os.environ, {TOKENVAR: NEPTOKEN}):
            self.assertNotIn("GIT_CONFIG_COUNT", nacht.git_omgeving({**ins, "remote_url": str(self.origin)}))

    def test_nooit_in_de_werkmap_of_een_worktree(self):
        ins = {"token_variabele": TOKENVAR, "remote_url": str(self.origin)}
        for plek in (PROJECT, PROJECT / "sub", PROJECT.parent):
            with self.subTest(plek=plek), self.assertRaises(nacht.NachtFout):
                nacht.controleer_plek(plek.resolve(), ins)
        worktree = self.tmp / "wt"
        git("worktree", "add", "--detach", str(worktree), cwd=self.ander)
        with self.assertRaises(nacht.NachtFout) as fout:
            nacht.controleer_plek(worktree, ins)
        self.assertIn("worktree", str(fout.exception))
        vreemd = self.tmp / "vreemd"
        vreemd.mkdir()
        (vreemd / "x").write_text("x", encoding="utf-8")
        with self.assertRaises(nacht.NachtFout):
            nacht.controleer_plek(vreemd, ins)


class Instellingen(unittest.TestCase):
    def test_config_in_git_is_compleet(self):
        from selectie import load_config
        # Gezien vanuit de werkmap van het team. Niet vanuit PROJECT: de nacht draait deze test in zijn eigen checkout,
        # en daar wijst ../VASTGOED-nacht naar zichzelf (eerste nacht die zover kwam: 2026-12-23).
        werkmap = PROJECT.resolve().parent / "VASTGOED"
        ins = nacht.instellingen(load_config(), werkmap)
        self.assertNotEqual(ins["checkout"], werkmap)
        self.assertNotIn("@", ins["remote_url"], "nooit een inlog in de URL")

    def test_ontbrekende_sleutel(self):
        from selectie import load_config
        for sleutel in nacht.SLEUTELS:
            with self.subTest(sleutel=sleutel):
                cfg = load_config()
                del cfg["nacht"][sleutel]
                with self.assertRaises(nacht.NachtFout) as fout:
                    nacht.instellingen(cfg)
                self.assertEqual(str(fout.exception), f"config.yaml mist nacht.{sleutel}.")

    def test_publiceert_nooit_data_of_de_mastervoorraad(self):
        for naam in nacht.PUBLICEREN:
            self.assertFalse(naam.startswith(nacht.NOOIT), naam)
        uit = {"maand": {"uitkomst": "gebouwd", "werklijst": "werklijst_nederland_2026-12.csv"},
               "controle": {"bestand": str(PROJECT / "data" / "x.csv")}}
        namen = nacht.te_publiceren(PROJECT, uit)
        self.assertIn("output/werklijst_nederland_2026-12.csv", namen)
        self.assertFalse(any(n.startswith(nacht.NOOIT) for n in namen), namen)


class GebouwdInGit(unittest.TestCase):
    """VA-77: de nacht leest uit de checkout welke GeoPackage al gebouwd is (GitHub Actions: lege schijf)."""

    def test_datum_uit_de_kolom_bron(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            map_ = Path(tmp)
            self.assertIsNone(nacht.gebouwd_in_git(map_))
            (map_ / "output").mkdir()
            (map_ / nacht.GEBOUWD_UIT).write_text(
                "﻿lead_id;bron\nA;PDOK BAG GeoPackage (bag_nl_2026-11-01.sqlite)\n"
                "B;PDOK BAG GeoPackage (bag_nl_2026-12-01.sqlite)\n", encoding="utf-8")
            self.assertEqual(nacht.gebouwd_in_git(map_), "2026-12-01")

    def test_de_gecommitte_proef_noemt_een_datum(self):
        # Niet op een maand gepind: de nachtrun herschrijft deze CSV en draait daarna deze tests (Vera, VA-77).
        datum = nacht.gebouwd_in_git(Path(nacht.__file__).parent)
        self.assertRegex(datum or "", r"^\d{4}-\d{2}-\d{2}$")


if __name__ == "__main__":
    unittest.main()
