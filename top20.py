"""
De top 20 op de server (VA-112): één gedeelde lijst van hoogstens 20 leads waar Levrai eerst aan werkt.

Levrai, aangescherpte acquisitiecriteria (december 2026), deel 7: "Uitsluitend leads vanaf 70 punten aanleveren." De
werklijst bevat kandidaten (vanaf drempels.score_min_voor_werklijst); zonder de eigendomsduur haalt bijna geen pand
de 70. Daarom:

- Een kandidaat neemt eerst een plaats in als "in onderzoek": de pagina toont hem niet, topverrijking.py haalt zijn
  laatste verkoop op bij het Kadaster (VA-114, dezelfde grenzen als voorheen: hoogstens top_per_dag per dag, en het
  weekplafond van betaald.py).
- Komt hij daarmee op drempels.score_min_aanleveren of hoger, dan is hij een lead en staat hij op de pagina. Een
  kandidaat die er zonder Kadaster al is, staat er meteen.
- Blijft hij eronder, dan valt hij af en komt hij niet terug; zijn plaats is voor de volgende kandidaat.
- Verandert de puntentelling (score.formule in config.yaml), dan begint de top opnieuw: wat er onder de oude
  telling in stond en niet bewaard of verborgen was, gaat eruit. De teller van de dag loopt door.

Ayman, 2026-12-10: "max 20 kwalitatieve leads per dag" en "20 leads bovenaan, en pas weg 1 wanneer het wel/niet
bewaard of verbegd word". Nova's lezingen N1-N4 en N7 (BACKLOG.md, "Top 20 en verrijking"):

- De kandidaten zijn de leads van de nieuwste werklijst (output/werklijst_<gebied>_<JJJJ-MM>.csv), leadscore
  minstens drempels.score_min_voor_werklijst, beste leadscore eerst, bij gelijke score de volgorde van de
  werklijst zelf (VA-32).
- Doorschuiven (2026-12-22): een pand staat door het register maar in één werklijst. Wie daar aan het eind van de
  maand nog niet was onderzocht, zou dus nooit meer aan de beurt komen. Is de nieuwste werklijst op, dan volgen
  daarom de oudere, de jongste eerst, tot en met score.formule_vanaf (een lijst van een andere puntentelling telt niet
  mee): alleen panden zonder bewaard Kadaster-antwoord en zonder stand (bewaard of verborgen, ook verlopen).
- Een lead gaat alleen uit de top als hij bewaard of verborgen is (de gedeelde stand in bewaard.py). Een betere
  lead die later binnenkomt, duwt er geen uit.
- Komt er een plaats vrij, dan schuift de volgende onbehandelde lead op, tenzij er vandaag (Amsterdamse dag, de
  eerste vulling meegeteld) al werklijst.top_per_dag leads zijn binnengekomen; dan blijft de plaats leeg tot morgen.
  Een Bewaar of Verberg ongedaan maken geeft een binnenkomst van die dag niet terug.
- Een verborgen lead waarvan de werklijst.verberg_dagen (VA-97) voorbij zijn, is weer onbehandeld (N4), ook als
  de browser zijn stand nog niet heeft gewist.
- Een lead in de top blijft er bij een nieuwe maandrun in tot hij behandeld is (N7, Q42); wat hij bij binnenkomst
  had (adres, score, klasse), staat in het bestand, zodat hij te tonen blijft als hij niet meer in de werklijst staat.
- Binnen de top is de volgorde de huidige leadscore (N6), bij gelijke score de volgorde van de werklijst.
- Een lead die binnenkomt, krijgt vanzelf Kadaster Koopsom (VA-114, topverrijking.py, in de achtergrond); per
  lead zegt `verrijkt` of er een bewaard Koopsom-antwoord is ("nog niet verrijkt" op de pagina als dat niet zo is).
- De huidige leadscore telt een bewaard Kadaster-antwoord mee (VA-111, eigendom.py): ook "best eerst" bij het
  vullen gebruikt hem. Is het bestand met antwoorden onleesbaar, dan telt eigendom als onbekend (0 punten, de
  v1.1-regel) en zegt het log dat.
- Een bewaard KVK-antwoord telt op dezelfde manier mee als leegstand van een winkel of kantoor (leegstand.py,
  2027-01-02); kvk_controle.py zoekt het vanzelf op voor de hele werklijst.

De top wordt bijgewerkt wanneer iemand hem opvraagt (GET /api/top in serve.py), onder één slot, en het bestand
wordt alleen geschreven als er iets veranderde. Het bestand staat op blijvende opslag, nooit in de app-map:

    VASTGOED_TOP                pad naar het JSON-bestand; anders
    RAILWAY_VOLUME_MOUNT_PATH   de map van het Railway-volume, met top20.json erin

Vorm op schijf:

    {"versie": 1, "formule": "levrai-2026-12", "dag": "2026-12-10", "binnen_vandaag": 20,
     "top": [{"id": "<bag_pand_id>", "binnen": "2026-12-10", "lead": {"leadscore": 70, "klasse": "A", ...}}]}

Alleen de standaardbibliotheek (en pyyaml, al een afhankelijkheid, voor config.yaml).
"""
from __future__ import annotations

import csv
import json
import os
import re
import threading
import time
from datetime import datetime
from pathlib import Path

import betaald  # amsterdam(): de Amsterdamse kloktijd zonder tijdzonedatabase
import bewaard
import eigendom
import leegstand

VAR_TOP = "VASTGOED_TOP"
VAR_VOLUME = "RAILWAY_VOLUME_MOUNT_PATH"
BESTAND = "top20.json"
VERSIE = 1
PAND_ID = re.compile(r"[0-9]{16}")
MAAND = re.compile(r"\d{4}-(0[1-9]|1[0-2])")
WERKLIJST_NAAM = re.compile(r"werklijst_(?P<gebied>[a-z0-9]+)_(?P<maand>\d{4}-\d{2})\.csv")
LANDELIJK = "nederland"   # nederland.SLUG; niet geïmporteerd, zodat de server de pijplijn niet laadt
# Wat een lead bij binnenkomst meeneemt, zodat hij te tonen blijft na een nieuwe maandrun (criterium 5).
LEADVELDEN = ("leadscore", "klasse", "hoofdadres", "woonplaats", "bag_viewer_url", "datapeildatum",
              "betrouwbaarheid", "onbekende_criteria")   # de laatste twee: VA-111 rekent ermee


class Fout(RuntimeError):
    """De top is nu niet te bepalen (config, werklijst of opslag); er is niets geschreven."""


def opslag_pad(omgeving: dict[str, str], verboden: Path) -> tuple[Path | None, str]:
    """Het pad van het bestand, of None met de reden. Een pad in de app-map (`verboden`) telt niet."""
    ruw = omgeving.get(VAR_TOP, "").strip()
    if not ruw:
        volume = omgeving.get(VAR_VOLUME, "").strip()
        if not volume:
            return None, f"{VAR_TOP} en {VAR_VOLUME} niet gezet; er is geen top 20"
        ruw = str(Path(volume) / BESTAND)
    pad = Path(ruw).resolve()
    if pad == verboden.resolve() or verboden.resolve() in pad.parents:
        return None, f"{pad} ligt in de app-map, die bij elke deploy wordt vervangen; er is geen top 20"
    return pad, ""


# ------------------------------------------------------------------------------ instellingen
def _heel(blok: dict, sleutel: str, naam: str) -> int:
    if not isinstance(blok, dict) or sleutel not in blok:
        raise Fout(f"config.yaml: {naam} ontbreekt")
    w = blok[sleutel]
    if isinstance(w, bool) or not isinstance(w, int) or w < 1:
        raise Fout(f"config.yaml: {naam} is {w!r}, geen positief geheel getal")
    return w


def instellingen(cfg) -> dict:
    """De vijf getallen, de puntentelling en het gebied uit config.yaml, kaal gelezen: wat ontbreekt, noemt de sleutel (LESSONS 11-11)."""
    if not isinstance(cfg, dict):
        raise Fout("config.yaml is geen blok")
    w, d = cfg.get("werklijst"), cfg.get("drempels")
    uit = {
        "grootte": _heel(w, "top_grootte", "werklijst.top_grootte"),
        "per_dag": _heel(w, "top_per_dag", "werklijst.top_per_dag"),
        "verberg_dagen": _heel(w, "verberg_dagen", "werklijst.verberg_dagen"),
        "drempel": _heel(d, "score_min_voor_werklijst", "drempels.score_min_voor_werklijst"),
        "aanleveren": _heel(d, "score_min_aanleveren", "drempels.score_min_aanleveren"),
        "formule": str((cfg.get("score") or {}).get("formule") or ""),
        "formule_vanaf": str((cfg.get("score") or {}).get("formule_vanaf") or ""),   # leeg: alleen de nieuwste werklijst
    }
    if uit["formule_vanaf"] and not MAAND.fullmatch(uit["formule_vanaf"]):
        raise Fout(f"config.yaml: score.formule_vanaf is {uit['formule_vanaf']!r}, geen JJJJ-MM")
    gebied = cfg.get("doelgebied") or {}
    if gebied.get("nederland"):
        uit["gebied"] = LANDELIJK
    else:
        steden = gebied.get("steden") or gebied.get("provincies") or []
        if not steden or not isinstance(steden[0], str):
            raise Fout("config.yaml: doelgebied noemt geen gebied")
        uit["gebied"] = re.sub(r"['\- ().]", "", steden[0].lower())   # gebieden.slug()
    uit["score"] = {"score": cfg.get("score"), "klassen": cfg.get("klassen")}   # VA-111; eigendom.py leest ze kaal
    return uit


def lees_config(pad: Path) -> dict:
    try:
        import yaml  # al een afhankelijkheid (requirements.txt); hier pas geladen zodat de server altijd opkomt
        with open(pad, encoding="utf-8") as f:
            cfg = yaml.safe_load(f)
    except Exception as fout:  # noqa: BLE001 - een onleesbare config: geen top, de server blijft op
        raise Fout(f"{pad.name} niet te lezen ({type(fout).__name__})") from fout
    return instellingen(cfg)


# ------------------------------------------------------------------------------ werklijst
def werklijsten(output: Path, gebied: str, vanaf: str = "") -> list[tuple[str, Path]]:
    """(maand, pad) van de werklijsten van een gebied, de nieuwste eerst; de oudere alleen vanaf 'vanaf' (leeg: geen)."""
    alle = sorted(((m.group("maand"), p) for p in output.glob(f"werklijst_{gebied}_*.csv")
                   if (m := WERKLIJST_NAAM.fullmatch(p.name)) and m.group("gebied") == gebied), reverse=True)
    return alle[:1] + [(maand, p) for maand, p in alle[1:] if vanaf and maand >= vanaf]


def lees_werklijst(pad: Path) -> list[dict]:
    """De leads van één werklijst-CSV in de volgorde van het bestand, met leadscore als getal."""
    leads = []
    with open(pad, encoding="utf-8-sig", newline="") as f:
        for rij in csv.DictReader(f, delimiter=";"):
            pid = (rij.get("bag_pand_id") or "").strip()
            try:
                score = int(rij.get("leadscore") or "")
            except ValueError:
                continue   # een rij zonder score kan nooit "best eerst" staan; hij doet niet mee
            if not PAND_ID.fullmatch(pid):
                continue
            leads.append({"id": pid, "leadscore": score,
                          "gebruiksdoelen": rij.get("gebruiksdoelen") or "",   # winkel of kantoor: leegstand.py
                          **{k: (rij.get(k) or "") for k in LEADVELDEN if k != "leadscore"}})
    return leads


# ------------------------------------------------------------------------------ behandeld
def _tijd(tekst) -> float | None:
    if not isinstance(tekst, str):
        return None
    try:
        return datetime.fromisoformat(tekst.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def behandeld(waarde, nu: float, verberg_dagen: int) -> bool:
    """
    Bewaard, of verborgen en nog niet verlopen (VA-97). Een verborgen pand zonder bruikbare 'sinds' of met een
    'sinds' in de toekomst telt als verborgen: het dashboard laat zo'n pand vanaf nu tellen (VA-97), dus verlopen
    is het zeker niet.
    """
    if not isinstance(waarde, dict):
        return False
    if waarde.get("stand") == "bewaard":
        return True
    if waarde.get("stand") != "verborgen":
        return False
    sinds = _tijd(waarde.get("sinds"))
    if sinds is None or sinds > nu:
        return True
    return nu < sinds + verberg_dagen * 86400


def amsterdamse_dag(moment: float) -> str:
    return betaald.amsterdam(moment).date().isoformat()


# ------------------------------------------------------------------------------ de top
class Top:
    """
    De top 20: lezen, bijwerken en schrijven onder één slot. `bewaard_opslag` is de gedeelde stand van
    Bewaar en Verberg; `config` en `output` zijn config.yaml en de map met de werklijsten.
    """

    def __init__(self, pad: Path | None, bewaard_opslag: bewaard.Opslag, config: Path, output: Path,
                 klok=time.time, antwoorden=None, log=print):
        self.antwoorden = antwoorden   # betaald.Antwoorden (VA-84): de bewaarde Kadaster-antwoorden, voor VA-111
        self.verrijker = None          # topverrijking.Verrijker (VA-114): krijgt de top na elke bijwerking
        self.kvk = None                # kvk_controle.Controle: krijgt de winkels en kantoren van de werklijst
        self.log = log
        self.pad = pad
        self.bewaard = bewaard_opslag
        self.config = config
        self.output = output
        self.klok = klok
        self.reden = ""
        self._slot = threading.Lock()
        self._cache: dict = {}

    @property
    def aan(self) -> bool:
        return self.pad is not None and self.bewaard.aan

    # -------------------------------------------------------------- bestand
    def _lees(self) -> dict:
        if not self.pad.exists():
            if not self.pad.parent.is_dir():
                raise OSError(f"map {self.pad.parent} bestaat niet")
            return {"versie": VERSIE, "dag": "", "binnen_vandaag": 0, "top": []}
        data = json.loads(self.pad.read_text(encoding="utf-8"))
        if (not isinstance(data, dict) or data.get("versie") != VERSIE or not isinstance(data.get("top"), list)
                or not isinstance(data.get("dag"), str) or not isinstance(data.get("binnen_vandaag"), int)
                or not all(isinstance(r, dict) and PAND_ID.fullmatch(str(r.get("id"))) for r in data["top"])):
            raise ValueError("onbekende vorm of versie")   # nooit overschrijven wat we niet begrijpen
        return data

    def _schrijf(self, data: dict) -> None:
        tijdelijk = self.pad.with_name(self.pad.name + ".nieuw")
        with open(tijdelijk, "w", encoding="utf-8", newline="\n") as f:
            json.dump(data, f, ensure_ascii=False, separators=(",", ":"))
            f.flush()
            os.fsync(f.fileno())
        os.replace(tijdelijk, self.pad)

    def _werklijst(self, gebied: str, vanaf: str) -> tuple[list[dict], list[dict], str]:
        """
        De nieuwste werklijst, wat er uit oudere kan doorschuiven (de jongste eerst) en de nieuwste maand; gelezen bij
        een nieuw of gewijzigd bestand, anders uit het geheugen.
        """
        paden = werklijsten(self.output, gebied, vanaf)
        if not paden:
            return [], [], ""
        sleutel = tuple((str(p), p.stat().st_mtime_ns) for _, p in paden)
        if self._cache.get("sleutel") != sleutel:
            nieuwste, *ouder = (lees_werklijst(p) for _, p in paden)
            gezien = {l["id"] for l in nieuwste}
            over = []
            for lijst in ouder:   # per lijst de beste eerst; een pand telt één keer, met zijn nieuwste gegevens
                over += sorted((l for l in lijst if l["id"] not in gezien), key=lambda l: -l["leadscore"])
                gezien |= {l["id"] for l in lijst}
            ruimte = [l["id"] for l in nieuwste + over if leegstand.winkel_of_kantoor(l["gebruiksdoelen"])]
            self._cache = {"sleutel": sleutel, "leads": nieuwste, "ouder": over, "maand": paden[0][0], "ruimte": ruimte}
        return self._cache["leads"], self._cache["ouder"], self._cache["maand"]

    def _eigendom(self, nu: float, cfg: dict) -> tuple[dict, set[str], bool, dict, dict]:
        """
        VA-111: per pand met een gedateerd antwoord of Koopsom "geen verkoop" zijn eigendomsregel; en VA-114: de
        panden met een bewaard Koopsom-antwoord (verrijkt). Onleesbaar: geen regels, niemand verrijkt, een logregel, en
        False: wie al was afgevallen, is dan niet te herkennen, dus komt er even niemand bij. Daarna, uit dezelfde
        lezing, de leegstandregels uit KVK (leegstand.py) en alle antwoorden per pand.
        """
        if self.antwoorden is None or getattr(self.antwoorden, "pad", None) is None:
            return {}, set(), True, {}, {}
        try:
            panden = eigendom.per_pand(self.antwoorden)
            regels = eigendom.regels_uit(panden, amsterdamse_dag(nu), cfg)
            leeg = leegstand.kvk_regels(panden, set(self._cache.get("ruimte", ())), cfg)
        except Exception as fout:  # noqa: BLE001 - dan is eigendom onbekend, 0 punten: nooit geraden
            self.log(f"LET OP: bewaarde antwoorden niet te lezen voor de top 20 ({type(fout).__name__})", flush=True)
            return {}, set(), False, {}, {}
        return regels, {pid for pid, a in panden.items() if eigendom.GEEN_VERKOOP_BRON in a}, True, leeg, panden

    # -------------------------------------------------------------- bijwerken
    def stand(self) -> dict:
        """
        Werk de top bij voor dit moment en geef hem terug zoals /api/top hem stuurt. Fout als de config, de
        werklijst of een van beide bestanden niet te lezen is; dan is er niets geschreven.
        """
        if not self.aan:
            raise Fout(self.reden or "geen opslag")
        ins = lees_config(self.config)
        nu = self.klok()
        dag = amsterdamse_dag(nu)
        with self._slot:
            leads, ouder, maand = self._werklijst(ins["gebied"], ins["formule_vanaf"])
            regels, verrijkt, leesbaar, leeg, antwoorden = self._eigendom(nu, ins["score"])

            def huidig(lead: dict, pid: str) -> dict:   # de CSV-waarden plus een bewaard Kadaster-antwoord (VA-111)
                uit = eigendom.pas_toe(lead, regels[pid], ins["score"]) if pid in regels else dict(lead)
                return leegstand.pas_toe(uit, leeg[pid], ins["score"]) if pid in leeg else uit   # plus KVK

            rauw = {l["id"]: l for l in leads}   # wat de CSV zegt, zonder VA-111
            leads = [{**huidig(l, l["id"]), "id": l["id"]} for l in leads]
            stand_bewaard = self.bewaard.alles()
            data = self._lees()
            oud = json.dumps(data, sort_keys=True)
            if data["dag"] != dag:   # een nieuwe Amsterdamse dag: de teller begint opnieuw
                data["dag"], data["binnen_vandaag"] = dag, 0

            if data.get("formule", "") != ins["formule"]:   # een andere puntentelling: de top begint opnieuw
                data["formule"], data["top"] = ins["formule"], []

            def punten(lead: dict) -> int:
                return int(lead.get("leadscore") or 0)

            def afgevallen(pid: str, lead: dict) -> bool:   # het Kadaster heeft geantwoord en het is niet genoeg
                return pid in verrijkt and punten(lead) < ins["aanleveren"]

            def open_(pid: str) -> bool:
                return not behandeld(stand_bewaard.get(pid), nu, ins["verberg_dagen"])

            positie = {l["id"]: i for i, l in enumerate(leads)}
            per_id = {l["id"]: l for l in leads}
            # 1. Wie behandeld is, gaat eruit; de rest blijft, ook als hij niet meer in de werklijst staat (N7).
            top = [r for r in data["top"] if open_(r["id"])]
            # 2. De gegevens van wie nog in de werklijst staat, volgen de werklijst (N6: verrijking telt mee).
            for r in top:
                if r["id"] in rauw:
                    r["lead"] = {k: rauw[r["id"]][k] for k in LEADVELDEN}
            # 3. Wie na het Kadaster onder de aanlevergrens blijft, is geen lead en maakt plaats.
            top = [r for r in top if not afgevallen(r["id"], huidig(r["lead"], r["id"]))]
            # 4. Vrije plaatsen vullen, beste eerst, zolang de dag nog binnenkomsten heeft.
            in_top = {r["id"] for r in top}
            kandidaten = sorted((l for l in leads if l["leadscore"] >= ins["drempel"] and not afgevallen(l["id"], l)),
                                key=lambda l: (-l["leadscore"], positie[l["id"]])) if leesbaar else []
            if leesbaar:   # daarna wie in een eerdere maand niet aan de beurt kwam
                kandidaten += [l for l in ouder if l["leadscore"] >= ins["drempel"] and l["id"] not in verrijkt
                               and l["id"] not in stand_bewaard]
                rauw.update((l["id"], l) for l in ouder)
            for l in kandidaten:
                if len(top) >= ins["grootte"] or data["binnen_vandaag"] >= ins["per_dag"]:
                    break
                if l["id"] in in_top or not open_(l["id"]):
                    continue
                top.append({"id": l["id"], "binnen": dag, "lead": {k: rauw[l["id"]][k] for k in LEADVELDEN}})
                in_top.add(l["id"])
                data["binnen_vandaag"] += 1
            # 5. Volgorde: huidige leadscore, dan de werklijst, dan wie het eerst binnenkwam.
            volgorde = {r["id"]: i for i, r in enumerate(top)}
            nu_lead = {r["id"]: huidig(r["lead"], r["id"]) for r in top}
            top.sort(key=lambda r: (-int(nu_lead[r["id"]].get("leadscore") or 0),
                                    positie.get(r["id"], len(positie)), volgorde[r["id"]]))
            data["top"] = top
            if json.dumps(data, sort_keys=True) != oud:
                self._schrijf(data)
        if self.verrijker is not None:   # VA-114: kopen gebeurt in de achtergrond; dit wacht nooit op Kadaster
            try:
                self.verrijker.meld([r["id"] for r in top], verrijkt)
            except Exception as fout:  # noqa: BLE001 - de top komt toch
                self.log(f"LET OP: verrijking van de top 20 niet gemeld ({type(fout).__name__})", flush=True)
        if self.kvk is not None and leesbaar:   # ook dit wacht nooit
            try:
                self.kvk.meld(self._cache["ruimte"][:], antwoorden)
            except Exception as fout:  # noqa: BLE001 - de top komt toch
                self.log(f"LET OP: KVK-controle niet gemeld ({type(fout).__name__})", flush=True)
        in_beeld = [r for r in top if punten(nu_lead[r["id"]]) >= ins["aanleveren"]]
        return {
            "ids": [r["id"] for r in in_beeld],
            "top": [{"id": r["id"], "binnen": r["binnen"], "in_werklijst": r["id"] in per_id, **nu_lead[r["id"]],
                     "eigendom": regels.get(r["id"]),
                     "leegstand": leeg.get(r["id"]) if leegstand.telt(r["lead"]) else None,
                     "verrijkt": r["id"] in verrijkt} for r in in_beeld],
            "in_onderzoek": len(top) - len(in_beeld),
            # "" = loopt; anders waarom het nu stilligt (topverrijking.Verrijker.wacht, of 'uit' zonder verrijker)
            "onderzoek_wacht": self.verrijker.wacht() if self.verrijker is not None else "uit",
            "aanleveren": ins["aanleveren"],
            "nog_vandaag": max(0, ins["per_dag"] - data["binnen_vandaag"]),
            "binnen_vandaag": data["binnen_vandaag"],
            "grootte": ins["grootte"],
            "per_dag": ins["per_dag"],
            "dag": dag,
            "maand": maand,
        }
