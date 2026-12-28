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


def test_sbb_nav2_listing_dates_cancelled_and_direct_pdf(monkeypatch) -> None:
    html = """
    <html><body>
      <ul id="nav2">
        <li>
          <time><h4>28</h4><h3>Aralık</h3></time>
          <a class="xx" href="ilanDetay.aspx?kod=AAA111">
            <span class="alt_p1">KIYI EMNİYETİ GENEL MÜDÜRLÜĞÜ</span>
            <span class="alt_p2">48 SÜREKLİ İŞÇİ ALACAK <em>28 Aralık - 4 Ocak</em></span>
          </a>
          <a class="xx" href="ilanDetay.aspx?kod=BBB222">
            <span class="alt_p1">KIYI EMNİYETİ GENEL MÜDÜRLÜĞÜ</span>
            <span class="alt_p2">48 SÜREKLİ İŞÇİ ALACAK <em>28 Aralık - 4 Ocak</em></span>
          </a>
          <a class="xx" href="ilanDetay.aspx?kod=CCC333">
            <span class="alt_p1">SİNOP ÜNİVERSİTESİ</span>
            <span class="alt_p2">1 PERSONEL ALIMI İPTAL İLANI <em>28 Aralık - 29 Aralık</em></span>
          </a>
        </li>
      </ul>
    </body></html>
    """
    scraper = SbbKamuIlanScraper()
    entries = scraper._extract_listing_links(BeautifulSoup(html, "lxml"))
    # Duplicate rotating kod token merged, cancelled notice skipped
    assert len(entries) == 1
    assert entries[0]["institution"] == "KIYI EMNİYETİ GENEL MÜDÜRLÜĞÜ"
    assert entries[0]["title"] == "48 SÜREKLİ İŞÇİ ALACAK"
    assert entries[0]["deadline"] == "4 Ocak"
    assert entries[0]["deadline_iso"].endswith("-01-04")
    assert entries[0]["application_start"].endswith("-12-28")

    # Direct %PDF response from ilanDetay.aspx?kod=... must be extracted as PDF (not HTML!)
    monkeypatch.setattr(
        "kamuradar.scrapers.sbb_kamuilan.extract_text_from_pdf_bytes",
        lambda b, max_pages=30, enable_ocr=True: "48 Sürekli İşçi Alım İlanı tam PDF metni ve başvuru şartları.",
    )
    parsed = scraper._parse_detail_response(
        None,
        b"%PDF-1.7 fake-pdf-bytes",
        "application/pdf",
        "",
        "https://kamuilan.sbb.gov.tr/ilanDetay.aspx?kod=AAA111",
    )
    assert "tam PDF metni" in parsed["text"]
    assert parsed["pdf_urls"] == ["https://kamuilan.sbb.gov.tr/ilanDetay.aspx?kod=AAA111"]
