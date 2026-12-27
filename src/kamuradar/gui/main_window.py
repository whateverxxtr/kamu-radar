"""Main Qt6 desktop window for KamuRadar."""

from __future__ import annotations

import html

from PySide6.QtCore import Qt, QTimer, QUrl
from PySide6.QtGui import QAction, QBrush, QCloseEvent, QColor, QDesktopServices, QKeySequence
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QComboBox,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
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
    JOB_CATEGORIES,
    USER_STATUS_LABELS,
    VERDICT_LABELS,
    AppSettings,
    JobWithAnalysis,
    ScanSummary,
    UserProfile,
)
from kamuradar.gui.icons import create_app_icon
from kamuradar.gui.profile_widget import ProfileWidget
from kamuradar.gui.settings_widget import SettingsWidget
from kamuradar.gui.theme import DARK_STYLESHEET, VERDICT_COLORS
from kamuradar.gui.tray import TrayController
from kamuradar.gui.workers import ReanalyzeAllWorker, ReanalyzeJobWorker, ScanWorker
from kamuradar.scrapers.registry import get_all_scrapers


CATEGORY_MAP = dict(JOB_CATEGORIES)
SOURCE_NAME_MAP = {s.source_id: s.display_name for s in get_all_scrapers()}


class MainWindow(QMainWindow):
    def __init__(self, db: Database, *, start_minimized: bool = False) -> None:
        super().__init__()
        self.db = db
        self._force_quit = False
        self._current_jobs: list[JobWithAnalysis] = []
        self._selected_job_id: int | None = None
        self._scan_worker: ScanWorker | None = None
        self._reanalyze_job_worker: ReanalyzeJobWorker | None = None
        self._reanalyze_all_worker: ReanalyzeAllWorker | None = None

        self.setWindowTitle(f"{__app_name__} v{__version__} — Kamu İlanları AI Takipçisi")
        self.setWindowIcon(create_app_icon())
        self.resize(1340, 820)
        self.setMinimumSize(1020, 640)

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
        sub_lbl = QLabel("Türkiye Kamu İlanları • Yerel Ollama Uygunluk Analizi")
        sub_lbl.setStyleSheet("font-size: 12px; color: #94a3b8;")
        title_col.addWidget(app_lbl)
        title_col.addWidget(sub_lbl)
        header.addLayout(title_col)

        header.addSpacing(12)

        # Stat pills
        self.stat_total = self._make_stat_card("Toplam", "0", "#cbd5e1")
        self.stat_uygun = self._make_stat_card("Uygun", "0", "#22c55e")
        self.stat_kismen = self._make_stat_card("Kısmen", "0", "#f59e0b")
        self.stat_favori = self._make_stat_card("Favori", "0", "#38bdf8")
        for card in (self.stat_total, self.stat_uygun, self.stat_kismen, self.stat_favori):
            header.addWidget(card)

        header.addStretch()

        self.ollama_pill = QLabel("Ollama: kontrol ediliyor...")
        self.ollama_pill.setStyleSheet(
            "background-color: #1e293b; border: 1px solid #334155; border-radius: 12px; "
            "padding: 5px 11px; color: #94a3b8; font-size: 12px; font-weight: 600;"
        )
        header.addWidget(self.ollama_pill)

        self.reanalyze_all_btn = QPushButton("Tümünü Yeniden Analiz Et")
        self.reanalyze_all_btn.clicked.connect(self.start_reanalyze_all)
        header.addWidget(self.reanalyze_all_btn)

        self.scan_btn = QPushButton("Şimdi Tara")
        self.scan_btn.setObjectName("primaryBtn")
        self.scan_btn.clicked.connect(self.start_scan)
        header.addWidget(self.scan_btn)

        root.addLayout(header)

        # Onboarding banner if profile isn't configured yet
        self.onboarding_bar = QFrame()
        self.onboarding_bar.setStyleSheet(
            "QFrame { background-color: #172554; border: 1px solid #1d4ed8; border-radius: 8px; padding: 6px 10px; }"
        )
        ob_layout = QHBoxLayout(self.onboarding_bar)
        ob_layout.setContentsMargins(8, 4, 8, 4)
        ob_lbl = QLabel(
            "Profilin henüz tanımlanmadı. Bölümünü, KPSS puanlarını ve tercihlerini girerek Ollama'nın sana özel ilanları seçmesini sağla."
        )
        ob_lbl.setStyleSheet("color: #dbeafe; border: none;")
        ob_btn = QPushButton("Profilimi Doldur")
        ob_btn.setObjectName("primaryBtn")
        ob_btn.clicked.connect(lambda: self.tabs.setCurrentIndex(1))
        ob_layout.addWidget(ob_lbl, 1)
        ob_layout.addWidget(ob_btn)
        root.addWidget(self.onboarding_bar)

        # Main Tabs
        self.tabs = QTabWidget()
        self.jobs_tab = self._build_jobs_tab()
        self.profile_widget = ProfileWidget()
        self.profile_widget.profile_saved.connect(self._on_profile_saved)

        self.settings_widget = SettingsWidget()
        self.settings_widget.settings_saved.connect(self._on_settings_saved)
        self.settings_widget.ollama_status_changed.connect(self._on_ollama_status_changed)

        self.tabs.addTab(self.jobs_tab, "Kamu İlanları")
        self.tabs.addTab(self.profile_widget, "Profilim")
        self.tabs.addTab(self.settings_widget, "Ayarlar && Ollama")
        root.addWidget(self.tabs, 1)

        self.setCentralWidget(central)

        # Status bar with live progress indicator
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

        # Filter bar
        flt = QHBoxLayout()
        flt.setSpacing(8)

        self.search_edit = QLineEdit()
        self.search_edit.setPlaceholderText("Kurum, unvan, şehir veya metin içinde ara...")
        self.search_edit.textChanged.connect(self.refresh_jobs_table)
        flt.addWidget(self.search_edit, 2)

        self.verdict_filter = QComboBox()
        self.verdict_filter.addItem("Tüm Uygunluklar", "")
        self.verdict_filter.addItem("Uygun + Kısmen Uygun", "uygun_ve_kismen")
        self.verdict_filter.addItem("Sadece Uygun", "uygun")
        self.verdict_filter.addItem("Kısmen Uygun", "kismen_uygun")
        self.verdict_filter.addItem("İncelenmeli (Belirsiz)", "belirsiz")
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

        # Splitter: table on left, AI detail panel on right
        splitter = QSplitter(Qt.Orientation.Horizontal)

        # Left: Jobs table
        self.table = QTableWidget(0, 6)
        self.table.setHorizontalHeaderLabels(
            ["Uygunluk", "Skor", "Kurum / İlan Başlığı", "Kadro", "Son Başvuru", "Durum"]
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
        hh.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        hh.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        hh.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        hh.setSectionResizeMode(4, QHeaderView.ResizeMode.ResizeToContents)
        hh.setSectionResizeMode(5, QHeaderView.ResizeMode.ResizeToContents)

        self.table.itemSelectionChanged.connect(self._on_table_selection_changed)
        self.table.cellDoubleClicked.connect(lambda _r, _c: self._open_selected_url())
        splitter.addWidget(self.table)

        # Right: Detail & AI Report pane
        detail_box = QWidget()
        detail_lay = QVBoxLayout(detail_box)
        detail_lay.setContentsMargins(6, 0, 0, 0)
        detail_lay.setSpacing(8)

        # Action toolbar for selected job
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

        for b in (self.open_url_btn, self.fav_btn, self.applied_btn, self.hide_btn, self.reanalyze_one_btn):
            b.setEnabled(False)
            act_row.addWidget(b)
        detail_lay.addLayout(act_row)

        self.detail_tabs = QTabWidget()
        self.report_browser = QTextBrowser()
        self.report_browser.setOpenExternalLinks(True)
        self.report_browser.setHtml(
            "<div style='color:#94a3b8; padding: 20px;'>"
            "<h3>İlan Seçilmedi</h3>"
            "<p>Soldaki listeden bir kamu ilanı seçerek Ollama uygunluk raporunu ve detaylarını inceleyebilirsin.</p>"
            "<p>İlk kez açıyorsan üstteki <b>Şimdi Tara</b> butonuna basarak güncel kamu ilanlarını çekebilirsin.</p>"
            "</div>"
        )

        self.raw_text_view = QPlainTextEdit()
        self.raw_text_view.setReadOnly(True)
        self.raw_text_view.setPlaceholderText("Seçili ilanın tam metni / PDF içeriği burada görünür.")

        self.detail_tabs.addTab(self.report_browser, "AI Uygunluk Raporu")
        self.detail_tabs.addTab(self.raw_text_view, "Tam İlan Metni / PDF")
        detail_lay.addWidget(self.detail_tabs, 1)

        splitter.addWidget(detail_box)
        splitter.setSizes([760, 540])
        layout.addWidget(splitter, 1)
        return tab

    def _setup_shortcuts(self) -> None:
        quit_act = QAction("Çıkış", self)
        quit_act.setShortcut(QKeySequence.StandardKey.Quit)
        quit_act.triggered.connect(self.quit_app)
        self.addAction(quit_act)

        refresh_act = QAction("Tara", self)
        refresh_act.setShortcut(QKeySequence("F5"))
        refresh_act.triggered.connect(self.start_scan)
        self.addAction(refresh_act)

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

    def _load_initial_state(self) -> None:
        profile = self.db.get_profile()
        settings = self.db.get_settings()
        self.profile_widget.load_profile(profile)
        self.settings_widget.load_settings(settings)
        self.onboarding_bar.setVisible(not profile.is_configured())
        self.refresh_stats()
        self.refresh_jobs_table()
        self.settings_widget.check_ollama_now()

        last_log = self.db.get_last_scan_log()
        if last_log:
            self.status_lbl.setText(
                f"Son tarama: {last_log['finished_at'][:19].replace('T', ' ')} UTC • "
                f"{last_log['total_fetched']} ilan çekildi, {last_log['eligible_count']} uygun."
            )

    # --- Data & Refresh ---

    def refresh_stats(self) -> None:
        stats = self.db.get_stats()
        self.stat_total.val_label.setText(str(stats["total"]))  # type: ignore[attr-defined]
        self.stat_uygun.val_label.setText(str(stats["uygun"]))  # type: ignore[attr-defined]
        self.stat_kismen.val_label.setText(str(stats["kismen_uygun"]))  # type: ignore[attr-defined]
        self.stat_favori.val_label.setText(str(stats["favori"]))  # type: ignore[attr-defined]
        self.tray.update_badge(stats["uygun"] + stats["kismen_uygun"])

    def refresh_jobs_table(self) -> None:
        verdict = str(self.verdict_filter.currentData() or "") or None
        category = str(self.category_filter.currentData() or "") or None
        source = str(self.source_filter.currentData() or "") or None
        status_val = str(self.status_filter.currentData() or "active")
        include_hidden = status_val == "gizli"
        user_status = None if status_val == "active" else status_val
        search = self.search_edit.text().strip()

        items = self.db.list_jobs(
            verdict=verdict,
            category=category,
            source=source,
            user_status=user_status,
            include_hidden=include_hidden,
            search=search,
            limit=300,
        )
        self._current_jobs = items

        self.table.blockSignals(True)
        self.table.setRowCount(len(items))
        selected_row = -1

        for row_idx, item in enumerate(items):
            job = item.job
            ana = item.analysis
            v_code = ana.verdict if ana else "bekliyor"
            v_label = VERDICT_LABELS.get(v_code, v_code)
            score = ana.score if ana else 0
            fg_hex, bg_hex = VERDICT_COLORS.get(v_code, ("#94a3b8", "#1e293b"))

            it_verdict = QTableWidgetItem(v_label)
            it_verdict.setForeground(QBrush(QColor(fg_hex)))
            it_verdict.setBackground(QBrush(QColor(bg_hex)))
            it_verdict.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            it_verdict.setData(Qt.ItemDataRole.UserRole, job.id)

            it_score = QTableWidgetItem(f"%{score}" if ana else "-")
            it_score.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            it_score.setForeground(QBrush(QColor(fg_hex)))

            title_display = f"{job.institution} — {job.title}" if job.institution else job.title
            it_title = QTableWidgetItem(title_display)
            it_title.setToolTip(title_display)

            it_cat = QTableWidgetItem(CATEGORY_MAP.get(job.category, job.category))
            it_cat.setTextAlignment(Qt.AlignmentFlag.AlignCenter)

            deadline_txt = job.deadline or (ana.extracted_deadline if ana else "") or "-"
            it_dead = QTableWidgetItem(deadline_txt)
            it_dead.setTextAlignment(Qt.AlignmentFlag.AlignCenter)

            st_label = USER_STATUS_LABELS.get(job.user_status, job.user_status)
            it_status = QTableWidgetItem(st_label)
            it_status.setTextAlignment(Qt.AlignmentFlag.AlignCenter)

            self.table.setItem(row_idx, 0, it_verdict)
            self.table.setItem(row_idx, 1, it_score)
            self.table.setItem(row_idx, 2, it_title)
            self.table.setItem(row_idx, 3, it_cat)
            self.table.setItem(row_idx, 4, it_dead)
            self.table.setItem(row_idx, 5, it_status)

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
        for b in (self.open_url_btn, self.fav_btn, self.applied_btn, self.hide_btn, self.reanalyze_one_btn):
            b.setEnabled(enabled)

    def _render_job_detail(self, item: JobWithAnalysis) -> None:
        self._set_detail_buttons_enabled(True)
        job = item.job
        ana = item.analysis

        v_code = ana.verdict if ana else "bekliyor"
        v_label = VERDICT_LABELS.get(v_code, v_code)
        fg_hex, bg_hex = VERDICT_COLORS.get(v_code, ("#94a3b8", "#1e293b"))
        score = ana.score if ana else 0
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

        positions_html = ""
        if ana and ana.matched_positions:
            pills = " ".join(
                f"<span style='display:inline-block; background:#0c4a6e; color:#e0f2fe; "
                f"padding:3px 8px; border-radius:6px; margin:2px 4px 2px 0; font-size:12px;'>{esc(p)}</span>"
                for p in ana.matched_positions
            )
            positions_html = f"<h4 style='color:#38bdf8; margin:12px 0 4px 0;'>Eşleşen Pozisyonlar</h4><div>{pills}</div>"

        notes_html = ""
        if ana and ana.prefilter_notes:
            notes_html = (
                "<h4 style='color:#94a3b8; margin:12px 0 4px 0;'>Ön Eleme / Sistem Notları</h4>"
                + bullet_list(ana.prefilter_notes, "#94a3b8", "")
            )

        summary_txt = ana.summary if ana and ana.summary else "Henüz yapay zeka özeti yok."

        report_html = f"""
        <div style="font-family: 'Inter', 'Noto Sans', sans-serif; color: #e2e8f0; line-height: 1.45;">
            <table width="100%" cellspacing="0" cellpadding="10" style="background-color:{bg_hex}; border:1px solid {fg_hex}; margin-bottom:10px;">
                <tr>
                    <td>
                        <span style="font-size:16px; font-weight:800; color:{fg_hex};">{esc(v_label).upper()} &nbsp;•&nbsp; %{score}</span><br/>
                        <span style="font-size:12px; color:#cbd5e1;">Motor: {esc(model_used)}</span>
                    </td>
                </tr>
            </table>

            <div style="font-size:12px; color:#38bdf8; font-weight:700; text-transform:uppercase;">{esc(job.institution or src_name)}</div>
            <h2 style="margin:4px 0 8px 0; color:#f8fafc; font-size:16px;">{esc(job.title)}</h2>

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
                <div style="font-size:12px; color:#38bdf8; font-weight:700; margin-bottom:4px;">YAPAY ZEKA ÖZETİ</div>
                <div>{esc(summary_txt)}</div>
            </div>

            {positions_html}

            <h4 style="color:#22c55e; margin:12px 0 4px 0;">Uyan Şartlar</h4>
            {bullet_list(ana.reasons_for if ana else [], "#bbf7d0", "Belirgin eşleşme notu yok.")}

            <h4 style="color:#f59e0b; margin:12px 0 4px 0;">Eksik / Dikkat Edilmesi Gereken Şartlar</h4>
            {bullet_list(ana.reasons_against if ana else [], "#fde68a", "Engelleyici şart tespit edilmedi.")}

            {notes_html}

            <p style="margin-top:14px; font-size:12px;">
                <b>Resmî İlan Bağlantısı:</b> <a href="{esc(job.url)}" style="color:#38bdf8;">{esc(job.url)}</a>
            </p>
        </div>
        """
        self.report_browser.setHtml(report_html)
        self.raw_text_view.setPlainText(job.raw_text or job.summary or "")

    # --- Actions & Workers ---

    def _set_busy(self, busy: bool, message: str = "") -> None:
        self.scan_btn.setEnabled(not busy)
        self.reanalyze_all_btn.setEnabled(not busy)
        self.reanalyze_one_btn.setEnabled(not busy and self._selected_job_id is not None)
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
            f"Tarama tamamlandı: {summary.total_fetched} ilan çekildi "
            f"({summary.total_new} yeni), {summary.analyzed_count} analiz edildi, "
            f"{summary.eligible_count} uygun."
        )
        if errors:
            msg += f" | Uyarı ({len(errors)} kaynak): {errors[0][:90]}"
        self.status_lbl.setText(msg)
        self.refresh_stats()
        self.refresh_jobs_table()

    def start_reanalyze_all(self) -> None:
        if self._reanalyze_all_worker and self._reanalyze_all_worker.isRunning():
            return
        self._set_busy(True, "Kayıtlı ilanlar güncel profille yeniden analiz ediliyor...")
        self._reanalyze_all_worker = ReanalyzeAllWorker(str(self.db.db_path))
        self._reanalyze_all_worker.progress_changed.connect(self.status_lbl.setText)
        self._reanalyze_all_worker.finished_all.connect(self._on_reanalyze_all_finished)
        self._reanalyze_all_worker.failed.connect(self._on_worker_failed)
        self._reanalyze_all_worker.start()

    def _on_reanalyze_all_finished(self, analyzed: int, eligible: int) -> None:
        self._set_busy(
            False,
            f"Yeniden analiz bitti: {analyzed} ilan incelendi, {eligible} uygun/kısmen uygun bulundu.",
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
        self.onboarding_bar.setVisible(not profile.is_configured())
        self.status_lbl.setText("Profil kaydedildi.")
        if trigger_reanalyze:
            self.tabs.setCurrentIndex(0)
            self.start_reanalyze_all()

    def _on_settings_saved(self, settings: AppSettings) -> None:
        self.db.save_settings(settings)
        self._apply_timer_interval()
        self.status_lbl.setText("Ayarlar kaydedildi.")
        self.settings_widget.check_ollama_now()

    def _on_ollama_status_changed(self, ready: bool, msg: str) -> None:
        settings = self.db.get_settings()
        if ready:
            self.ollama_pill.setText(f"Ollama: {settings.ollama_model}")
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

    # --- Window / Tray Lifecycle ---

    def _restore_from_tray(self) -> None:
        self.show()
        self.showNormal()
        self.raise_()
        self.activateWindow()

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
        workers = [
            self._scan_worker,
            self._reanalyze_job_worker,
            self._reanalyze_all_worker,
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

    # Single-instance guard: clicking KamuRadar in COSMIC Launcher/Dock raises existing window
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
    win = MainWindow(db, start_minimized=start_minimized)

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
