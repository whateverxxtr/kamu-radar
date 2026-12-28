"""Settings tab widget for Ollama, portals, OCR, reminders, systemd timer, and mobile REST API/ntfy."""

from __future__ import annotations

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from kamuradar.analyzer.ollama_client import RECOMMENDED_MODELS
from kamuradar.core.models import AppSettings
from kamuradar.core.text_utils import is_ocr_available
from kamuradar.gui.workers import OllamaCheckWorker
from kamuradar.scrapers.registry import get_all_scrapers
from kamuradar.services.notifier import DesktopNotifier
from kamuradar.services.systemd_helper import (
    disable_and_remove_timer,
    get_timer_status,
    install_and_enable_timer,
)


class SettingsWidget(QWidget):
    settings_saved = Signal(object)  # AppSettings
    ollama_status_changed = Signal(bool, str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._ollama_worker: OllamaCheckWorker | None = None
        self._build_ui()
        self.refresh_systemd_status()

    def _build_ui(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(12, 12, 12, 12)
        outer.setSpacing(10)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)

        content = QWidget()
        layout = QVBoxLayout(content)
        layout.setSpacing(12)

        # --- Group 1: Ollama AI ---
        ollama_group = QGroupBox("Yerel Ollama Yapay Zeka Ayarları")
        ollama_form = QFormLayout(ollama_group)
        ollama_form.setSpacing(8)

        self.use_ollama_cb = QCheckBox("Ollama ile derin uygunluk analizi ve ilan sohbeti kullan")
        self.use_ollama_cb.setChecked(True)
        ollama_form.addRow("", self.use_ollama_cb)

        url_row = QHBoxLayout()
        self.ollama_url_edit = QLineEdit("http://localhost:11434")
        self.test_ollama_btn = QPushButton("Bağlantıyı Test Et / Modelleri Çek")
        self.test_ollama_btn.clicked.connect(self.check_ollama_now)
        url_row.addWidget(self.ollama_url_edit, 1)
        url_row.addWidget(self.test_ollama_btn)
        ollama_form.addRow("Ollama Adresi:", url_row)

        self.model_combo = QComboBox()
        self.model_combo.setEditable(True)
        for m in RECOMMENDED_MODELS:
            self.model_combo.addItem(m)
        ollama_form.addRow("Model:", self.model_combo)

        self.ollama_status_lbl = QLabel("Durum kontrol edilmedi.")
        self.ollama_status_lbl.setWordWrap(True)
        self.ollama_status_lbl.setStyleSheet("color: #94a3b8;")
        ollama_form.addRow("Durum:", self.ollama_status_lbl)

        hint = QLabel(
            "Türkçe kamu ilanları için önerilen yerel modeller: "
            "qwen2.5:7b (hızlı/dengeli), qwen2.5:14b (çok yüksek doğruluk), qwen3:8b, gemma2:9b."
        )
        hint.setWordWrap(True)
        hint.setStyleSheet("color: #64748b; font-size: 12px;")
        ollama_form.addRow("", hint)

        limits_row = QHBoxLayout()
        self.max_chars_spin = QSpinBox()
        self.max_chars_spin.setRange(3000, 32000)
        self.max_chars_spin.setSingleStep(1000)
        self.max_chars_spin.setSuffix(" karakter")

        self.timeout_spin = QSpinBox()
        self.timeout_spin.setRange(20, 600)
        self.timeout_spin.setSuffix(" sn")

        limits_row.addWidget(QLabel("İlan metin limiti:"))
        limits_row.addWidget(self.max_chars_spin)
        limits_row.addSpacing(16)
        limits_row.addWidget(QLabel("Zaman aşımı:"))
        limits_row.addWidget(self.timeout_spin)
        limits_row.addStretch()
        ollama_form.addRow("Gelişmiş:", limits_row)

        layout.addWidget(ollama_group)

        # --- Group 2: Sources & PDF OCR ---
        src_group = QGroupBox("Taranacak Kamu İlanı Siteleri, Tarih Filtresi ve Türkçe OCR")
        src_layout = QVBoxLayout(src_group)
        src_layout.setSpacing(6)

        self.source_checks: dict[str, QCheckBox] = {}
        for scraper in get_all_scrapers():
            cb = QCheckBox(f"{scraper.display_name} — {scraper.description}")
            cb.setChecked(True)
            self.source_checks[scraper.source_id] = cb
            src_layout.addWidget(cb)

        self.hide_expired_cb = QCheckBox(
            "Süresi geçen ilanları gizle (yalnızca başvurusu devam eden veya başlamamış ilanları göster)"
        )
        self.hide_expired_cb.setChecked(True)
        src_layout.addWidget(self.hide_expired_cb)

        ocr_ok = is_ocr_available()
        ocr_note = (
            "Hazır (tesseract + poppler kurulu)"
            if ocr_ok
            else "Opsiyonel — kurmak için: sudo pacman -S tesseract tesseract-data-tur poppler"
        )
        self.ocr_cb = QCheckBox(f"Taranmış (görsel) PDF ilanlar için otomatik Türkçe OCR kullan ({ocr_note})")
        self.ocr_cb.setChecked(True)
        src_layout.addWidget(self.ocr_cb)

        src_opts = QHBoxLayout()
        self.rg_days_spin = QSpinBox()
        self.rg_days_spin.setRange(1, 14)
        self.rg_days_spin.setSuffix(" gün")
        self.max_per_src_spin = QSpinBox()
        self.max_per_src_spin.setRange(5, 100)
        self.max_per_src_spin.setSuffix(" ilan")

        src_opts.addWidget(QLabel("Resmî Gazete geriye dönük:"))
        src_opts.addWidget(self.rg_days_spin)
        src_opts.addSpacing(16)
        src_opts.addWidget(QLabel("Kaynak başı üst limit:"))
        src_opts.addWidget(self.max_per_src_spin)
        src_opts.addStretch()
        src_layout.addLayout(src_opts)

        layout.addWidget(src_group)

        # --- Group 3: Notifications & Schedule ---
        notif_group = QGroupBox("COSMIC / Linux Bildirimleri, Hatırlatıcılar ve Zamanlayıcı")
        notif_form = QFormLayout(notif_group)
        notif_form.setSpacing(8)

        self.desktop_notif_cb = QCheckBox("Uygun yeni ilan bulunduğunda PC masaüstü bildirimi gönder")
        self.deadline_rem_cb = QCheckBox(
            "Favori ve uygun ilanların son başvuru tarihine 3 gün ve 1 gün kala hatırlatma bildirimi gönder"
        )
        self.tray_cb = QCheckBox("Pencere kapatıldığında sistem tepsisinde arka planda çalışmaya devam et")
        notif_form.addRow("", self.desktop_notif_cb)
        notif_form.addRow("", self.deadline_rem_cb)
        notif_form.addRow("", self.tray_cb)

        verdict_row = QHBoxLayout()
        self.notify_uygun_cb = QCheckBox("Uygun")
        self.notify_kismen_cb = QCheckBox("Kısmen Uygun")
        self.min_score_spin = QSpinBox()
        self.min_score_spin.setRange(0, 100)
        self.min_score_spin.setPrefix("%")
        verdict_row.addWidget(self.notify_uygun_cb)
        verdict_row.addWidget(self.notify_kismen_cb)
        verdict_row.addSpacing(16)
        verdict_row.addWidget(QLabel("Minimum skor:"))
        verdict_row.addWidget(self.min_score_spin)
        verdict_row.addStretch()
        notif_form.addRow("Bildirim Eşiği:", verdict_row)

        interval_row = QHBoxLayout()
        self.interval_spin = QSpinBox()
        self.interval_spin.setRange(15, 1440)
        self.interval_spin.setSingleStep(15)
        self.interval_spin.setSuffix(" dakikada bir")
        self.test_notif_btn = QPushButton("Test Bildirimi Gönder")
        self.test_notif_btn.clicked.connect(self._send_test_notification)
        interval_row.addWidget(self.interval_spin)
        interval_row.addSpacing(12)
        interval_row.addWidget(self.test_notif_btn)
        interval_row.addStretch()
        notif_form.addRow("Otomatik Tarama:", interval_row)

        sd_row = QHBoxLayout()
        self.systemd_status_lbl = QLabel("Kontrol ediliyor...")
        self.systemd_status_lbl.setStyleSheet("color: #94a3b8;")
        self.install_timer_btn = QPushButton("systemd Zamanlayıcıyı Kur / Güncelle")
        self.install_timer_btn.clicked.connect(self._install_systemd)
        self.remove_timer_btn = QPushButton("Kaldır")
        self.remove_timer_btn.clicked.connect(self._remove_systemd)
        sd_row.addWidget(self.systemd_status_lbl, 1)
        sd_row.addWidget(self.install_timer_btn)
        sd_row.addWidget(self.remove_timer_btn)
        notif_form.addRow("CachyOS Arka Plan Servisi:", sd_row)

        layout.addWidget(notif_group)

        # --- Group 4: Mobile App REST API & ntfy Push ---
        api_group = QGroupBox("Mobil Uygulama Hazırlığı (Yerel REST API & ntfy Push)")
        api_form = QFormLayout(api_group)
        api_form.setSpacing(8)

        self.ntfy_url_edit = QLineEdit()
        self.ntfy_url_edit.setPlaceholderText("İsteğe bağlı: https://ntfy.sh/benim-gizli-kamuradar-kanalim")
        api_form.addRow("ntfy Push Adresi:", self.ntfy_url_edit)

        api_row = QHBoxLayout()
        self.api_host_edit = QLineEdit("127.0.0.1")
        self.api_host_edit.setMaximumWidth(160)
        self.api_port_spin = QSpinBox()
        self.api_port_spin.setRange(1024, 65535)
        self.api_port_spin.setValue(8765)
        self.api_token_edit = QLineEdit()
        self.api_token_edit.setPlaceholderText("İsteğe bağlı Bearer token (Tailscale/LAN için önerilir)")
        api_row.addWidget(QLabel("Host:"))
        api_row.addWidget(self.api_host_edit)
        api_row.addWidget(QLabel("Port:"))
        api_row.addWidget(self.api_port_spin)
        api_row.addWidget(QLabel("Token:"))
        api_row.addWidget(self.api_token_edit, 1)
        api_form.addRow("Yerel API:", api_row)

        api_hint = QLabel(
            "Mobil uygulamaya veri sağlamak için terminalde `kamuradar serve --host 0.0.0.0` çalıştırabilirsin. "
            "Uç noktalar: GET /api/jobs, GET /api/jobs/<id>, PATCH /api/jobs/<id>, POST /api/jobs/<id>/ask, GET /api/export/calendar.ics"
        )
        api_hint.setWordWrap(True)
        api_hint.setStyleSheet("color: #64748b; font-size: 12px;")
        api_form.addRow("", api_hint)

        layout.addWidget(api_group)
        layout.addStretch()

        scroll.setWidget(content)
        outer.addWidget(scroll, 1)

        btn_row = QHBoxLayout()
        btn_row.addStretch()
        self.save_btn = QPushButton("Ayarları Kaydet")
        self.save_btn.setObjectName("primaryBtn")
        self.save_btn.clicked.connect(lambda: self.settings_saved.emit(self.build_settings()))
        btn_row.addWidget(self.save_btn)
        outer.addLayout(btn_row)

    def load_settings(self, settings: AppSettings) -> None:
        self.use_ollama_cb.setChecked(settings.use_ollama)
        self.ollama_url_edit.setText(settings.ollama_url)
        self.model_combo.setCurrentText(settings.ollama_model)
        self.max_chars_spin.setValue(settings.ollama_max_chars)
        self.timeout_spin.setValue(settings.ollama_timeout_sec)

        enabled = set(settings.enabled_sources)
        for src_id, cb in self.source_checks.items():
            cb.setChecked(src_id in enabled)

        self.hide_expired_cb.setChecked(settings.hide_expired)
        self.ocr_cb.setChecked(settings.enable_pdf_ocr)
        self.rg_days_spin.setValue(settings.resmi_gazete_days)
        self.max_per_src_spin.setValue(settings.max_jobs_per_source)
        self.desktop_notif_cb.setChecked(settings.desktop_notifications)
        self.deadline_rem_cb.setChecked(settings.deadline_reminders)
        self.tray_cb.setChecked(settings.minimize_to_tray)
        self.notify_uygun_cb.setChecked("uygun" in settings.notify_verdicts)
        self.notify_kismen_cb.setChecked("kismen_uygun" in settings.notify_verdicts)
        self.min_score_spin.setValue(settings.min_notify_score)
        self.interval_spin.setValue(settings.scan_interval_minutes)

        self.ntfy_url_edit.setText(settings.ntfy_url)
        self.api_host_edit.setText(settings.api_host or "127.0.0.1")
        self.api_port_spin.setValue(int(settings.api_port or 8765))
        self.api_token_edit.setText(settings.api_token)

    def build_settings(self) -> AppSettings:
        verdicts: list[str] = []
        if self.notify_uygun_cb.isChecked():
            verdicts.append("uygun")
        if self.notify_kismen_cb.isChecked():
            verdicts.append("kismen_uygun")

        enabled_sources = [sid for sid, cb in self.source_checks.items() if cb.isChecked()]

        return AppSettings(
            ollama_url=self.ollama_url_edit.text().strip() or "http://localhost:11434",
            ollama_model=self.model_combo.currentText().strip() or "qwen2.5:7b",
            ollama_timeout_sec=self.timeout_spin.value(),
            ollama_max_chars=self.max_chars_spin.value(),
            use_ollama=self.use_ollama_cb.isChecked(),
            scan_interval_minutes=self.interval_spin.value(),
            resmi_gazete_days=self.rg_days_spin.value(),
            enabled_sources=enabled_sources,
            notify_verdicts=verdicts or ["uygun"],
            min_notify_score=self.min_score_spin.value(),
            desktop_notifications=self.desktop_notif_cb.isChecked(),
            deadline_reminders=self.deadline_rem_cb.isChecked(),
            hide_expired=self.hide_expired_cb.isChecked(),
            enable_pdf_ocr=self.ocr_cb.isChecked(),
            minimize_to_tray=self.tray_cb.isChecked(),
            max_jobs_per_source=self.max_per_src_spin.value(),
            ntfy_url=self.ntfy_url_edit.text().strip(),
            api_host=self.api_host_edit.text().strip() or "127.0.0.1",
            api_port=self.api_port_spin.value(),
            api_token=self.api_token_edit.text().strip(),
        )

    def check_ollama_now(self) -> None:
        self.test_ollama_btn.setEnabled(False)
        self.ollama_status_lbl.setText("Ollama kontrol ediliyor...")
        self.ollama_status_lbl.setStyleSheet("color: #38bdf8;")
        self._ollama_worker = OllamaCheckWorker(self.ollama_url_edit.text().strip())
        self._ollama_worker.checked.connect(self._on_ollama_checked)
        self._ollama_worker.start()

    def _on_ollama_checked(self, ok: bool, msg: str, models: list) -> None:
        self.test_ollama_btn.setEnabled(True)
        self.ollama_status_lbl.setText(msg)
        self.ollama_status_lbl.setStyleSheet(
            "color: #22c55e; font-weight: 600;" if ok and models else "color: #f59e0b;"
        )
        if models:
            current = self.model_combo.currentText().strip()
            self.model_combo.clear()
            for m in models:
                self.model_combo.addItem(m)
            if current in models:
                self.model_combo.setCurrentText(current)
            else:
                self.model_combo.setCurrentIndex(0)
        self.ollama_status_changed.emit(bool(ok and models), msg)

    def _send_test_notification(self) -> None:
        ok = DesktopNotifier(ntfy_url=self.ntfy_url_edit.text().strip()).send(
            "KamuRadar • Test Bildirimi",
            "COSMIC / Linux masaüstü bildirimleri aktif! Uygun bir kamu ilanı bulunduğunda bu şekilde haber alacaksın.",
        )
        if ok:
            self.systemd_status_lbl.setText("Test bildirimi gönderildi.")
        else:
            self.systemd_status_lbl.setText("notify-send bulunamadı (`sudo pacman -S libnotify`).")

    def refresh_systemd_status(self) -> None:
        active, msg = get_timer_status()
        self.systemd_status_lbl.setText(msg)
        self.systemd_status_lbl.setStyleSheet(
            "color: #22c55e; font-weight: 600;" if active else "color: #94a3b8;"
        )

    def _install_systemd(self) -> None:
        ok, msg = install_and_enable_timer(self.interval_spin.value())
        self.systemd_status_lbl.setText(msg)
        self.systemd_status_lbl.setStyleSheet(
            "color: #22c55e; font-weight: 600;" if ok else "color: #ef4444;"
        )

    def _remove_systemd(self) -> None:
        _ok, msg = disable_and_remove_timer()
        self.systemd_status_lbl.setText(msg)
        self.systemd_status_lbl.setStyleSheet("color: #94a3b8;")
