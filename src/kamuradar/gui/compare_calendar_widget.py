"""Side-by-side job comparison matrix and interactive monthly deadline calendar tab."""

from __future__ import annotations

from collections import defaultdict
from datetime import date

from PySide6.QtCore import QDate, QLocale, Qt, Signal
from PySide6.QtGui import QBrush, QColor, QFont, QTextCharFormat
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCalendarWidget,
    QComboBox,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from kamuradar.core.models import (
    APPLICATION_STAGE_LABELS,
    JOB_CATEGORIES,
    VERDICT_LABELS,
    JobWithAnalysis,
)
from kamuradar.core.text_utils import days_until_deadline, parse_turkish_date
from kamuradar.gui.theme import VERDICT_COLORS


_CAT_MAP = dict(JOB_CATEGORIES)


class CompareCalendarWidget(QWidget):
    """4th main tab: side-by-side job comparison matrix + monthly application deadline calendar."""

    job_jump_requested = Signal(int)  # job_id
    export_ics_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._all_jobs: list[JobWithAnalysis] = []
        self._compare_rows: list[JobWithAnalysis] = []
        self._jobs_by_date: dict[date, list[JobWithAnalysis]] = {}
        self._formatted_dates: set[QDate] = set()
        self._show_month_mode = False
        self._build_ui()

    def _build_ui(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(10, 10, 10, 10)
        outer.setSpacing(8)

        self.sub_tabs = QTabWidget()
        self.compare_tab = self._build_compare_tab()
        self.calendar_tab = self._build_calendar_tab()

        self.sub_tabs.addTab(self.compare_tab, "İlan Karşılaştırma Matrisi")
        self.sub_tabs.addTab(self.calendar_tab, "Aylık Başvuru Takvimi")
        outer.addWidget(self.sub_tabs, 1)

    def _build_compare_tab(self) -> QWidget:
        tab = QWidget()
        lay = QVBoxLayout(tab)
        lay.setContentsMargins(10, 10, 10, 10)
        lay.setSpacing(8)

        bar = QHBoxLayout()
        bar.setSpacing(8)

        bar.addWidget(QLabel("Kapsam:"))
        self.scope_combo = QComboBox()
        self.scope_combo.addItem("Başvurabilirsin & Favoriler", "eligible_or_fav")
        self.scope_combo.addItem("Sadece Başvurabilirsin", "uygun")
        self.scope_combo.addItem("Favoriler & Başvurulanlar", "tracked")
        self.scope_combo.addItem("Tüm Aktif İlanlar", "all")
        self.scope_combo.currentIndexChanged.connect(self._refresh_compare_table)
        bar.addWidget(self.scope_combo)

        bar.addWidget(QLabel("Mülakat:"))
        self.interview_combo = QComboBox()
        self.interview_combo.addItem("Tümü", "")
        self.interview_combo.addItem("Mülakatsız (Sadece KPSS)", "yok")
        self.interview_combo.addItem("Mülakatlı / Sözlü Sınav", "var")
        self.interview_combo.currentIndexChanged.connect(self._refresh_compare_table)
        bar.addWidget(self.interview_combo)

        self.compare_count_lbl = QLabel("0 ilan")
        self.compare_count_lbl.setStyleSheet("color: #94a3b8; font-weight: 600;")
        bar.addWidget(self.compare_count_lbl)

        bar.addStretch()

        self.jump_btn = QPushButton("Seçili İlanı Detayda Aç")
        self.jump_btn.setObjectName("primaryBtn")
        self.jump_btn.setEnabled(False)
        self.jump_btn.clicked.connect(self._jump_selected_compare_row)
        bar.addWidget(self.jump_btn)

        lay.addLayout(bar)

        self.compare_table = QTableWidget(0, 10)
        self.compare_table.setHorizontalHeaderLabels(
            [
                "Karar",
                "Kurum",
                "İlan / Pozisyon",
                "Son Başvuru",
                "Şehir",
                "Mülakat",
                "Kontenjan",
                "Kadro / Kanal",
                "KPSS",
                "Evrak",
            ]
        )
        self.compare_table.setAlternatingRowColors(True)
        self.compare_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.compare_table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.compare_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.compare_table.setSortingEnabled(False)
        self.compare_table.verticalHeader().setVisible(False)
        self.compare_table.verticalHeader().setDefaultSectionSize(42)
        self.compare_table.setShowGrid(False)

        hh = self.compare_table.horizontalHeader()
        hh.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        hh.setSectionResizeMode(1, QHeaderView.ResizeMode.Interactive)
        hh.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        hh.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        hh.setSectionResizeMode(4, QHeaderView.ResizeMode.ResizeToContents)
        hh.setSectionResizeMode(5, QHeaderView.ResizeMode.ResizeToContents)
        hh.setSectionResizeMode(6, QHeaderView.ResizeMode.ResizeToContents)
        hh.setSectionResizeMode(7, QHeaderView.ResizeMode.Interactive)
        hh.setSectionResizeMode(8, QHeaderView.ResizeMode.Interactive)
        hh.setSectionResizeMode(9, QHeaderView.ResizeMode.ResizeToContents)
        self.compare_table.setColumnWidth(1, 155)
        self.compare_table.setColumnWidth(7, 155)
        self.compare_table.setColumnWidth(8, 105)

        self.compare_table.itemSelectionChanged.connect(self._on_compare_selection)
        self.compare_table.cellDoubleClicked.connect(lambda _r, _c: self._jump_selected_compare_row())
        lay.addWidget(self.compare_table, 1)

        hint = QLabel(
            "İpucu: İlanları mülakat durumu, kontenjan, başvuru kanalı ve kalan gün sayısına göre yan yana kıyaslayabilir; "
            "herhangi bir satıra çift tıklayarak tam AI karar raporuna geçebilirsin."
        )
        hint.setStyleSheet("color: #64748b; font-size: 12px;")
        lay.addWidget(hint)
        return tab

    def _build_calendar_tab(self) -> QWidget:
        tab = QWidget()
        lay = QVBoxLayout(tab)
        lay.setContentsMargins(10, 10, 10, 10)
        lay.setSpacing(8)

        splitter = QSplitter(Qt.Orientation.Horizontal)

        # Left side: Monthly Calendar + Legend
        left = QWidget()
        left_lay = QVBoxLayout(left)
        left_lay.setContentsMargins(0, 0, 8, 0)
        left_lay.setSpacing(8)

        self.calendar = QCalendarWidget()
        self.calendar.setLocale(QLocale(QLocale.Language.Turkish, QLocale.Country.Turkey))
        self.calendar.setGridVisible(True)
        self.calendar.setVerticalHeaderFormat(QCalendarWidget.VerticalHeaderFormat.NoVerticalHeader)
        self.calendar.setFirstDayOfWeek(Qt.DayOfWeek.Monday)

        # Dark-theme weekday header & weekend text formats (prevents white Qt default bar)
        hdr_fmt = QTextCharFormat()
        hdr_fmt.setBackground(QBrush(QColor("#182030")))
        hdr_fmt.setForeground(QBrush(QColor("#94a3b8")))
        hdr_fmt.setFontWeight(QFont.Weight.Bold)
        self.calendar.setHeaderTextFormat(hdr_fmt)

        wknd_fmt = QTextCharFormat()
        wknd_fmt.setForeground(QBrush(QColor("#f87171")))
        self.calendar.setWeekdayTextFormat(Qt.DayOfWeek.Saturday, wknd_fmt)
        self.calendar.setWeekdayTextFormat(Qt.DayOfWeek.Sunday, wknd_fmt)

        self.calendar.selectionChanged.connect(self._on_calendar_date_selected)
        self.calendar.currentPageChanged.connect(self._on_calendar_page_changed)
        left_lay.addWidget(self.calendar, 1)

        legend_box = QFrame()
        legend_box.setObjectName("card")
        leg_lay = QHBoxLayout(legend_box)
        leg_lay.setContentsMargins(10, 8, 10, 8)
        leg_lay.setSpacing(12)

        for color_bg, color_fg, text in (
            ("#7f1d1d", "#fecaca", "Acil (≤3 gün)"),
            ("#064e3b", "#6ee7b7", "Başvurabilirsin"),
            ("#451a03", "#fcd34d", "Favori / Başvuruldu"),
            ("#1e3a5f", "#bae6fd", "Diğer Aktif İlan"),
        ):
            pill = QLabel(text)
            pill.setStyleSheet(
                f"background-color: {color_bg}; color: {color_fg}; "
                "padding: 3px 8px; border-radius: 5px; font-size: 11px; font-weight: 700;"
            )
            leg_lay.addWidget(pill)
        leg_lay.addStretch()

        self.cal_ics_btn = QPushButton("Takvime Aktar (.ics)")
        self.cal_ics_btn.clicked.connect(self.export_ics_requested.emit)
        leg_lay.addWidget(self.cal_ics_btn)
        left_lay.addWidget(legend_box)

        splitter.addWidget(left)

        # Right side: Selected day / month closing postings
        right = QWidget()
        right_lay = QVBoxLayout(right)
        right_lay.setContentsMargins(8, 0, 0, 0)
        right_lay.setSpacing(8)

        hdr_row = QHBoxLayout()
        self.cal_day_lbl = QLabel("Seçili Gün")
        self.cal_day_lbl.setStyleSheet("font-size: 15px; font-weight: 800; color: #f8fafc;")
        self.cal_month_toggle_btn = QPushButton("Bu Aydaki Tüm Kapanışlar")
        self.cal_month_toggle_btn.setCheckable(True)
        self.cal_month_toggle_btn.toggled.connect(self._on_month_mode_toggled)
        hdr_row.addWidget(self.cal_day_lbl, 1)
        hdr_row.addWidget(self.cal_month_toggle_btn)
        right_lay.addLayout(hdr_row)

        self.cal_jobs_list = QListWidget()
        self.cal_jobs_list.setStyleSheet(
            "QListWidget { background-color: #0e131d; border: 1px solid #263044; border-radius: 8px; padding: 6px; }"
            "QListWidget::item { padding: 8px; border-bottom: 1px solid #1e293b; }"
            "QListWidget::item:selected { background-color: #1e3a5f; border-radius: 6px; }"
        )
        self.cal_jobs_list.itemDoubleClicked.connect(self._on_cal_item_double_clicked)
        right_lay.addWidget(self.cal_jobs_list, 1)

        open_cal_row = QHBoxLayout()
        open_cal_row.addStretch()
        self.cal_jump_btn = QPushButton("Seçili İlanı İncele")
        self.cal_jump_btn.setObjectName("primaryBtn")
        self.cal_jump_btn.setEnabled(False)
        self.cal_jump_btn.clicked.connect(self._jump_selected_calendar_item)
        self.cal_jobs_list.itemSelectionChanged.connect(
            lambda: self.cal_jump_btn.setEnabled(self.cal_jobs_list.currentItem() is not None)
        )
        open_cal_row.addWidget(self.cal_jump_btn)
        right_lay.addLayout(open_cal_row)

        splitter.addWidget(right)
        splitter.setSizes([640, 560])
        lay.addWidget(splitter, 1)
        return tab

    # --- Public Data Binding ---

    def set_jobs(self, items: list[JobWithAnalysis]) -> None:
        self._all_jobs = list(items)
        self._refresh_compare_table()
        self._refresh_calendar()

    # --- Compare Matrix Rendering ---

    def _refresh_compare_table(self) -> None:
        scope = str(self.scope_combo.currentData() or "eligible_or_fav")
        interview_flt = str(self.interview_combo.currentData() or "")
        today = date.today()

        filtered: list[JobWithAnalysis] = []
        for item in self._all_jobs:
            job = item.job
            ana = item.analysis
            v = ana.verdict if ana else "bekliyor"
            if scope == "eligible_or_fav":
                if not (v == "uygun" or job.user_status in ("favori", "basvuruldu")):
                    continue
            elif scope == "uygun":
                if v != "uygun":
                    continue
            elif scope == "tracked":
                if job.user_status not in ("favori", "basvuruldu"):
                    continue

            if interview_flt:
                iv = (ana.interview_status if ana else "") or ""
                if iv != interview_flt:
                    continue
            filtered.append(item)

        self._compare_rows = filtered
        self.compare_count_lbl.setText(f"{len(filtered)} ilan karşılaştırılıyor")

        self.compare_table.setRowCount(len(filtered))
        for row_idx, item in enumerate(filtered):
            job = item.job
            ana = item.analysis
            v_code = ana.verdict if ana else "bekliyor"
            v_label = VERDICT_LABELS.get(v_code, v_code)
            fg_hex, bg_hex = VERDICT_COLORS.get(v_code, ("#94a3b8", "#1e293b"))

            it_v = QTableWidgetItem(v_label)
            it_v.setForeground(QBrush(QColor(fg_hex)))
            it_v.setBackground(QBrush(QColor(bg_hex)))
            it_v.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            it_v.setData(Qt.ItemDataRole.UserRole, job.id)

            it_inst = QTableWidgetItem(job.institution or job.source)
            it_inst.setToolTip(job.institution or job.source)

            pos_suffix = ""
            if ana and ana.matched_positions:
                pos_suffix = f"  [{', '.join(ana.matched_positions[:2])}]"
            it_title = QTableWidgetItem(f"{job.title}{pos_suffix}")
            it_title.setToolTip(f"{job.title}{pos_suffix}")

            raw_dead = job.deadline or (ana.extracted_deadline if ana else "") or job.deadline_iso or "-"
            rem = days_until_deadline(job.deadline_iso or raw_dead, today=today)
            dead_disp = raw_dead
            dead_color = "#cbd5e1"
            if rem is not None:
                if rem < 0:
                    dead_disp = f"{raw_dead} (Geçti)"
                    dead_color = "#ef4444"
                elif rem == 0:
                    dead_disp = f"{raw_dead} (Bugün!)"
                    dead_color = "#ef4444"
                elif rem <= 3:
                    dead_disp = f"{raw_dead} ({rem}g)"
                    dead_color = "#f59e0b"
                else:
                    dead_disp = f"{raw_dead} ({rem}g)"
            it_dead = QTableWidgetItem(dead_disp)
            it_dead.setForeground(QBrush(QColor(dead_color)))
            it_dead.setTextAlignment(Qt.AlignmentFlag.AlignCenter)

            it_city = QTableWidgetItem(job.city or "Türkiye Geneli")
            it_city.setTextAlignment(Qt.AlignmentFlag.AlignCenter)

            iv = (ana.interview_status if ana else "") or ""
            if iv == "yok":
                it_iv = QTableWidgetItem("Mülakatsız")
                it_iv.setForeground(QBrush(QColor("#22c55e")))
            elif iv == "var":
                it_iv = QTableWidgetItem("Mülakatlı")
                it_iv.setForeground(QBrush(QColor("#f59e0b")))
            else:
                it_iv = QTableWidgetItem("-")
                it_iv.setForeground(QBrush(QColor("#64748b")))
            it_iv.setTextAlignment(Qt.AlignmentFlag.AlignCenter)

            it_quota = QTableWidgetItem((ana.quota_count if ana else "") or "-")
            it_quota.setTextAlignment(Qt.AlignmentFlag.AlignCenter)

            contract = (ana.salary_or_contract if ana else "") or _CAT_MAP.get(job.category, job.category)
            channel = (ana.application_channel if ana else "") or ""
            it_chan = QTableWidgetItem(f"{contract}" + (f" • {channel}" if channel else ""))

            it_kpss = QTableWidgetItem((ana.extracted_kpss if ana else "") or "-")
            it_kpss.setTextAlignment(Qt.AlignmentFlag.AlignCenter)

            done_cnt = sum(1 for c in job.checklist if c.get("done"))
            tot_cnt = len(job.checklist)
            stage_full = APPLICATION_STAGE_LABELS.get(job.application_stage, job.application_stage)
            stage_short = stage_full.split("/")[0].strip()
            track_txt = f"{done_cnt}/{tot_cnt} • {stage_short}" if tot_cnt else stage_short
            it_track = QTableWidgetItem(track_txt)
            it_track.setToolTip(f"{done_cnt}/{tot_cnt} evrak • {stage_full}" if tot_cnt else stage_full)
            it_track.setTextAlignment(Qt.AlignmentFlag.AlignCenter)

            for col, cell in enumerate(
                (it_v, it_inst, it_title, it_dead, it_city, it_iv, it_quota, it_chan, it_kpss, it_track)
            ):
                self.compare_table.setItem(row_idx, col, cell)

        self.jump_btn.setEnabled(False)

    def _on_compare_selection(self) -> None:
        self.jump_btn.setEnabled(bool(self.compare_table.selectionModel().selectedRows()))

    def _jump_selected_compare_row(self) -> None:
        rows = self.compare_table.selectionModel().selectedRows()
        if not rows:
            return
        idx = rows[0].row()
        if 0 <= idx < len(self._compare_rows):
            jid = self._compare_rows[idx].job.id
            if jid is not None:
                self.job_jump_requested.emit(jid)

    # --- Monthly Calendar Rendering ---

    def _refresh_calendar(self) -> None:
        # Clear previous custom formats
        default_fmt = QTextCharFormat()
        for qd in self._formatted_dates:
            self.calendar.setDateTextFormat(qd, default_fmt)
        self._formatted_dates.clear()

        by_date: dict[date, list[JobWithAnalysis]] = defaultdict(list)
        for item in self._all_jobs:
            raw = item.job.deadline_iso or item.job.deadline or (
                item.analysis.extracted_deadline if item.analysis else ""
            )
            dt = parse_turkish_date(raw) if raw else None
            if dt is not None:
                by_date[dt].append(item)
        self._jobs_by_date = dict(by_date)

        today = date.today()
        for dt, day_items in self._jobs_by_date.items():
            qd = QDate(dt.year, dt.month, dt.day)
            fmt = QTextCharFormat()
            fmt.setFontWeight(QFont.Weight.Bold)

            rem = (dt - today).days
            has_uygun = any(i.analysis and i.analysis.verdict == "uygun" for i in day_items)
            has_tracked = any(i.job.user_status in ("favori", "basvuruldu") for i in day_items)

            if 0 <= rem <= 3 and (has_uygun or has_tracked):
                fmt.setBackground(QBrush(QColor("#7f1d1d")))
                fmt.setForeground(QBrush(QColor("#fecaca")))
            elif has_uygun:
                fmt.setBackground(QBrush(QColor("#064e3b")))
                fmt.setForeground(QBrush(QColor("#6ee7b7")))
            elif has_tracked:
                fmt.setBackground(QBrush(QColor("#451a03")))
                fmt.setForeground(QBrush(QColor("#fcd34d")))
            else:
                fmt.setBackground(QBrush(QColor("#1e3a5f")))
                fmt.setForeground(QBrush(QColor("#bae6fd")))

            self.calendar.setDateTextFormat(qd, fmt)
            self._formatted_dates.add(qd)

        self._render_calendar_side_list()

    def _on_calendar_date_selected(self) -> None:
        if self._show_month_mode:
            self.cal_month_toggle_btn.blockSignals(True)
            self.cal_month_toggle_btn.setChecked(False)
            self.cal_month_toggle_btn.blockSignals(False)
            self._show_month_mode = False
        self._render_calendar_side_list()

    def _on_calendar_page_changed(self, _year: int, _month: int) -> None:
        if self._show_month_mode:
            self._render_calendar_side_list()

    def _on_month_mode_toggled(self, checked: bool) -> None:
        self._show_month_mode = checked
        self._render_calendar_side_list()

    def _render_calendar_side_list(self) -> None:
        self.cal_jobs_list.clear()
        self.cal_jump_btn.setEnabled(False)

        if self._show_month_mode:
            y = self.calendar.yearShown()
            m = self.calendar.monthShown()
            month_items: list[tuple[date, JobWithAnalysis]] = []
            for dt, items in sorted(self._jobs_by_date.items()):
                if dt.year == y and dt.month == m:
                    for it in items:
                        month_items.append((dt, it))
            self.cal_day_lbl.setText(f"{m:02d}/{y} Ayı Kapanışları ({len(month_items)} ilan)")
            entries = month_items
        else:
            qd = self.calendar.selectedDate()
            sel = date(qd.year(), qd.month(), qd.day())
            items = self._jobs_by_date.get(sel, [])
            self.cal_day_lbl.setText(f"{sel.strftime('%d.%m.%Y')} Kapanan İlanlar ({len(items)})")
            entries = [(sel, it) for it in items]

        if not entries:
            placeholder = QListWidgetItem(
                "Bu tarihte son başvuru günü olan kayıtlı ilan yok.\n"
                "Renkli günlere tıklayın veya 'Bu Aydaki Tüm Kapanışlar' butonunu açın."
            )
            placeholder.setFlags(Qt.ItemFlag.NoItemFlags)
            placeholder.setForeground(QBrush(QColor("#64748b")))
            self.cal_jobs_list.addItem(placeholder)
            return

        for dt, item in entries:
            job = item.job
            ana = item.analysis
            v_code = ana.verdict if ana else "bekliyor"
            v_lbl = VERDICT_LABELS.get(v_code, v_code)
            fg_hex, _bg_hex = VERDICT_COLORS.get(v_code, ("#cbd5e1", "#1e293b"))

            extras: list[str] = []
            if ana and ana.interview_status == "yok":
                extras.append("Mülakatsız")
            elif ana and ana.interview_status == "var":
                extras.append("Mülakatlı")
            if ana and ana.quota_count:
                extras.append(ana.quota_count)
            if job.user_status == "favori":
                extras.append("★ Favori")
            elif job.user_status == "basvuruldu":
                extras.append("✓ Başvuruldu")
            extra_str = f"\n   {' • '.join(extras)}" if extras else ""

            prefix_date = f"[{dt.strftime('%d.%m')}] " if self._show_month_mode else ""
            li = QListWidgetItem(
                f"{prefix_date}[{v_lbl}] {job.institution or job.source}\n"
                f"   {job.title}{extra_str}"
            )
            li.setData(Qt.ItemDataRole.UserRole, job.id)
            li.setForeground(QBrush(QColor(fg_hex if v_code == "uygun" else "#e2e8f0")))
            self.cal_jobs_list.addItem(li)

    def _on_cal_item_double_clicked(self, item: QListWidgetItem) -> None:
        jid = item.data(Qt.ItemDataRole.UserRole)
        if jid is not None:
            self.job_jump_requested.emit(int(jid))

    def _jump_selected_calendar_item(self) -> None:
        cur = self.cal_jobs_list.currentItem()
        if cur is not None:
            self._on_cal_item_double_clicked(cur)
