"""Tests for portal parsers (Kariyer Kapısı RSS, Resmî Gazete HTML, SBB HTML)."""

from bs4 import BeautifulSoup

from kamuradar.scrapers.kariyer_kapisi import KariyerKapisiScraper
from kamuradar.scrapers.resmi_gazete import ResmiGazeteScraper
from kamuradar.scrapers.sbb_kamuilan import SbbKamuIlanScraper


def test_kariyer_kapisi_rss_parsing() -> None:
    sample_rss = """<?xml version="1.0" encoding="utf-8"?>
<rss version="2.0"><channel>
  <item>
    <guid isPermaLink="true">https://kariyerkapisi.gov.tr/IlanDetay?i=5136b022-b233-438f-bba7-6bcfa2c22b13</guid>
    <link>https://kariyerkapisi.gov.tr/IlanDetay?i=5136b022-b233-438f-bba7-6bcfa2c22b13</link>
    <category>Sözleşmeli Personel İlanları</category>
    <title>SAĞLIK BAKANLIĞI - 9 SÖZLEŞMELİ BİLİŞİM PERSONELİ ALIM İLANI</title>
    <description>Detaylı bilişim personeli alım ilanı.</description>
    <pubDate>Thu, 17 Dec 2026 10:00:00 +0300</pubDate>
  </item>
</channel></rss>"""
    scraper = KariyerKapisiScraper()
    items = scraper._parse_rss(sample_rss)
    assert len(items) == 1
    assert items[0]["guid"] == "5136b022-b233-438f-bba7-6bcfa2c22b13"
    assert items[0]["institution"] == "SAĞLIK BAKANLIĞI"
    assert "BİLİŞİM PERSONELİ" in items[0]["title"]
    assert items[0]["published_at"] == "2026-12-17"


def test_resmi_gazete_cp1254_and_pdf_links() -> None:
    html_str = (
        '<html><head><meta charset="Windows-1254"></head><body>'
        '<a href="20261225-4-7.pdf">İçişleri Bakanlığından:</a>'
        '<a href="20261225-4_dosyalar/filelist.xml">meta</a>'
        "</body></html>"
    )
    decoded = ResmiGazeteScraper._decode_rg_html(html_str.encode("cp1254"))
    assert "İçişleri Bakanlığından" in decoded

    links = ResmiGazeteScraper._extract_pdf_links(
        decoded, "https://www.resmigazete.gov.tr/ilanlar/eskiilanlar/2026/12/20261225-4.htm"
    )
    assert len(links) == 1
    assert links[0][0] == "https://www.resmigazete.gov.tr/ilanlar/eskiilanlar/2026/12/20261225-4-7.pdf"
    assert "İçişleri" in links[0][1]


def test_sbb_listing_parser() -> None:
    html = """
    <html><body>
      <ul>
        <li><a href="ilanDetay.aspx?id=4455">
          <b>SAĞLIK BAKANLIĞI</b>
          <span>9 SÖZLEŞMELİ BİLİŞİM PERSONELİ ALACAK (17 Aralık - 4 Ocak)</span>
        </a></li>
      </ul>
    </body></html>
    """
    scraper = SbbKamuIlanScraper()
    entries = scraper._extract_listing_links(BeautifulSoup(html, "lxml"))
    assert len(entries) == 1
    assert entries[0]["external_id"] == "4455"
    assert entries[0]["institution"] == "SAĞLIK BAKANLIĞI"
    assert entries[0]["deadline"] == "4 Ocak"
