"""Searchable read-only text viewer with Ctrl+F inline find bar, Turkish-folded matching, and match highlights."""

from __future__ import annotations

from PySide6.QtCore import QEvent, QObject, Qt, Signal
from PySide6.QtGui import QColor, QKeyEvent, QTextCharFormat, QTextCursor
from PySide6.QtWidgets import (
    QCheckBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from kamuradar.core.text_utils import tr_fold


def find_match_spans(
    text: str,
    query: str,
    *,
    case_sensitive: bool = False,
) -> list[tuple[int, int]]:
    """Return exact (start, end) character spans of query in text.

    When case_sensitive is False, uses Turkish-aware folding (İ/ı/I/i, ş/s, ğ/g, ç/c, ö/o, ü/u)
    with an exact character-index map so cursor highlights never drift on combining marks.
    """
    if not text or not query:
        return []

    if case_sensitive:
        spans: list[tuple[int, int]] = []
        qlen = len(query)
        pos = 0
        while True:
            idx = text.find(query, pos)
            if idx < 0:
                break
            spans.append((idx, idx + qlen))
            pos = idx + max(1, qlen)
        return spans

    q_folded = tr_fold(query)
    if not q_folded:
        return []

    folded_chars: list[str] = []
    orig_indices: list[int] = []
    for i, ch in enumerate(text):
        if ch == "\u0307":
            continue
        f_ch = tr_fold(ch)
        for sub in f_ch:
            folded_chars.append(sub)
            orig_indices.append(i)

    haystack = "".join(folded_chars)
    qlen = len(q_folded)
    spans = []
    pos = 0
    while True:
        idx = haystack.find(q_folded, pos)
        if idx < 0:
            break
        orig_start = orig_indices[idx]
        orig_end = orig_indices[idx + qlen - 1] + 1
        # Extend over any immediately following combining dot
        while orig_end < len(text) and text[orig_end] == "\u0307":
            orig_end += 1
        spans.append((orig_start, orig_end))
        pos = idx + max(1, qlen)
    return spans


class SearchableTextPanel(QWidget):
    """Full extracted announcement/PDF text panel with Ctrl+F inline search and OCR refetch action."""

    refetch_ocr_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._matches: list[tuple[int, int]] = []
        self._current_idx: int = -1
        self._build_ui()

    def _build_ui(self) -> None:
        lay = QVBoxLayout(self)
        lay.setContentsMargins(6, 6, 6, 6)
        lay.setSpacing(6)

        # Top utility bar
        top_row = QHBoxLayout()
        top_row.setSpacing(8)
        self.info_lbl = QLabel("İlan seçilmedi.")
        self.info_lbl.setStyleSheet("color: #94a3b8; font-size: 12px;")

        self.find_btn = QPushButton("Ara (Ctrl+F)")
        self.find_btn.setStyleSheet("padding: 4px 10px; font-size: 12px;")
        self.find_btn.setToolTip("Çekilen tam metin / PDF içeriğinde arama yap (Ctrl+F)")
        self.find_btn.clicked.connect(self.open_find_bar)

        self.refetch_ocr_btn = QPushButton("PDF / OCR Oku")
        self.refetch_ocr_btn.setStyleSheet("padding: 4px 10px; font-size: 12px;")
        self.refetch_ocr_btn.setToolTip(
            "Fotoğraf/taranmış PDF veya eksik metinli ilanlar için PDF ve görselleri yeniden indirip OCR ile oku"
        )
        self.refetch_ocr_btn.setEnabled(False)
        self.refetch_ocr_btn.clicked.connect(self.refetch_ocr_requested.emit)

        top_row.addWidget(self.info_lbl, 1)
        top_row.addWidget(self.find_btn)
        top_row.addWidget(self.refetch_ocr_btn)
        lay.addLayout(top_row)

        # Inline Ctrl+F Find Bar (hidden until opened)
        self.find_bar = QFrame()
        self.find_bar.setObjectName("card")
        self.find_bar.setStyleSheet(
            "QFrame#card { background-color: #172033; border: 1px solid #38bdf8; border-radius: 7px; }"
        )
        fb = QHBoxLayout(self.find_bar)
        fb.setContentsMargins(8, 5, 8, 5)
        fb.setSpacing(6)

        self.find_edit = QLineEdit()
        self.find_edit.setPlaceholderText(
            "Metinde ara (Türkçe uyumlu — Enter: Sonraki, Shift+Enter: Önceki, Esc: Kapat)..."
        )
        self.find_edit.textChanged.connect(self._on_query_changed)
        self.find_edit.installEventFilter(self)

        self.match_count_lbl = QLabel("0 / 0")
        self.match_count_lbl.setMinimumWidth(56)
        self.match_count_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.match_count_lbl.setStyleSheet("color: #94a3b8; font-weight: 700; font-size: 12px;")

        self.prev_btn = QPushButton("▲")
        self.prev_btn.setToolTip("Önceki eşleşme (Shift+Enter / Shift+F3)")
        self.prev_btn.setStyleSheet("padding: 4px 9px;")
        self.prev_btn.clicked.connect(self.find_prev)

        self.next_btn = QPushButton("▼")
        self.next_btn.setToolTip("Sonraki eşleşme (Enter / F3)")
        self.next_btn.setStyleSheet("padding: 4px 9px;")
        self.next_btn.clicked.connect(self.find_next)

        self.case_cb = QCheckBox("Aa")
        self.case_cb.setToolTip("Büyük/küçük harf ve Türkçe karakter birebir eşleşsin")
        self.case_cb.stateChanged.connect(lambda _s: self._on_query_changed(self.find_edit.text()))

        self.close_find_btn = QPushButton("✕")
        self.close_find_btn.setToolTip("Arama çubuğunu kapat (Esc)")
        self.close_find_btn.setStyleSheet("padding: 4px 9px;")
        self.close_find_btn.clicked.connect(self.close_find_bar)

        fb.addWidget(self.find_edit, 1)
        fb.addWidget(self.match_count_lbl)
        fb.addWidget(self.prev_btn)
        fb.addWidget(self.next_btn)
        fb.addWidget(self.case_cb)
        fb.addWidget(self.close_find_btn)
        self.find_bar.hide()
        lay.addWidget(self.find_bar)

        # Main read-only text area
        self.text_edit = QPlainTextEdit()
        self.text_edit.setReadOnly(True)
        self.text_edit.setPlaceholderText("Seçili ilanın tam metni / PDF / OCR içeriği burada görünür.")
        self.text_edit.installEventFilter(self)
        lay.addWidget(self.text_edit, 1)

    def set_document(
        self,
        text: str,
        *,
        pdf_count: int = 0,
        revision_count: int = 0,
        can_refetch: bool = False,
    ) -> None:
        self.text_edit.setPlainText(text or "")
        n_chars = len((text or "").strip())
        parts = [f"{n_chars:,} karakter".replace(",", ".")]
        if pdf_count > 0:
            parts.append(f"{pdf_count} PDF")
        if revision_count > 0:
            parts.append(f"{revision_count} düzeltme")
        if n_chars == 0:
            self.info_lbl.setText("Metin boş — 'PDF / OCR Tekrar Oku' ile yeniden çekmeyi deneyebilirsin.")
            self.info_lbl.setStyleSheet("color: #f87171; font-size: 12px; font-weight: 600;")
        elif n_chars < 220:
            self.info_lbl.setText(f"{' • '.join(parts)} (Kısa metin — fotoğraf/taranmış PDF olabilir)")
            self.info_lbl.setStyleSheet("color: #fbbf24; font-size: 12px; font-weight: 600;")
        else:
            self.info_lbl.setText(" • ".join(parts))
            self.info_lbl.setStyleSheet("color: #94a3b8; font-size: 12px;")

        self.refetch_ocr_btn.setEnabled(can_refetch)
        if self.find_bar.isVisible() and self.find_edit.text():
            self._recompute_matches(jump_to_first=True)
        else:
            self._matches = []
            self._current_idx = -1
            self.text_edit.setExtraSelections([])
            self._update_counter()

    def open_find_bar(self, initial_query: str = "") -> None:
        self.find_bar.show()
        if initial_query:
            self.find_edit.setText(initial_query)
        else:
            # Pre-fill with currently selected text in editor if short
            sel = self.text_edit.textCursor().selectedText().strip()
            if sel and len(sel) <= 60 and "\u2029" not in sel:
                self.find_edit.setText(sel)
        self.find_edit.setFocus()
        self.find_edit.selectAll()
        self._recompute_matches(jump_to_first=True)

    def close_find_bar(self) -> None:
        self.find_bar.hide()
        self._matches = []
        self._current_idx = -1
        self.text_edit.setExtraSelections([])
        self._update_counter()
        self.text_edit.setFocus()

    def match_count(self) -> int:
        return len(self._matches)

    def current_match_index(self) -> int:
        return self._current_idx

    def _on_query_changed(self, _text: str) -> None:
        self._recompute_matches(jump_to_first=True)

    def _recompute_matches(self, *, jump_to_first: bool = True) -> None:
        query = self.find_edit.text()
        full_text = self.text_edit.toPlainText()
        self._matches = find_match_spans(
            full_text,
            query,
            case_sensitive=self.case_cb.isChecked(),
        )
        if not self._matches:
            self._current_idx = -1
            self.text_edit.setExtraSelections([])
            self._update_counter()
            return

        if jump_to_first or self._current_idx < 0 or self._current_idx >= len(self._matches):
            self._current_idx = 0
        self._apply_highlights_and_scroll()

    def find_next(self) -> None:
        if not self._matches:
            self._recompute_matches(jump_to_first=True)
            return
        self._current_idx = (self._current_idx + 1) % len(self._matches)
        self._apply_highlights_and_scroll()

    def find_prev(self) -> None:
        if not self._matches:
            self._recompute_matches(jump_to_first=True)
            return
        self._current_idx = (self._current_idx - 1) % len(self._matches)
        self._apply_highlights_and_scroll()

    def _apply_highlights_and_scroll(self) -> None:
        selections: list[QTextEdit.ExtraSelection] = []
        doc = self.text_edit.document()

        all_fmt = QTextCharFormat()
        all_fmt.setBackground(QColor("#78350f"))
        all_fmt.setForeground(QColor("#fef3c7"))

        active_fmt = QTextCharFormat()
        active_fmt.setBackground(QColor("#0284c7"))
        active_fmt.setForeground(QColor("#ffffff"))

        # Cap painted extra selections to 1500 so giant 50k docs stay instant
        for idx, (start, end) in enumerate(self._matches[:1500]):
            sel = QTextEdit.ExtraSelection()
            cur = QTextCursor(doc)
            cur.setPosition(start)
            cur.setPosition(end, QTextCursor.MoveMode.KeepAnchor)
            sel.cursor = cur
            sel.format = active_fmt if idx == self._current_idx else all_fmt
            selections.append(sel)

        self.text_edit.setExtraSelections(selections)

        if 0 <= self._current_idx < len(self._matches):
            start, end = self._matches[self._current_idx]
            cur = QTextCursor(doc)
            cur.setPosition(start)
            cur.setPosition(end, QTextCursor.MoveMode.KeepAnchor)
            self.text_edit.setTextCursor(cur)
            self.text_edit.centerCursor()

        self._update_counter()

    def _update_counter(self) -> None:
        query = self.find_edit.text()
        total = len(self._matches)
        if not query:
            self.match_count_lbl.setText("0 / 0")
            self.match_count_lbl.setStyleSheet("color: #94a3b8; font-weight: 700; font-size: 12px;")
        elif total == 0:
            self.match_count_lbl.setText("0 / 0")
            self.match_count_lbl.setStyleSheet("color: #f87171; font-weight: 700; font-size: 12px;")
        else:
            self.match_count_lbl.setText(f"{self._current_idx + 1} / {total}")
            self.match_count_lbl.setStyleSheet("color: #34d399; font-weight: 700; font-size: 12px;")

        has = total > 0
        self.prev_btn.setEnabled(has)
        self.next_btn.setEnabled(has)

    def eventFilter(self, obj: QObject, event: QEvent) -> bool:
        if event.type() == QEvent.Type.KeyPress:
            ke: QKeyEvent = event  # type: ignore[assignment]
            key = ke.key()
            mods = ke.modifiers()
            if obj is self.find_edit:
                if key == Qt.Key.Key_Escape:
                    self.close_find_bar()
                    return True
                if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                    if mods & Qt.KeyboardModifier.ShiftModifier:
                        self.find_prev()
                    else:
                        self.find_next()
                    return True
                if key == Qt.Key.Key_F3:
                    if mods & Qt.KeyboardModifier.ShiftModifier:
                        self.find_prev()
                    else:
                        self.find_next()
                    return True
            elif obj is self.text_edit:
                if (mods & Qt.KeyboardModifier.ControlModifier) and key == Qt.Key.Key_F:
                    self.open_find_bar()
                    return True
                if key == Qt.Key.Key_F3 and self.find_bar.isVisible():
                    if mods & Qt.KeyboardModifier.ShiftModifier:
                        self.find_prev()
                    else:
                        self.find_next()
                    return True
                if key == Qt.Key.Key_Escape and self.find_bar.isVisible():
                    self.close_find_bar()
                    return True
        return super().eventFilter(obj, event)
