"""Tests for KamuRadar v0.6.0 features:
- 3 new official portals (TÜBİTAK Kariyer, Sağlık Bakanlığı YHGM, MSB PERTEM) -> 12 portals total
- DB migration auto-enabling the 3 new sources for existing installs
- Full Turkish graduation departments catalog (450+ Lise/Ön Lisans/Lisans departments)
- Expanded ÖSYM KPSS Nitelik Kodu dictionary (160+ codes, search & department-to-code lookup)
- GUI ProfileWidget searchable department picker, DepartmentPickerDialog, OsymCodesDialog, and MainWindow integration
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import sqlite3

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from kamuradar.core.bolumler import (
    ALL_DEPARTMENTS,
    get_departments_for_level,
    search_departments,
)
from kamuradar.core.database import Database
from kamuradar.core.models import AppSettings, UserProfile
from kamuradar.core.nitelik_kodlari import (
    OSYM_NITELIK_KODLARI,
    find_codes_for_departments,
    search_osym_codes,
)
from kamuradar.gui.catalog_dialogs import DepartmentPickerDialog, OsymCodesDialog
from kamuradar.gui.main_window import MainWindow
from kamuradar.gui.profile_widget import ProfileWidget
from kamuradar.scrapers.msb_pertem import MsbPertemScraper
from kamuradar.scrapers.registry import get_all_scrapers
from kamuradar.scrapers.saglik_yhgm import SaglikYhgmScraper
from kamuradar.scrapers.tubitak import TubitakScraper


def _ensure_qapp() -> QApplication:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    return QApplication.instance() or QApplication([])


def test_12_portals_registry_and_v060_db_migration(tmp_path: Path):
    scrapers = get_all_scrapers()
    ids = {s.source_id for s in scrapers}
    assert len(scrapers) == 12
    assert {"tubitak", "saglik_yhgm", "msb_pertem"}.issubset(ids)

    # Default AppSettings includes all 12 sources
    default_settings = AppSettings()
    assert {"tubitak", "saglik_yhgm", "msb_pertem"}.issubset(set(default_settings.enabled_sources))

    # Simulate an existing v0.5.0 user DB that only had 9 sources enabled
    db_path = tmp_path / "legacy_v050.db"
    db = Database(db_path)
    legacy_sources = [
        "kariyer_kapisi",
        "resmi_gazete",
        "iskur",
        "osym",
        "yok_akademik",
        "yerel_yonetimler",
        "adalet_pgm",
        "sbb_kamuilan",
        "ilan_gov",
    ]
    db.save_settings(AppSettings(enabled_sources=legacy_sources))
    with sqlite3.connect(db_path) as conn:
        conn.execute("DELETE FROM kv_store WHERE key = 'migration_v060_new_sources'")
        conn.commit()

    # Re-opening Database triggers v0.6.0 migration
    db2 = Database(db_path)
    migrated = db2.get_settings()
    assert {"tubitak", "saglik_yhgm", "msb_pertem"}.issubset(set(migrated.enabled_sources))
    assert len(migrated.enabled_sources) == 12


def test_tubitak_scraper_listing_parser():
    scraper = TubitakScraper()
    item = {
        "ilanDetayId": 9842,
        "enstituAdi": "BİLGEM",
        "unvanAdi": "Araştırmacı (Yazılım Geliştirme)",
        "referansKod": "TUBITAK-BILGEM-2026-01",
        "gorevYeri": "Kocaeli",
        "ilanBaslangicTarih": "01.12.2026",
        "ilanBitisTarih": "31.12.2027",
        "personelSayisi": 12,
        "aciklama": "Bilgisayar Mühendisliği veya Yazılım Mühendisliği lisans mezunu.",
    }
    post = scraper._parse_listing_item(item)
    assert post is not None
    assert post.source == "tubitak"
    assert post.external_id == "tubitak-9842"
    assert "TÜBİTAK BİLGEM" in post.institution
    assert "TUBITAK-BILGEM-2026-01" in post.title
    assert post.city == "Kocaeli"
    assert post.deadline_iso == "2027-12-31"
    assert "Toplam 12 kişi" in post.raw_text
    assert post.url == "https://kariyer.tubitak.gov.tr/aday/ilan/ilan-detay/9842"


def test_saglik_yhgm_scraper_listing_and_followups():
    scraper = SaglikYhgmScraper()
    html = """
    <html><body><table>
      <tr data-id="129336">
        <th><a href="/TR-129336/8939-surekli-isci-alim-ilani.html">8.939 Sürekli İşçi Alım İlanı</a></th>
      </tr>
      <tr data-id="129335">
        <th><a href="/TR-129335/38000-personel-istihdamina-iliskin-duyuru.html">38.000 Personel İstihdamına İlişkin Duyuru</a></th>
      </tr>
      <tr data-id="129330">
        <th><a href="/TR-129330/mufettis-yardimciligi-sozlu-sinav-sonuclari.html">Müfettiş Yardımcılığı Sözlü Sınav Sonuçları Duyurusu</a></th>
      </tr>
      <tr data-id="129320">
        <th><a href="/TR-129320/yemekhane-hizmet-duyurusu.html">Bakanlık Yemekhane Saatleri Hakkında</a></th>
      </tr>
    </table></body></html>
    """
    entries = scraper._parse_listing(html)
    assert len(entries) == 2
    assert entries[0]["external_id"] == "yhgm-129336"
    assert entries[1]["external_id"] == "yhgm-129335"
    assert len(scraper.last_followup_notices) == 1
    assert "Sonuçları" in scraper.last_followup_notices[0]["title"]


def test_msb_pertem_scraper_homepage_and_followups():
    scraper = MsbPertemScraper()
    html = """
    <html><body>
      <div class="tab-border-left">
        <div onclick="location.href='/AnaSayfa/DuyuruDetay/?id=aaaa-1111';" class="item cal">
          <h3>2026 Yılı Millî Savunma Bakanlığı Memur ve Sözleşmeli Personel Temini</h3>
          <p class="date">20.12.2026</p>
        </div>
      </div>
      <div class="tab-border-right">
        <div onclick="location.href='/AnaSayfa/DuyuruDetay/?id=bbbb-2222';" class="item cal">
          <h3>2026 Yılı Uzman Erbaş Temini Kesin Kayıt Sonuçları Duyurusu</h3>
          <p class="date">22.12.2026</p>
        </div>
        <div onclick="location.href='/AnaSayfa/DuyuruDetay/?id=cccc-3333';" class="item cal">
          <h3>2026 Yılı Sürekli İşçi Alım İlanı</h3>
          <p class="date">24.12.2026</p>
        </div>
      </div>
    </body></html>
    """
    entries = scraper._parse_homepage(html)
    ids = [e["external_id"] for e in entries]
    assert "msb-aaaa-1111" in ids
    assert "msb-cccc-3333" in ids
    assert "msb-bbbb-2222" not in ids
    assert any("Kesin Kayıt Sonuçları" in n["title"] for n in scraper.last_followup_notices)


def test_full_turkish_departments_catalog():
    assert len(ALL_DEPARTMENTS) >= 350
    lisans = get_departments_for_level("lisans")
    onlisans = get_departments_for_level("onlisans")
    lise = get_departments_for_level("lise")
    assert len(lisans) >= 150
    assert len(onlisans) >= 120
    assert len(lise) >= 40

    # Turkish-folded search without diacritics
    cs_hits = search_departments("bilgisayar muhendisligi", level="lisans")
    assert any(e.name == "Bilgisayar Mühendisliği" for e in cs_hits)

    nurse_hits = search_departments("hemsirelik")
    assert any("Hemşirelik" in e.name for e in nurse_hits)

    myo_hits = search_departments("tibbi goruntuleme", level="onlisans")
    assert any("Tıbbi Görüntüleme" in e.name for e in myo_hits)

    # Postgraduate maps to lisans departments
    assert len(get_departments_for_level("yuksek_lisans")) == len(lisans)


def test_expanded_osym_codes_dictionary_and_lookup():
    assert len(OSYM_NITELIK_KODLARI) >= 140

    # Exact code lookup
    res_4531 = search_osym_codes("4531")
    assert res_4531 and res_4531[0].code == "4531"

    # Turkish-folded department search
    res_nurse = search_osym_codes("hemsirelik", level="lisans")
    assert any(c.code == "4587" for c in res_nurse)

    # Strict level filtering excludes special codes
    lisans_only = search_osym_codes("", level="lisans")
    assert all(c.education_level == "lisans" for c in lisans_only)
    assert not any(c.kind == "special" for c in lisans_only)

    # Special filter returns only special codes
    special_only = search_osym_codes("", kind="special")
    assert len(special_only) >= 15
    assert all(c.kind == "special" for c in special_only)

    # Reverse department -> ÖSYM codes lookup
    codes = find_codes_for_departments(["Bilgisayar Mühendisliği"], "lisans")
    code_nums = {c.code for c in codes}
    assert "4001" in code_nums
    assert "4531" in code_nums

    myo_codes = find_codes_for_departments(["Bilgisayar Programcılığı"], "onlisans")
    myo_nums = {c.code for c in myo_codes}
    assert "3001" in myo_nums
    assert "3249" in myo_nums


def test_gui_department_picker_and_osym_dictionary(tmp_path: Path):
    _ensure_qapp()

    # 1. ProfileWidget department picker + live ÖSYM preview + backward-compatible dept_edit
    pw = ProfileWidget()
    assert pw.dept_picker_combo.count() >= 350

    pw.load_profile(
        UserProfile(
            education_level="lisans",
            departments=["Bilgisayar Mühendisliği"],
            kpss_scores={"KPSSP3": 85.0},
        )
    )
    assert pw.selected_depts_list.count() == 1
    assert pw.dept_edit.text() == "Bilgisayar Mühendisliği"
    assert "4531" in pw.dept_osym_preview_lbl.text()

    # Add second department via combo
    pw.dept_picker_combo.setCurrentText("Yazılım Mühendisliği")
    pw._add_dept_from_combo()
    assert pw.selected_depts_list.count() == 2
    assert pw.build_profile().departments == ["Bilgisayar Mühendisliği", "Yazılım Mühendisliği"]

    # Duplicate add is ignored
    assert pw.add_department("bilgisayar mühendisliği") is False
    assert pw.selected_depts_list.count() == 2

    # Remove selected row
    pw.selected_depts_list.setCurrentRow(1)
    pw._remove_selected_dept()
    assert pw.build_profile().departments == ["Bilgisayar Mühendisliği"]

    # 2. DepartmentPickerDialog search + multi-select check/uncheck
    dp = DepartmentPickerDialog(initial_selected=["Hukuk"], initial_level="lisans")
    assert dp.selected_departments() == ["Hukuk"]
    dp.search_edit.setText("bilgisayar muhendisligi")
    assert dp.list_widget.count() >= 1
    first_item = dp.list_widget.item(0)
    first_item.setCheckState(Qt.CheckState.Checked)
    assert "Hukuk" in dp.selected_departments()
    assert any("Bilgisayar" in d for d in dp.selected_departments())

    # 3. OsymCodesDialog search + signals
    osym_dlg = OsymCodesDialog()
    assert osym_dlg.table.rowCount() == len(OSYM_NITELIK_KODLARI)
    osym_dlg.search_edit.setText("4531")
    assert osym_dlg.table.rowCount() == 1
    osym_dlg.table.selectRow(0)
    assert osym_dlg.add_dept_btn.isEnabled()
    assert osym_dlg.search_jobs_btn.isEnabled()

    captured_depts: list[str] = []
    captured_codes: list[str] = []
    osym_dlg.add_department_requested.connect(captured_depts.append)
    osym_dlg.search_in_jobs_requested.connect(captured_codes.append)
    osym_dlg._emit_add_department()
    osym_dlg._emit_search_in_jobs()
    assert captured_depts == ["Bilgisayar Mühendisliği"]
    assert captured_codes == ["4531"]

    # 4. MainWindow integration (12 sources + ÖSYM handlers)
    db = Database(tmp_path / "gui_v060.db")
    win = MainWindow(db)
    assert len(win.settings_widget.source_checks) == 12
    assert "tubitak" in win.settings_widget.source_checks
    assert "saglik_yhgm" in win.settings_widget.source_checks
    assert "msb_pertem" in win.settings_widget.source_checks

    win._add_department_from_dictionary("Endüstri Mühendisliği")
    assert "Endüstri Mühendisliği" in win.profile_widget.build_profile().departments

    win._search_osym_code_in_jobs("4531")
    assert win.tabs.currentWidget() is win.jobs_tab
    assert win.search_edit.text() == "4531"
    win.close()
