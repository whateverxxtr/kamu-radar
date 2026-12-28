"""Tests for KamuRadar v0.7.0 features:
- Per-page hybrid scanned/photographed PDF OCR, pypdf embedded image extraction, Ollama Vision OCR fallback,
  direct image OCR, and ScanService.refetch_job_text for Metin Eksik announcements
- Ctrl+F inline full-text search with Turkish-folded matching, highlight extra selections, and cycling
- Automatic and manual correction/extension announcement merging with past & active original jobs
"""

from __future__ import annotations

import os
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from PySide6.QtWidgets import QApplication

from kamuradar.core.database import Database
from kamuradar.core.models import AppSettings, JobPosting, UserProfile
from kamuradar.core.text_utils import (
    _VISION_UNSUPPORTED_MODELS,
    configure_ocr_runtime,
    extract_text_from_image_bytes,
    extract_text_from_pdf_bytes,
    get_ocr_diagnostics,
)
from kamuradar.gui.catalog_dialogs import MergeCorrectionDialog
from kamuradar.gui.main_window import MainWindow
from kamuradar.gui.searchable_text_panel import SearchableTextPanel, find_match_spans
from kamuradar.scrapers.sbb_kamuilan import SbbKamuIlanScraper
from kamuradar.services.correction_merger import (
    auto_merge_existing_corrections,
    find_best_original_job,
    is_correction_announcement,
    merge_correction_into_job,
)
from kamuradar.services.scanner import ScanService


def _ensure_qapp() -> QApplication:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    return QApplication.instance() or QApplication([])


def test_per_page_hybrid_pdf_ocr_and_embedded_images_without_poppler(monkeypatch):
    """Page 1 has >350 chars native text, Page 2 is a photographed image page -> Page 2 MUST still get OCR'd!"""
    page1_text = (
        "T.C. ÖRNEK BAKANLIĞI SÖZLEŞMELİ PERSONEL ALIM İLANI GENEL HÜKÜMLER. "
        "657 sayılı Devlet Memurları Kanununun 4/B maddesi uyarınca sözleşmeli personel alınacaktır. "
        "Başvurular Kariyer Kapısı üzerinden elektronik ortamda alınacaktır. "
        "Detaylı nitelikler ve kadro dağılım tablosu ikinci sayfada yer almaktadır. "
        "Adayların genel şartları eksiksiz olarak taşıması zorunludur."
    )
    assert len(page1_text) >= 350

    fake_img_bytes = b"\xff\xd8\xff\xe0" + b"X" * 2048
    fake_page1 = SimpleNamespace(extract_text=lambda: page1_text, images=[])
    fake_page2 = SimpleNamespace(
        extract_text=lambda: "",
        images=[SimpleNamespace(name="scan2.jpg", data=fake_img_bytes)],
    )
    fake_reader = SimpleNamespace(pages=[fake_page1, fake_page2])

    ocr_called_with: list[bytes] = []

    def _fake_img_ocr(img_bytes, **kwargs):
        ocr_called_with.append(img_bytes)
        return "TABLO 1: Bilgisayar Mühendisliği (4531) - KPSSP3 en az 70 puan - 10 kontenjan"

    # Simulate poppler (pdftoppm) AND gs NOT installed -> must fall back to pypdf page.images!
    monkeypatch.setattr("kamuradar.core.text_utils.PdfReader", lambda _bio: fake_reader)
    monkeypatch.setattr(
        "kamuradar.core.text_utils.shutil.which",
        lambda name: "/usr/bin/tesseract" if name == "tesseract" else None,
    )
    monkeypatch.setattr("kamuradar.core.text_utils.extract_text_from_image_bytes", _fake_img_ocr)

    combined = extract_text_from_pdf_bytes(b"%PDF-1.4 dummy", enable_ocr=True)
    assert len(ocr_called_with) == 1
    assert ocr_called_with[0] == fake_img_bytes
    assert "GENEL HÜKÜMLER" in combined
    assert "Bilgisayar Mühendisliği (4531)" in combined


def test_ollama_vision_ocr_fallback_and_direct_image_sbb(monkeypatch):
    """When tesseract is unavailable, local Ollama Vision fallback transcribes photographed announcement images."""
    _VISION_UNSUPPORTED_MODELS.clear()
    configure_ocr_runtime(
        ollama_url="http://127.0.0.1:11434",
        ollama_model="qwen3.5:9b",
        use_ollama_vision=True,
    )
    monkeypatch.setattr("kamuradar.core.text_utils.shutil.which", lambda _name: None)

    mock_resp = MagicMock()
    mock_resp.status_code = 200
    mock_resp.json.return_value = {
        "message": {
            "content": "T.C. SAĞLIK BAKANLIĞI Bilgisayar Mühendisi Alımı KPSSP3 75 Puan Son Başvuru 30.12.2027"
        }
    }
    mock_client = MagicMock()
    mock_client.__enter__.return_value.post.return_value = mock_resp

    with patch("httpx.Client", return_value=mock_client):
        fake_png = b"\x89PNG\r\n\x1a\n" + b"0" * 512
        txt = extract_text_from_image_bytes(fake_png)
        assert "Bilgisayar Mühendisi Alımı" in txt
        assert "KPSSP3 75" in txt

        # Also verify SBB scraper handles direct image/jpeg response cleanly
        sbb = SbbKamuIlanScraper()
        parsed = sbb._parse_detail_response(
            client=None,
            raw_bytes=b"\xff\xd8\xff\xe0" + b"1" * 512,
            content_type="image/jpeg",
            html_text="",
            base_url="https://kamuilan.sbb.gov.tr/ilanDetay.aspx?kod=abc",
            enable_ocr=True,
        )
        assert "Bilgisayar Mühendisi Alımı" in parsed["text"]

    diag = get_ocr_diagnostics()
    assert diag["ollama_vision"] is True
    assert diag["ready"] is True
    configure_ocr_runtime(ollama_url="", ollama_model="", use_ollama_vision=False)


def test_scan_service_refetch_job_text_fixes_metin_eksik(tmp_path: Path, monkeypatch):
    db = Database(tmp_path / "refetch.db")
    db.save_profile(
        UserProfile(
            education_level="lisans",
            departments=["Bilgisayar Mühendisliği"],
            kpss_scores={"KPSSP3": 85.0},
        )
    )
    db.save_settings(AppSettings(use_ollama=False, enable_pdf_ocr=True))

    job_id, _, _ = db.upsert_job(
        JobPosting(
            source="sbb_kamuilan",
            external_id="sbb-photo-1",
            title="Örnek Kurum Bilişim Personeli Alımı",
            institution="Örnek Kurum Başkanlığı",
            url="https://kamuilan.sbb.gov.tr/ilanDetay.aspx?kod=photo1",
            category="sozlesmeli",
            deadline="31.12.2027",
            deadline_iso="2027-12-31",
            summary="Örnek Kurum Bilişim Personeli Alımı",
            raw_text="Örnek Kurum Bilişim Personeli Alımı",  # < 220 chars -> Metin Eksik!
            pdf_urls=["https://kamuilan.sbb.gov.tr/ilanDetay.aspx?kod=photo1"],
        )
    )

    full_ocr_text = (
        "ÖRNEK KURUM BAŞKANLIĞI 4/B SÖZLEŞMELİ BİLİŞİM PERSONELİ ALIM İLANI\n"
        "Bilgisayar Mühendisliği veya Yazılım Mühendisliği lisans mezunu adaylar başvurabilir.\n"
        "2026 KPSSP3 puan türünden en az 70 puan almış olmak gerekmektedir. Mülakat yapılmayacaktır.\n"
        "Başvurular Kariyer Kapısı üzerinden 31.12.2027 tarihine kadar alınacaktır. Toplam 15 kişi alınacaktır."
    )

    mock_http_resp = MagicMock()
    mock_http_resp.status_code = 200
    mock_http_resp.content = b"%PDF-1.4 fake scanned pdf"
    mock_http_resp.headers = {"content-type": "application/pdf"}
    mock_client = MagicMock()
    mock_client.__enter__.return_value.get.return_value = mock_http_resp

    monkeypatch.setattr("kamuradar.services.scanner.build_http_client", lambda timeout=45.0: mock_client)
    monkeypatch.setattr(
        "kamuradar.services.scanner.extract_text_from_pdf_bytes",
        lambda raw, **kw: full_ocr_text,
    )

    service = ScanService(db)
    ok, msg, analysis = service.refetch_job_text(job_id)
    assert ok is True
    assert "karakter" in msg
    assert analysis is not None
    assert analysis.verdict == "uygun"

    updated = db.get_job(job_id)
    assert updated is not None
    assert "Bilgisayar Mühendisliği" in updated.job.raw_text


def test_turkish_folded_ctrl_f_search_and_panel():
    _ensure_qapp()

    # Combining-mark safe Turkish folding test (İ/ı/Ş/Ğ/Ö/Ü)
    sample = (
        "1) BİLGİSAYAR MÜHENDİSLİĞİ veya Yazılım Mühendisliği mezunu olmak.\n"
        "2) En az 70 KPSSP3 puanı ve Bilişim / Mühendis tecrübesi aranır.\n"
        "3) I\u0307STANBUL ve Ankara illeri için Mühendis alımı yapılacaktır."
    )
    spans = find_match_spans(sample, "muhendis")
    assert len(spans) == 4
    # Verify exact slices match the original text without any offset drift
    slices = [sample[s:e] for s, e in spans]
    assert slices[0] == "MÜHENDİS"
    assert slices[1] == "Mühendis"
    assert slices[2] == "Mühendis"
    assert slices[3] == "Mühendis"

    # Case-sensitive mode matches exact case only
    exact_spans = find_match_spans(sample, "Mühendis", case_sensitive=True)
    assert len(exact_spans) == 3

    # SearchableTextPanel widget interaction
    panel = SearchableTextPanel()
    panel.set_document(sample, pdf_count=2, revision_count=1, can_refetch=True)
    assert "2 PDF" in panel.info_lbl.text()
    assert "1 düzeltme" in panel.info_lbl.text()

    panel.open_find_bar("muhendis")
    assert panel.find_bar.isVisibleTo(panel)
    assert panel.match_count() == 4
    assert panel.match_count_lbl.text() == "1 / 4"
    assert len(panel.text_edit.extraSelections()) == 4

    panel.find_next()
    assert panel.match_count_lbl.text() == "2 / 4"
    panel.find_prev()
    assert panel.match_count_lbl.text() == "1 / 4"
    panel.find_prev()  # wraps to last
    assert panel.match_count_lbl.text() == "4 / 4"

    panel.close_find_bar()
    assert not panel.find_bar.isVisibleTo(panel)
    assert len(panel.text_edit.extraSelections()) == 0


def test_correction_merging_with_past_expired_job_and_reupsert_preservation(tmp_path: Path):
    assert is_correction_announcement("Adalet Bakanlığı Sözleşmeli Mühendis Alımı Düzeltme İlanı")
    assert is_correction_announcement("Başvuru Süresi Uzatımı Duyurusu (Ek Süre)")
    assert not is_correction_announcement("Sözleşmeli Mühendis Alımı Sözlü Sınav Sonuçları")
    assert not is_correction_announcement("2026 Yılı Sözleşmeli Mühendis Alım İlanı")

    db = Database(tmp_path / "merge.db")

    # Insert a PAST / EXPIRED original announcement (deadline in 2025!)
    orig_id, _, _ = db.upsert_job(
        JobPosting(
            source="resmi_gazete",
            external_id="rg-2025-12-01.pdf",
            title="Sözleşmeli Bilgisayar Mühendisi ve Büro Personeli Alım İlanı",
            institution="T.C. Çevre Şehircilik ve İklim Değişikliği Bakanlığı",
            url="https://www.resmigazete.gov.tr/ilanlar/eskiilanlar/2025/12/orig.pdf",
            category="sozlesmeli",
            published_at="2025-12-01",
            deadline="15.12.2025",
            deadline_iso="2025-12-15",
            summary="Asıl ilan metni",
            raw_text="ASIL İLAN: 657 sayılı Kanun 4/B kapsamında 20 Bilgisayar Mühendisi alınacaktır. Son başvuru 15.12.2025.",
            pdf_urls=["https://www.resmigazete.gov.tr/ilanlar/eskiilanlar/2025/12/orig.pdf"],
        )
    )

    # Confirm it is hidden under active_only=True before correction merge
    assert len(db.list_jobs(active_only=True)) == 0

    # Correction / deadline-extension announcement referencing the original ad!
    corr_job = JobPosting(
        source="resmi_gazete",
        external_id="rg-2026-12-28-duzeltme.pdf",
        title="Sözleşmeli Bilgisayar Mühendisi Alım İlanı Düzeltme ve Ek Süre İlanı",
        institution="T.C. Çevre Şehircilik ve İklim Değişikliği Bakanlığı",
        url="https://www.resmigazete.gov.tr/ilanlar/eskiilanlar/2026/12/duzeltme.pdf",
        category="sozlesmeli",
        published_at="2026-12-28",
        deadline="20.02.2027",
        deadline_iso="2027-02-20",
        summary="Düzeltme metni",
        raw_text="01.12.2025 tarihli ilanda yer alan son başvuru tarihi 20.02.2027 olarak uzatılmış, KPSS taban puanı 65'e düşürülmüştür.",
        pdf_urls=["https://www.resmigazete.gov.tr/ilanlar/eskiilanlar/2026/12/duzeltme.pdf"],
    )

    best = find_best_original_job(db, corr_job)
    assert best is not None
    assert best.job.id == orig_id

    ok, msg = merge_correction_into_job(db, orig_id, corr_job)
    assert ok is True
    assert "2027-02-20" in msg

    merged = db.get_job(orig_id)
    assert merged is not None
    assert "DÜZELTME / GÜNCELLEME İLANI" in merged.job.raw_text
    assert "KPSS taban puanı 65'e düşürülmüştür" in merged.job.raw_text
    assert merged.job.deadline_iso == "2027-02-20"
    assert len(merged.job.pdf_urls) == 2
    assert len(merged.job.metadata.get("revisions", [])) == 1

    # Resurrected past job now appears in active_only=True!
    active_after = db.list_jobs(active_only=True)
    assert len(active_after) == 1
    assert active_after[0].job.id == orig_id

    # Idempotency: merging same correction again must not duplicate text or revisions
    ok2, _msg2 = merge_correction_into_job(db, orig_id, corr_job)
    assert ok2 is False
    assert len(db.get_job(orig_id).job.metadata["revisions"]) == 1

    # Re-upserting the original job on a future scan must NOT erase merged revisions or regress deadline!
    db.upsert_job(
        JobPosting(
            source="resmi_gazete",
            external_id="rg-2025-12-01.pdf",
            title="Sözleşmeli Bilgisayar Mühendisi ve Büro Personeli Alım İlanı",
            institution="T.C. Çevre Şehircilik ve İklim Değişikliği Bakanlığı",
            url="https://www.resmigazete.gov.tr/ilanlar/eskiilanlar/2025/12/orig.pdf",
            category="sozlesmeli",
            published_at="2025-12-01",
            deadline="15.12.2025",
            deadline_iso="2025-12-15",
            summary="Asıl ilan metni",
            raw_text="ASIL İLAN TEKRAR ÇEKİLDİ",
            pdf_urls=["https://www.resmigazete.gov.tr/ilanlar/eskiilanlar/2025/12/orig.pdf"],
        )
    )
    after_reupsert = db.get_job(orig_id)
    assert after_reupsert is not None
    assert after_reupsert.job.deadline_iso == "2027-02-20"
    assert "DÜZELTME / GÜNCELLEME İLANI" in after_reupsert.job.raw_text
    assert len(after_reupsert.job.metadata.get("revisions", [])) == 1


def test_auto_merge_existing_and_gui_merge_dialog_and_ctrl_f(tmp_path: Path):
    _ensure_qapp()
    db = Database(tmp_path / "gui_v070.db")

    base_id, _, _ = db.upsert_job(
        JobPosting(
            source="adalet_pgm",
            external_id="pgm-base",
            title="2026 Yılı Sözleşmeli Mühendis Alımı İlanı",
            institution="T.C. Adalet Bakanlığı (PGM)",
            url="https://pgm.adalet.gov.tr/Home/SayfaDetay/muhendis-alimi",
            category="sozlesmeli",
            deadline="10.01.2027",
            deadline_iso="2027-01-10",
            raw_text="Adalet Bakanlığı 2026 Yılı Sözleşmeli Bilgisayar Mühendisi Alımı. KPSSP3 en az 70 puan gereklidir. " * 6,
        )
    )
    corr_id, _, _ = db.upsert_job(
        JobPosting(
            source="adalet_pgm",
            external_id="pgm-corr",
            title="2026 Yılı Sözleşmeli Mühendis Alımı Düzeltme İlanı",
            institution="T.C. Adalet Bakanlığı (PGM)",
            url="https://pgm.adalet.gov.tr/Home/SayfaDetay/muhendis-alimi-duzeltme",
            category="sozlesmeli",
            deadline="25.01.2027",
            deadline_iso="2027-01-25",
            raw_text="Düzeltme: Kontenjan 25 kişiden 40 kişiye çıkarılmış, son başvuru 25.01.2027 olarak güncellenmiştir.",
        )
    )

    # Test MergeCorrectionDialog pre-selects the matching base job
    corr_item = db.get_job(corr_id)
    assert corr_item is not None
    dlg = MergeCorrectionDialog(db, corr_item.job)
    assert dlg.table.rowCount() >= 1
    assert dlg.table.item(0, 0).text() == "★ Önerilen"

    # Merge via dialog action
    dlg._merge_selected()
    assert dlg.merged_target_id == base_id
    assert db.get_job(corr_id) is None  # duplicate correction row cleanly folded

    merged_item = db.get_job(base_id)
    assert merged_item is not None
    assert merged_item.job.deadline_iso == "2027-01-25"
    assert len(merged_item.job.metadata.get("revisions", [])) == 1

    # Also test batch auto_merge_existing_corrections on a second pair
    b2_id, _, _ = db.upsert_job(
        JobPosting(
            source="saglik_yhgm",
            external_id="yhgm-base2",
            title="38.000 Sözleşmeli Sağlık Personeli Alım İlanı",
            institution="T.C. Sağlık Bakanlığı (YHGM)",
            url="https://yhgm.saglik.gov.tr/TR-1/saglik-alim.html",
            category="sozlesmeli",
            deadline="15.01.2027",
            deadline_iso="2027-01-15",
            raw_text="Sağlık Bakanlığı Hemşire ve Sağlık Teknikeri alım ilanı metni. " * 6,
        )
    )
    c2_id, _, _ = db.upsert_job(
        JobPosting(
            source="saglik_yhgm",
            external_id="yhgm-corr2",
            title="38.000 Sözleşmeli Sağlık Personeli Alım İlanı Ek Süre Duyurusu",
            institution="T.C. Sağlık Bakanlığı (YHGM)",
            url="https://yhgm.saglik.gov.tr/TR-2/saglik-ek-sure.html",
            category="sozlesmeli",
            deadline="01.02.2027",
            deadline_iso="2027-02-01",
            raw_text="Başvuru süresi 01.02.2027 tarihine kadar uzatılmıştır.",
        )
    )
    merged_list = auto_merge_existing_corrections(db)
    assert len(merged_list) == 1
    assert merged_list[0]["target_id"] == b2_id
    assert db.get_job(c2_id) is None

    # Test MainWindow rendering of merged revisions + Ctrl+F full text search
    win = MainWindow(db)
    win._jump_to_job(base_id)
    report_html = win.report_browser.toHtml()
    assert "1 Düzeltme" in report_html
    assert "BİRLEŞTİRİLEN DÜZELTME" in report_html

    # Trigger Ctrl+F -> switches to Tam Metin / PDF and opens inline find bar
    win._handle_ctrl_f()
    assert win.detail_tabs.currentWidget() is win.raw_text_panel
    assert win.raw_text_panel.find_bar.isVisibleTo(win.raw_text_panel)
    win.raw_text_panel.find_edit.setText("kontenjan")
    assert win.raw_text_panel.match_count() >= 1
    win.close()
