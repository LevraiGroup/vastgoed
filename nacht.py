"""
De nachtrun in één opdracht (VA-74): de GeoPackage-controle (VA-72), zo nodig de maandrun (VA-73) en
de controle van de werklijst (VA-75), in een eigen checkout, en alleen een compleet, groen resultaat
wordt gepubliceerd.

    python nacht.py
    python nacht.py --checkout <map> --data <datamap> --remote <git-url>

Volgorde, elke nacht:

1. Een slot (nacht.lock in de datamap). Draait er al een nachtrun, dan stopt deze meteen met een
   melding en exitcode 2, en raakt niets aan.
2. De eigen checkout (nacht.checkout; nooit de werkmap van het team en nooit een worktree) wordt
   precies origin/<tak>: fetch, reset --hard, clean. Bestaat hij nog niet, dan wordt hij gekloond.
3. In die checkout, met de datamap als VASTGOED_DATA:
   - gpkg_ophalen.py (VA-72). Is er een nieuwere GeoPackage, dan kijkt hij eerst of de sleutel van EP-online er
     is en werkt (--labelsleutel), en een afgebroken download probeert hij dezelfde nacht opnieuw. Faalt hij, dan
     stopt de nacht. Behalve als zijn uitkomst van deze nacht
     'niet_nieuwer' is: een compleet gedownload .deel waarvan de last_change niet nieuwer is (VA-74
     criterium 11). Dan wordt de maandrun overgeslagen, gaat de controle van de werklijst door, en
     staat er een LET OP in het statusbestand en het logboek. Het .deel blijft staan.
   - maandrun.py (VA-73); doet niets als er geen nieuwere GeoPackage is.
   - werklijst_controle.py (VA-75).
4. Het statusbestand output/nachtstatus.json (gecommit; het dashboard leest het, VA-76).
5. python -m py_compile op *.py, bronnen/*.py en tests/*.py, en python -m unittest discover tests.
6. Alleen de bestanden die de stappen horen te veranderen worden gestaged, bij naam (PUBLICEREN plus de
   werklijst van de maand en het wijzigingenbestand van VA-75), nooit data/ en nooit
   mastervoorraad_nederland.csv. Eén commit met een vaste Nederlandse boodschap, push naar origin
   <tak>, nooit geforceerd.
7. Weigert origin de push omdat <tak> intussen verschoven is, dan begint de nacht één keer opnieuw
   vanaf de nieuwe origin/<tak> (opnieuw bouwen, opnieuw testen). Weigert hij weer, dan wordt er die
   nacht niets gepubliceerd.

Bij elke fout: geen commit, geen push, exitcode 1, en een Nederlandse regel met de stap en de reden in
het logboek nacht.log in de datamap. Een geslaagde nacht schrijft daar ook een regel.

Inloggen bij git: de bestaande git-inlog van de machine, of een GitHub-token uit de omgevingsvariabele
die nacht.token_variabele noemt (op Railway). Dat token gaat alleen via de omgeving van het git-proces
mee (GIT_CONFIG_COUNT, een http.extraheader voor de host van de remote); het komt nooit in een bestand,
de git-config op schijf, het logboek, de uitvoer of een remote-URL, en de stappen krijgen het niet mee.
"""
from __future__ import annotations

import argparse
import base64
import csv
import json
import re
import os
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit

from ingest_gpkg import naar_amsterdam
from selectie import load_config

BASE = Path(__file__).parent
SLEUTELS = ("checkout", "data_map", "remote_url", "tak", "token_variabele", "git_naam", "git_email")
STATUS = "output/nachtstatus.json"
# Wat de stappen horen te veranderen, bij naam (criterium 5). Daarbij komen de werklijst van de maand
# (uit het resultaat van de maandrun) en het wijzigingenbestand van VA-75 (uit zijn resultaat).
PUBLICEREN = ("output/proefresultaat_20_nederland.csv", "design/index.html", "design/brein.html",
              "register/geleverde_panden.csv", STATUS)
NOOIT = ("data/", "output/mastervoorraad_nederland.csv")
BOODSCHAP = "Nachtrun {nacht}: controle GeoPackage en werklijst"
STAP_GPKG, STAP_MAAND, STAP_CONTROLE = "gpkg_ophalen.py", "maandrun.py", "werklijst_controle.py"
VAST_DEEL = "niet_nieuwer"  # de uitkomst van VA-72 bij een compleet .deel dat de last_change-toets niet haalt
WEG_UIT_STAPPEN = ("GIT_CONFIG_COUNT", "GIT_ASKPASS")


class NachtFout(RuntimeError):
    """De nacht stopt; 'stap' zegt waar. Er is niets gepubliceerd."""

    def __init__(self, stap: str, reden: str):
        super().__init__(reden)
        self.stap = stap


class Verschoven(RuntimeError):
    """origin/<tak> is verschoven terwijl deze nacht liep: de push is geweigerd."""


# ---------------------------------------------------------------------------------------- instellingen
def _pad(waarde, basis: Path) -> Path:
    pad = Path(waarde)
    return pad if pad.is_absolute() else basis / pad


def instellingen(cfg: dict, basis: Path = BASE) -> dict:
    """config.yaml nacht.*, zonder stille standaardwaarden; paden relatief aan deze projectmap."""
    blok = cfg.get("nacht") if isinstance(cfg, dict) else None
    ontbreekt = [f"nacht.{k}" for k in SLEUTELS if not isinstance(blok, dict) or blok.get(k) in (None, "")]
    if ontbreekt:
        raise NachtFout("instellingen", f"config.yaml mist {', '.join(ontbreekt)}.")
    ins = {k: blok[k] for k in SLEUTELS}
    ins["checkout"] = _pad(ins["checkout"], basis).resolve()
    ins["data_map"] = _pad(ins["data_map"], basis).resolve()
    return ins


def paden(data: Path) -> dict[str, Path]:
    """De vaste plekken in de datamap; dezelfde indeling als de standaardwaarden in config.yaml."""
    return {"bron": data / "bron", "gpkg_resultaat": data / "bron" / "controle_geopackage.json",
            "maand_resultaat": data / "maandrun.json", "controle_resultaat": data / "controle_werklijst.json",
            "basis": data / "controle", "slot": data / "nacht.lock", "log": data / "nacht.log"}


# ------------------------------------------------------------------------------------------- geheimen
def token(ins: dict) -> str:
    return os.environ.get(ins["token_variabele"], "").strip()


def zonder_geheim(tekst: str, ins: dict) -> str:
    """Haal het token (en zijn base64-vorm) uit een tekst, voor het geval een programma het herhaalt."""
    t = token(ins)
    if not t:
        return tekst
    for geheim in (t, _basic(t)):
        tekst = tekst.replace(geheim, "***")
    return tekst


def _basic(t: str) -> str:
    return base64.b64encode(f"x-access-token:{t}".encode()).decode()


def git_omgeving(ins: dict) -> dict[str, str]:
    """
    De omgeving van elk git-proces. Met een token: één http.extraheader voor de host van de remote, alleen in
    deze omgeving (GIT_CONFIG_COUNT, git 2.31+). Niets op schijf, niets in de URL. Nooit een wachtwoordvraag.
    """
    omgeving = {k: v for k, v in os.environ.items() if k != ins["token_variabele"]}
    omgeving["GIT_TERMINAL_PROMPT"] = "0"
    t = token(ins)
    delen = urlsplit(str(ins["remote_url"]))
    if t and delen.scheme == "https" and delen.netloc:
        omgeving.update(GIT_CONFIG_COUNT="1",
                        GIT_CONFIG_KEY_0=f"http.https://{delen.netloc}/.extraheader",
                        GIT_CONFIG_VALUE_0=f"AUTHORIZATION: basic {_basic(t)}")
    return omgeving


def stap_omgeving(ins: dict, data: Path) -> dict[str, str]:
    """De omgeving van een stap: zonder token en zonder git-instellingen, met de datamap."""
    omgeving = {k: v for k, v in os.environ.items()
                if k != ins["token_variabele"] and not k.startswith("GIT_CONFIG_") and k not in WEG_UIT_STAPPEN}
    omgeving.update(VASTGOED_DATA=str(data), PYTHONIOENCODING="utf-8", PYTHONUNBUFFERED="1")
    return omgeving


def test_omgeving(ins: dict) -> dict[str, str]:
    """De omgeving van lint en tests: als een stap, maar zonder VASTGOED_DATA/-REGISTER (nooit de echte data)."""
    omgeving = stap_omgeving(ins, Path("."))
    for k in ("VASTGOED_DATA", "VASTGOED_REGISTER", "VASTGOED_TMP"):
        omgeving.pop(k, None)
    return omgeving


# ------------------------------------------------------------------------------------------- processen
def git(args: list[str], cwd: Path | None, ins: dict) -> tuple[int, str]:
    try:
        p = subprocess.run(["git", *args], cwd=cwd, env=git_omgeving(ins), capture_output=True, text=True,
                           encoding="utf-8", errors="replace")
    except OSError as fout:
        return -1, f"git kon niet starten: {fout}"
    return p.returncode, zonder_geheim((p.stdout + p.stderr).strip(), ins)


def git_ok(args: list[str], cwd: Path | None, ins: dict, stap: str) -> str:
    code, uit = git(args, cwd, ins)
    if code != 0:
        raise NachtFout(stap, f"git {args[0]} gaf exitcode {code}: {_laatste(uit)}")
    return uit


def draai(argv: list[str], cwd: Path, omgeving: dict[str, str], ins: dict) -> tuple[int, list[str]]:
    """Een Python-proces; elke regel gaat meteen naar het scherm (de log van de dienst) en wordt bewaard."""
    regels: list[str] = []
    try:
        with subprocess.Popen([sys.executable, *argv], cwd=cwd, env=omgeving, stdout=subprocess.PIPE,
                              stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace") as proces:
            for regel in proces.stdout:
                regel = zonder_geheim(regel.rstrip("\r\n"), ins)
                print(f"    {regel}", flush=True)
                regels.append(regel)
    except OSError as fout:
        return -1, [f"FOUT: het proces kon niet starten: {fout}"]
    return proces.returncode, regels


def _laatste(tekst: str | list[str]) -> str:
    """De laatste FOUT-regel, anders de laatste niet-lege regel."""
    regels = [r.strip() for r in (tekst.splitlines() if isinstance(tekst, str) else tekst) if r.strip()]
    for regel in reversed(regels):
        if regel.startswith("FOUT") or "error" in regel.lower() or "rejected" in regel.lower():
            return regel
    return regels[-1] if regels else "(geen uitvoer)"


# ------------------------------------------------------------------------------------------------ slot
def neem_slot(pad: Path):
    """Een besturingssysteemslot op nacht.lock: vervalt vanzelf als het proces stopt. None als het bezet is."""
    pad.parent.mkdir(parents=True, exist_ok=True)
    fh = open(pad, "a+")
    try:
        if os.name == "nt":
            import msvcrt
            fh.seek(0)
            msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        fh.close()
        return None
    return fh


def geef_slot(fh) -> None:
    try:
        if os.name == "nt":
            import msvcrt
            fh.seek(0)
            msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl
            fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
    finally:
        fh.close()


# -------------------------------------------------------------------------------------------- checkout
def controleer_plek(checkout: Path, ins: dict) -> None:
    """Nooit de werkmap van het team (de map van dit bestand) en nooit een worktree van een andere repository."""
    werkmap = BASE.resolve()
    if checkout == werkmap or werkmap in checkout.parents or checkout in werkmap.parents:
        raise NachtFout("checkout", f"nacht.checkout ({checkout}) valt samen met de werkmap {werkmap}; de "
                        "nachtrun werkt alleen in een eigen checkout.")
    if not checkout.exists():
        return
    if not (checkout / ".git").is_dir():
        if (checkout / ".git").exists():
            raise NachtFout("checkout", f"{checkout} is een worktree van een andere repository, geen eigen "
                            "checkout; de nachtrun raakt hem niet aan.")
        if any(checkout.iterdir()):
            raise NachtFout("checkout", f"{checkout} bestaat, is niet leeg en is geen git-checkout; de "
                            "nachtrun raakt hem niet aan.")


def naar_origin(checkout: Path, ins: dict) -> str:
    """Breng de checkout precies naar origin/<tak> (gekloond als hij er niet is). Geeft de SHA."""
    tak, url = ins["tak"], str(ins["remote_url"])
    controleer_plek(checkout, ins)
    if not (checkout / ".git").is_dir():
        checkout.parent.mkdir(parents=True, exist_ok=True)
        git_ok(["clone", "--branch", tak, url, str(checkout)], None, ins, "checkout")
    else:
        git_ok(["remote", "set-url", "origin", url], checkout, ins, "checkout")
        git_ok(["fetch", "origin", f"+refs/heads/{tak}:refs/remotes/origin/{tak}"], checkout, ins, "checkout")
    git_ok(["checkout", "-f", "-B", tak, f"origin/{tak}"], checkout, ins, "checkout")
    git_ok(["reset", "--hard", f"origin/{tak}"], checkout, ins, "checkout")
    git_ok(["clean", "-ffd"], checkout, ins, "checkout")  # zonder -x: genegeerde bestanden blijven
    sha = git_ok(["rev-parse", "HEAD"], checkout, ins, "checkout").strip()
    if sha != git_ok(["rev-parse", f"origin/{tak}"], checkout, ins, "checkout").strip():
        raise NachtFout("checkout", f"de checkout staat niet op origin/{tak}.")
    if git_ok(["status", "--porcelain"], checkout, ins, "checkout").strip():
        raise NachtFout("checkout", "de checkout is na reset en clean niet schoon.")
    return sha


# ----------------------------------------------------------------------------------------------- stappen
def lees_json(pad: Path) -> dict | None:
    try:
        r = json.loads(pad.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return r if isinstance(r, dict) else None


def _van_deze_nacht(r: dict | None, begin: datetime, sleutel: str) -> bool:
    try:
        return datetime.fromisoformat(r[sleutel]) >= begin.replace(microsecond=0)
    except (TypeError, KeyError, ValueError):
        return False


def stap(naam: str, argv: list[str], checkout: Path, ins: dict, data: Path) -> tuple[int, list[str]]:
    print(f"\n=== Stap {naam} ===", flush=True)
    t0 = time.monotonic()
    code, regels = draai([str(checkout / naam), *argv], checkout, stap_omgeving(ins, data), ins)
    print(f"Stap {naam}: exitcode {code}, {time.monotonic() - t0:.1f} s".replace(".", ","), flush=True)
    return code, regels


GEBOUWD_UIT = "output/proefresultaat_20_nederland.csv"  # zijn kolom 'bron' noemt bag_nl_<datum>.sqlite
GEBOUWD_RE = re.compile(r"bag_nl_(\d{4}-\d{2}-\d{2})\.sqlite")


def gebouwd_in_git(checkout: Path) -> str | None:
    """
    De datum van de GeoPackage waaruit de gepubliceerde werklijst is gebouwd, uit de checkout (VA-77).
    Op GitHub Actions is de datamap elke nacht leeg; zonder deze datum zou gpkg_ophalen.py elke nacht de
    hele GeoPackage opnieuw binnenhalen. Geen bestand of geen datum: None (dan beslist alleen de schijf).
    """
    pad = checkout / GEBOUWD_UIT
    if not pad.is_file():
        return None
    with open(pad, encoding="utf-8-sig", newline="") as fh:
        datums = {m.group(1) for r in csv.DictReader(fh, delimiter=";") if (m := GEBOUWD_RE.search(r.get("bron") or ""))}
    return max(datums) if datums else None


def gezien_in_git(checkout: Path) -> str | None:
    """
    'JJJJ-MM-DD/bytes' van de GeoPackage in de feed die de laatste gepubliceerde nacht verwerkte, uit zijn
    statusbestand (gpkg_ophalen.py --gezien). Gepubliceerd betekent: de maand is eruit gebouwd, of hij bleek niet nieuwer.
    Zijn datum kan later zijn dan die in het bestand zelf (gebouwd_in_git); zonder deze zou dezelfde GeoPackage elke nacht
    opnieuw binnenkomen.
    """
    g = (lees_json(checkout / STATUS) or {}).get("geopackage")
    if not isinstance(g, dict):
        return None
    gezien = f"{g.get('feed_datum')}/{g.get('feed_lengte')}"
    return gezien if re.fullmatch(r"\d{4}-\d{2}-\d{2}/\d+", gezien) else None


def stappen(checkout: Path, ins: dict, data: Path, p: dict[str, Path]) -> dict:
    """VA-72, VA-73 en VA-75. Geeft wat ze vonden; NachtFout bij de eerste stap die de nacht stopt."""
    uit: dict = {"waarschuwingen": []}
    begin = datetime.now(timezone.utc)
    gebouwd, gezien = gebouwd_in_git(checkout), gezien_in_git(checkout)
    code, regels = stap(STAP_GPKG, ["--bron", str(p["bron"]), "--resultaat", str(p["gpkg_resultaat"]),
                                    "--labelsleutel", str(data),
                                    *(["--gebouwd", gebouwd] if gebouwd else []),
                                    *(["--gezien", gezien] if gezien else [])], checkout, ins, data)
    gpkg = lees_json(p["gpkg_resultaat"])
    vast = code != 0 and _van_deze_nacht(gpkg, begin, "gecontroleerd_om") and gpkg.get("uitkomst") == VAST_DEEL
    if code != 0 and not vast:
        raise NachtFout(STAP_GPKG, f"exitcode {code}: {_laatste(regels)}")
    uit["gpkg"] = gpkg if code == 0 or vast else None
    uit["gpkg_geslaagd"] = code == 0
    if vast:
        deel = gpkg.get("deelbestand") or "het .deel-bestand"
        uit["waarschuwingen"].append({"bron": STAP_GPKG, "tekst": (
            f"LET OP: {deel} in {p['bron']} is compleet binnen, maar zijn last_change is niet nieuwer dan het "
            f"nieuwste bestand op schijf. Hij wordt deze maand niet opnieuw gedownload en niet verwijderd; de "
            f"maandrun is overgeslagen, de controle van de werklijst niet. Wat te doen: zie README, Nachtrun.")})
        uit["maand"] = {"uitkomst": "overgeslagen", "melding": "Overgeslagen: het .deel-bestand haalde de "
                        "last_change-toets niet (zie waarschuwingen)."}
    else:
        code, regels = stap(STAP_MAAND, ["--bron", str(p["bron"]), "--data", str(data),
                                         "--resultaat", str(p["maand_resultaat"])], checkout, ins, data)
        if code != 0:
            raise NachtFout(STAP_MAAND, f"exitcode {code}: {_laatste(regels)}")
        uit["maand"] = lees_json(p["maand_resultaat"]) or {}
        for w in uit["maand"].get("waarschuwingen") or []:
            uit["waarschuwingen"].append({"bron": f"{STAP_MAAND} ({w.get('stap')})", "tekst": w.get("tekst")})
    code, regels = stap(STAP_CONTROLE, ["--resultaat", str(p["controle_resultaat"]), "--basis", str(p["basis"]),
                                        "--snapshots", str(data)], checkout, ins, data)
    if code != 0:
        raise NachtFout(STAP_CONTROLE, f"exitcode {code}: {_laatste(regels)}")
    controle = lees_json(p["controle_resultaat"])
    if not _van_deze_nacht(controle, begin, "gecontroleerd_om"):
        raise NachtFout(STAP_CONTROLE, f"exitcode 0, maar {p['controle_resultaat'].name} is niet van deze nacht.")
    uit["controle"] = controle
    if controle.get("waarschuwing"):
        uit["waarschuwingen"].append({"bron": STAP_CONTROLE, "tekst": f"LET OP: {controle['waarschuwing']}"})
    return uit


def _relatief(pad: str | None, checkout: Path) -> str | None:
    if not pad:
        return None
    try:
        return Path(pad).resolve().relative_to(checkout.resolve()).as_posix()
    except ValueError:
        return None


def status(vorige: dict | None, uit: dict, nacht: str, nu: str, checkout: Path) -> dict:
    """Het statusbestand: wanneer elke controle het laatst slaagde, wat ze vonden, en de waarschuwingen."""
    vorige = vorige or {}
    gpkg, maand, controle = uit.get("gpkg") or {}, uit.get("maand") or {}, uit["controle"]
    vorige_gpkg = vorige.get("geopackage") or {}
    s = {
        "nacht": nacht,
        "bijgewerkt_om": nu,
        "geopackage": {
            "laatst_geslaagd_om": gpkg.get("gecontroleerd_om") if uit.get("gpkg_geslaagd")
            else vorige_gpkg.get("laatst_geslaagd_om"),
            "uitkomst": gpkg.get("uitkomst"), "melding": gpkg.get("melding"),
            "feed_datum": gpkg.get("feed_datum"), "feed_lengte": gpkg.get("feed_lengte"),
            "nieuwste_op_schijf": gpkg.get("nieuwste_op_schijf"),
        },
        "werklijstcontrole": {
            "laatst_geslaagd_om": controle.get("gecontroleerd_om"),
            "uitkomst": controle.get("uitkomst"), "melding": controle.get("melding"),
            "werklijst": controle.get("werklijst"), "panden": controle.get("panden"),
            "gecontroleerd": controle.get("gecontroleerd"), "niet_gecontroleerd": controle.get("niet_gecontroleerd"),
            "verschillen_per_soort": controle.get("verschillen_per_soort"),
            "bestand": _relatief(controle.get("bestand"), checkout),
        },
        "maandrun": {"uitkomst": maand.get("uitkomst"), "melding": maand.get("melding"),
                     "werklijst": maand.get("werklijst") if maand.get("uitkomst") == "gebouwd" else None},
        # De dekking (VA-14) van de laatst gebouwde maand; op een nacht zonder maandrun blijft de vorige staan.
        "dekking": maand.get("dekking") if maand.get("dekking") else vorige.get("dekking"),
        "waarschuwingen": uit["waarschuwingen"],
    }
    return s


def te_publiceren(checkout: Path, uit: dict) -> list[str]:
    """De bestanden die gestaged mogen worden, bij naam: PUBLICEREN, de werklijst van de maand, VA-75's bestand."""
    namen = list(PUBLICEREN)
    maand = uit.get("maand") or {}
    if maand.get("uitkomst") == "gebouwd" and maand.get("werklijst"):
        namen.append(f"output/{maand['werklijst']}")
    eigen = _relatief(uit["controle"].get("bestand"), checkout)
    if eigen:
        namen.append(eigen)
    return [n for n in namen if not n.startswith(NOOIT)]


def groen(checkout: Path, ins: dict) -> None:
    """py_compile en de hele testsuite in de checkout; NachtFout als een van beide rood is."""
    bestanden = sorted(str(p.relative_to(checkout)) for patroon in ("*.py", "bronnen/*.py", "tests/*.py")
                       for p in checkout.glob(patroon))
    omgeving = test_omgeving(ins)
    code, regels = draai(["-m", "py_compile", *bestanden], checkout, omgeving, ins)
    if code != 0:
        raise NachtFout("py_compile", f"exitcode {code}: {_laatste(regels)}")
    print("\n=== Tests ===", flush=True)
    code, regels = draai(["-m", "unittest", "discover", "tests"], checkout, omgeving, ins)
    if code != 0:
        raise NachtFout("tests", f"exitcode {code}: {_laatste(regels)}")


def publiceer(checkout: Path, ins: dict, namen: list[str], nacht: str, basis_sha: str) -> str:
    """Stage alleen 'namen', één commit, push zonder force. Verschoven als origin intussen bewoog."""
    bestaand = [n for n in namen if (checkout / n).is_file()]
    git_ok(["add", "--", *bestaand], checkout, ins, "commit")
    gestaged = git_ok(["diff", "--cached", "--name-only"], checkout, ins, "commit").split()
    vreemd = sorted(set(gestaged) - set(namen))
    if vreemd:
        raise NachtFout("commit", f"onverwachte bestanden gestaged: {', '.join(vreemd)}.")
    if not gestaged:
        raise NachtFout("commit", "er is niets te publiceren (zelfs het statusbestand is gelijk).")
    git_ok(["-c", f"user.name={ins['git_naam']}", "-c", f"user.email={ins['git_email']}",
            "commit", "--no-verify", "-m", BOODSCHAP.format(nacht=nacht)], checkout, ins, "commit")
    sha = git_ok(["rev-parse", "HEAD"], checkout, ins, "commit").strip()
    code, uitvoer = git(["push", "origin", f"HEAD:refs/heads/{ins['tak']}"], checkout, ins)
    if code == 0:
        return sha
    # Geweigerd: is origin/<tak> verschoven? Dan begint de nacht één keer opnieuw.
    git_ok(["fetch", "origin", f"+refs/heads/{ins['tak']}:refs/remotes/origin/{ins['tak']}"], checkout, ins, "push")
    nu = git_ok(["rev-parse", f"origin/{ins['tak']}"], checkout, ins, "push").strip()
    if nu != basis_sha:
        raise Verschoven(f"origin/{ins['tak']} is verschoven ({basis_sha[:7]} -> {nu[:7]}): {_laatste(uitvoer)}")
    raise NachtFout("push", f"git push gaf exitcode {code}: {_laatste(uitvoer)}")


# ------------------------------------------------------------------------------------------------- log
def log(pad: Path, regel: str, ins: dict) -> None:
    moment = naar_amsterdam(datetime.now(timezone.utc)).strftime("%Y-%m-%d %H:%M:%S")
    pad.parent.mkdir(parents=True, exist_ok=True)
    with open(pad, "a", encoding="utf-8") as fh:
        fh.write(zonder_geheim(f"{moment} {regel}", ins).replace("\n", " ") + "\n")


# ------------------------------------------------------------------------------------------------ nacht
def nacht(ins: dict) -> int:
    data, checkout = Path(ins["data_map"]), Path(ins["checkout"])
    p = paden(data)
    slot = neem_slot(p["slot"])
    if slot is None:
        print(f"Er draait al een nachtrun (slot {p['slot']} is bezet). Deze start doet niets.", file=sys.stderr)
        return 2
    try:
        return _nacht(ins, data, checkout, p)
    finally:
        geef_slot(slot)


def _nacht(ins: dict, data: Path, checkout: Path, p: dict[str, Path]) -> int:
    begin = time.monotonic()
    nacht_ = naar_amsterdam(datetime.now(timezone.utc)).date().isoformat()
    for poging in (1, 2):
        try:
            if poging == 2:
                print("\norigin is verschoven: de nacht begint één keer opnieuw vanaf de nieuwe stand.", flush=True)
            basis_sha = naar_origin(checkout, ins)
            print(f"Checkout {checkout} staat op origin/{ins['tak']} ({basis_sha[:7]}).", flush=True)
            uit = stappen(checkout, ins, data, p)
            nu = naar_amsterdam(datetime.now(timezone.utc)).isoformat(timespec="seconds")
            st = status(lees_json(checkout / STATUS), uit, nacht_, nu, checkout)
            (checkout / STATUS).write_text(json.dumps(st, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            groen(checkout, ins)
            sha = publiceer(checkout, ins, te_publiceren(checkout, uit), nacht_, basis_sha)
        except Verschoven as fout:
            if poging == 1:
                log(p["log"], f"LET OP stap push: {fout}. Eén nieuwe poging vanaf de nieuwe origin.", ins)
                continue
            return _fout(p, ins, "push", f"opnieuw geweigerd, {fout}. Deze nacht is niets gepubliceerd.")
        except NachtFout as fout:
            return _fout(p, ins, fout.stap, str(fout))
        except Exception as fout:  # noqa: BLE001 - een onverwachte fout hoort ook in het logboek
            return _fout(p, ins, "nachtrun", f"onverwachte fout {type(fout).__name__}: {fout}")
        for w in uit["waarschuwingen"]:
            log(p["log"], f"LET OP {w['bron']}: {w['tekst'].removeprefix('LET OP: ')}", ins)
        controle = uit["controle"]
        regel = (f"OK gepubliceerd {sha[:7]}: GeoPackage {(uit.get('gpkg') or {}).get('uitkomst')}, maandrun "
                 f"{(uit.get('maand') or {}).get('uitkomst')}, werklijst {controle.get('gecontroleerd')} van "
                 f"{controle.get('panden')} panden gecontroleerd; {time.monotonic() - begin:.0f} s.")
        log(p["log"], regel, ins)
        print(f"\n{regel}")
        return 0
    return 1  # niet bereikbaar: poging 2 eindigt altijd hierboven


def _fout(p: dict[str, Path], ins: dict, stap_: str, reden: str) -> int:
    regel = f"FOUT stap {stap_}: {reden} Niets gepubliceerd."
    log(p["log"], regel, ins)
    print(f"\n{zonder_geheim(regel, ins)}", file=sys.stderr)
    return 1


def main(argv: list[str] | None = None) -> int:
    for stroom in (sys.stdout, sys.stderr):
        if hasattr(stroom, "reconfigure"):
            stroom.reconfigure(errors="replace")
    parser = argparse.ArgumentParser(description="De nachtrun: VA-72, VA-73, VA-75 en publiceren (VA-74).")
    parser.add_argument("--checkout", type=Path, help="de eigen checkout (standaard nacht.checkout)")
    parser.add_argument("--data", type=Path, help="de datamap (standaard nacht.data_map)")
    parser.add_argument("--remote", help="de git-URL van origin (standaard nacht.remote_url)")
    args = parser.parse_args(argv)
    try:
        ins = instellingen(load_config())
    except NachtFout as fout:
        print(f"FOUT: {fout} Niets gedaan.", file=sys.stderr)
        return 1
    if args.checkout:
        ins["checkout"] = args.checkout.resolve()
    if args.data:
        ins["data_map"] = args.data.resolve()
    if args.remote:
        ins["remote_url"] = args.remote
    return nacht(ins)


if __name__ == "__main__":
    raise SystemExit(main())
