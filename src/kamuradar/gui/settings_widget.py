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

from kamuradar import __version__
from kamuradar.analyzer.ollama_client import RECOMMENDED_MODELS, pick_best_ollama_model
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
from kamuradar.services.updater import GITHUB_REPO_URL, get_installed_meta


class SettingsWidget(QWidget):
    settings_saved = Signal(object)  # AppSettings
    ollama_status_changed = Signal(bool, str, str)  # ready, msg, active_model
    update_check_requested = Signal()
    update_apply_requested = Signal()
    mobile_server_toggle_requested = Signal(bool)  # True=start, False=stop

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._ollama_worker: OllamaCheckWorker | None = None
        self._mobile_server_running = False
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
            "qwen3.5:9b, qwen3:8b, qwen2.5:7b (hızlı/dengeli), qwen2.5:14b (çok yüksek doğruluk), gemma2:9b."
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
        all_scrapers = get_all_scrapers()
        src_group = QGroupBox(
            f"Taranacak Resmi Kamu İlanı Siteleri ({len(all_scrapers)} Kaynak), Tarih Filtresi ve Türkçe OCR"
        )
        src_layout = QVBoxLayout(src_group)
        src_layout.setSpacing(6)

        self.source_checks: dict[str, QCheckBox] = {}
        for scraper in all_scrapers:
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
        notif_group = QGroupBox("COSMIC / Linux, Telegram, Discord, ntfy Bildirimleri ve Zamanlayıcı")
        notif_form = QFormLayout(notif_group)
        notif_form.setSpacing(8)

        self.desktop_notif_cb = QCheckBox(
            "Yalnızca kesin 'Başvurabilirsin' ilanları veya takip duyuruları bulunduğunda bildirim gönder"
        )
        self.deadline_rem_cb = QCheckBox(
            "Favori ve başvurabileceğin ilanların son tarihine 3 gün ve 1 gün kala hatırlatma bildirimi gönder"
        )
        self.tray_cb = QCheckBox("Pencere kapatıldığında sistem tepsisinde arka planda çalışmaya devam et")
        notif_form.addRow("", self.desktop_notif_cb)
        notif_form.addRow("", self.deadline_rem_cb)
        notif_form.addRow("", self.tray_cb)

        self.ntfy_url_edit = QLineEdit()
        self.ntfy_url_edit.setPlaceholderText("İsteğe bağlı: https://ntfy.sh/benim-gizli-kamuradar-kanalim")
        notif_form.addRow("ntfy Push Adresi:", self.ntfy_url_edit)

        tg_row = QHBoxLayout()
        self.telegram_token_edit = QLineEdit()
        self.telegram_token_edit.setPlaceholderText("Bot Token (@BotFather'dan, ör: 123456:ABC...)")
        self.telegram_token_edit.setEchoMode(QLineEdit.EchoMode.PasswordEchoOnEdit)
        self.telegram_chat_edit = QLineEdit()
        self.telegram_chat_edit.setPlaceholderText("Chat ID (ör: 987654321)")
        self.telegram_chat_edit.setMaximumWidth(180)
        tg_row.addWidget(self.telegram_token_edit, 1)
        tg_row.addWidget(QLabel("Chat ID:"))
        tg_row.addWidget(self.telegram_chat_edit)
        notif_form.addRow("Telegram Bot:", tg_row)

        self.discord_webhook_edit = QLineEdit()
        self.discord_webhook_edit.setPlaceholderText("İsteğe bağlı: https://discord.com/api/webhooks/...")
        notif_form.addRow("Discord Webhook:", self.discord_webhook_edit)

        interval_row = QHBoxLayout()
        self.interval_spin = QSpinBox()
        self.interval_spin.setRange(15, 1440)
        self.interval_spin.setSingleStep(15)
        self.interval_spin.setSuffix(" dakikada bir")
        self.test_notif_btn = QPushButton("Tüm Kanallara Test Bildirimi Gönder")
        self.test_notif_btn.clicked.connect(self._send_test_notification)
        interval_row.addWidget(self.interval_spin)
        interval_row.addSpacing(12)
        interval_row.addWidget(self.test_notif_btn)
        interval_row.addStretch()
        notif_form.addRow("Otomatik Tarama:", interval_row)

        sd_row = QHBoxLayout()
        self.systemd_status_lbl = QLabel("Kontrol ediliyor...")
        self.systemd_status_lbl.setStyleSheet("color: #94a3b8;")
        self.systemd_status_lbl.setWordWrap(True)
        self.install_timer_btn = QPushButton("systemd Zamanlayıcıyı Kur / Güncelle")
        self.install_timer_btn.clicked.connect(self._install_systemd)
        self.remove_timer_btn = QPushButton("Kaldır")
        self.remove_timer_btn.clicked.connect(self._remove_systemd)
        sd_row.addWidget(self.systemd_status_lbl, 1)
        sd_row.addWidget(self.install_timer_btn)
        sd_row.addWidget(self.remove_timer_btn)
        notif_form.addRow("CachyOS Arka Plan Servisi:", sd_row)

        layout.addWidget(notif_group)

        # --- Group 4: Mobile Web (PWA) & REST API ---
        api_group = QGroupBox("Mobil Web Arayüzü (PWA) ve Yerel REST API Sunucusu")
        api_form = QFormLayout(api_group)
        api_form.setSpacing(8)

        api_row = QHBoxLayout()
        self.api_host_edit = QLineEdit("0.0.0.0")
        self.api_host_edit.setMaximumWidth(140)
        self.api_host_edit.setToolTip("Telefonun bağlanabilmesi için 0.0.0.0, sadece bu PC için 127.0.0.1 yazın")
        self.api_port_spin = QSpinBox()
        self.api_port_spin.setRange(1024, 65535)
        self.api_port_spin.setValue(8765)
        self.api_token_edit = QLineEdit()
        self.api_token_edit.setPlaceholderText("İsteğe bağlı Bearer token (Tailscale/LAN şifresi)")
        api_row.addWidget(QLabel("Host:"))
        api_row.addWidget(self.api_host_edit)
        api_row.addWidget(QLabel("Port:"))
        api_row.addWidget(self.api_port_spin)
        api_row.addWidget(QLabel("Token:"))
        api_row.addWidget(self.api_token_edit, 1)
        api_form.addRow("Sunucu Ayarları:", api_row)

        srv_row = QHBoxLayout()
        self.mobile_server_btn = QPushButton("Mobil Web Sunucusunu Başlat")
        self.mobile_server_btn.setObjectName("successBtn")
        self.mobile_server_btn.clicked.connect(self._on_toggle_mobile_server)
        self.mobile_server_status_lbl = QLabel("Durduruldu — Telefondan erişmek için başlatın.")
        self.mobile_server_status_lbl.setOpenExternalLinks(True)
        self.mobile_server_status_lbl.setWordWrap(True)
        self.mobile_server_status_lbl.setStyleSheet("color: #94a3b8;")
        srv_row.addWidget(self.mobile_server_btn)
        srv_row.addWidget(self.mobile_server_status_lbl, 1)
        api_form.addRow("Canlı Mobil PWA:", srv_row)

        api_hint = QLabel(
            "Sunucu başlatıldığında aynı Wi-Fi veya Tailscale ağındaki telefondan verilen adresi açıp "
            "'Ana Ekrana Ekle' diyerek KamuRadar'ı mobil uygulama gibi kullanabilirsin. "
            "REST uç noktaları: /api/jobs, /api/followups, /api/jobs/<id>/ask, /api/export/calendar.ics"
        )
        api_hint.setWordWrap(True)
        api_hint.setStyleSheet("color: #64748b; font-size: 12px;")
        api_form.addRow("", api_hint)

        layout.addWidget(api_group)

        # --- Group 5: App Updates (GitHub) ---
        upd_group = QGroupBox("Uygulama Güncellemeleri (GitHub)")
        upd_form = QFormLayout(upd_group)
        upd_form.setSpacing(8)

        meta = get_installed_meta()
        commit_short = str(meta.get("commit") or "")[:7]
        ver_text = f"v{__version__}" + (f" (commit {commit_short})" if commit_short else "")
        self.version_lbl = QLabel(f"{ver_text}  •  {GITHUB_REPO_URL}")
        self.version_lbl.setStyleSheet("color: #e2e8f0; font-weight: 600;")
        upd_form.addRow("Mevcut Sürüm:", self.version_lbl)

        self.auto_update_cb = QCheckBox(
            "Açılışta GitHub'dan yeni sürüm veya geliştirme güncellemesi kontrol et"
        )
        self.auto_update_cb.setChecked(True)
        upd_form.addRow("", self.auto_update_cb)

        upd_btn_row = QHBoxLayout()
        self.check_update_btn = QPushButton("Güncelleme Kontrol Et")
        self.check_update_btn.clicked.connect(self.update_check_requested.emit)
        self.apply_update_btn = QPushButton("Şimdi Güncelle")
        self.apply_update_btn.setObjectName("successBtn")
        self.apply_update_btn.clicked.connect(self.update_apply_requested.emit)
        upd_btn_row.addWidget(self.check_update_btn)
        upd_btn_row.addWidget(self.apply_update_btn)
        upd_btn_row.addStretch()
        upd_form.addRow("İşlemler:", upd_btn_row)

        self.update_status_lbl = QLabel(
            "Profilin ve kayıtlı ilan veritabanın güncellemelerde korunur. Terminalden: `kamuradar update`"
        )
        self.update_status_lbl.setWordWrap(True)
        self.update_status_lbl.setStyleSheet("color: #94a3b8; font-size: 12px;")
        upd_form.addRow("Durum:", self.update_status_lbl)

        layout.addWidget(upd_group)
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

    def _on_toggle_mobile_server(self) -> None:
        self.mobile_server_toggle_requested.emit(not self._mobile_server_running)

    def set_mobile_server_state(self, running: bool, url: str = "", error: str = "") -> None:
        self._mobile_server_running = running
        if error:
            self.mobile_server_btn.setText("Mobil Web Sunucusunu Başlat")
            self.mobile_server_btn.setObjectName("successBtn")
            self.mobile_server_status_lbl.setText(f"Başlatılamadı: {error}")
            self.mobile_server_status_lbl.setStyleSheet("color: #ef4444; font-weight: 600;")
        elif running:
            self.mobile_server_btn.setText("Mobil Sunucuyu Durdur")
            self.mobile_server_btn.setObjectName("dangerBtn")
            self.mobile_server_status_lbl.setText(
                f'Aktif! Telefondan aç: <a href="{url}" style="color:#38bdf8;font-weight:700;">{url}</a>'
            )
            self.mobile_server_status_lbl.setStyleSheet("color: #34d399; font-weight: 600;")
        else:
            self.mobile_server_btn.setText("Mobil Web Sunucusunu Başlat")
            self.mobile_server_btn.setObjectName("successBtn")
            self.mobile_server_status_lbl.setText("Durduruldu — Telefondan erişmek için başlatın.")
            self.mobile_server_status_lbl.setStyleSheet("color: #94a3b8;")
        self.mobile_server_btn.style().unpolish(self.mobile_server_btn)
        self.mobile_server_btn.style().polish(self.mobile_server_btn)

    def set_update_status(
        self,
        text: str,
        *,
        color: str = "#94a3b8",
        busy: bool = False,
    ) -> None:
        self.update_status_lbl.setText(text)
        self.update_status_lbl.setStyleSheet(f"color: {color}; font-size: 12px;")
        self.check_update_btn.setEnabled(not busy)
        self.apply_update_btn.setEnabled(not busy)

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
        self.auto_update_cb.setChecked(settings.auto_check_updates)
        self.interval_spin.setValue(settings.scan_interval_minutes)

        self.ntfy_url_edit.setText(settings.ntfy_url)
        self.telegram_token_edit.setText(settings.telegram_bot_token)
        self.telegram_chat_edit.setText(settings.telegram_chat_id)
        self.discord_webhook_edit.setText(settings.discord_webhook_url)
        self.api_host_edit.setText(settings.api_host or "0.0.0.0")
        self.api_port_spin.setValue(int(settings.api_port or 8765))
        self.api_token_edit.setText(settings.api_token)

    def build_settings(self) -> AppSettings:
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
            notify_verdicts=["uygun"],
            min_notify_score=100,
            desktop_notifications=self.desktop_notif_cb.isChecked(),
            deadline_reminders=self.deadline_rem_cb.isChecked(),
            hide_expired=self.hide_expired_cb.isChecked(),
            enable_pdf_ocr=self.ocr_cb.isChecked(),
            minimize_to_tray=self.tray_cb.isChecked(),
            auto_check_updates=self.auto_update_cb.isChecked(),
            max_jobs_per_source=self.max_per_src_spin.value(),
            ntfy_url=self.ntfy_url_edit.text().strip(),
            telegram_bot_token=self.telegram_token_edit.text().strip(),
            telegram_chat_id=self.telegram_chat_edit.text().strip(),
            discord_webhook_url=self.discord_webhook_edit.text().strip(),
            api_host=self.api_host_edit.text().strip() or "0.0.0.0",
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
        active_model = ""
        if models:
            current = self.model_combo.currentText().strip()
            resolved = pick_best_ollama_model(current, models)
            self.model_combo.clear()
            for m in models:
                self.model_combo.addItem(m)
            self.model_combo.setCurrentText(resolved)
            active_model = resolved
        self.ollama_status_changed.emit(bool(ok and models), msg, active_model)

    def _send_test_notification(self) -> None:
        notifier = DesktopNotifier(
            ntfy_url=self.ntfy_url_edit.text().strip(),
            telegram_bot_token=self.telegram_token_edit.text().strip(),
            telegram_chat_id=self.telegram_chat_edit.text().strip(),
            discord_webhook_url=self.discord_webhook_edit.text().strip(),
        )
        report = notifier.send_with_report(
            "KamuRadar • Test Bildirimi",
            "Bildirim kanallarınız aktif! Başvurabileceğiniz yeni bir kamu ilanı veya takip duyurusu yakalandığında anında haber alacaksınız.",
        )
        if not report:
            self.systemd_status_lbl.setText("Hiçbir bildirim kanalı bulunamadı (`sudo pacman -S libnotify`).")
            self.systemd_status_lbl.setStyleSheet("color: #ef4444; font-weight: 600;")
            return
        parts = [f"{ch}: {'OK' if ok else 'HATA'}" for ch, ok in report.items()]
        all_ok = all(report.values())
        self.systemd_status_lbl.setText("Test sonucu → " + " | ".join(parts))
        self.systemd_status_lbl.setStyleSheet(
            "color: #22c55e; font-weight: 600;" if all_ok else "color: #f59e0b; font-weight: 600;"
        )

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
