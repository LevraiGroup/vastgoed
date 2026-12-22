"""
Kadaster Koopsom voor elke lead in de top 20, één keer, vanzelf (VA-114).

Sinds de criteria van december 2026 horen daar ook de kandidaten bij die een plaats in de top hebben maar nog "in
onderzoek" zijn (top20.py): hun eigendomsduur beslist of ze de 70 punten halen. De grenzen zijn dezelfde gebleven.

Ayman, 2026-12-10: "alleen voor de 20 kwalitatieve leads" en, na Rex's onderzoek (geen product van € 0,15; het
goedkoopste met een verkoopdatum is KadasterCheck Koopsom, € 0,45 per adres): "20 per dag, plafond €80".

- Komt een lead in de top 20 (top20.py) en heeft hij nog geen bewaard Koopsom-antwoord (VA-84), dan koopt deze
  module Koopsom voor zijn hoofdadres, door de ene bewaker heen (betaald.Bewaker: eerst reserveren, dicht bij
  twijfel, de € 80 per week voor alle betaalde bronnen samen). Het antwoord wordt bewaard zoals bij de knop, en
  daarna nooit opnieuw gekocht: de bewaker geeft een bewaard antwoord gratis terug.
- Nooit voor een lead buiten de top: vlak voor elke aankoop wordt gekeken of hij er nog in staat.
- Hoogstens 20 per dag volgt uit de top zelf (hoogstens werklijst.top_per_dag binnenkomsten per dag) en uit de
  regel hieronder (per lead hoogstens één poging per dag).
- Een mislukte aankoop (Kadaster gaf een fout) wordt niet bewaard en hoogstens één keer per Amsterdamse dag
  opnieuw geprobeerd. Of er vandaag al een betaalde poging was, staat in het grootboek (een post voor deze bron
  en dit pand met vandaag als datum), dus een herstart of deploy doet het niet nog eens. Een weigering zonder
  kosten (pand of hoofdadres onbekend, niet verstuurd) onthoudt de draad zelf tot de volgende dag.
- Is de week vol (HTTP 429 van de bewaker), dan wordt er die week niets meer gekocht, ook niet voor een andere
  lead; de lead blijft "nog niet verrijkt" en komt in de nieuwe week weer aan de beurt.
- Een fout die voor elke lead geldt (geen sleutel, geen grootboek, sleutel of bestedingsruimte door Kadaster
  geweigerd), zet de verrijking stil tot de volgende dag, met één logregel.
- GET /api/top wacht nooit op Kadaster: `meld()` zet alleen in een wachtrij; één achtergronddraad koopt, één
  tegelijk, met één logregel per aankoop (bron, pand, kosten; nooit een sleutel of een koopsom).

Alleen de standaardbibliotheek.
"""
from __future__ import annotations

import queue
import threading
import time
from datetime import datetime

import betaald

BRON = "kadaster_koopsom"   # bronnen.koopsom.NAAM
# Uitkomsten van Kadaster die niet aan de lead liggen: dan heeft een volgende lead dezelfde fout.
BRONBREED = ("sleutel_geweigerd", "limiet_kadaster")   # bronnen.koopsom.SLEUTEL en .LIMIET


class Verrijker:
    """
    De wachtrij en de draad. `bewaker` is betaald.Bewaker. `start=False` (tests): geen draad; `werk_af()` doet de
    wachtrij in de aanroepende draad leeg.
    """

    def __init__(self, bewaker: betaald.Bewaker, klok=time.time, log=print, start: bool = True):
        self.bewaker = bewaker
        self.klok = klok
        self.log = log
        self._rij: queue.Queue[str] = queue.Queue()
        self._slot = threading.Lock()
        self._in_rij: set[str] = set()
        self._top: set[str] = set()
        self._vol_week = ""        # de week waarin de bewaker 429 gaf: die week niets meer
        self._stil_dag = ""        # de dag waarop een bronbrede fout kwam: die dag niets meer
        self._stil_reden = "morgen"   # voor wacht(): 'uit' als het aan de instelling ligt (sleutel, prijs, opslag)
        self._mislukt: dict[str, str] = {}   # pand -> dag van een mislukte poging zonder grootboekpost (404, 422, 502)
        self._draad = None
        if start:
            self._draad = threading.Thread(target=self._lus, name="top20-verrijking", daemon=True)
            self._draad.start()

    # ------------------------------------------------------------------ status
    def _dag(self) -> str:
        return betaald.amsterdam(self.klok()).date().isoformat()

    def _week(self) -> str:
        return betaald.iso_week(self.klok())

    def verrijkt(self, pand_id: str) -> bool:
        """Is er een bewaard Koopsom-antwoord? Onleesbaar: False (de bewaker koopt dan ook niets)."""
        try:
            return self.bewaker.antwoorden.haal(BRON, pand_id) is not None
        except Exception:  # noqa: BLE001
            return False

    def wacht(self) -> str:
        """
        Waarom er nu niets wordt opgezocht: 'week' (weekplafond bereikt), 'uit' (geen sleutel, prijs of opslag op
        de server), 'morgen' (fout bij de bron) of ''.
        """
        with self._slot:
            return "week" if self._vol_week == self._week() else self._stil_reden if self._stil_dag == self._dag() else ""

    def vandaag_geprobeerd(self, pand_id: str) -> bool:
        """Staat er in het grootboek een post voor deze bron en dit pand van vandaag (Amsterdam)? Onleesbaar: ja."""
        g = self.bewaker.grootboek
        if g.pad is None:
            return True
        dag = self._dag()
        try:
            with g._slot:
                data = g._lees()
        except Exception:  # noqa: BLE001 - dicht bij twijfel
            return True
        for posten in data["weken"].values():
            for p in posten:
                if p.get("bron") != BRON or p.get("bag_pand_id") != pand_id:
                    continue
                try:
                    moment = datetime.fromisoformat(str(p.get("tijd"))).timestamp()
                except ValueError:
                    return True
                if betaald.amsterdam(moment).date().isoformat() == dag:
                    return True
        return False

    # ------------------------------------------------------------------ van de top
    def meld(self, ids: list[str], verrijkt: set[str]) -> None:
        """
        De top na een bijwerking (top20.Top.stand), in volgorde. Wie nog niet verrijkt is, gaat in de wachtrij
        (één keer tegelijk). Wacht nooit op het netwerk.
        """
        with self._slot:
            self._top = set(ids)
            if self._vol_week == self._week() or self._stil_dag == self._dag():
                return
            for pid in ids:
                if pid in verrijkt or pid in self._in_rij:
                    continue
                self._in_rij.add(pid)
                self._rij.put(pid)

    # ------------------------------------------------------------------ kopen
    def _lus(self) -> None:
        while True:
            pid = self._rij.get()
            try:
                self._koop(pid)
            except Exception as fout:  # noqa: BLE001 - de draad blijft leven; de server ook
                self.log(f"TOP20 VERRIJKING: {pid} fout ({type(fout).__name__})")
            finally:
                with self._slot:
                    self._in_rij.discard(pid)

    def werk_af(self) -> None:
        """Tests: de hele wachtrij in deze draad."""
        while True:
            try:
                pid = self._rij.get_nowait()
            except queue.Empty:
                return
            try:
                self._koop(pid)
            finally:
                with self._slot:
                    self._in_rij.discard(pid)

    def _koop(self, pid: str) -> None:
        with self._slot:
            if pid not in self._top:   # criterium 4: alleen wie nu in de top staat
                return
            if self._vol_week == self._week() or self._stil_dag == self._dag():
                return
        if self._mislukt.get(pid) == self._dag() or self.verrijkt(pid) or self.vandaag_geprobeerd(pid):
            return
        status, antwoord = self.bewaker.zoek(BRON, pid)
        kosten = antwoord.get("kosten_cent", 0)
        if status == 200 and antwoord.get("onthouden"):
            return   # al bewaard (bijv. net met de knop gekocht): niets betaald
        if status == 429:
            with self._slot:
                self._vol_week = antwoord.get("week") or self._week()
            self.log(f"TOP20 VERRIJKING: weekplafond bereikt in {self._vol_week}; tot de nieuwe week wordt "
                     "niets meer gekocht")
            return
        resultaat = antwoord.get("resultaat") if isinstance(antwoord.get("resultaat"), dict) else {}
        uitkomst = resultaat.get("status", "")
        if status == 200 and not resultaat.get("fout"):
            self.log(f"TOP20 VERRIJKT: {BRON} {pid} gekocht ({kosten} cent): {uitkomst}")
            return
        with self._slot:
            self._mislukt[pid] = self._dag()
        self.log(f"TOP20 VERRIJKING MISLUKT: {BRON} {pid} HTTP {status}, {uitkomst or 'geen uitkomst'} "
                 f"({kosten} cent); morgen opnieuw")
        if status in (503, 500) or uitkomst in BRONBREED:   # geldt voor elke lead: vandaag niets meer
            with self._slot:
                self._stil_dag = self._dag()
                self._stil_reden = "uit" if status == 503 else "morgen"
            self.log("TOP20 VERRIJKING: tot morgen stil, de fout geldt voor elke lead")
