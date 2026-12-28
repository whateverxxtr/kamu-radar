"""Main Qt6 desktop window for KamuRadar (CachyOS COSMIC Wayland + Ollama ready)."""

from __future__ import annotations

from datetime import date
import html
import time

from PySide6.QtCore import Qt, QTimer, QUrl
from PySide6.QtGui import QAction, QBrush, QCloseEvent, QColor, QDesktopServices, QKeySequence
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QSplitter,
    QStatusBar,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

from kamuradar import __app_name__, __version__
from kamuradar.core.database import Database
from kamuradar.core.models import (
    APPLICATION_STAGES,
    CHECK_LABELS,
    FOLLOWUP_ALERT_LABELS,
    JOB_CATEGORIES,
    USER_STATUS_LABELS,
    VERDICT_LABELS,
    AppSettings,
    JobWithAnalysis,
    ScanSummary,
    UserProfile,
)
from kamuradar.core.text_utils import days_until_deadline, parse_turkish_date
from kamuradar.gui.catalog_dialogs import MergeCorrectionDialog, OsymCodesDialog
from kamuradar.gui.compare_calendar_widget import CompareCalendarWidget
from kamuradar.gui.icons import create_app_icon
from kamuradar.gui.profile_widget import ProfileWidget
from kamuradar.gui.searchable_text_panel import SearchableTextPanel
from kamuradar.gui.settings_widget import SettingsWidget
from kamuradar.gui.theme import DARK_STYLESHEET, VERDICT_COLORS
from kamuradar.gui.tray import TrayController
from kamuradar.gui.workers import (
    JobChatWorker,
    ReanalyzeAllWorker,
    ReanalyzeJobWorker,
    RefetchOcrWorker,
    ScanWorker,
    UpdateApplyWorker,
    UpdateCheckWorker,
)
from kamuradar.scrapers.registry import get_all_scrapers
from kamuradar.services.api_server import EmbeddedApiServerManager
from kamuradar.services.correction_merger import is_correction_announcement
from kamuradar.services.exporter import export_jobs_to_csv, export_jobs_to_ics
from kamuradar.services.updater import UpdateApplyResult, UpdateCheckResult, relaunch_app


CATEGORY_MAP = dict(JOB_CATEGORIES)
SOURCE_NAME_MAP = {s.source_id: s.display_name for s in get_all_scrapers()}


class MainWindow(QMainWindow):
    def __init__(
        self,
        db: Database,
        *,
        start_minimized: bool = False,
        instance_server: object | None = None,
        custom_db_path: str | None = None,
    ) -> None:
        super().__init__()
        self.db = db
        self._instance_server = instance_server
        self._custom_db_path = custom_db_path
        self._force_quit = False
        self._current_jobs: list[JobWithAnalysis] = []
        self._selected_job_id: int | None = None
        self._latest_followup_job_id: int | None = None
        self._chat_histories: dict[int, list[dict[str, str]]] = {}
        self._last_update_check: UpdateCheckResult | None = None
        self._last_update_check_ts: float = 0.0
        self._notified_update_commit: str = ""
        self._update_check_silent = True
        self._mobile_server = EmbeddedApiServerManager()

        self._scan_worker: ScanWorker | None = None
        self._reanalyze_job_worker: ReanalyzeJobWorker | None = None
        self._refetch_ocr_worker: RefetchOcrWorker | None = None
        self._reanalyze_all_worker: ReanalyzeAllWorker | None = None
        self._chat_worker: JobChatWorker | None = None
        self._update_check_worker: UpdateCheckWorker | None = None
        self._update_apply_worker: UpdateApplyWorker | None = None

        self._startup_update_timer = QTimer(self)
        self._startup_update_timer.setSingleShot(True)
        self._startup_update_timer.timeout.connect(self._maybe_auto_check_updates)

        self._periodic_update_timer = QTimer(self)
        self._periodic_update_timer.timeout.connect(self._maybe_auto_check_updates)

        self._restart_timer = QTimer(self)
        self._restart_timer.setSingleShot(True)
        self._restart_timer.timeout.connect(self.restart_app)

        self.setWindowTitle(f"{__app_name__} v{__version__} — Kamu İlanları AI Takipçisi")
        self.setWindowIcon(create_app_icon())
        self.resize(1380, 850)
        self.setMinimumSize(1040, 660)

        self._build_ui()
        self._setup_shortcuts()
        self._setup_tray()
        self._setup_auto_timer()

        self._load_initial_state()
        if start_minimized and self.tray.tray is not None:
            self.hide()

    # --- UI Construction ---

    def _build_ui(self) -> None:
        central = QWidget()
        root = QVBoxLayout(central)
        root.setContentsMargins(12, 10, 12, 8)
        root.setSpacing(10)

        # Header bar
        header = QHBoxLayout()
        header.setSpacing(10)

        title_col = QVBoxLayout()
        title_col.setSpacing(1)
        app_lbl = QLabel("KamuRadar")
        app_lbl.setStyleSheet("font-size: 20px; font-weight: 800; color: #f8fafc;")
        sub_lbl = QLabel(f"v{__version__} • Kamu İlanları & Ollama AI")
        sub_lbl.setStyleSheet("font-size: 12px; color: #94a3b8;")
        title_col.addWidget(app_lbl)
        title_col.addWidget(sub_lbl)
        header.addLayout(title_col)

        header.addSpacing(10)

        self.stat_total = self._make_stat_card("Aktif", "0", "#cbd5e1")
        self.stat_uygun = self._make_stat_card("Başvurabilirsin", "0", "#22c55e")
        self.stat_kontrol = self._make_stat_card("Metin Eksik", "0", "#38bdf8")
        self.stat_favori = self._make_stat_card("Favori", "0", "#f59e0b")
        for card in (self.stat_total, self.stat_uygun, self.stat_kontrol, self.stat_favori):
            header.addWidget(card)

        header.addStretch()

        self.header_update_btn = QPushButton("↑ Güncelleme Var")
        self.header_update_btn.setStyleSheet(
            "QPushButton { background-color: #16a34a; border: 1px solid #4ade80; color: #ffffff; "
            "font-weight: 800; padding: 6px 13px; border-radius: 6px; }"
            "QPushButton:hover { background-color: #15803d; }"
            "QPushButton:disabled { background-color: #14532d; color: #bbf7d0; border-color: #166534; }"
        )
        self.header_update_btn.clicked.connect(lambda: self.start_apply_update(force=False))
        self.header_update_btn.hide()
        header.addWidget(self.header_update_btn)

        self.ollama_pill = QLabel("Ollama: kontrol ediliyor...")
        self.ollama_pill.setStyleSheet(
            "background-color: #1e293b; border: 1px solid #334155; border-radius: 12px; "
            "padding: 5px 11px; color: #94a3b8; font-size: 12px; font-weight: 600;"
        )
        header.addWidget(self.ollama_pill)

        self.reanalyze_all_btn = QPushButton("Tümünü Analiz Et")
        self.reanalyze_all_btn.clicked.connect(self.start_reanalyze_all)
        header.addWidget(self.reanalyze_all_btn)

        self.scan_btn = QPushButton("Şimdi Tara")
        self.scan_btn.setObjectName("primaryBtn")
        self.scan_btn.clicked.connect(self.start_scan)
        header.addWidget(self.scan_btn)

        root.addLayout(header)

        # Onboarding banner
        self.onboarding_bar = QFrame()
        self.onboarding_bar.setStyleSheet(
            "QFrame { background-color: #172554; border: 1px solid #1d4ed8; border-radius: 8px; padding: 6px 10px; }"
        )
        ob_layout = QHBoxLayout(self.onboarding_bar)
        ob_layout.setContentsMargins(8, 4, 8, 4)
        ob_lbl = QLabel(
            "Profilin henüz tanımlanmadı. Bölümünü, KPSS puanlarını (veya ÖSYM PDF'ini) ekleyerek kesin 'Başvurabilirsin / Uygun Değil' kontrolünü başlat."
        )
        ob_lbl.setStyleSheet("color: #dbeafe; border: none;")
        ob_btn = QPushButton("Profilimi Doldur")
        ob_btn.setObjectName("primaryBtn")
        ob_btn.clicked.connect(lambda: self.tabs.setCurrentWidget(self.profile_widget))
        ob_layout.addWidget(ob_lbl, 1)
        ob_layout.addWidget(ob_btn)
        root.addWidget(self.onboarding_bar)

        # Update notification banner (hidden until a newer GitHub version/commit is detected)
        self.update_bar = QFrame()
        self.update_bar.setStyleSheet(
            "QFrame { background-color: #052e16; border: 1px solid #22c55e; border-radius: 8px; padding: 6px 10px; }"
        )
        upd_layout = QHBoxLayout(self.update_bar)
        upd_layout.setContentsMargins(8, 4, 8, 4)
        upd_layout.setSpacing(8)
        self.update_bar_lbl = QLabel("Yeni KamuRadar güncellemesi mevcut.")
        self.update_bar_lbl.setStyleSheet("color: #bbf7d0; font-weight: 600; border: none;")
        self.update_bar_lbl.setWordWrap(True)
        self.update_now_btn = QPushButton("Şimdi Güncelle")
        self.update_now_btn.setObjectName("successBtn")
        self.update_now_btn.clicked.connect(lambda: self.start_apply_update(force=False))
        self.update_dismiss_btn = QPushButton("Sonra")
        self.update_dismiss_btn.clicked.connect(self.update_bar.hide)
        upd_layout.addWidget(self.update_bar_lbl, 1)
        upd_layout.addWidget(self.update_now_btn)
        upd_layout.addWidget(self.update_dismiss_btn)
        self.update_bar.hide()
        root.addWidget(self.update_bar)

        # Follow-up alerts banner (ek süre, düzeltme, iptal, mülakat, sonuç for favori/basvuruldu jobs)
        self.followup_bar = QFrame()
        self.followup_bar.setStyleSheet(
            "QFrame { background-color: #451a03; border: 1px solid #f59e0b; border-radius: 8px; padding: 6px 10px; }"
        )
        fu_layout = QHBoxLayout(self.followup_bar)
        fu_layout.setContentsMargins(8, 4, 8, 4)
        fu_layout.setSpacing(8)
        self.followup_bar_lbl = QLabel("")
        self.followup_bar_lbl.setStyleSheet("color: #fde68a; font-weight: 600; border: none;")
        self.followup_bar_lbl.setWordWrap(True)
        self.followup_inspect_btn = QPushButton("İlgili İlana Git")
        self.followup_inspect_btn.setObjectName("primaryBtn")
        self.followup_inspect_btn.clicked.connect(self._inspect_latest_followup)
        self.followup_seen_btn = QPushButton("Okundu İşaretle")
        self.followup_seen_btn.clicked.connect(self._mark_all_followups_seen)
        fu_layout.addWidget(self.followup_bar_lbl, 1)
        fu_layout.addWidget(self.followup_inspect_btn)
        fu_layout.addWidget(self.followup_seen_btn)
        self.followup_bar.hide()
        root.addWidget(self.followup_bar)

        # Main Tabs (4 tabs)
        self.tabs = QTabWidget()
        self.jobs_tab = self._build_jobs_tab()

        self.compare_calendar_widget = CompareCalendarWidget()
        self.compare_calendar_widget.job_jump_requested.connect(self._jump_to_job)
        self.compare_calendar_widget.export_ics_requested.connect(self._export_ics)

        self.profile_widget = ProfileWidget()
        self.profile_widget.profile_saved.connect(self._on_profile_saved)
        self.profile_widget.profile_switched.connect(self._on_profile_switched)
        self.profile_widget.profile_created.connect(self._on_profile_created)
        self.profile_widget.profile_deleted.connect(self._on_profile_deleted)
        self.profile_widget.pdf_imported.connect(self.status_lbl_safe_set)
        self.profile_widget.osym_dictionary_requested.connect(self._open_osym_dictionary)

        self.settings_widget = SettingsWidget()
        self.settings_widget.settings_saved.connect(self._on_settings_saved)
        self.settings_widget.ollama_status_changed.connect(self._on_ollama_status_changed)
        self.settings_widget.update_check_requested.connect(
            lambda: self.check_for_updates_now(silent=False)
        )
        self.settings_widget.update_apply_requested.connect(
            lambda: self.start_apply_update(force=False)
        )
        self.settings_widget.mobile_server_toggle_requested.connect(
            self._on_toggle_mobile_server
        )

        self.tabs.addTab(self.jobs_tab, "Kamu İlanları")
        self.tabs.addTab(self.compare_calendar_widget, "Karşılaştırma && Takvim")
        self.tabs.addTab(self.profile_widget, "Profilim")
        self.tabs.addTab(self.settings_widget, "Ayarlar && Ollama")
        root.addWidget(self.tabs, 1)

        self.setCentralWidget(central)

        sb = QStatusBar()
        self.status_lbl = QLabel("Hazır.")
        self.progress_bar = QProgressBar()
        self.progress_bar.setMaximumWidth(210)
        self.progress_bar.setMaximumHeight(14)
        self.progress_bar.setRange(0, 0)
        self.progress_bar.hide()
        sb.addWidget(self.status_lbl, 1)
        sb.addPermanentWidget(self.progress_bar)
        self.setStatusBar(sb)

    def _make_stat_card(self, label: str, value: str, color: str) -> QFrame:
        frame = QFrame()
        frame.setObjectName("statCard")
        lay = QVBoxLayout(frame)
        lay.setContentsMargins(6, 2, 6, 2)
        lay.setSpacing(0)
        val_lbl = QLabel(value)
        val_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        val_lbl.setStyleSheet(f"font-size: 16px; font-weight: 800; color: {color};")
        txt_lbl = QLabel(label)
        txt_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        txt_lbl.setStyleSheet("font-size: 11px; color: #94a3b8;")
        lay.addWidget(val_lbl)
        lay.addWidget(txt_lbl)
        frame.val_label = val_lbl  # type: ignore[attr-defined]
        return frame

    def _build_jobs_tab(self) -> QWidget:
        tab = QWidget()
        layout = QVBoxLayout(tab)
        layout.setContentsMargins(10, 10, 10, 10)
        layout.setSpacing(8)

        # Row 1: Filter bar
        flt = QHBoxLayout()
        flt.setSpacing(8)

        self.search_edit = QLineEdit()
        self.search_edit.setPlaceholderText("Kurum, unvan, şehir, ÖSYM kodu veya metin ara...")
        self.search_edit.textChanged.connect(self.refresh_jobs_table)
        flt.addWidget(self.search_edit, 2)

        self.verdict_filter = QComboBox()
        self.verdict_filter.addItem("Tüm Kararlar", "")
        self.verdict_filter.addItem("Sadece Başvurabilirsin", "uygun")
        self.verdict_filter.addItem("Metin Eksik (Kontrol Et)", "kontrol_et")
        self.verdict_filter.addItem("Uygun Değil", "uygun_degil")
        self.verdict_filter.addItem("Analiz Bekliyor", "bekliyor")
        self.verdict_filter.currentIndexChanged.connect(self.refresh_jobs_table)
        flt.addWidget(self.verdict_filter)

        self.category_filter = QComboBox()
        self.category_filter.addItem("Tüm Kadrolar", "")
        for code, label in JOB_CATEGORIES:
            self.category_filter.addItem(label, code)
        self.category_filter.currentIndexChanged.connect(self.refresh_jobs_table)
        flt.addWidget(self.category_filter)

        self.source_filter = QComboBox()
        self.source_filter.addItem("Tüm Kaynaklar", "")
        for s in get_all_scrapers():
            self.source_filter.addItem(s.display_name, s.source_id)
        self.source_filter.currentIndexChanged.connect(self.refresh_jobs_table)
        flt.addWidget(self.source_filter)

        self.status_filter = QComboBox()
        self.status_filter.addItem("Aktif İlanlar", "active")
        self.status_filter.addItem("Yeni", "yeni")
        self.status_filter.addItem("Favoriler", "favori")
        self.status_filter.addItem("Başvurulanlar", "basvuruldu")
        self.status_filter.addItem("Gizlenenler", "gizli")
        self.status_filter.currentIndexChanged.connect(self.refresh_jobs_table)
        flt.addWidget(self.status_filter)

        layout.addLayout(flt)

        # Row 2: Active-only + Eligible-only quick toggles + export buttons
        sub_bar = QHBoxLayout()
        sub_bar.setSpacing(14)

        self.active_only_cb = QCheckBox("Süresi Geçenleri Gizle")
        self.active_only_cb.setChecked(True)
        self.active_only_cb.stateChanged.connect(self._on_active_only_toggled)
        sub_bar.addWidget(self.active_only_cb)

        self.only_eligible_cb = QCheckBox("Sadece Başvurabileceklerimi Göster")
        self.only_eligible_cb.setStyleSheet("color: #86efac; font-weight: 700;")
        self.only_eligible_cb.stateChanged.connect(self.refresh_jobs_table)
        sub_bar.addWidget(self.only_eligible_cb)

        sub_bar.addStretch()

        self.osym_dict_btn = QPushButton("ÖSYM Kod Sözlüğü")
        self.osym_dict_btn.setToolTip("ÖSYM KPSS nitelik kodlarını kod veya bölüm adıyla ara")
        self.osym_dict_btn.clicked.connect(self._open_osym_dictionary)
        sub_bar.addWidget(self.osym_dict_btn)

        self.export_ics_btn = QPushButton("Takvime Aktar (.ics)")
        self.export_ics_btn.clicked.connect(self._export_ics)
        sub_bar.addWidget(self.export_ics_btn)

        self.export_csv_btn = QPushButton("Excel / CSV Aktar")
        self.export_csv_btn.clicked.connect(self._export_csv)
        sub_bar.addWidget(self.export_csv_btn)

        layout.addLayout(sub_bar)

        # Splitter: 5-column table on left (NO % score!), 4-tab detail pane on right
        splitter = QSplitter(Qt.Orientation.Horizontal)

        self.table = QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels(
            ["Karar", "Kurum / İlan Başlığı", "Kadro", "Son Başvuru", "Durum"]
        )
        self.table.setAlternatingRowColors(True)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(44)
        self.table.setShowGrid(False)

        hh = self.table.horizontalHeader()
        hh.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        hh.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        hh.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        hh.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        hh.setSectionResizeMode(4, QHeaderView.ResizeMode.ResizeToContents)

        self.table.itemSelectionChanged.connect(self._on_table_selection_changed)
        self.table.cellDoubleClicked.connect(lambda _r, _c: self._open_selected_url())
        splitter.addWidget(self.table)

        # Right: Detail & AI Report + Checklist + Job Chat + Raw Text
        detail_box = QWidget()
        detail_lay = QVBoxLayout(detail_box)
        detail_lay.setContentsMargins(6, 0, 0, 0)
        detail_lay.setSpacing(8)

        act_row = QHBoxLayout()
        act_row.setSpacing(6)
        self.open_url_btn = QPushButton("İlanı Aç")
        self.open_url_btn.setObjectName("primaryBtn")
        self.open_url_btn.clicked.connect(self._open_selected_url)

        self.fav_btn = QPushButton("Favori")
        self.fav_btn.clicked.connect(lambda: self._set_selected_status("favori"))

        self.applied_btn = QPushButton("Başvurdum")
        self.applied_btn.setObjectName("successBtn")
        self.applied_btn.clicked.connect(lambda: self._set_selected_status("basvuruldu"))

        self.hide_btn = QPushButton("Gizle")
        self.hide_btn.clicked.connect(lambda: self._set_selected_status("gizli"))

        self.reanalyze_one_btn = QPushButton("Ollama Analiz")
        self.reanalyze_one_btn.clicked.connect(self._reanalyze_selected)

        self.merge_btn = QPushButton("Birleştir")
        self.merge_btn.setToolTip(
            "Bu düzeltme / ek süre ilanını geçmiş veya aktif asıl ilanla birleştir"
        )
        self.merge_btn.clicked.connect(self._open_merge_correction_dialog)

        for b in (
            self.open_url_btn,
            self.fav_btn,
            self.applied_btn,
            self.hide_btn,
            self.reanalyze_one_btn,
            self.merge_btn,
        ):
            b.setEnabled(False)
            act_row.addWidget(b)
        detail_lay.addLayout(act_row)

        self.detail_tabs = QTabWidget()
        self.detail_tabs.setStyleSheet("QTabBar::tab { padding: 7px 12px; }")

        self.report_browser = QTextBrowser()
        self.report_browser.setOpenExternalLinks(True)
        self.report_browser.setHtml(
            "<div style='color:#94a3b8; padding: 20px;'>"
            "<h3>İlan Seçilmedi</h3>"
            "<p>Soldaki listeden bir kamu ilanı seçerek kesin <b>Başvurabilirsin / Uygun Değil</b> kararını, "
            "7 şart kontrol tablosunu, ÖSYM kodlarını ve evrak listesini görebilirsin.</p>"
            "</div>"
        )
        self.detail_tabs.addTab(self.report_browser, "Karar Raporu")

        self.tracking_tab = self._build_tracking_tab()
        self.detail_tabs.addTab(self.tracking_tab, "Evrak && Takip")

        self.chat_tab = self._build_chat_tab()
        self.detail_tabs.addTab(self.chat_tab, "İlana Sor (AI)")

        self.raw_text_panel = SearchableTextPanel()
        self.raw_text_panel.refetch_ocr_requested.connect(self._refetch_selected_ocr)
        self.raw_text_view = self.raw_text_panel.text_edit
        self.detail_tabs.addTab(self.raw_text_panel, "Tam Metin / PDF")

        detail_lay.addWidget(self.detail_tabs, 1)

        splitter.addWidget(detail_box)
        splitter.setSizes([770, 560])
        layout.addWidget(splitter, 1)
        return tab

    def _build_tracking_tab(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(10, 10, 10, 10)
        lay.setSpacing(8)

        stage_row = QHBoxLayout()
        stage_row.addWidget(QLabel("Başvuru Aşaması:"))
        self.stage_combo = QComboBox()
        for code, label in APPLICATION_STAGES:
            self.stage_combo.addItem(label, code)
        stage_row.addWidget(self.stage_combo, 1)
        lay.addLayout(stage_row)

        lay.addWidget(QLabel("Gerekli Evrak Kontrol Listesi (tikleyip kaydet):"))
        self.checklist_widget = QListWidget()
        self.checklist_widget.setStyleSheet(
            "QListWidget { background-color: #0e131d; border: 1px solid #263044; border-radius: 6px; padding: 4px; }"
            "QListWidget::item { padding: 5px; }"
        )
        lay.addWidget(self.checklist_widget, 2)

        add_row = QHBoxLayout()
        self.new_doc_edit = QLineEdit()
        self.new_doc_edit.setPlaceholderText("Yeni evrak veya yapılacak madde ekle...")
        self.add_doc_btn = QPushButton("Ekle")
        self.add_doc_btn.clicked.connect(self._add_checklist_item)
        self.del_doc_btn = QPushButton("Seçiliyi Sil")
        self.del_doc_btn.clicked.connect(self._remove_checklist_item)
        add_row.addWidget(self.new_doc_edit, 1)
        add_row.addWidget(self.add_doc_btn)
        add_row.addWidget(self.del_doc_btn)
        lay.addLayout(add_row)

        lay.addWidget(QLabel("Kişisel Notlar (sınav tarihi, evrak teslim adresi, hatırlatmalar):"))
        self.user_notes_edit = QPlainTextEdit()
        self.user_notes_edit.setMaximumHeight(95)
        lay.addWidget(self.user_notes_edit, 1)

        # Per-job follow-up notices box (düzeltme / ek süre / mülakat / sonuç)
        self.job_followups_lbl = QLabel("Bu İlana Ait Güncelleme / Mülakat / Sonuç Duyuruları:")
        self.job_followups_lbl.setStyleSheet("color: #fbbf24; font-weight: 700;")
        self.job_followups_lbl.hide()
        lay.addWidget(self.job_followups_lbl)

        self.job_followups_browser = QTextBrowser()
        self.job_followups_browser.setOpenExternalLinks(True)
        self.job_followups_browser.setMaximumHeight(115)
        self.job_followups_browser.hide()
        lay.addWidget(self.job_followups_browser)

        save_row = QHBoxLayout()
        save_row.addStretch()
        self.save_tracking_btn = QPushButton("Evrak Listesi ve Notları Kaydet")
        self.save_tracking_btn.setObjectName("successBtn")
        self.save_tracking_btn.clicked.connect(self._save_selected_tracking)
        save_row.addWidget(self.save_tracking_btn)
        lay.addLayout(save_row)
        return w

    def _build_chat_tab(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(10, 10, 10, 10)
        lay.setSpacing(8)

        quick_row = QHBoxLayout()
        quick_row.setSpacing(6)
        for label, prompt in (
            ("Mülakat var mı?", "Bu ilanda yazılı veya sözlü mülakat var mı? Puanlama nasıl yapılıyor?"),
            ("İstenen belgeler?", "Başvuru için hangi belgeler isteniyor ve nereye teslim edilecek?"),
            ("Maaş / haklar?", "İlanda maaş katsayısı, brüt ücret veya özlük hakları belirtilmiş mi?"),
            ("Nasıl başvurulur?", "Başvuru tarihleri ve başvuru yöntemi (e-Devlet / şahsen / posta) nedir?"),
        ):
            btn = QPushButton(label)
            btn.setStyleSheet("padding: 4px 8px; font-size: 12px;")
            btn.clicked.connect(lambda _checked=False, q=prompt: self._ask_job_question(q))
            quick_row.addWidget(btn)
        lay.addLayout(quick_row)

        self.chat_browser = QTextBrowser()
        self.chat_browser.setHtml(
            "<div style='color:#94a3b8; padding:12px;'>"
            "Seçili ilan (veya 20 sayfalık PDF) hakkında yerel Ollama modeline doğrudan soru sorabilirsin."
            "</div>"
        )
        lay.addWidget(self.chat_browser, 1)

        input_row = QHBoxLayout()
        self.chat_input = QLineEdit()
        self.chat_input.setPlaceholderText("Bu ilan hakkında soru sor (ör: 'Yaş şartı hangi tarihe göre hesaplanıyor?')")
        self.chat_input.returnPressed.connect(lambda: self._ask_job_question())
        self.chat_send_btn = QPushButton("Sor")
        self.chat_send_btn.setObjectName("primaryBtn")
        self.chat_send_btn.clicked.connect(lambda: self._ask_job_question())
        self.chat_clear_btn = QPushButton("Temizle")
        self.chat_clear_btn.clicked.connect(self._clear_job_chat)
        input_row.addWidget(self.chat_input, 1)
        input_row.addWidget(self.chat_send_btn)
        input_row.addWidget(self.chat_clear_btn)
        lay.addLayout(input_row)
        return w

    def _setup_shortcuts(self) -> None:
        quit_act = QAction("Çıkış", self)
        quit_act.setShortcut(QKeySequence.StandardKey.Quit)
        quit_act.triggered.connect(self.quit_app)
        self.addAction(quit_act)

        refresh_act = QAction("Tara", self)
        refresh_act.setShortcut(QKeySequence("F5"))
        refresh_act.triggered.connect(self.start_scan)
        self.addAction(refresh_act)

        find_act = QAction("Metinde Ara", self)
        find_act.setShortcut(QKeySequence.StandardKey.Find)
        find_act.triggered.connect(self._handle_ctrl_f)
        self.addAction(find_act)

    def _setup_tray(self) -> None:
        self.tray = TrayController(self)
        self.tray.show_requested.connect(self._restore_from_tray)
        self.tray.scan_requested.connect(self.start_scan)
        self.tray.quit_requested.connect(self.quit_app)

    def _setup_auto_timer(self) -> None:
        self.auto_timer = QTimer(self)
        self.auto_timer.timeout.connect(self.start_scan)
        self._apply_timer_interval()

    def _apply_timer_interval(self) -> None:
        settings = self.db.get_settings()
        mins = max(15, int(settings.scan_interval_minutes))
        self.auto_timer.start(mins * 60 * 1000)

    def status_lbl_safe_set(self, msg: str) -> None:
        if hasattr(self, "status_lbl"):
            self.status_lbl.setText(msg)

    def _sync_profiles_ui(self) -> None:
        self.profile_widget.set_profiles(
            self.db.list_profiles(), self.db.get_active_profile_id()
        )

    def _load_initial_state(self) -> None:
        profile = self.db.get_profile()
        settings = self.db.get_settings()
        self._sync_profiles_ui()
        self.profile_widget.load_profile(profile)
        self.settings_widget.load_settings(settings)
        self.active_only_cb.blockSignals(True)
        self.active_only_cb.setChecked(settings.hide_expired)
        self.active_only_cb.blockSignals(False)
        self.onboarding_bar.setVisible(not profile.is_configured())
        self.refresh_stats()
        self.refresh_followup_banner()
        self.refresh_jobs_table()
        self.settings_widget.check_ollama_now()
        if settings.auto_check_updates:
            self._startup_update_timer.start(1500)
            self._periodic_update_timer.start(5 * 60 * 1000)

        last_log = self.db.get_last_scan_log()
        if last_log:
            self.status_lbl.setText(
                f"Son tarama: {last_log['finished_at'][:19].replace('T', ' ')} UTC • "
                f"{last_log['total_fetched']} aktif ilan, {last_log['eligible_count']} başvurabilirsin."
            )

    # --- Data & Refresh ---

    def _on_active_only_toggled(self) -> None:
        settings = self.db.get_settings()
        settings.hide_expired = self.active_only_cb.isChecked()
        self.db.save_settings(settings)
        self.settings_widget.load_settings(settings)
        self.refresh_stats()
        self.refresh_jobs_table()

    def refresh_stats(self) -> None:
        active_only = self.active_only_cb.isChecked()
        stats = self.db.get_stats(active_only=active_only)
        self.stat_total.val_label.setText(str(stats["total"]))  # type: ignore[attr-defined]
        self.stat_uygun.val_label.setText(str(stats["uygun"]))  # type: ignore[attr-defined]
        self.stat_kontrol.val_label.setText(str(stats["kontrol_et"]))  # type: ignore[attr-defined]
        self.stat_favori.val_label.setText(str(stats["favori"]))  # type: ignore[attr-defined]
        self.tray.update_badge(stats["uygun"])

    def refresh_followup_banner(self) -> None:
        unseen = self.db.list_followup_alerts(unseen_only=True, limit=20)
        if not unseen:
            self._latest_followup_job_id = None
            self.followup_bar.hide()
            return
        top = unseen[0]
        self._latest_followup_job_id = top.job_id
        lbl = FOLLOWUP_ALERT_LABELS.get(top.alert_type, "Güncelleme")
        extra = f" (+{len(unseen) - 1} duyuru daha)" if len(unseen) > 1 else ""
        self.followup_bar_lbl.setText(
            f"Takip Uyarısı [{lbl}]{extra}: {top.title}  ({top.job_institution or top.job_title[:50]})"
        )
        self.followup_bar.show()

    def _inspect_latest_followup(self) -> None:
        if self._latest_followup_job_id is not None:
            self._jump_to_job(self._latest_followup_job_id, open_tracking_tab=True)

    def _mark_all_followups_seen(self) -> None:
        self.db.mark_followup_alerts_seen()
        self.refresh_followup_banner()
        self.status_lbl.setText("Takip duyuruları okundu olarak işaretlendi.")

    def _jump_to_job(self, job_id: int, *, open_tracking_tab: bool = False) -> None:
        """Switch to Kamu İlanları tab and highlight the specified job."""
        self.tabs.setCurrentWidget(self.jobs_tab)
        self._selected_job_id = job_id

        # If filters hide this job, relax filters so it becomes visible
        if not any(it.job.id == job_id for it in self._current_jobs):
            self.search_edit.blockSignals(True)
            self.search_edit.clear()
            self.search_edit.blockSignals(False)
            self.only_eligible_cb.blockSignals(True)
            self.only_eligible_cb.setChecked(False)
            self.only_eligible_cb.blockSignals(False)
            self.verdict_filter.blockSignals(True)
            self.verdict_filter.setCurrentIndex(0)
            self.verdict_filter.blockSignals(False)
            self.category_filter.blockSignals(True)
            self.category_filter.setCurrentIndex(0)
            self.category_filter.blockSignals(False)
            self.source_filter.blockSignals(True)
            self.source_filter.setCurrentIndex(0)
            self.source_filter.blockSignals(False)
            self.status_filter.blockSignals(True)
            self.status_filter.setCurrentIndex(0)
            self.status_filter.blockSignals(False)
            self.refresh_jobs_table()

        for row_idx, item in enumerate(self._current_jobs):
            if item.job.id == job_id:
                self.table.selectRow(row_idx)
                self.table.scrollToItem(self.table.item(row_idx, 0))
                self._render_job_detail(item)
                break
        if open_tracking_tab:
            self.detail_tabs.setCurrentWidget(self.tracking_tab)

    def refresh_jobs_table(self) -> None:
        verdict = "uygun" if self.only_eligible_cb.isChecked() else (str(self.verdict_filter.currentData() or "") or None)
        category = str(self.category_filter.currentData() or "") or None
        source = str(self.source_filter.currentData() or "") or None
        status_val = str(self.status_filter.currentData() or "active")
        include_hidden = status_val == "gizli"
        user_status = None if status_val == "active" else status_val
        active_only = self.active_only_cb.isChecked()
        search = self.search_edit.text().strip()

        items = self.db.list_jobs(
            verdict=verdict,
            category=category,
            source=source,
            user_status=user_status,
            include_hidden=include_hidden,
            active_only=active_only,
            search=search,
            limit=300,
        )
        self._current_jobs = items
        today = date.today()

        self.table.blockSignals(True)
        self.table.setRowCount(len(items))
        selected_row = -1

        for row_idx, item in enumerate(items):
            job = item.job
            ana = item.analysis
            v_code = ana.verdict if ana else "bekliyor"
            v_label = VERDICT_LABELS.get(v_code, v_code)
            fg_hex, bg_hex = VERDICT_COLORS.get(v_code, ("#94a3b8", "#1e293b"))

            prefix = "✓ " if v_code == "uygun" else ("✕ " if v_code == "uygun_degil" else "")
            it_verdict = QTableWidgetItem(f"{prefix}{v_label}")
            it_verdict.setForeground(QBrush(QColor(fg_hex)))
            it_verdict.setBackground(QBrush(QColor(bg_hex)))
            it_verdict.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            it_verdict.setData(Qt.ItemDataRole.UserRole, job.id)

            title_display = f"{job.institution} — {job.title}" if job.institution else job.title
            it_title = QTableWidgetItem(title_display)
            it_title.setToolTip(title_display)

            it_cat = QTableWidgetItem(CATEGORY_MAP.get(job.category, job.category))
            it_cat.setTextAlignment(Qt.AlignmentFlag.AlignCenter)

            deadline_txt, deadline_color = self._format_deadline_cell(job, ana, today)
            it_dead = QTableWidgetItem(deadline_txt)
            it_dead.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            if deadline_color:
                it_dead.setForeground(QBrush(QColor(deadline_color)))

            st_label = USER_STATUS_LABELS.get(job.user_status, job.user_status)
            it_status = QTableWidgetItem(st_label)
            it_status.setTextAlignment(Qt.AlignmentFlag.AlignCenter)

            self.table.setItem(row_idx, 0, it_verdict)
            self.table.setItem(row_idx, 1, it_title)
            self.table.setItem(row_idx, 2, it_cat)
            self.table.setItem(row_idx, 3, it_dead)
            self.table.setItem(row_idx, 4, it_status)

            if self._selected_job_id is not None and job.id == self._selected_job_id:
                selected_row = row_idx

        self.table.blockSignals(False)
        if selected_row >= 0:
            self.table.selectRow(selected_row)
            self._render_job_detail(items[selected_row])
        elif items and self._selected_job_id is None:
            self.table.selectRow(0)
            self._render_job_detail(items[0])
        elif not items:
            self._selected_job_id = None
            self._set_detail_buttons_enabled(False)
            if self.only_eligible_cb.isChecked():
                self.report_browser.setHtml(
                    "<div style='color:#94a3b8; padding:20px;'>"
                    "<h3>Şu An Kesin Başvurabileceğin İlan Bulunamadı</h3>"
                    "<p>Tüm aktif ilanlar 7 şart üzerinden sıkı şekilde elendi. "
                    "<b>Sadece Başvurabileceklerimi Göster</b> işaretini kaldırarak her ilanın "
                    "neden elendiğini (bölüm, KPSS, YDS, yaş vb.) tek tek görebilirsin.</p>"
                    "</div>"
                )

        # Keep Compare & Calendar tab fed with the full unfiltered active list
        all_for_compare = self.db.list_jobs(active_only=active_only, limit=400)
        self.compare_calendar_widget.set_jobs(all_for_compare)

    @staticmethod
    def _format_deadline_cell(job, ana, today: date) -> tuple[str, str]:
        raw_disp = job.deadline or (ana.extracted_deadline if ana else "") or job.deadline_iso
        if not raw_disp:
            return "-", ""
        rem = days_until_deadline(job.deadline_iso or raw_disp, today=today)
        start_dt = parse_turkish_date(job.application_start) if job.application_start else None
        if start_dt and start_dt > today:
            return f"{raw_disp} (Başlamadı)", "#38bdf8"
        if rem is None:
            return raw_disp, ""
        if rem < 0:
            return f"{raw_disp} (Geçti)", "#ef4444"
        if rem == 0:
            return f"{raw_disp} (Bugün!)", "#ef4444"
        if rem <= 3:
            return f"{raw_disp} ({rem}g)", "#f59e0b"
        return f"{raw_disp} ({rem}g)", "#cbd5e1"

    def _on_table_selection_changed(self) -> None:
        rows = self.table.selectionModel().selectedRows()
        if not rows:
            return
        idx = rows[0].row()
        if 0 <= idx < len(self._current_jobs):
            item = self._current_jobs[idx]
            self._selected_job_id = item.job.id
            self._render_job_detail(item)

    def _set_detail_buttons_enabled(self, enabled: bool) -> None:
        for b in (
            self.open_url_btn,
            self.fav_btn,
            self.applied_btn,
            self.hide_btn,
            self.reanalyze_one_btn,
            self.merge_btn,
            self.save_tracking_btn,
            self.chat_send_btn,
        ):
            b.setEnabled(enabled)
        if not enabled:
            self.raw_text_panel.set_document("", can_refetch=False)

    def _render_job_detail(self, item: JobWithAnalysis) -> None:
        self._set_detail_buttons_enabled(True)
        job = item.job
        ana = item.analysis

        is_corr = is_correction_announcement(job.title, job.raw_text)
        if is_corr:
            self.merge_btn.setText("Düzeltmeyi Birleştir")
            self.merge_btn.setStyleSheet(
                "QPushButton { background-color: #92400e; border: 1px solid #f59e0b; color: #fef3c7; font-weight: 700; }"
                "QPushButton:hover { background-color: #b45309; }"
            )
        else:
            self.merge_btn.setText("Birleştir")
            self.merge_btn.setStyleSheet("")

        v_code = ana.verdict if ana else "bekliyor"
        v_label = VERDICT_LABELS.get(v_code, v_code)
        fg_hex, bg_hex = VERDICT_COLORS.get(v_code, ("#94a3b8", "#1e293b"))
        src_name = SOURCE_NAME_MAP.get(job.source, job.source)
        cat_name = CATEGORY_MAP.get(job.category, job.category)
        deadline = job.deadline or (ana.extracted_deadline if ana else "") or "Belirtilmedi"
        kpss = (ana.extracted_kpss if ana else "") or "Metinden kontrol ediniz"
        model_used = (ana.model_used if ana else "henüz analiz edilmedi") or "-"

        def esc(s: str) -> str:
            return html.escape(s or "")

        def bullet_list(items_list: list[str], color: str, empty_msg: str) -> str:
            if not items_list:
                return f"<p style='color:#64748b; margin:4px 0;'>{esc(empty_msg)}</p>"
            lis = "".join(f"<li style='margin-bottom:4px; color:{color};'>{esc(x)}</li>" for x in items_list)
            return f"<ul style='margin:4px 0 8px 18px; padding:0;'>{lis}</ul>"

        banner_icon = "✓" if v_code == "uygun" else ("✕" if v_code == "uygun_degil" else "•")

        # 4 Summary Badge Pills (+ Merged Correction Badge if revisions exist)
        revisions = list((job.metadata or {}).get("revisions") or [])
        badge_cells: list[str] = []
        if ana and ana.interview_status == "yok":
            badge_cells.append(
                "<span style='background-color:#064e3b; color:#6ee7b7; padding:3px 9px; "
                "font-size:11px; font-weight:700;'>✓ Mülakat: Yok</span>"
            )
        elif ana and ana.interview_status == "var":
            badge_cells.append(
                "<span style='background-color:#451a03; color:#fcd34d; padding:3px 9px; "
                "font-size:11px; font-weight:700;'>! Mülakat: Var</span>"
            )
        if ana and ana.quota_count:
            badge_cells.append(
                f"<span style='background-color:#1e293b; color:#38bdf8; padding:3px 9px; "
                f"font-size:11px; font-weight:700;'>Kontenjan: {esc(ana.quota_count)}</span>"
            )
        if ana and ana.salary_or_contract:
            badge_cells.append(
                f"<span style='background-color:#1e1b4b; color:#c4b5fd; padding:3px 9px; "
                f"font-size:11px; font-weight:700;'>{esc(ana.salary_or_contract)}</span>"
            )
        if ana and ana.application_channel:
            badge_cells.append(
                f"<span style='background-color:#172554; color:#93c5fd; padding:3px 9px; "
                f"font-size:11px; font-weight:700;'>{esc(ana.application_channel)}</span>"
            )
        if revisions:
            badge_cells.append(
                f"<span style='background-color:#4c1d95; color:#ede9fe; padding:3px 9px; "
                f"font-size:11px; font-weight:700;'>✎ {len(revisions)} Düzeltme</span>"
            )
        badges_html = (
            f"<div style='margin:6px 0 10px 0; line-height:2.1;'>{' &nbsp; '.join(badge_cells)}</div>"
            if badge_cells
            else ""
        )

        # Merged correction / amendment timeline box
        revisions_html = ""
        if revisions:
            rev_rows = []
            for rev in revisions:
                r_type = FOLLOWUP_ALERT_LABELS.get(str(rev.get("type") or "duzeltme"), "Düzeltme")
                r_date = str(rev.get("published_at") or (rev.get("merged_at") or "")[:10])
                r_title = str(rev.get("title") or "Düzeltme İlanı")
                r_url = str(rev.get("url") or "")
                old_dl = str(rev.get("old_deadline") or "")
                new_dl = str(rev.get("new_deadline") or "")
                dl_note = ""
                if new_dl:
                    dl_note = (
                        f" <span style='color:#6ee7b7; font-weight:700;'>"
                        f"(Son başvuru: {esc(old_dl or 'Yok')} → {esc(new_dl)})</span>"
                    )
                link_part = (
                    f"<a href='{esc(r_url)}' style='color:#ddd6fe;'>{esc(r_title)}</a>"
                    if r_url
                    else esc(r_title)
                )
                rev_rows.append(
                    f"<div style='margin:4px 0; font-size:12px;'>"
                    f"<b style='color:#c4b5fd;'>[{esc(r_type)}]</b> "
                    f"<span style='color:#94a3b8;'>{esc(r_date)}</span> — {link_part}{dl_note}</div>"
                )
            revisions_html = (
                "<div style='background:#1e1633; border:1px solid #6d28d9; border-radius:8px; "
                "padding:8px 11px; margin:8px 0 10px 0;'>"
                "<div style='font-size:12px; color:#c4b5fd; font-weight:700; margin-bottom:4px;'>"
                "BİRLEŞTİRİLEN DÜZELTME / EK SÜRE İLANLARI (Tam Metin sekmesinde birleştirildi)</div>"
                + "".join(rev_rows)
                + "</div>"
            )

        # 7-gate checks table
        checks_html = ""
        if ana and ana.checks:
            rows_html = ""
            for key, label in CHECK_LABELS.items():
                if key not in ana.checks:
                    continue
                ok = bool(ana.checks[key])
                badge = (
                    "<span style='color:#22c55e; font-weight:700;'>✓ Uygun</span>"
                    if ok
                    else "<span style='color:#f87171; font-weight:700;'>✕ Tutmuyor</span>"
                )
                rows_html += f"<tr><td style='padding:3px 6px; color:#cbd5e1;'>{esc(label)}</td><td style='padding:3px 6px;'>{badge}</td></tr>"
            if rows_html:
                checks_html = (
                    "<h4 style='color:#38bdf8; margin:12px 0 4px 0;'>Şart Kontrol Tablosu</h4>"
                    f"<table width='100%' cellspacing='0' cellpadding='2' style='background:#121826; border:1px solid #243045; font-size:12px;'>{rows_html}</table>"
                )

        positions_html = ""
        if ana and ana.matched_positions:
            pills = " ".join(
                f"<span style='display:inline-block; background:#052e16; border:1px solid #22c55e; color:#bbf7d0; "
                f"padding:3px 8px; border-radius:6px; margin:2px 4px 2px 0; font-size:12px;'>{esc(p)}</span>"
                for p in ana.matched_positions
            )
            positions_html = f"<h4 style='color:#22c55e; margin:12px 0 4px 0;'>Başvurabileceğin Pozisyon(lar)</h4><div>{pills}</div>"

        evidence_html = ""
        if ana and ana.evidence_quote and v_code == "uygun":
            evidence_html = (
                "<div style='background:#0c1e16; border-left:3px solid #22c55e; padding:8px 10px; margin:10px 0; font-size:12px; color:#dcfce7;'>"
                f"<b>İlandan Kanıt:</b> “{esc(ana.evidence_quote)}”</div>"
            )

        blockers_title = "Elenme Nedenleri (Neden Başvuramazsın)" if v_code == "uygun_degil" else "Notlar"
        blockers_color = "#fca5a5" if v_code == "uygun_degil" else "#fde68a"

        osym_html = ""
        if ana and ana.osym_codes:
            osym_html = (
                "<h4 style='color:#a78bfa; margin:12px 0 4px 0;'>Tespit Edilen ÖSYM Nitelik Kodları</h4>"
                + bullet_list(ana.osym_codes[:10], "#ddd6fe", "")
            )

        docs_html = ""
        if ana and ana.required_documents and v_code == "uygun":
            docs_html = (
                "<h4 style='color:#38bdf8; margin:12px 0 4px 0;'>Gerekli Belgeler (Evrak & Takip sekmesine aktarıldı)</h4>"
                + bullet_list(ana.required_documents[:10], "#bae6fd", "")
            )

        summary_txt = ana.summary if ana and ana.summary else "Henüz analiz edilmedi."

        report_html = f"""
        <div style="font-family: 'Inter', 'Noto Sans', sans-serif; color: #e2e8f0; line-height: 1.45;">
            <table width="100%" cellspacing="0" cellpadding="10" style="background-color:{bg_hex}; border:1px solid {fg_hex}; margin-bottom:10px;">
                <tr>
                    <td>
                        <span style="font-size:17px; font-weight:800; color:{fg_hex};">{banner_icon} &nbsp;{esc(v_label).upper()}</span><br/>
                        <span style="font-size:12px; color:#cbd5e1;">Motor: {esc(model_used)}</span>
                    </td>
                </tr>
            </table>

            <div style="font-size:12px; color:#38bdf8; font-weight:700; text-transform:uppercase;">{esc(job.institution or src_name)}</div>
            <h2 style="margin:4px 0 6px 0; color:#f8fafc; font-size:16px;">{esc(job.title)}</h2>
            {badges_html}
            {revisions_html}

            <table style="width:100%; border-collapse:collapse; margin-bottom:10px; font-size:12px; color:#cbd5e1;">
                <tr>
                    <td style="padding:3px 6px;"><b>Kaynak:</b> {esc(src_name)}</td>
                    <td style="padding:3px 6px;"><b>Kadro Türü:</b> {esc(cat_name)}</td>
                </tr>
                <tr>
                    <td style="padding:3px 6px;"><b>Son Başvuru:</b> {esc(deadline)}</td>
                    <td style="padding:3px 6px;"><b>Şehir:</b> {esc(job.city or 'İlan metninde')}</td>
                </tr>
                <tr>
                    <td style="padding:3px 6px;"><b>KPSS:</b> {esc(kpss)}</td>
                    <td style="padding:3px 6px;"><b>Yayın Tarihi:</b> {esc(job.published_at or '-')}</td>
                </tr>
            </table>

            <div style="background:#171f2f; border:1px solid #263248; border-radius:8px; padding:10px 12px; margin-bottom:10px;">
                <div style="font-size:12px; color:#38bdf8; font-weight:700; margin-bottom:4px;">KARAR ÖZETİ</div>
                <div>{esc(summary_txt)}</div>
            </div>

            {positions_html}
            {evidence_html}
            {checks_html}

            <h4 style="color:{'#f87171' if v_code == 'uygun_degil' else '#f59e0b'}; margin:12px 0 4px 0;">{esc(blockers_title)}</h4>
            {bullet_list(ana.reasons_against if ana else [], blockers_color, "Engelleyici şart yok.")}

            <h4 style="color:#22c55e; margin:12px 0 4px 0;">Sağlanan Şartlar</h4>
            {bullet_list(ana.reasons_for if ana else [], "#bbf7d0", "Belirgin eşleşme yok.")}

            {osym_html}
            {docs_html}

            <p style="margin-top:14px; font-size:12px;">
                <b>Resmî İlan Bağlantısı:</b> <a href="{esc(job.url)}" style="color:#38bdf8;">{esc(job.url)}</a>
            </p>
        </div>
        """
        self.report_browser.setHtml(report_html)
        self.raw_text_panel.set_document(
            job.raw_text or job.summary or "",
            pdf_count=len(job.pdf_urls or []),
            revision_count=len(revisions),
            can_refetch=bool(job.pdf_urls or job.url),
        )

        st_idx = self.stage_combo.findData(job.application_stage)
        if st_idx >= 0:
            self.stage_combo.setCurrentIndex(st_idx)

        self.checklist_widget.clear()
        checklist_items = job.checklist or [
            {"text": d, "done": False} for d in (ana.required_documents if ana else [])
        ]
        for entry in checklist_items:
            li = QListWidgetItem(str(entry.get("text") or ""))
            li.setFlags(li.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            li.setCheckState(
                Qt.CheckState.Checked if entry.get("done") else Qt.CheckState.Unchecked
            )
            self.checklist_widget.addItem(li)

        self.user_notes_edit.setPlainText(job.user_notes or "")

        # Per-job follow-up alerts inside Evrak & Takip tab
        job_alerts = self.db.list_followup_alerts(job_id=job.id) if job.id is not None else []
        if job_alerts:
            items_html = []
            for al in job_alerts[:8]:
                al_lbl = FOLLOWUP_ALERT_LABELS.get(al.alert_type, "Güncelleme")
                dt_short = (al.detected_at or "")[:10]
                items_html.append(
                    f"<div style='margin-bottom:6px; padding:5px 8px; background:#271a07; border-left:3px solid #f59e0b;'>"
                    f"<b style='color:#fbbf24;'>[{esc(al_lbl)}]</b> <span style='color:#94a3b8; font-size:11px;'>{esc(dt_short)}</span><br/>"
                    f"<a href='{esc(al.url)}' style='color:#fde68a;'>{esc(al.title)}</a></div>"
                )
            self.job_followups_browser.setHtml("".join(items_html))
            self.job_followups_lbl.show()
            self.job_followups_browser.show()
        else:
            self.job_followups_lbl.hide()
            self.job_followups_browser.hide()

        self._render_chat_transcript()

    # --- Checklist & Tracking Handlers ---

    def _add_checklist_item(self) -> None:
        text = self.new_doc_edit.text().strip()
        if not text:
            return
        li = QListWidgetItem(text)
        li.setFlags(li.flags() | Qt.ItemFlag.ItemIsUserCheckable)
        li.setCheckState(Qt.CheckState.Unchecked)
        self.checklist_widget.addItem(li)
        self.new_doc_edit.clear()

    def _remove_checklist_item(self) -> None:
        row = self.checklist_widget.currentRow()
        if row >= 0:
            self.checklist_widget.takeItem(row)

    def _save_selected_tracking(self) -> None:
        if self._selected_job_id is None:
            return
        checklist = []
        for idx in range(self.checklist_widget.count()):
            li = self.checklist_widget.item(idx)
            checklist.append(
                {"text": li.text(), "done": li.checkState() == Qt.CheckState.Checked}
            )
        stage = str(self.stage_combo.currentData() or "hazirlik")
        notes = self.user_notes_edit.toPlainText().strip()
        self.db.update_job_tracking(
            self._selected_job_id,
            application_stage=stage,
            user_notes=notes,
            checklist=checklist,
        )
        self.status_lbl.setText("Evrak kontrol listesi, aşama ve notlar kaydedildi.")
        self.refresh_jobs_table()

    # --- Interactive Job Chat ("İlana Sor") ---

    def _render_chat_transcript(self) -> None:
        if self._selected_job_id is None:
            return
        history = self._chat_histories.get(self._selected_job_id, [])
        if not history:
            self.chat_browser.setHtml(
                "<div style='color:#94a3b8; padding:12px;'>"
                "Yukarıdaki hazır sorulardan birine tıkla veya aşağıya kendi sorunu yaz — "
                "yerel Ollama modeli seçili ilanın tüm metnine göre yanıtlasın."
                "</div>"
            )
            return
        blocks: list[str] = []
        for msg in history:
            role = msg["role"]
            content = html.escape(msg["content"]).replace("\n", "<br/>")
            if role == "user":
                blocks.append(
                    f"<div style='background:#1e3a5f; color:#f8fafc; padding:8px 10px; "
                    f"border-radius:8px; margin-bottom:8px;'><b>Sen:</b> {content}</div>"
                )
            else:
                blocks.append(
                    f"<div style='background:#171f2f; border:1px solid #263248; color:#e2e8f0; "
                    f"padding:8px 10px; border-radius:8px; margin-bottom:10px;'>"
                    f"<b style='color:#38bdf8;'>Ollama:</b><br/>{content}</div>"
                )
        self.chat_browser.setHtml("".join(blocks))
        sb = self.chat_browser.verticalScrollBar()
        sb.setValue(sb.maximum())

    def _ask_job_question(self, preset_question: str | None = None) -> None:
        if self._selected_job_id is None:
            return
        if self._chat_worker and self._chat_worker.isRunning():
            return
        question = (preset_question if preset_question is not None else self.chat_input.text()).strip()
        if not question:
            return
        self.chat_input.clear()
        history = self._chat_histories.setdefault(self._selected_job_id, [])
        history.append({"role": "user", "content": question})
        self._render_chat_transcript()

        self.chat_send_btn.setEnabled(False)
        self.progress_bar.setVisible(True)
        self.status_lbl.setText("Ollama ilanı inceleyip yanıt hazırlıyor...")
        self._chat_worker = JobChatWorker(
            str(self.db.db_path), self._selected_job_id, question, history[:-1]
        )
        self._chat_worker.answered.connect(self._on_chat_answered)
        self._chat_worker.failed.connect(self._on_chat_failed)
        self._chat_worker.start()

    def _on_chat_answered(self, job_id: int, _question: str, answer: str) -> None:
        self.chat_send_btn.setEnabled(True)
        self.progress_bar.setVisible(False)
        self.status_lbl.setText("Ollama yanıtladı.")
        self._chat_histories.setdefault(job_id, []).append({"role": "assistant", "content": answer})
        if job_id == self._selected_job_id:
            self._render_chat_transcript()

    def _on_chat_failed(self, err: str) -> None:
        self.chat_send_btn.setEnabled(True)
        self.progress_bar.setVisible(False)
        self.status_lbl.setText(f"Sohbet hatası: {err}")
        if self._selected_job_id is not None:
            self._chat_histories.setdefault(self._selected_job_id, []).append(
                {"role": "assistant", "content": f"Hata: {err}"}
            )
            self._render_chat_transcript()

    def _clear_job_chat(self) -> None:
        if self._selected_job_id is not None:
            self._chat_histories.pop(self._selected_job_id, None)
            self._render_chat_transcript()

    # --- ÖSYM Qualification Code Dictionary ---

    def _open_osym_dictionary(self) -> None:
        dlg = OsymCodesDialog(
            allow_add_to_profile=True,
            allow_search_jobs=True,
            parent=self,
        )
        dlg.search_in_jobs_requested.connect(self._search_osym_code_in_jobs)
        dlg.add_department_requested.connect(self._add_department_from_dictionary)
        dlg.exec()

    def _search_osym_code_in_jobs(self, code: str) -> None:
        self.tabs.setCurrentWidget(self.jobs_tab)
        self.search_edit.setText(code)
        self.status_lbl.setText(f"İlanlarda ÖSYM {code} kodu filtrelendi.")

    def _add_department_from_dictionary(self, dept: str) -> None:
        added = self.profile_widget.add_department(dept)
        if added:
            self.status_lbl.setText(
                f"'{dept}' profil bölüm listesine eklendi (kalıcı olması için Profilim sekmesinde Kaydet'e basın)."
            )
        else:
            self.status_lbl.setText(f"'{dept}' zaten profil bölüm listenizde mevcut.")

    # --- Exporters (.ics / .csv) ---

    def _export_ics(self) -> None:
        if not self._current_jobs:
            QMessageBox.information(self, "Takvim Aktarımı", "Dışa aktarılacak aktif ilan bulunamadı.")
            return
        path, _ = QFileDialog.getSaveFileName(
            self,
            "Son Başvuru Tarihlerini Takvime Aktar (.ics)",
            "kamuradar-ilanlar.ics",
            "iCalendar (*.ics)",
        )
        if not path:
            return
        count = export_jobs_to_ics(self._current_jobs, path)
        self.status_lbl.setText(f"{count} ilan takvim dosyasına aktarıldı: {path}")

    def _export_csv(self) -> None:
        if not self._current_jobs:
            QMessageBox.information(self, "CSV Aktarımı", "Dışa aktarılacak aktif ilan bulunamadı.")
            return
        path, _ = QFileDialog.getSaveFileName(
            self,
            "İlan Listesini CSV Olarak Kaydet",
            "kamuradar-ilanlar.csv",
            "CSV Dosyası (*.csv)",
        )
        if not path:
            return
        count = export_jobs_to_csv(self._current_jobs, path)
        self.status_lbl.setText(f"{count} ilan CSV dosyasına aktarıldı: {path}")

    # --- Scan / Analysis Workers ---

    def _set_busy(self, busy: bool, message: str = "") -> None:
        self.scan_btn.setEnabled(not busy)
        self.reanalyze_all_btn.setEnabled(not busy)
        self.reanalyze_one_btn.setEnabled(not busy and self._selected_job_id is not None)
        self.raw_text_panel.refetch_ocr_btn.setEnabled(not busy and self._selected_job_id is not None)
        self.progress_bar.setVisible(busy)
        if message:
            self.status_lbl.setText(message)

    def start_scan(self) -> None:
        if self._scan_worker and self._scan_worker.isRunning():
            return
        self._set_busy(True, "Kamu ilanları taranıyor...")
        self._scan_worker = ScanWorker(str(self.db.db_path), notify=True)
        self._scan_worker.progress_changed.connect(self.status_lbl.setText)
        self._scan_worker.scan_finished.connect(self._on_scan_finished)
        self._scan_worker.scan_failed.connect(self._on_worker_failed)
        self._scan_worker.start()

    def _on_scan_finished(self, summary: ScanSummary) -> None:
        self._set_busy(False)
        errors = [f"{sr.source_name}: {sr.error}" for sr in summary.source_results if not sr.ok]
        msg = (
            f"Tarama tamamlandı: {summary.total_fetched} aktif ilan çekildi "
            f"({summary.total_new} yeni), {summary.analyzed_count} analiz, "
            f"{summary.eligible_count} uygun."
        )
        if summary.merged_corrections:
            msg += f" | {summary.merged_corrections} düzeltme ilanı birleştirildi"
        if summary.reminded_count:
            msg += f" | {summary.reminded_count} son başvuru hatırlatması"
        if summary.followup_count:
            msg += f" | {summary.followup_count} takip duyurusu!"
        if errors:
            msg += f" | Uyarı ({len(errors)} kaynak): {errors[0][:80]}"
        self.status_lbl.setText(msg)
        self.refresh_stats()
        self.refresh_followup_banner()
        self.refresh_jobs_table()

    def start_reanalyze_all(self) -> None:
        if self._reanalyze_all_worker and self._reanalyze_all_worker.isRunning():
            return
        self._set_busy(True, "Aktif ilanlar güncel profille yeniden analiz ediliyor...")
        self._reanalyze_all_worker = ReanalyzeAllWorker(str(self.db.db_path))
        self._reanalyze_all_worker.progress_changed.connect(self.status_lbl.setText)
        self._reanalyze_all_worker.finished_all.connect(self._on_reanalyze_all_finished)
        self._reanalyze_all_worker.failed.connect(self._on_worker_failed)
        self._reanalyze_all_worker.start()

    def _on_reanalyze_all_finished(self, analyzed: int, eligible: int) -> None:
        self._set_busy(
            False,
            f"Yeniden analiz bitti: {analyzed} ilan incelendi, {eligible} başvurabileceğin ilan bulundu.",
        )
        self.refresh_stats()
        self.refresh_jobs_table()

    def _reanalyze_selected(self) -> None:
        if self._selected_job_id is None:
            return
        if self._reanalyze_job_worker and self._reanalyze_job_worker.isRunning():
            return
        self._set_busy(True, "Seçili ilan Ollama ile analiz ediliyor...")
        self._reanalyze_job_worker = ReanalyzeJobWorker(str(self.db.db_path), self._selected_job_id)
        self._reanalyze_job_worker.finished_job.connect(self._on_reanalyze_one_finished)
        self._reanalyze_job_worker.failed.connect(self._on_worker_failed)
        self._reanalyze_job_worker.start()

    def _on_reanalyze_one_finished(self, job_id: int, _analysis) -> None:
        self._set_busy(False, f"İlan #{job_id} analizi güncellendi.")
        self.refresh_stats()
        self.refresh_jobs_table()

    def _handle_ctrl_f(self) -> None:
        """Context-aware Ctrl+F: search inside extracted full text when a job is selected."""
        if self.tabs.currentWidget() is self.jobs_tab:
            if self._selected_job_id is not None and self.raw_text_view.toPlainText().strip():
                self.detail_tabs.setCurrentWidget(self.raw_text_panel)
                self.raw_text_panel.open_find_bar()
                return
            self.search_edit.setFocus()
            self.search_edit.selectAll()

    def _refetch_selected_ocr(self) -> None:
        if self._selected_job_id is None:
            return
        if self._refetch_ocr_worker and self._refetch_ocr_worker.isRunning():
            return
        self._set_busy(True, "PDF ve görseller yeniden indirilip OCR ile okunuyor...")
        self._refetch_ocr_worker = RefetchOcrWorker(str(self.db.db_path), self._selected_job_id)
        self._refetch_ocr_worker.progress_changed.connect(self.status_lbl.setText)
        self._refetch_ocr_worker.finished_refetch.connect(self._on_refetch_ocr_finished)
        self._refetch_ocr_worker.failed.connect(self._on_worker_failed)
        self._refetch_ocr_worker.start()

    def _on_refetch_ocr_finished(self, job_id: int, ok: bool, message: str, _analysis) -> None:
        self._set_busy(False, message or f"İlan #{job_id} PDF/OCR yenilendi.")
        self.refresh_stats()
        self.refresh_jobs_table()
        if not ok and message:
            QMessageBox.information(self, "PDF / OCR Yenileme", message)

    def _open_merge_correction_dialog(self) -> None:
        if self._selected_job_id is None:
            return
        item = self.db.get_job(self._selected_job_id)
        if not item:
            return
        dlg = MergeCorrectionDialog(self.db, item.job, parent=self)
        if dlg.exec() == MergeCorrectionDialog.DialogCode.Accepted:
            self.refresh_stats()
            self.refresh_followup_banner()
            if dlg.merged_target_id is not None:
                self._selected_job_id = dlg.merged_target_id
                self.refresh_jobs_table()
                self._jump_to_job(dlg.merged_target_id)
                self._reanalyze_selected()
            else:
                self.refresh_jobs_table()
            if dlg.result_message:
                self.status_lbl.setText(dlg.result_message)

    def _on_worker_failed(self, err: str) -> None:
        self._set_busy(False, f"Hata: {err}")
        QMessageBox.warning(self, "İşlem Hatası", err)

    def _open_selected_url(self) -> None:
        if self._selected_job_id is None:
            return
        item = self.db.get_job(self._selected_job_id)
        if item and item.job.url:
            QDesktopServices.openUrl(QUrl(item.job.url))
            if item.job.user_status == "yeni":
                self.db.set_job_status(self._selected_job_id, "incelendi")
                self.refresh_jobs_table()

    def _set_selected_status(self, status: str) -> None:
        if self._selected_job_id is None:
            return
        self.db.set_job_status(self._selected_job_id, status)
        self.refresh_stats()
        self.refresh_jobs_table()
        self.status_lbl.setText(f"İlan durumu '{USER_STATUS_LABELS.get(status, status)}' olarak güncellendi.")

    # --- Profile & Settings Callbacks ---

    def _on_profile_saved(self, profile: UserProfile, trigger_reanalyze: bool) -> None:
        self.db.save_profile(profile)
        if profile.full_name.strip():
            self.db.rename_profile(self.db.get_active_profile_id(), profile.full_name.strip())
        self._sync_profiles_ui()
        self.onboarding_bar.setVisible(not profile.is_configured())
        self.status_lbl.setText("Profil kaydedildi.")
        if trigger_reanalyze:
            self.tabs.setCurrentWidget(self.jobs_tab)
            self.start_reanalyze_all()

    def _on_profile_switched(self, profile_id: str) -> None:
        prof = self.db.switch_profile(profile_id)
        self.profile_widget.load_profile(prof)
        self._sync_profiles_ui()
        self.onboarding_bar.setVisible(not prof.is_configured())
        self.status_lbl.setText(
            "Aktif profil değiştirildi. İlanları bu profile göre taramak için 'Tümünü Analiz Et' butonuna tıklayabilirsin."
        )

    def _on_profile_created(self, name: str) -> None:
        _pid, prof = self.db.create_profile(name, UserProfile(full_name=name), activate=True)
        self.profile_widget.load_profile(prof)
        self._sync_profiles_ui()
        self.onboarding_bar.setVisible(not prof.is_configured())
        self.status_lbl.setText(f"Yeni profil oluşturuldu ve aktifleştirildi: {name}")

    def _on_profile_deleted(self, profile_id: str) -> None:
        if self.db.delete_profile(profile_id):
            prof = self.db.get_profile()
            self.profile_widget.load_profile(prof)
            self._sync_profiles_ui()
            self.onboarding_bar.setVisible(not prof.is_configured())
            self.status_lbl.setText("Profil silindi.")

    def _on_toggle_mobile_server(self, start: bool) -> None:
        if start:
            settings = self.settings_widget.build_settings()
            self.db.save_settings(settings)
            try:
                url = self._mobile_server.start(
                    self.db,
                    host=settings.api_host or "0.0.0.0",
                    port=int(settings.api_port or 8765),
                    token=settings.api_token or "",
                )
                self.settings_widget.set_mobile_server_state(True, url=url)
                self.status_lbl.setText(f"Mobil Web (PWA) sunucusu başlatıldı: {url}")
            except Exception as exc:
                self.settings_widget.set_mobile_server_state(False, error=str(exc))
                self.status_lbl.setText(f"Mobil sunucu başlatılamadı: {exc}")
        else:
            self._mobile_server.stop()
            self.settings_widget.set_mobile_server_state(False)
            self.status_lbl.setText("Mobil Web (PWA) sunucusu durduruldu.")

    def _on_settings_saved(self, settings: AppSettings) -> None:
        self.db.save_settings(settings)
        self.active_only_cb.blockSignals(True)
        self.active_only_cb.setChecked(settings.hide_expired)
        self.active_only_cb.blockSignals(False)
        self._apply_timer_interval()
        if settings.auto_check_updates:
            if not self._periodic_update_timer.isActive():
                self._periodic_update_timer.start(5 * 60 * 1000)
        else:
            self._periodic_update_timer.stop()
        self.status_lbl.setText("Ayarlar kaydedildi.")
        self.refresh_stats()
        self.refresh_jobs_table()
        self.settings_widget.check_ollama_now()

    def _on_ollama_status_changed(self, ready: bool, msg: str, active_model: str = "") -> None:
        settings = self.db.get_settings()
        model_label = active_model.strip() or settings.ollama_model
        if ready and active_model.strip() and settings.ollama_model != active_model.strip():
            settings.ollama_model = active_model.strip()
            self.db.save_settings(settings)
        if ready:
            self.ollama_pill.setText(f"Ollama: {model_label}")
            self.ollama_pill.setStyleSheet(
                "background-color: #052e16; border: 1px solid #22c55e; border-radius: 12px; "
                "padding: 5px 11px; color: #86efac; font-size: 12px; font-weight: 700;"
            )
        else:
            self.ollama_pill.setText("Ollama: Bağlı Değil (Ön Eleme)")
            self.ollama_pill.setStyleSheet(
                "background-color: #451a03; border: 1px solid #f59e0b; border-radius: 12px; "
                "padding: 5px 11px; color: #fde68a; font-size: 12px; font-weight: 700;"
            )
        self.ollama_pill.setToolTip(msg)

    # --- GitHub Auto-Update & 1-Click Auto-Restart ---

    def _maybe_auto_check_updates(self) -> None:
        if self.db.get_settings().auto_check_updates:
            self.check_for_updates_now(silent=True)

    def check_for_updates_now(self, *, silent: bool = False) -> None:
        if self._update_check_worker and self._update_check_worker.isRunning():
            return
        if self._update_apply_worker and self._update_apply_worker.isRunning():
            return
        self._update_check_silent = silent
        self._last_update_check_ts = time.monotonic()
        if not silent:
            self.status_lbl.setText("GitHub'dan güncelleme kontrol ediliyor...")
        self.settings_widget.set_update_status(
            "GitHub'dan son sürüm kontrol ediliyor...", color="#38bdf8", busy=True
        )
        self._update_check_worker = UpdateCheckWorker()
        self._update_check_worker.checked.connect(self._on_update_checked)
        self._update_check_worker.start()

    def _on_update_checked(self, result: UpdateCheckResult) -> None:
        self._last_update_check = result
        if result.error:
            self.settings_widget.set_update_status(result.error, color="#f59e0b", busy=False)
            if not self._update_check_silent:
                self.status_lbl.setText(result.error)
            return

        if result.update_available:
            rem_tag = f"v{result.remote_version}"
            if result.short_remote_commit:
                rem_tag += f" ({result.short_remote_commit})"
            msg_part = f" — {result.commit_message[:90]}" if result.commit_message else ""
            banner_txt = f"Yeni KamuRadar güncellemesi hazır: {rem_tag}{msg_part}"
            self.update_bar_lbl.setText(banner_txt)
            self.update_now_btn.setEnabled(True)
            self.update_bar.show()

            btn_label = (
                f"↑ Güncelleme Var (v{result.remote_version})"
                if result.remote_version and result.remote_version != result.current_version
                else "↑ Güncelleme Var"
            )
            self.header_update_btn.setText(btn_label)
            self.header_update_btn.setToolTip(
                f"Yeni güncelleme: {rem_tag}\n{result.commit_message or 'GitHub üzerinde yeni sürüm hazır.'}\n"
                "Tıkla: otomatik günceller ve uygulamayı yeniden başlatır."
            )
            self.header_update_btn.setEnabled(True)
            self.header_update_btn.show()

            self.settings_widget.set_update_status(
                f"Yeni güncelleme var: {rem_tag}{msg_part}", color="#4ade80", busy=False
            )
            if not self._update_check_silent:
                self.status_lbl.setText(f"Yeni sürüm bulundu: {rem_tag}")

            # Notify once per remote commit if window is hidden in tray
            commit_key = result.remote_commit or result.remote_version
            if (
                commit_key
                and commit_key != self._notified_update_commit
                and not self.isVisible()
                and self.db.get_settings().desktop_notifications
            ):
                self._notified_update_commit = commit_key
                self.tray.notify(
                    f"KamuRadar Güncellemesi Hazır ({rem_tag})",
                    "Uygulamayı açıp sağ üstteki '↑ Güncelleme Var' tuşuna tıklayarak tek tıkla güncelleyebilirsin.",
                )
        else:
            self.header_update_btn.hide()
            self.update_bar.hide()
            cur_tag = f"v{result.current_version}"
            if result.short_current_commit:
                cur_tag += f" ({result.short_current_commit})"
            ok_txt = f"En güncel sürümü kullanıyorsunuz ({cur_tag})."
            self.settings_widget.set_update_status(ok_txt, color="#4ade80", busy=False)
            if not self._update_check_silent:
                self.status_lbl.setText(ok_txt)

    def start_apply_update(self, *, force: bool = False) -> None:
        if self._update_apply_worker and self._update_apply_worker.isRunning():
            return
        self.update_now_btn.setEnabled(False)
        self.header_update_btn.setEnabled(False)
        self.header_update_btn.setText("Güncelleniyor...")
        self.progress_bar.show()
        self.status_lbl.setText("Güncelleme başlatılıyor...")
        self.settings_widget.set_update_status(
            "Güncelleme indiriliyor ve kuruluyor...", color="#38bdf8", busy=True
        )
        self._update_apply_worker = UpdateApplyWorker(
            force=force,
            check_result=self._last_update_check if (self._last_update_check and self._last_update_check.update_available) else None,
        )
        self._update_apply_worker.progress_changed.connect(self._on_update_progress)
        self._update_apply_worker.finished_update.connect(self._on_update_applied)
        self._update_apply_worker.start()

    def _on_update_progress(self, msg: str) -> None:
        self.status_lbl.setText(msg)
        self.settings_widget.set_update_status(msg, color="#38bdf8", busy=True)

    def _on_update_applied(self, res: UpdateApplyResult) -> None:
        self.progress_bar.hide()
        self.update_now_btn.setEnabled(True)

        if not res.ok:
            self.header_update_btn.setText("↑ Güncelleme Var")
            self.header_update_btn.setEnabled(True)
            self.status_lbl.setText(f"Güncelleme başarısız: {res.message[:90]}")
            self.settings_widget.set_update_status(res.message, color="#f87171", busy=False)
            QMessageBox.warning(self, "Güncelleme Hatası", res.message)
            return

        if not res.restart_required:
            self.header_update_btn.hide()
            self.update_bar.hide()
            self.status_lbl.setText(res.message)
            self.settings_widget.set_update_status(res.message, color="#4ade80", busy=False)
            QMessageBox.information(self, "KamuRadar Güncel", res.message)
            return

        # One-click seamless auto-restart (no extra confirmation prompt needed!)
        self.update_bar.hide()
        self.header_update_btn.setText("✓ Yeniden başlatılıyor...")
        self.header_update_btn.setEnabled(False)
        self.header_update_btn.show()
        self.status_lbl.setText(f"{res.message} Uygulama otomatik yeniden başlatılıyor...")
        self.settings_widget.set_update_status(
            f"{res.message} Uygulama yeniden başlatılıyor...",
            color="#4ade80",
            busy=True,
        )
        self._restart_timer.start(900)

    def restart_app(self) -> None:
        """Cleanly release single-instance lock, relaunch updated KamuRadar, and quit."""
        self._force_quit = True
        self._stop_workers()
        self.tray.hide()
        if self._instance_server is not None:
            try:
                from PySide6.QtNetwork import QLocalServer

                self._instance_server.close()
                QLocalServer.removeServer("kamuradar-single-instance")
            except Exception:
                pass
        relaunch_app(db_path=self._custom_db_path)
        QApplication.quit()

    # --- Window / Tray Lifecycle ---

    def _restore_from_tray(self) -> None:
        self.show()
        self.showNormal()
        self.raise_()
        self.activateWindow()
        if (
            self.db.get_settings().auto_check_updates
            and (time.monotonic() - self._last_update_check_ts) > 60.0
        ):
            self.check_for_updates_now(silent=True)

    def closeEvent(self, event: QCloseEvent) -> None:
        settings = self.db.get_settings()
        if not self._force_quit and settings.minimize_to_tray and self.tray.tray is not None:
            event.ignore()
            self.hide()
            self.tray.notify(
                "KamuRadar arka planda çalışıyor",
                "Yeni kamu ilanları otomatik olarak taranmaya devam edecek.",
            )
            return
        self._stop_workers()
        self.tray.hide()
        event.accept()

    def quit_app(self) -> None:
        self._force_quit = True
        self._stop_workers()
        self.tray.hide()
        QApplication.quit()

    def _stop_workers(self) -> None:
        self._mobile_server.stop()
        for timer in (self._startup_update_timer, self._periodic_update_timer, self._restart_timer):
            if timer.isActive():
                timer.stop()
        workers = [
            self._scan_worker,
            self._reanalyze_job_worker,
            self._refetch_ocr_worker,
            self._reanalyze_all_worker,
            self._chat_worker,
            self._update_check_worker,
            self._update_apply_worker,
            getattr(self.settings_widget, "_ollama_worker", None),
        ]
        for worker in workers:
            if worker and worker.isRunning():
                worker.wait(5000)


def _configure_wayland_env() -> None:
    """Prefer native Wayland with automatic XWayland fallback (ideal for CachyOS COSMIC)."""
    import os

    if "QT_QPA_PLATFORM" not in os.environ and os.environ.get("WAYLAND_DISPLAY"):
        os.environ["QT_QPA_PLATFORM"] = "wayland;xcb"


def run_gui(db_path: str | None = None, *, start_minimized: bool = False) -> int:
    from PySide6.QtNetwork import QLocalServer, QLocalSocket

    _configure_wayland_env()

    app = QApplication.instance() or QApplication([])
    app.setApplicationName(__app_name__)
    app.setApplicationVersion(__version__)
    app.setDesktopFileName("kamuradar")
    app.setStyleSheet(DARK_STYLESHEET)

    server_name = "kamuradar-single-instance"
    probe = QLocalSocket()
    probe.connectToServer(server_name)
    if probe.waitForConnected(250):
        probe.write(b"show")
        probe.flush()
        probe.waitForBytesWritten(250)
        probe.disconnectFromServer()
        return 0

    QLocalServer.removeServer(server_name)
    instance_server = QLocalServer(app)
    instance_server.listen(server_name)

    db = Database(db_path)
    win = MainWindow(
        db,
        start_minimized=start_minimized,
        instance_server=instance_server,
        custom_db_path=db_path,
    )

    def _on_second_instance() -> None:
        conn = instance_server.nextPendingConnection()
        if conn:
            conn.readAll()
            conn.close()
        win._restore_from_tray()

    instance_server.newConnection.connect(_on_second_instance)

    if not start_minimized:
        win.show()
    code = app.exec()
    instance_server.close()
    return code
