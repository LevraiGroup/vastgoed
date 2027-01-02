"""
KVK voor elke winkel en elk kantoor op de werklijst, vanzelf (Ayman 2027-01-02: leegstand zonder handwerk).

Staat er op geen enkel adres van zo'n pand een bedrijf ingeschreven, dan is dat een aanwijzing voor leegstand
(leegstand.py). Zoeken bij KVK kost niets per vraag (config.yaml, betaalde_bronnen.kvk: gratis), maar gaat wel door de
ene bewaker heen (betaald.Bewaker): één weg naar buiten, en het antwoord wordt bewaard zoals bij de KVK-knop.

- Alleen panden van de nieuwste werklijst met een winkel- of kantoorfunctie, in de volgorde van de lijst.
- Een bewaard antwoord geldt VERS_DAGEN dagen; daarna wordt het opnieuw gevraagd.
- Alleen met de productieomgeving van KVK. De testomgeving geeft verzonnen bedrijven: dan doet deze module niets.
- Is de bron niet langer gratis, dan doet hij ook niets: dit mag nooit vanzelf geld kosten.
- Een mislukte vraag wordt diezelfde dag niet herhaald en staat daarna achteraan, zodat één adres dat KVK afkeurt de
  rest nooit ophoudt. Mislukt het STIL_NA keer achter elkaar, of is de opslag er niet, dan ligt de controle stil tot de
  volgende dag.
- `meld()` zet alleen in een wachtrij; GET /api/top wacht nooit op KVK. Eén achtergronddraad vraagt, één tegelijk.

Alleen de standaardbibliotheek.
"""
from __future__ import annotations

import queue
import threading
import time
from datetime import datetime

import betaald
from bronnen import kvk

BRON = kvk.NAAM
VERS_DAGEN = 30
STIL_NA = 3


class Controle:
    """De wachtrij en de draad. `start=False` (tests): geen draad; `werk_af()` doet de wachtrij in de aanroepende draad."""

    def __init__(self, bewaker: betaald.Bewaker, omgeving: dict[str, str], klok=time.time, log=print, start: bool = True):
        self.bewaker = bewaker
        self.klok = klok
        self.log = log
        self.reden = self._waarom_niet(omgeving)
        self._rij: queue.Queue[str] = queue.Queue()
        self._slot = threading.Lock()
        self._in_rij: set[str] = set()
        self._stil_dag = ""
        self._mislukt: dict[str, str] = {}   # pand -> dag van een mislukte vraag
        self._achtereen = ("", 0)   # (dag, mislukte vragen achter elkaar op die dag)
        if start and self.aan:
            threading.Thread(target=self._lus, name="kvk-controle", daemon=True).start()

    @property
    def aan(self) -> bool:
        return not self.reden

    def _waarom_niet(self, omgeving: dict[str, str]) -> str:
        prijs = self.bewaker.prijzen.get(BRON)
        if prijs is None:
            return "geen KVK-bron in config.yaml"
        if prijs.cent:
            return "KVK is niet gratis; vanzelf opzoeken gebeurt alleen gratis"
        if self.bewaker.grootboek.pad is None:
            return "geen vaste opslag"
        try:
            basis, _ = kvk.instellingen(omgeving)
        except kvk.KvkFout:
            return f"{kvk.VAR_SLEUTEL} niet gezet"
        return "" if basis == kvk.PRODUCTIE_BASIS else "KVK staat op de testomgeving"

    def _dag(self) -> str:
        return betaald.amsterdam(self.klok()).date().isoformat()

    def _vers(self, antwoord) -> bool:
        if not isinstance(antwoord, dict):
            return False
        try:
            return self.klok() - datetime.fromisoformat(str(antwoord.get("opgezocht"))).timestamp() < VERS_DAGEN * 86400
        except ValueError:
            return False

    def meld(self, ids: list[str], antwoorden: dict[str, dict]) -> None:
        """De winkels en kantoren van de werklijst; wie geen vers antwoord heeft, gaat in de wachtrij. Wacht nooit."""
        if not self.aan:
            return
        with self._slot:
            if self._stil_dag == self._dag():
                return
            for pid in sorted(ids, key=self._mislukt.__contains__):   # wie eerder mislukte, achteraan
                if (pid in self._in_rij or self._mislukt.get(pid) == self._dag()
                        or self._vers((antwoorden.get(pid) or {}).get(BRON))):
                    continue
                self._in_rij.add(pid)
                self._rij.put(pid)

    def _lus(self) -> None:
        while True:
            self._doe(self._rij.get())

    def werk_af(self) -> None:
        """Tests: de hele wachtrij in deze draad."""
        while True:
            try:
                pid = self._rij.get_nowait()
            except queue.Empty:
                return
            self._doe(pid)

    def _doe(self, pid: str) -> None:
        try:
            self._vraag(pid)
        except Exception as fout:  # noqa: BLE001 - de draad blijft leven; de server ook
            self._mislukt[pid] = self._dag()
            self.log(f"KVK-CONTROLE: {pid} fout ({type(fout).__name__})")
        finally:
            with self._slot:
                self._in_rij.discard(pid)

    def _vraag(self, pid: str) -> None:
        with self._slot:
            if self._stil_dag == self._dag():
                return
        eerder = self.bewaker.antwoorden.haal(BRON, pid)
        if self._vers(eerder):   # net met de knop gevraagd
            return
        status, antwoord = self.bewaker.zoek(BRON, pid, opnieuw=eerder is not None)
        adressen = (antwoord.get("resultaat") or {}).get("adressen") if isinstance(antwoord.get("resultaat"), dict) else None
        fouten = [a for a in adressen or [] if a.get("fout")]
        if status == 200 and adressen and not fouten:
            self._mislukt.pop(pid, None)
            self._achtereen = ("", 0)
            self.log(f"KVK-CONTROLE: {pid} {sum(a['aantal'] for a in adressen)} inschrijvingen op {len(adressen)} adressen")
            return
        with self._slot:
            self._mislukt[pid] = self._dag()
            dag, n = self._achtereen
            self._achtereen = (self._dag(), n + 1 if dag == self._dag() else 1)
            if status in (429, 503) or self._achtereen[1] >= STIL_NA:   # de opslag, of KVK zelf
                self._stil_dag = self._dag()
        self.log(f"KVK-CONTROLE MISLUKT: {pid} HTTP {status}; "
                 + ("vandaag niets meer" if self._stil_dag == self._dag() else "morgen opnieuw"))
