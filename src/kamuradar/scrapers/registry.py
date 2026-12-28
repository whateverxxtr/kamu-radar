"""Scraper registry for all supported Turkish public job portals."""

from __future__ import annotations

from kamuradar.scrapers.base import BaseScraper
from kamuradar.scrapers.ilan_gov import IlanGovScraper
from kamuradar.scrapers.iskur import IskurScraper
from kamuradar.scrapers.kariyer_kapisi import KariyerKapisiScraper
from kamuradar.scrapers.osym import OsymScraper
from kamuradar.scrapers.resmi_gazete import ResmiGazeteScraper
from kamuradar.scrapers.sbb_kamuilan import SbbKamuIlanScraper
from kamuradar.scrapers.yok_akademik import YokAkademikScraper


ALL_SCRAPERS: list[type[BaseScraper]] = [
    KariyerKapisiScraper,
    ResmiGazeteScraper,
    IskurScraper,
    OsymScraper,
    YokAkademikScraper,
    SbbKamuIlanScraper,
    IlanGovScraper,
]


def get_all_scrapers() -> list[BaseScraper]:
    return [cls() for cls in ALL_SCRAPERS]


def get_enabled_scrapers(enabled_ids: list[str]) -> list[BaseScraper]:
    enabled_set = set(enabled_ids)
    return [cls() for cls in ALL_SCRAPERS if cls.source_id in enabled_set]
