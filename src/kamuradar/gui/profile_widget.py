"""User profile editor widget tailored to Turkish public sector recruitment criteria."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Any

from PySide6.QtCore import Signal
from PySide6.QtGui import QDragEnterEvent, QDropEvent
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from kamuradar.core.models import EDUCATION_LEVELS, JOB_CATEGORIES, UserProfile
from kamuradar.core.text_utils import parse_csv_items
from kamuradar.services.profile_pdf_parser import merge_into_profile, parse_profile_from_pdf


class ProfileWidget(QWidget):
    profile_saved = Signal(object, bool)  # UserProfile, trigger_reanalyze
    profile_switched = Signal(str)  # profile_id
    profile_created = Signal(str)  # profile_name
    profile_deleted = Signal(str)  # profile_id
    pdf_imported = Signal(str)  # summary status message

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._loading_profiles = False
        self.setAcceptDrops(True)
        self._build_ui()

    def _build_ui(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(12, 12, 12, 12)
        outer.setSpacing(10)

        # --- Top Bar: Multi-Profile Switcher + PDF Auto-Fill ---
        top_bar = QFrame()
        top_bar.setObjectName("card")
        top_layout = QHBoxLayout(top_bar)
        top_layout.setContentsMargins(12, 8, 12, 8)
        top_layout.setSpacing(8)

        prof_lbl = QLabel("Aktif Profil:")
        prof_lbl.setStyleSheet("font-weight: 700; color: #e2e8f0;")
        self.profile_combo = QComboBox()
        self.profile_combo.setMinimumWidth(190)
        self.profile_combo.currentIndexChanged.connect(self._on_profile_combo_changed)

        self.new_profile_btn = QPushButton("+ Yeni Profil")
        self.new_profile_btn.setToolTip("Farklı bir aday veya farklı KPSS/bölüm kombinasyonu için yeni profil ekle")
        self.new_profile_btn.clicked.connect(self._on_new_profile_clicked)

        self.delete_profile_btn = QPushButton("Sil")
        self.delete_profile_btn.setObjectName("dangerBtn")
        self.delete_profile_btn.setToolTip("Seçili profili sil")
        self.delete_profile_btn.clicked.connect(self._on_delete_profile_clicked)

        self.import_pdf_btn = QPushButton("PDF'den Otomatik Doldur (KPSS / Mezuniyet)")
        self.import_pdf_btn.setObjectName("primaryBtn")
        self.import_pdf_btn.setToolTip(
            "ÖSYM KPSS/ALES/YDS sonuç PDF'ini veya e-Devlet Mezuniyet Belgesi PDF'ini seçin "
            "(ya da dosyayı doğrudan bu pencereye sürükleyip bırakın)."
        )
        self.import_pdf_btn.clicked.connect(self._on_import_pdf_clicked)

        top_layout.addWidget(prof_lbl)
        top_layout.addWidget(self.profile_combo)
        top_layout.addWidget(self.new_profile_btn)
        top_layout.addWidget(self.delete_profile_btn)
        top_layout.addStretch()
        top_layout.addWidget(self.import_pdf_btn)
        outer.addWidget(top_bar)

        self.pdf_status_lbl = QLabel("")
        self.pdf_status_lbl.setWordWrap(True)
        self.pdf_status_lbl.setStyleSheet("color: #34d399; font-weight: 600;")
        self.pdf_status_lbl.setVisible(False)
        outer.addWidget(self.pdf_status_lbl)

        intro = QLabel(
            "Eğitim düzeyi, bölüm, KPSS, YDS/ALES, yaş ve özel kotalar KESİN eleme kuralı olarak kullanılır: "
            "tek bir zorunlu şart bile tutmazsa ilan 'Uygun Değil' sayılır, tüm şartlar tutarsa 'Başvurabilirsin' olarak işaretlenir. "
            "İpucu: ÖSYM KPSS veya e-Devlet Mezuniyet PDF'ini doğrudan buraya sürükleyip bırakabilirsiniz."
        )
        intro.setWordWrap(True)
        intro.setStyleSheet("color: #94a3b8; padding-bottom: 4px;")
        outer.addWidget(intro)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)

        content = QWidget()
        grid = QGridLayout(content)
        grid.setSpacing(12)

        # --- Group 1: Education & Field ---
        edu_group = QGroupBox("Eğitim ve Mezuniyet")
        edu_form = QFormLayout(edu_group)
        edu_form.setSpacing(8)

        self.name_edit = QLineEdit()
        self.name_edit.setPlaceholderText("İsteğe bağlı (ör. Ahmet)")
        edu_form.addRow("Ad / Profil Etiketi:", self.name_edit)

        self.edu_combo = QComboBox()
        for code, label in EDUCATION_LEVELS:
            self.edu_combo.addItem(label, code)
        edu_form.addRow("Eğitim Düzeyi:", self.edu_combo)

        self.dept_edit = QLineEdit()
        self.dept_edit.setPlaceholderText("Virgülle ayırın: Bilgisayar Mühendisliği, Yazılım Mühendisliği")
        edu_form.addRow("Mezuniyet Bölüm(leri):", self.dept_edit)

        self.exp_spin = QSpinBox()
        self.exp_spin.setRange(0, 50)
        self.exp_spin.setSuffix(" yıl")
        edu_form.addRow("İş Deneyimi:", self.exp_spin)

        self.certs_edit = QLineEdit()
        self.certs_edit.setPlaceholderText("Ör: B sınıfı ehliyet, Python, Linux, Bilgisayar İşletmenliği")
        edu_form.addRow("Ehliyet / Sertifikalar:", self.certs_edit)

        grid.addWidget(edu_group, 0, 0)

        # --- Group 2: Exam Scores ---
        exam_group = QGroupBox("KPSS / ALES / YDS Puanları")
        exam_form = QFormLayout(exam_group)
        exam_form.setSpacing(8)

        self.kpss_p3 = self._make_score_spin()
        self.kpss_p93 = self._make_score_spin()
        self.kpss_p94 = self._make_score_spin()
        self.kpss_p1 = self._make_score_spin()
        self.kpss_other = QLineEdit()
        self.kpss_other.setPlaceholderText("Diğer puanlar (ör: KPSSP48: 81.5, KPSSP10: 79)")
        self.ales_spin = self._make_score_spin()
        self.yds_spin = self._make_score_spin()

        exam_form.addRow("KPSSP3 (Lisans B Grubu):", self.kpss_p3)
        exam_form.addRow("KPSSP93 (Ön Lisans):", self.kpss_p93)
        exam_form.addRow("KPSSP94 (Lise / Ortaöğretim):", self.kpss_p94)
        exam_form.addRow("KPSSP1 / A Grubu:", self.kpss_p1)
        exam_form.addRow("Ek KPSS Puanları:", self.kpss_other)
        exam_form.addRow("ALES Puanı:", self.ales_spin)
        exam_form.addRow("YDS / YÖKDİL Puanı:", self.yds_spin)

        grid.addWidget(exam_group, 0, 1)

        # --- Group 3: Personal & Location ---
        pers_group = QGroupBox("Kişisel Şartlar, Özel Kotalar ve Şehir Tercihi")
        pers_form = QFormLayout(pers_group)
        pers_form.setSpacing(8)

        birth_row = QHBoxLayout()
        self.birth_year_spin = QSpinBox()
        self.birth_year_spin.setRange(0, datetime.now().year - 15)
        self.birth_year_spin.setSpecialValueText("Belirtilmedi")
        self.birth_year_spin.setValue(0)
        self.age_preview = QLabel("")
        self.age_preview.setStyleSheet("color: #38bdf8; font-weight: 600;")
        self.birth_year_spin.valueChanged.connect(self._update_age_preview)
        birth_row.addWidget(self.birth_year_spin)
        birth_row.addWidget(self.age_preview)
        birth_row.addStretch()
        pers_form.addRow("Doğum Yılı:", birth_row)

        self.gender_combo = QComboBox()
        self.gender_combo.addItem("Belirtilmedi", "belirtilmedi")
        self.gender_combo.addItem("Erkek", "erkek")
        self.gender_combo.addItem("Kadın", "kadin")
        pers_form.addRow("Cinsiyet:", self.gender_combo)

        self.military_combo = QComboBox()
        self.military_combo.addItem("İlgisiz / Muaf", "ilgisiz")
        self.military_combo.addItem("Yapıldı", "yapildi")
        self.military_combo.addItem("Tecilli", "tecilli")
        self.military_combo.addItem("Muaf", "muaf")
        pers_form.addRow("Askerlik Durumu:", self.military_combo)

        self.cities_edit = QLineEdit()
        self.cities_edit.setPlaceholderText("Boş bırakılırsa Tüm Türkiye (ör: Ankara, İstanbul, İzmir)")
        pers_form.addRow("Tercih Edilen Şehirler:", self.cities_edit)

        self.disabled_quota_cb = QCheckBox("Engelli kadrolarına (EKPSS / Engelli İşçi) başvurabilirim")
        self.exconvict_quota_cb = QCheckBox("Eski Hükümlü / TMY kadrolarına başvurabilirim")
        pers_form.addRow("Özel Kotalar:", self.disabled_quota_cb)
        pers_form.addRow("", self.exconvict_quota_cb)

        grid.addWidget(pers_group, 1, 0)

        # --- Group 4: Target Categories & Keywords ---
        cat_group = QGroupBox("Takip Edilecek Kadro Türleri ve Filtreler")
        cat_layout = QVBoxLayout(cat_group)
        cat_layout.setSpacing(8)

        cb_grid = QGridLayout()
        self.cat_checks: dict[str, QCheckBox] = {}
        for idx, (code, label) in enumerate(JOB_CATEGORIES):
            cb = QCheckBox(label)
            cb.setChecked(True)
            self.cat_checks[code] = cb
            cb_grid.addWidget(cb, idx // 2, idx % 2)
        cat_layout.addLayout(cb_grid)

        kw_form = QFormLayout()
        self.include_edit = QLineEdit()
        self.include_edit.setPlaceholderText("Öncelikli kelimeler: bilişim, mühendis, uzman yardımcısı")
        self.exclude_edit = QLineEdit()
        self.exclude_edit.setPlaceholderText("Görmek istemediğin kelimeler: şoför, temizlik, gemi adamı")
        kw_form.addRow("Aranan Kelimeler:", self.include_edit)
        kw_form.addRow("Hariç Tutulanlar:", self.exclude_edit)
        cat_layout.addLayout(kw_form)

        grid.addWidget(cat_group, 1, 1)

        # --- Group 5: Extra Notes for Ollama ---
        notes_group = QGroupBox("Ollama Yapay Zeka İçin Ek Notlar (Özel Durumlar)")
        notes_layout = QVBoxLayout(notes_group)
        self.notes_edit = QPlainTextEdit()
        self.notes_edit.setMaximumHeight(90)
        self.notes_edit.setPlaceholderText(
            "Örnek: 'Yalnızca mühendislik veya bilişim personeli pozisyonlarıyla ilgileniyorum. "
            "Vardiyalı güvenlik veya temizlik kadrolarını uygun sayma. 4 yıl Linux/Python tecrübem var.'"
        )
        notes_layout.addWidget(self.notes_edit)
        grid.addWidget(notes_group, 2, 0, 1, 2)

        scroll.setWidget(content)
        outer.addWidget(scroll, 1)

        # Bottom action buttons
        btn_row = QHBoxLayout()
        btn_row.addStretch()
        self.save_btn = QPushButton("Profili Kaydet")
        self.save_btn.setObjectName("primaryBtn")
        self.save_btn.clicked.connect(lambda: self._emit_save(False))

        self.save_reanalyze_btn = QPushButton("Kaydet ve İlanları Yeniden Analiz Et")
        self.save_reanalyze_btn.setObjectName("successBtn")
        self.save_reanalyze_btn.clicked.connect(lambda: self._emit_save(True))

        btn_row.addWidget(self.save_btn)
        btn_row.addWidget(self.save_reanalyze_btn)
        outer.addLayout(btn_row)

    @staticmethod
    def _make_score_spin() -> QDoubleSpinBox:
        spin = QDoubleSpinBox()
        spin.setRange(0.0, 100.0)
        spin.setDecimals(2)
        spin.setSingleStep(1.0)
        spin.setSpecialValueText("Yok / Girilmedi")
        spin.setValue(0.0)
        return spin

    def _update_age_preview(self, year: int) -> None:
        if year >= 1940:
            age = datetime.now().year - year
            self.age_preview.setText(f"({age} yaş)")
        else:
            self.age_preview.setText("")

    def load_profile(self, profile: UserProfile) -> None:
        self.name_edit.setText(profile.full_name)
        idx = self.edu_combo.findData(profile.education_level)
        if idx >= 0:
            self.edu_combo.setCurrentIndex(idx)
        self.dept_edit.setText(", ".join(profile.departments))
        self.exp_spin.setValue(int(profile.experience_years or 0))
        self.certs_edit.setText(", ".join(profile.certificates_and_licenses))

        self.kpss_p3.setValue(float(profile.kpss_scores.get("KPSSP3", 0.0)))
        self.kpss_p93.setValue(float(profile.kpss_scores.get("KPSSP93", 0.0)))
        self.kpss_p94.setValue(float(profile.kpss_scores.get("KPSSP94", 0.0)))
        self.kpss_p1.setValue(float(profile.kpss_scores.get("KPSSP1", 0.0)))
        others = [
            f"{k}: {v}"
            for k, v in profile.kpss_scores.items()
            if k not in ("KPSSP3", "KPSSP93", "KPSSP94", "KPSSP1") and v
        ]
        self.kpss_other.setText(", ".join(others))
        self.ales_spin.setValue(float(profile.ales_score or 0.0))
        self.yds_spin.setValue(float(profile.yds_score or 0.0))

        self.birth_year_spin.setValue(int(profile.birth_year or 0))
        self._update_age_preview(self.birth_year_spin.value())

        g_idx = self.gender_combo.findData(profile.gender)
        if g_idx >= 0:
            self.gender_combo.setCurrentIndex(g_idx)

        m_idx = self.military_combo.findData(profile.military_status)
        if m_idx >= 0:
            self.military_combo.setCurrentIndex(m_idx)

        self.cities_edit.setText(", ".join(profile.preferred_cities))
        self.disabled_quota_cb.setChecked(bool(profile.eligible_for_disabled_quota))
        self.exconvict_quota_cb.setChecked(bool(profile.eligible_for_exconvict_quota))

        targets = set(profile.target_categories or [c for c, _ in JOB_CATEGORIES])
        for code, cb in self.cat_checks.items():
            cb.setChecked(code in targets)

        self.include_edit.setText(", ".join(profile.include_keywords))
        self.exclude_edit.setText(", ".join(profile.exclude_keywords))
        self.notes_edit.setPlainText(profile.extra_notes)

    def build_profile(self) -> UserProfile:
        kpss: dict[str, float] = {}
        if self.kpss_p3.value() > 0:
            kpss["KPSSP3"] = round(self.kpss_p3.value(), 2)
        if self.kpss_p93.value() > 0:
            kpss["KPSSP93"] = round(self.kpss_p93.value(), 2)
        if self.kpss_p94.value() > 0:
            kpss["KPSSP94"] = round(self.kpss_p94.value(), 2)
        if self.kpss_p1.value() > 0:
            kpss["KPSSP1"] = round(self.kpss_p1.value(), 2)

        for entry in parse_csv_items(self.kpss_other.text()):
            if ":" in entry:
                k, v = entry.split(":", 1)
                try:
                    code = k.strip().upper()
                    if not code.startswith("KPSS"):
                        code = "KPSS" + code
                    kpss[code] = round(float(v.strip().replace(",", ".")), 2)
                except ValueError:
                    continue

        birth_val = self.birth_year_spin.value()
        birth_year = birth_val if birth_val >= 1940 else None
        selected_cats = [code for code, cb in self.cat_checks.items() if cb.isChecked()]

        return UserProfile(
            full_name=self.name_edit.text().strip(),
            education_level=str(self.edu_combo.currentData()),
            departments=parse_csv_items(self.dept_edit.text()),
            kpss_scores=kpss,
            ales_score=round(self.ales_spin.value(), 2) if self.ales_spin.value() > 0 else None,
            yds_score=round(self.yds_spin.value(), 2) if self.yds_spin.value() > 0 else None,
            birth_year=birth_year,
            gender=str(self.gender_combo.currentData()),
            military_status=str(self.military_combo.currentData()),
            preferred_cities=parse_csv_items(self.cities_edit.text()),
            target_categories=selected_cats or [c for c, _ in JOB_CATEGORIES],
            certificates_and_licenses=parse_csv_items(self.certs_edit.text()),
            experience_years=self.exp_spin.value(),
            eligible_for_disabled_quota=self.disabled_quota_cb.isChecked(),
            eligible_for_exconvict_quota=self.exconvict_quota_cb.isChecked(),
            include_keywords=parse_csv_items(self.include_edit.text()),
            exclude_keywords=parse_csv_items(self.exclude_edit.text()),
            extra_notes=self.notes_edit.toPlainText().strip(),
        )

    def _emit_save(self, reanalyze: bool) -> None:
        self.profile_saved.emit(self.build_profile(), reanalyze)

    # --- Multi-Profile Management ---

    def set_profiles(self, profiles: list[dict[str, Any]], active_id: str) -> None:
        self._loading_profiles = True
        try:
            self.profile_combo.clear()
            selected_idx = 0
            for idx, entry in enumerate(profiles):
                pid = str(entry.get("id") or "")
                name = str(entry.get("name") or pid)
                self.profile_combo.addItem(name, pid)
                if pid == active_id:
                    selected_idx = idx
            if self.profile_combo.count() > 0:
                self.profile_combo.setCurrentIndex(selected_idx)
            self.delete_profile_btn.setEnabled(len(profiles) > 1)
        finally:
            self._loading_profiles = False

    def _on_profile_combo_changed(self, idx: int) -> None:
        if self._loading_profiles or idx < 0:
            return
        pid = str(self.profile_combo.itemData(idx) or "")
        if pid:
            self.pdf_status_lbl.setVisible(False)
            self.profile_switched.emit(pid)

    def _on_new_profile_clicked(self) -> None:
        name, ok = QInputDialog.getText(
            self,
            "Yeni Profil Oluştur",
            "Profil adı (ör. 'Ön Lisans Profili' veya 'Kardeşim / Eş'):",
        )
        if ok and name.strip():
            self.profile_created.emit(name.strip())

    def _on_delete_profile_clicked(self) -> None:
        if self.profile_combo.count() <= 1:
            return
        pid = str(self.profile_combo.currentData() or "")
        label = self.profile_combo.currentText()
        if not pid:
            return
        ans = QMessageBox.question(
            self,
            "Profili Sil",
            f"'{label}' profilini silmek istediğinize emin misiniz?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if ans == QMessageBox.StandardButton.Yes:
            self.profile_deleted.emit(pid)

    # --- PDF Profile Auto-Fill (Dialog + Drag-and-Drop) ---

    def _on_import_pdf_clicked(self) -> None:
        paths, _ = QFileDialog.getOpenFileNames(
            self,
            "KPSS / ALES / YDS veya Mezuniyet PDF'i Seçin",
            str(Path.home()),
            "PDF Belgeleri (*.pdf);;Tüm Dosyalar (*)",
        )
        if paths:
            self.import_pdf_files(paths)

    def import_pdf_files(self, paths: list[str]) -> list[str]:
        """Parse one or more PDF files and merge extracted fields into the form."""
        current = self.build_profile()
        all_changes: list[str] = []
        detected_types: list[str] = []
        errors: list[str] = []

        for p in paths:
            try:
                parsed = parse_profile_from_pdf(p, enable_ocr=True)
                if parsed.has_any_data():
                    current, changes = merge_into_profile(current, parsed)
                    all_changes.extend(changes)
                    for dt in parsed.detected_doc_types:
                        if dt not in detected_types:
                            detected_types.append(dt)
                else:
                    errors.append(f"{Path(p).name}: tanınabilir KPSS/mezuniyet verisi bulunamadı")
            except Exception as exc:
                errors.append(f"{Path(p).name}: {exc}")

        if all_changes:
            self.load_profile(current)
            doc_info = f" ({', '.join(detected_types)})" if detected_types else ""
            msg = f"PDF'den otomatik dolduruldu{doc_info}: {' • '.join(all_changes[:6])}. Kaydetmek için aşağıdaki butona basın."
            self.pdf_status_lbl.setStyleSheet("color: #34d399; font-weight: 600;")
            self.pdf_status_lbl.setText(msg)
            self.pdf_status_lbl.setVisible(True)
            self.pdf_imported.emit(msg)
        elif errors:
            msg = "PDF okunamadı: " + "; ".join(errors[:2])
            self.pdf_status_lbl.setStyleSheet("color: #fbbf24; font-weight: 600;")
            self.pdf_status_lbl.setText(msg)
            self.pdf_status_lbl.setVisible(True)
            self.pdf_imported.emit(msg)
        return all_changes

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        if event.mimeData().hasUrls():
            urls = event.mimeData().urls()
            if any(u.isLocalFile() and u.toLocalFile().lower().endswith(".pdf") for u in urls):
                event.acceptProposedAction()
                return
        event.ignore()

    def dropEvent(self, event: QDropEvent) -> None:
        if event.mimeData().hasUrls():
            pdf_paths = [
                u.toLocalFile()
                for u in event.mimeData().urls()
                if u.isLocalFile() and u.toLocalFile().lower().endswith(".pdf")
            ]
            if pdf_paths:
                self.import_pdf_files(pdf_paths)
                event.acceptProposedAction()
                return
        event.ignore()
