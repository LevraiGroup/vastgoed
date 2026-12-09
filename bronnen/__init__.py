"""
Levrai Group - externe verrijkingsbronnen.

Actieve module(s):
  - energielabel : RVO EP-online          -> slecht_of_ontbrekend_energielabel (+2)

Betaald, per pand via de knop en alleen door betaald.py (nooit in bulk, geen score): kvk (VA-55/56)
koopsom (Kadaster, VA-59) en eigenaar (Kadaster Objectinformatie, per adres; Ayman 12-07, 12-09).

Contract per module:
  NAAM: str
  beschikbaar(cfg) -> tuple[bool, str]      # (bruikbaar?, uitleg)
  verrijk(kandidaten, cfg) -> dict[str, dict]   # bag_pand_id -> velden om te mergen

De modules doen ALLE netwerkcalls; de scoring (selectie.py) leest alleen het
resultaat uit de cache data/verrijking_<woonplaats>.json. Zo blijft de dagelijkse
scoring snel en offline, net zoals ingest en scoring al gescheiden zijn.
"""
from . import energielabel

MODULES = {
    "energielabel": energielabel,
}
