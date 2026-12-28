"""Local Ollama HTTP client for structured eligibility analysis and interactive job Q&A chat."""

from __future__ import annotations

import json
import re
from typing import Any

import httpx

from kamuradar.core.models import EDUCATION_LEVELS, JOB_CATEGORIES, JobPosting, UserProfile
from kamuradar.core.nitelik_kodlari import extract_osym_codes, format_osym_codes_for_prompt


_EDU_LABEL = dict(EDUCATION_LEVELS)
_CAT_LABEL = dict(JOB_CATEGORIES)

RECOMMENDED_MODELS = (
    "qwen2.5:7b",
    "qwen2.5:14b",
    "qwen3:8b",
    "gemma2:9b",
    "llama3.1:8b",
)

RESPONSE_JSON_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "verdict": {
            "type": "string",
            "enum": ["uygun", "kismen_uygun", "uygun_degil", "belirsiz"],
        },
        "score": {"type": "integer", "minimum": 0, "maximum": 100},
        "matched_positions": {"type": "array", "items": {"type": "string"}},
        "summary": {"type": "string"},
        "reasons_for": {"type": "array", "items": {"type": "string"}},
        "reasons_against": {"type": "array", "items": {"type": "string"}},
        "required_documents": {"type": "array", "items": {"type": "string"}},
        "extracted_deadline": {"type": "string"},
        "extracted_kpss": {"type": "string"},
    },
    "required": [
        "verdict",
        "score",
        "matched_positions",
        "summary",
        "reasons_for",
        "reasons_against",
        "required_documents",
        "extracted_deadline",
        "extracted_kpss",
    ],
}

SYSTEM_PROMPT = """Sen Türkiye'deki kamu personeli alım ilanlarını (memur, 4/B sözleşmeli, sürekli/geçici işçi, akademik personel) analiz eden uzman bir kariyer danışmanısın.

Görevin: Verilen ADAY PROFİLİ ile KAMU İLANI METNİNİ titizlikle karşılaştırıp adayın ilandaki pozisyonlardan EN AZ BİRİNE başvurup başvuramayacağını belirlemek ve YALNIZCA geçerli JSON döndürmektir.

Değerlendirme kuralları:
1. Tek bir ilanda birden fazla pozisyon/kadro olabilir. Aday en az bir pozisyonun mezuniyet bölümü, ÖSYM nitelik kodu, KPSS puan türü/taban puanı, yaş, cinsiyet, askerlik, YDS ve özel şartlarını karşılıyorsa verdict="uygun" ver ve o pozisyon adlarını matched_positions listesine yaz.
2. İlan metni sadece başlık/kısa özet içeriyorsa ve detaylı şartlar metinde yoksa kesin ret verme; adayın alanıyla alakalı görünüyorsa verdict="kismen_uygun" veya "belirsiz" ver ve eksik detayları reasons_against içine not et.
3. Bölüm, eğitim düzeyi, KPSS puanı veya yaş şartı açıkça tutmuyorsa verdict="uygun_degil" ver ve nedenini net yaz.
4. Sadece 1-2 belge/sertifika/YDS/şehir belirsizliği varsa verdict="kismen_uygun" ver.
5. required_documents alanına başvuru için istenen belgeleri (ör. Diploma, KPSS Sonuç Belgesi, SGK Hizmet Dökümü, YDS Belgesi, Sağlık Raporu vb.) kısa maddeler halinde listele.
6. score değeri 0-100 arası tam sayı olmalı (uygun: 75-100, kismen_uygun: 45-74, belirsiz: 30-55, uygun_degil: 0-39).
7. Tüm açıklamalar kısa, net ve Türkçe olsun. JSON dışında hiçbir metin yazma."""

CHAT_SYSTEM_PROMPT = """Sen Türkiye kamu ilanları konusunda uzman bir kariyer asistanısın.
Sana verilen İLAN METNİ ve ADAY PROFİLİ çerçevesinde kullanıcının ilanla ilgili sorularını (mülakat, maaş/katsayı, istenen belgeler, başvuru şekli, özel şartlar vb.) kısa, net ve tamamen ilan metnine sadık kalarak Türkçe yanıtla.
İlan metninde açıkça yazmayan bir bilgiyi uydurma; metinde geçmiyorsa 'İlan metninde bu bilgi açıkça belirtilmemiş' diye söyle."""


def format_profile_for_prompt(profile: UserProfile) -> str:
    kpss_str = (
        ", ".join(f"{k}: {v}" for k, v in profile.kpss_scores.items() if v)
        if profile.kpss_scores
        else "Belirtilmedi"
    )
    cats = ", ".join(_CAT_LABEL.get(c, c) for c in profile.target_categories) or "Hepsi"
    lines = [
        f"- Eğitim Düzeyi: {_EDU_LABEL.get(profile.education_level, profile.education_level)}",
        f"- Mezun Olunan Bölüm(ler): {', '.join(profile.departments) or 'Belirtilmedi'}",
        f"- KPSS Puanları: {kpss_str}",
        f"- ALES Puanı: {profile.ales_score if profile.ales_score is not None else 'Belirtilmedi'}",
        f"- YDS / YÖKDİL Puanı: {profile.yds_score if profile.yds_score is not None else 'Belirtilmedi'}",
        f"- Yaş: {profile.age if profile.age is not None else 'Belirtilmedi'}",
        f"- Cinsiyet: {profile.gender}",
        f"- Askerlik Durumu: {profile.military_status}",
        f"- Tercih Edilen Şehirler: {', '.join(profile.preferred_cities) or 'Tüm Türkiye'}",
        f"- Takip Edilen Kadro Türleri: {cats}",
        f"- Ehliyet / Sertifikalar: {', '.join(profile.certificates_and_licenses) or 'Yok / Belirtilmedi'}",
        f"- İş Deneyimi: {profile.experience_years} yıl",
        f"- İlgi / Aranan Kelimeler: {', '.join(profile.include_keywords) or 'Yok'}",
        f"- Hariç Tutulan Kelimeler: {', '.join(profile.exclude_keywords) or 'Yok'}",
        f"- Ek Notlar: {profile.extra_notes.strip() or 'Yok'}",
    ]
    return "\n".join(lines)


def build_user_prompt(job: JobPosting, profile: UserProfile, focused_text: str) -> str:
    codes = extract_osym_codes(focused_text)
    codes_block = format_osym_codes_for_prompt(codes)
    codes_section = f"\n\n{codes_block}" if codes_block else ""
    return (
        "### ADAY PROFİLİ\n"
        f"{format_profile_for_prompt(profile)}\n\n"
        "### KAMU İLANI BİLGİLERİ\n"
        f"- Kaynak: {job.source}\n"
        f"- Kurum: {job.institution or 'Belirtilmedi'}\n"
        f"- Başlık: {job.title}\n"
        f"- Kategori: {_CAT_LABEL.get(job.category, job.category)}\n"
        f"- Şehir(ler): {job.city or 'İlan metninde'}\n"
        f"- Son Başvuru Tarihi: {job.deadline or 'Metinden çıkar'}\n"
        f"- Link: {job.url}{codes_section}\n\n"
        "### İLAN METNİ\n"
        f"{focused_text}\n\n"
        "Lütfen yukarıdaki kurallara göre JSON formatında uygunluk analizini döndür."
    )


class OllamaClient:
    """Thin client for local Ollama server (http://localhost:11434)."""

    def __init__(self, base_url: str = "http://localhost:11434", timeout_sec: int = 120) -> None:
        self.base_url = (base_url or "http://localhost:11434").rstrip("/")
        self.timeout_sec = max(15, int(timeout_sec))

    def health_check(self) -> tuple[bool, str, list[str]]:
        try:
            with httpx.Client(timeout=5.0) as client:
                resp = client.get(f"{self.base_url}/api/tags")
                resp.raise_for_status()
                data = resp.json()
                models = sorted(
                    {
                        str(m.get("name") or "").strip()
                        for m in (data.get("models") or [])
                        if m.get("name")
                    }
                )
                if models:
                    return True, f"Ollama aktif ({len(models)} model yüklü).", models
                return True, "Ollama aktif ancak yüklü model bulunamadı (`ollama pull qwen2.5:7b`).", []
        except httpx.ConnectError:
            return False, f"Ollama sunucusuna bağlanılamadı ({self.base_url}). `systemctl start ollama` veya `ollama serve` çalıştırın.", []
        except Exception as exc:
            return False, f"Ollama bağlantı hatası: {exc}", []

    def analyze_eligibility(
        self,
        model: str,
        job: JobPosting,
        profile: UserProfile,
        focused_text: str,
    ) -> tuple[dict[str, Any], str]:
        messages = [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": build_user_prompt(job, profile, focused_text)},
        ]
        payload = {
            "model": model,
            "messages": messages,
            "stream": False,
            "format": RESPONSE_JSON_SCHEMA,
            "options": {
                "temperature": 0.1,
                "num_ctx": 8192,
            },
        }

        with httpx.Client(timeout=httpx.Timeout(self.timeout_sec, connect=8.0)) as client:
            resp = client.post(f"{self.base_url}/api/chat", json=payload)
            if resp.status_code == 400:
                payload["format"] = "json"
                resp = client.post(f"{self.base_url}/api/chat", json=payload)
            resp.raise_for_status()
            body = resp.json()

        raw_content = str((body.get("message") or {}).get("content") or "").strip()
        parsed = parse_llm_json(raw_content)
        return parsed, raw_content

    def ask_about_job(
        self,
        model: str,
        job: JobPosting,
        profile: UserProfile,
        focused_text: str,
        question: str,
        history: list[dict[str, str]] | None = None,
    ) -> str:
        """Interactive Q&A about a specific public job posting using local Ollama."""
        context_block = (
            "### ADAY PROFİLİ\n"
            f"{format_profile_for_prompt(profile)}\n\n"
            f"### İLAN: {job.institution} — {job.title}\n"
            f"Son Başvuru: {job.deadline or 'Metinden bakınız'} | Şehir: {job.city or 'İlan metninde'}\n"
            f"Link: {job.url}\n\n"
            f"### İLAN METNİ\n{focused_text}"
        )
        messages: list[dict[str, str]] = [
            {"role": "system", "content": CHAT_SYSTEM_PROMPT + "\n\n" + context_block}
        ]
        for msg in (history or [])[-8:]:
            role = msg.get("role")
            content = (msg.get("content") or "").strip()
            if role in ("user", "assistant") and content:
                messages.append({"role": role, "content": content})
        messages.append({"role": "user", "content": question.strip()})

        payload = {
            "model": model,
            "messages": messages,
            "stream": False,
            "options": {
                "temperature": 0.2,
                "num_ctx": 8192,
            },
        }
        with httpx.Client(timeout=httpx.Timeout(self.timeout_sec, connect=8.0)) as client:
            resp = client.post(f"{self.base_url}/api/chat", json=payload)
            resp.raise_for_status()
            body = resp.json()

        raw = str((body.get("message") or {}).get("content") or "").strip()
        return _THINK_TAG_RE.sub("", raw).strip() or "Yanıt üretilemedi."


_THINK_TAG_RE = re.compile(r"<think>.*?</think>", re.DOTALL | re.IGNORECASE)
_CODE_FENCE_RE = re.compile(r"```(?:json)?\s*(.*?)\s*```", re.DOTALL | re.IGNORECASE)


def parse_llm_json(raw_text: str) -> dict[str, Any]:
    cleaned = _THINK_TAG_RE.sub("", raw_text or "").strip()
    fence = _CODE_FENCE_RE.search(cleaned)
    if fence:
        cleaned = fence.group(1).strip()

    try:
        obj = json.loads(cleaned)
    except json.JSONDecodeError:
        start = cleaned.find("{")
        end = cleaned.rfind("}")
        if start != -1 and end > start:
            obj = json.loads(cleaned[start : end + 1])
        else:
            raise ValueError(f"Ollama yanıtı geçerli JSON değil: {raw_text[:200]}")

    if not isinstance(obj, dict):
        raise ValueError("Ollama JSON nesnesi döndürmedi.")

    verdict = str(obj.get("verdict") or "belirsiz").strip().lower()
    if verdict not in {"uygun", "kismen_uygun", "uygun_degil", "belirsiz"}:
        verdict = "belirsiz"

    try:
        score = int(round(float(obj.get("score", 50))))
    except Exception:
        score = 50
    score = max(0, min(100, score))

    def _str_list(val: Any) -> list[str]:
        if isinstance(val, list):
            return [str(x).strip() for x in val if str(x).strip()]
        if isinstance(val, str) and val.strip():
            return [val.strip()]
        return []

    return {
        "verdict": verdict,
        "score": score,
        "matched_positions": _str_list(obj.get("matched_positions")),
        "summary": str(obj.get("summary") or "").strip(),
        "reasons_for": _str_list(obj.get("reasons_for")),
        "reasons_against": _str_list(obj.get("reasons_against")),
        "required_documents": _str_list(obj.get("required_documents")),
        "extracted_deadline": str(obj.get("extracted_deadline") or "").strip(),
        "extracted_kpss": str(obj.get("extracted_kpss") or "").strip(),
    }
