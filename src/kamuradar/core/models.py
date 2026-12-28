"""Core domain models for KamuRadar (strict binary eligibility)."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime
from typing import Any


JOB_CATEGORIES = (
    ("memur", "Memur"),
    ("sozlesmeli", "Sözleşmeli (4/B)"),
    ("isci", "Sürekli / Geçici İşçi"),
    ("akademik", "Akademik Personel"),
    ("diger", "Diğer Kamu İlanı"),
)

EDUCATION_LEVELS = (
    ("lise", "Lise (Ortaöğretim)"),
    ("onlisans", "Ön Lisans"),
    ("lisans", "Lisans"),
    ("yuksek_lisans", "Yüksek Lisans"),
    ("doktora", "Doktora"),
)

VERDICT_LABELS = {
    "uygun": "Başvurabilirsin",
    "uygun_degil": "Uygun Değil",
    "kontrol_et": "Metin Eksik",
    "bekliyor": "Bekliyor",
    # Legacy v0.1/v0.2 DB values mapped cleanly
    "kismen_uygun": "Metin Eksik",
    "belirsiz": "Metin Eksik",
}

CHECK_LABELS = {
    "education_ok": "Eğitim Düzeyi",
    "department_ok": "Bölüm / Nitelik Kodu",
    "kpss_ok": "KPSS Puanı",
    "age_ok": "Yaş Şartı",
    "yds_ales_ok": "YDS / ALES",
    "special_conditions_ok": "Özel Şartlar (Ehliyet/Deneyim/Kota)",
    "city_ok": "Şehir Tercihi",
}

USER_STATUS_LABELS = {
    "yeni": "Yeni",
    "incelendi": "İncelendi",
    "favori": "Favori",
    "basvuruldu": "Başvuruldu",
    "gizli": "İlgilenmiyorum",
}

APPLICATION_STAGES = (
    ("hazirlik", "Hazırlık / İnceleniyor"),
    ("basvuruldu", "Başvuru Yapıldı"),
    ("evrak_teslim", "Evrak Teslim Edildi"),
    ("mulakat", "Yazılı / Sözlü Mülakat"),
    ("asil", "Asil Kazandı"),
    ("yedek", "Yedek Liste"),
    ("sonuclandi", "Sonuçlandı / Kapandı"),
)

APPLICATION_STAGE_LABELS = dict(APPLICATION_STAGES)

FOLLOWUP_ALERT_LABELS = {
    "ek_sure": "Ek Süre / Süre Uzatımı",
    "duzeltme": "Düzeltme / Zeyilname",
    "iptal": "İptal Duyurusu",
    "mulakat": "Sözlü / Mülakat Duyurusu",
    "sonuc": "Sonuç / Kazanan Listesi",
    "evrak": "Evrak Teslim Duyurusu",
    "guncelleme": "Güncelleme Duyurusu",
}


@dataclass
class UserProfile:
    full_name: str = ""
    education_level: str = "lisans"  # lise, onlisans, lisans, yuksek_lisans, doktora
    departments: list[str] = field(default_factory=list)
    kpss_scores: dict[str, float] = field(default_factory=dict)  # {"KPSSP3": 80.0}
    ales_score: float | None = None
    yds_score: float | None = None
    birth_year: int | None = None
    gender: str = "belirtilmedi"  # belirtilmedi, erkek, kadin
    military_status: str = "ilgisiz"  # ilgisiz, yapildi, muaf, tecilli
    preferred_cities: list[str] = field(default_factory=list)  # empty => Tüm Türkiye
    target_categories: list[str] = field(
        default_factory=lambda: ["memur", "sozlesmeli", "isci", "akademik", "diger"]
    )
    certificates_and_licenses: list[str] = field(default_factory=list)
    experience_years: int = 0
    eligible_for_disabled_quota: bool = False
    eligible_for_exconvict_quota: bool = False
    include_keywords: list[str] = field(default_factory=list)
    exclude_keywords: list[str] = field(default_factory=list)
    extra_notes: str = ""

    @property
    def age(self) -> int | None:
        if not self.birth_year:
            return None
        return datetime.now().year - self.birth_year

    def is_configured(self) -> bool:
        return bool(
            self.departments
            or self.kpss_scores
            or self.include_keywords
            or self.extra_notes.strip()
        )

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> "UserProfile":
        if not data:
            return cls()
        known = {f.name for f in cls.__dataclass_fields__.values()}
        filtered = {k: v for k, v in data.items() if k in known}
        return cls(**filtered)


@dataclass
class AppSettings:
    ollama_url: str = "http://localhost:11434"
    ollama_model: str = "qwen2.5:7b"
    ollama_timeout_sec: int = 120
    ollama_max_chars: int = 14000
    use_ollama: bool = True
    scan_interval_minutes: int = 60
    resmi_gazete_days: int = 3
    enabled_sources: list[str] = field(
        default_factory=lambda: [
            "kariyer_kapisi",
            "resmi_gazete",
            "iskur",
            "osym",
            "yok_akademik",
            "sbb_kamuilan",
            "ilan_gov",
            "yerel_yonetimler",
            "adalet_pgm",
            "tubitak",
            "saglik_yhgm",
            "msb_pertem",
        ]
    )
    # Strictly notify ONLY when verdict == "uygun" (Başvurabilirsin)
    notify_verdicts: list[str] = field(default_factory=lambda: ["uygun"])
    min_notify_score: int = 100
    desktop_notifications: bool = True
    deadline_reminders: bool = True
    hide_expired: bool = True
    only_eligible_default: bool = False
    enable_pdf_ocr: bool = True
    minimize_to_tray: bool = True
    auto_check_updates: bool = True
    max_jobs_per_source: int = 40
    ntfy_url: str = ""
    telegram_bot_token: str = ""
    telegram_chat_id: str = ""
    discord_webhook_url: str = ""
    api_host: str = "127.0.0.1"
    api_port: int = 8765
    api_token: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> "AppSettings":
        if not data:
            return cls()
        known = {f.name for f in cls.__dataclass_fields__.values()}
        filtered = {k: v for k, v in data.items() if k in known}
        settings = cls(**filtered)
        # Upgrade legacy settings that still had kismen_uygun in notify_verdicts
        settings.notify_verdicts = ["uygun"]
        return settings


@dataclass
class JobPosting:
    source: str
    external_id: str
    title: str
    institution: str
    url: str
    category: str = "diger"
    city: str = ""
    published_at: str = ""
    application_start: str = ""
    deadline: str = ""
    deadline_iso: str = ""
    summary: str = ""
    raw_text: str = ""
    pdf_urls: list[str] = field(default_factory=list)
    metadata: dict[str, Any] = field(default_factory=dict)
    content_hash: str = ""
    id: int | None = None
    first_seen_at: str = ""
    user_status: str = "yeni"
    application_stage: str = "hazirlik"
    user_notes: str = ""
    checklist: list[dict[str, Any]] = field(default_factory=list)
    notified_at: str | None = None
    deadline_reminded_days: list[int] = field(default_factory=list)


@dataclass
class EligibilityAnalysis:
    job_id: int
    verdict: str = "bekliyor"  # strictly: uygun, uygun_degil, kontrol_et, bekliyor
    score: int = 0  # 100 if uygun, 0 otherwise
    prefilter_score: int = 0
    prefilter_notes: list[str] = field(default_factory=list)
    matched_positions: list[str] = field(default_factory=list)
    evidence_quote: str = ""
    checks: dict[str, bool] = field(default_factory=dict)
    summary: str = ""
    reasons_for: list[str] = field(default_factory=list)
    reasons_against: list[str] = field(default_factory=list)
    required_documents: list[str] = field(default_factory=list)
    osym_codes: list[str] = field(default_factory=list)
    extracted_deadline: str = ""
    extracted_kpss: str = ""
    interview_status: str = ""  # "var", "yok", or ""
    quota_count: str = ""  # e.g. "52 kişi"
    application_channel: str = ""  # e.g. "Kariyer Kapısı (e-Devlet)"
    salary_or_contract: str = ""  # e.g. "4/B Sözleşmeli"
    model_used: str = ""
    analyzed_at: str = ""
    raw_response: str = ""


@dataclass
class JobWithAnalysis:
    job: JobPosting
    analysis: EligibilityAnalysis | None = None


@dataclass
class FollowupAlert:
    id: int | None
    job_id: int
    alert_type: str  # ek_sure, duzeltme, iptal, mulakat, sonuc, evrak, guncelleme
    title: str
    url: str
    source: str
    detected_at: str = ""
    seen: bool = False
    notified_at: str | None = None
    job_title: str = ""
    job_institution: str = ""


@dataclass
class SourceScanResult:
    source: str
    source_name: str
    ok: bool
    fetched_count: int = 0
    new_count: int = 0
    error: str = ""


@dataclass
class ScanSummary:
    started_at: str
    finished_at: str
    source_results: list[SourceScanResult] = field(default_factory=list)
    total_fetched: int = 0
    total_new: int = 0
    analyzed_count: int = 0
    eligible_count: int = 0
    notified_count: int = 0
    reminded_count: int = 0
    followup_count: int = 0
    merged_corrections: int = 0
