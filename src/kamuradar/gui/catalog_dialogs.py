"""Searchable Turkish Department Picker Dialog and ÖSYM Qualification Code Dictionary Dialog."""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QBrush, QColor
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QComboBox,
    QDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from kamuradar.core.bolumler import (
    ALL_DEPARTMENTS,
    LEVEL_LABELS,
    search_departments,
)
from kamuradar.core.nitelik_kodlari import (
    OSYM_NITELIK_KODLARI,
    NitelikKodu,
    search_osym_codes,
)
from kamuradar.core.text_utils import tr_fold


class DepartmentPickerDialog(QDialog):
    """Multi-select searchable dialog listing all Turkish Lise, Ön Lisans, and Lisans departments."""

    def __init__(
        self,
        *,
        initial_selected: list[str] | None = None,
        initial_level: str = "",
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Mezuniyet Bölümü Seç — Türkiye Bölümler Kataloğu")
        self.resize(740, 560)

        self._selected_order: list[str] = []
        self._selected_folds: set[str] = set()
        for dept in initial_selected or []:
            clean = (dept or "").strip()
            if clean and tr_fold(clean) not in self._selected_folds:
                self._selected_order.append(clean)
                self._selected_folds.add(tr_fold(clean))

        self._populating = False
        self._build_ui(initial_level)
        self._refresh_list()

    def _build_ui(self, initial_level: str) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(14, 14, 14, 14)
        root.setSpacing(10)

        hdr = QLabel(
            f"Listeden bir veya birden fazla mezuniyet bölümü seçebilirsin (toplam {len(ALL_DEPARTMENTS)} bölüm). "
            "Yazdıkça Türkçe karakter uyumlu anında süzülür."
        )
        hdr.setWordWrap(True)
        hdr.setStyleSheet("color: #94a3b8;")
        root.addWidget(hdr)

        flt_row = QHBoxLayout()
        flt_row.setSpacing(8)

        self.search_edit = QLineEdit()
        self.search_edit.setPlaceholderText("Bölüm veya alan ara (ör. Bilgisayar, Hemşirelik, Hukuk, Elektrik, Adalet)...")
        self.search_edit.textChanged.connect(self._refresh_list)
        flt_row.addWidget(self.search_edit, 2)

        self.level_combo = QComboBox()
        self.level_combo.addItem(f"Tüm Düzeyler ({len(ALL_DEPARTMENTS)})", "")
        self.level_combo.addItem("Lisans / Lisansüstü", "lisans")
        self.level_combo.addItem("Ön Lisans (MYO)", "onlisans")
        self.level_combo.addItem("Lise / Ortaöğretim", "lise")
        norm = "lisans" if initial_level in ("yuksek_lisans", "doktora") else initial_level
        idx = self.level_combo.findData(norm)
        if idx >= 0:
            self.level_combo.setCurrentIndex(idx)
        self.level_combo.currentIndexChanged.connect(self._refresh_list)
        flt_row.addWidget(self.level_combo, 1)

        root.addLayout(flt_row)

        self.list_widget = QListWidget()
        self.list_widget.setStyleSheet(
            "QListWidget { background-color: #0e131d; border: 1px solid #263044; border-radius: 8px; padding: 4px; }"
            "QListWidget::item { padding: 6px 8px; border-bottom: 1px solid #182030; }"
            "QListWidget::item:selected { background-color: #1e3a5f; }"
        )
        self.list_widget.itemChanged.connect(self._on_item_changed)
        self.list_widget.itemDoubleClicked.connect(self._on_item_double_clicked)
        root.addWidget(self.list_widget, 1)

        self.selected_preview_lbl = QLabel("")
        self.selected_preview_lbl.setWordWrap(True)
        self.selected_preview_lbl.setStyleSheet("color: #34d399; font-weight: 600; font-size: 12px;")
        root.addWidget(self.selected_preview_lbl)

        btn_row = QHBoxLayout()
        self.clear_btn = QPushButton("Seçimi Temizle")
        self.clear_btn.clicked.connect(self._clear_selection)
        btn_row.addWidget(self.clear_btn)
        btn_row.addStretch()

        cancel_btn = QPushButton("İptal")
        cancel_btn.clicked.connect(self.reject)
        ok_btn = QPushButton("Seçilen Bölümleri Uygula")
        ok_btn.setObjectName("successBtn")
        ok_btn.clicked.connect(self.accept)
        btn_row.addWidget(cancel_btn)
        btn_row.addWidget(ok_btn)
        root.addLayout(btn_row)

    def _refresh_list(self) -> None:
        self._populating = True
        try:
            self.list_widget.clear()
            level = str(self.level_combo.currentData() or "")
            entries = search_departments(self.search_edit.text(), level=level)
            for entry in entries:
                lvl_lbl = LEVEL_LABELS.get(entry.level, entry.level)
                li = QListWidgetItem(f"{entry.name}   [{entry.group} • {lvl_lbl}]")
                li.setData(Qt.ItemDataRole.UserRole, entry.name)
                li.setFlags(li.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                checked = tr_fold(entry.name) in self._selected_folds
                li.setCheckState(Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked)
                if checked:
                    li.setForeground(QBrush(QColor("#86efac")))
                self.list_widget.addItem(li)
        finally:
            self._populating = False
        self._update_preview()

    def _on_item_changed(self, item: QListWidgetItem) -> None:
        if self._populating:
            return
        name = str(item.data(Qt.ItemDataRole.UserRole) or "").strip()
        if not name:
            return
        fold = tr_fold(name)
        if item.checkState() == Qt.CheckState.Checked:
            if fold not in self._selected_folds:
                self._selected_folds.add(fold)
                self._selected_order.append(name)
            item.setForeground(QBrush(QColor("#86efac")))
        else:
            if fold in self._selected_folds:
                self._selected_folds.remove(fold)
                self._selected_order = [d for d in self._selected_order if tr_fold(d) != fold]
            item.setForeground(QBrush(QColor("#e2e8f0")))
        self._update_preview()

    def _on_item_double_clicked(self, item: QListWidgetItem) -> None:
        new_state = (
            Qt.CheckState.Unchecked
            if item.checkState() == Qt.CheckState.Checked
            else Qt.CheckState.Checked
        )
        item.setCheckState(new_state)

    def _clear_selection(self) -> None:
        self._selected_order.clear()
        self._selected_folds.clear()
        self._refresh_list()

    def _update_preview(self) -> None:
        if not self._selected_order:
            self.selected_preview_lbl.setText("Henüz bölüm seçilmedi.")
            self.selected_preview_lbl.setStyleSheet("color: #94a3b8; font-size: 12px;")
            return
        shown = ", ".join(self._selected_order[:6])
        extra = f" (+{len(self._selected_order) - 6} daha)" if len(self._selected_order) > 6 else ""
        self.selected_preview_lbl.setText(f"Seçili ({len(self._selected_order)}): {shown}{extra}")
        self.selected_preview_lbl.setStyleSheet("color: #34d399; font-weight: 600; font-size: 12px;")

    def selected_departments(self) -> list[str]:
        return list(self._selected_order)


class OsymCodesDialog(QDialog):
    """Interactive ÖSYM KPSS Nitelik Kodu search & lookup dictionary."""

    search_in_jobs_requested = Signal(str)  # code e.g. "4531"
    add_department_requested = Signal(str)  # department name

    def __init__(
        self,
        *,
        initial_query: str = "",
        allow_add_to_profile: bool = True,
        allow_search_jobs: bool = True,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("ÖSYM KPSS Nitelik Kodu Sözlüğü")
        self.resize(820, 560)
        self._allow_add = allow_add_to_profile
        self._allow_search_jobs = allow_search_jobs
        self._rows: list[NitelikKodu] = []
        self._build_ui(initial_query)
        self._refresh_table()

    def _build_ui(self, initial_query: str) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(14, 14, 14, 14)
        root.setSpacing(10)

        hdr = QLabel(
            f"Resmi ÖSYM KPSS Nitelik Kodları ({len(OSYM_NITELIK_KODLARI)} kod). "
            "İster kod numarasını (ör. 4531, 3249, 4001, 6225), ister bölüm veya şart adını (ör. Bilgisayar, Hemşirelik, Ehliyet, YDS) yazıp anında arayabilirsin."
        )
        hdr.setWordWrap(True)
        hdr.setStyleSheet("color: #94a3b8;")
        root.addWidget(hdr)

        bar = QHBoxLayout()
        bar.setSpacing(8)

        self.search_edit = QLineEdit(initial_query)
        self.search_edit.setPlaceholderText("Kod veya bölüm/şart ara (ör. 4531, 3001, Hukuk, Elektrik, YDS)...")
        self.search_edit.textChanged.connect(self._refresh_table)
        bar.addWidget(self.search_edit, 2)

        self.filter_combo = QComboBox()
        self.filter_combo.addItem("Tüm Kodlar", ("", ""))
        self.filter_combo.addItem("Lisans Kodları (4xxx)", ("lisans", ""))
        self.filter_combo.addItem("Ön Lisans Kodları (3xxx)", ("onlisans", ""))
        self.filter_combo.addItem("Lise Kodları (2xxx)", ("lise", ""))
        self.filter_combo.addItem("Özel Şartlar (1xxx / 6xxx / 7xxx)", ("", "special"))
        self.filter_combo.currentIndexChanged.connect(self._refresh_table)
        bar.addWidget(self.filter_combo, 1)

        root.addLayout(bar)

        self.table = QTableWidget(0, 3)
        self.table.setHorizontalHeaderLabels(["ÖSYM Kodu", "Düzey / Tür", "Kapsanan Bölüm veya Nitelik Şartı"])
        self.table.setAlternatingRowColors(True)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(36)
        self.table.setShowGrid(False)

        hh = self.table.horizontalHeader()
        hh.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        hh.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        hh.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        self.table.itemSelectionChanged.connect(self._on_selection_changed)
        root.addWidget(self.table, 1)

        self.status_lbl = QLabel("")
        self.status_lbl.setStyleSheet("color: #38bdf8; font-size: 12px;")
        root.addWidget(self.status_lbl)

        btn_row = QHBoxLayout()
        self.copy_btn = QPushButton("Kodu Kopyala")
        self.copy_btn.setEnabled(False)
        self.copy_btn.clicked.connect(self._copy_selected_code)
        btn_row.addWidget(self.copy_btn)

        self.search_jobs_btn = QPushButton("Bu Kodu İlanlarda Ara")
        self.search_jobs_btn.setObjectName("primaryBtn")
        self.search_jobs_btn.setEnabled(False)
        self.search_jobs_btn.setVisible(self._allow_search_jobs)
        self.search_jobs_btn.clicked.connect(self._emit_search_in_jobs)
        btn_row.addWidget(self.search_jobs_btn)

        self.add_dept_btn = QPushButton("+ Bölümü Profilime Ekle")
        self.add_dept_btn.setObjectName("successBtn")
        self.add_dept_btn.setEnabled(False)
        self.add_dept_btn.setVisible(self._allow_add)
        self.add_dept_btn.clicked.connect(self._emit_add_department)
        btn_row.addWidget(self.add_dept_btn)

        btn_row.addStretch()
        close_btn = QPushButton("Kapat")
        close_btn.clicked.connect(self.accept)
        btn_row.addWidget(close_btn)
        root.addLayout(btn_row)

    def _refresh_table(self) -> None:
        level, kind = self.filter_combo.currentData() or ("", "")
        rows = search_osym_codes(self.search_edit.text(), level=level, kind=kind)
        self._rows = rows
        self.table.setRowCount(len(rows))

        kind_labels = {
            "education": "Genel Mezuniyet",
            "department": "Bölüm Kodu",
            "special": "Özel Şart",
        }
        lvl_labels = {
            "lisans": "Lisans",
            "onlisans": "Ön Lisans",
            "lise": "Lise",
            "": "Özel Şart",
        }

        for r_idx, item in enumerate(rows):
            it_code = QTableWidgetItem(item.code)
            it_code.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            it_code.setForeground(QBrush(QColor("#38bdf8")))

            lvl_txt = lvl_labels.get(item.education_level, item.education_level)
            if item.kind == "education":
                lvl_txt = f"{lvl_txt} (Genel)"
            elif item.kind == "special":
                lvl_txt = kind_labels["special"]
            it_lvl = QTableWidgetItem(lvl_txt)
            it_lvl.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            if item.kind == "special":
                it_lvl.setForeground(QBrush(QColor("#fbbf24")))
            elif item.kind == "education":
                it_lvl.setForeground(QBrush(QColor("#22c55e")))

            it_title = QTableWidgetItem(item.title)
            self.table.setItem(r_idx, 0, it_code)
            self.table.setItem(r_idx, 1, it_lvl)
            self.table.setItem(r_idx, 2, it_title)

        self.status_lbl.setText(f"{len(rows)} ÖSYM nitelik kodu gösteriliyor.")
        self._on_selection_changed()

    def _selected_item(self) -> NitelikKodu | None:
        sel = self.table.selectionModel().selectedRows()
        if not sel:
            return None
        idx = sel[0].row()
        if 0 <= idx < len(self._rows):
            return self._rows[idx]
        return None

    def _on_selection_changed(self) -> None:
        item = self._selected_item()
        has = item is not None
        self.copy_btn.setEnabled(has)
        self.search_jobs_btn.setEnabled(has)
        self.add_dept_btn.setEnabled(bool(item and item.kind == "department"))

    def _copy_selected_code(self) -> None:
        item = self._selected_item()
        if not item:
            return
        cb = QApplication.clipboard()
        if cb is not None:
            cb.setText(item.code)
        self.status_lbl.setText(f"{item.code} panoya kopyalandı: {item.title}")

    def _emit_search_in_jobs(self) -> None:
        item = self._selected_item()
        if item:
            self.search_in_jobs_requested.emit(item.code)
            self.accept()

    def _emit_add_department(self) -> None:
        item = self._selected_item()
        if item and item.kind == "department":
            primary = item.title.split("/")[0].split("(")[0].strip()
            if primary:
                self.add_department_requested.emit(primary)
                self.status_lbl.setText(f"'{primary}' profil bölüm listesine eklendi.")
