"""Local Ollama HTTP client for strict binary eligibility verification and interactive job Q&A."""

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
    "qwen3.5:9b",
    "qwen3:8b",
    "qwen2.5:7b",
    "qwen2.5:14b",
    "gemma2:9b",
    "llama3.1:8b",
)

_MODEL_PRIORITY_PREFIXES = (
    "qwen3.5",
    "qwen3",
    "qwen2.5",
    "qwen",
    "gemma3",
    "gemma2",
    "llama3",
    "mistral",
    "deepseek",
)


def pick_best_ollama_model(preferred: str, installed_models: list[str]) -> str:
    """Resolve preferred model against installed Ollama models, auto-falling back to the best installed model."""
    cleaned = [m.strip() for m in installed_models if m and m.strip()]
    if not cleaned:
        return (preferred or "").strip()

    target = (preferred or "").strip()
    if target:
        for m in cleaned:
            if m == target:
                return m
        target_low = target.lower()
        for m in cleaned:
            ml = m.lower()
            if ml == target_low or ml.startswith(target_low + ":"):
                return m

    for prefix in _MODEL_PRIORITY_PREFIXES:
        for m in cleaned:
            if m.lower().startswith(prefix):
                return m
    return cleaned[0]


RESPONSE_JSON_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "eligible": {"type": "boolean"},
        "checks": {
            "type": "object",
            "properties": {
                "education_ok": {"type": "boolean"},
                "department_ok": {"type": "boolean"},
                "kpss_ok": {"type": "boolean"},
                "age_ok": {"type": "boolean"},
                "yds_ales_ok": {"type": "boolean"},
                "special_conditions_ok": {"type": "boolean"},
                "city_ok": {"type": "boolean"},
            },
            "required": [
                "education_ok",
                "department_ok",
                "kpss_ok",
                "age_ok",
                "yds_ales_ok",
                "special_conditions_ok",
                "city_ok",
            ],
        },
        "matched_positions": {"type": "array", "items": {"type": "string"}},
        "evidence_quote": {"type": "string"},
        "summary": {"type": "string"},
        "reasons_for": {"type": "array", "items": {"type": "string"}},
        "blocking_reasons": {"type": "array", "items": {"type": "string"}},
        "required_documents": {"type": "array", "items": {"type": "string"}},
        "extracted_deadline": {"type": "string"},
        "extracted_kpss": {"type": "string"},
        "interview_status": {"type": "string", "enum": ["var", "yok", ""]},
        "quota_count": {"type": "string"},
        "application_channel": {"type": "string"},
        "salary_or_contract": {"type": "string"},
    },
    "required": [
        "eligible",
        "checks",
        "matched_positions",
        "evidence_quote",
        "summary",
        "reasons_for",
        "blocking_reasons",
        "required_documents",
        "extracted_deadline",
        "extracted_kpss",
        "interview_status",
        "quota_count",
        "application_channel",
        "salary_or_contract",
    ],
}

SYSTEM_PROMPT = """Sen Türkiye kamu personeli alım ilanlarında (657 memur, 4/B sözleşmeli, kamu işçisi, akademik) ÇOK SIKI ve SIFIR TAVİZLİ başvuru uygunluk denetçisisin.

KESİN KURAL: "Kısmen uygun" veya "%70 uygun" diye bir şey YOKTUR! Bir aday ilandaki en az bir pozisyona YA GERÇEKTEN BAŞVURABİLİR (eligible=true) YA DA BAŞVURAMAZ (eligible=false).

Şu 7 şartı TEK TEK denetle (bir pozisyon için HEPSİ BİRDEN true değilse eligible=false YAP):
1. education_ok: Adayın eğitim düzeyi (Lise / Ön Lisans / Lisans / YL / Doktora) ilandaki o pozisyonun eğitim şartıyla BİREBİR uyumlu mu? (Türkiye KPSS kuralı: Lisans mezunu yalnızca Ön Lisans/KPSSP93 veya Lise/KPSSP94 isteyen kadroya BAŞVURAMAZ -> false!)
2. department_ok: Adayın mezuniyet bölümü ilandaki o pozisyonda AÇIKÇA yazılı mı, YOKSA ilanda o pozisyon için açıkça "herhangi bir lisans/ön lisans/ortaöğretim programından mezun" (4001/3001/2001) yazıyor mu? Bölüm eşleşmiyorsa KESİNLİKLE false yap! (Sadece "Ankara, KPSS, yaş uyuyor" diye ASLA true verme!)
3. kpss_ok: İlanın istediği KPSS puan türü (ör. KPSSP3/KPSSP93/KPSSP94) ve taban puanı adayın profilinde sağlanıyor mu? İlan KPSS istemiyorsa true.
4. age_ok: Yaş sınırı (ör. 35 yaş altı) sağlanıyor mu? Yaş şartı yoksa true.
5. yds_ales_ok: İlan zorunlu YDS/YÖKDİL veya ALES taban puanı istiyorsa adayda bu puan var mı ve yetiyor mu? Zorunlu YDS/ALES isteniyor ama adayın profilinde yoksa -> FALSE yap! İstenmiyorsa true.
6. special_conditions_ok: Cinsiyet, askerlik, zorunlu deneyim yılı (ör. "en az 3 yıl bilişim tecrübesi"), özel ehliyet (C/D/SRC), özel güvenlik kartı, engelli/eski hükümlü kotası gibi zorunlu özel şartların HEPSİ sağlanıyor mu? Tek biri bile eksikse -> FALSE!
7. city_ok: Aday tercih edilen şehir belirttiyse ilandaki görev yerlerinden biri o şehirlerden mi? Aday "Tüm Türkiye" seçtiyse true.

Ayrıca ilandan şu 4 kısa özet bilgisini çıkar (metinde yoksa boş "" bırak):
- interview_status: Sözlü sınav / mülakat varsa "var", açıkça mülakatsız / sadece KPSS sıralaması ise "yok", belirsizse "".
- quota_count: Toplam alım kontenjanı (ör. "52 kişi" veya "15 kadro").
- application_channel: Başvuru yeri (ör. "Kariyer Kapısı (e-Devlet)", "İŞKUR", "ÖSYM (AİS)", "Şahsen / Posta").
- salary_or_contract: Kadro/statü tipi (ör. "4/B Sözleşmeli", "657 Kadrolu Memur", "4/D Sürekli İşçi", "375 KHK Bilişim").

Çıktı kuralları:
- YALNIZCA yukarıdaki 7 şartın TAMAMI (hepsi true) aynı pozisyon için sağlanıyorsa eligible=true ver, o pozisyonun adını matched_positions listesine yaz ve ilandan bu uygunluğu kanıtlayan kısa bir cümleyi evidence_quote alanına birebir kopyala.
- Şartlardan TEK BİRİ BİLE false ise eligible=false ver, matched_positions=[] yap ve engelleyen kesin sebebi blocking_reasons listesine net Türkçe cümleyle yaz.
- YALNIZCA geçerli JSON döndür, başka hiçbir metin yazma."""

CHAT_SYSTEM_PROMPT = """Sen Türkiye kamu ilanları konusunda uzman bir kariyer asistanısın.
Sana verilen İLAN METNİ ve ADAY PROFİLİ çerçevesinde kullanıcının ilanla ilgili sorularını (mülakat, maaş/katsayı, istenen belgeler, başvuru şekli, özel şartlar vb.) kısa, net ve tamamen ilan metnine sadık kalarak Türkçe yanıtla.
İlan metninde açıkça yazmayan bir bilgiyi uydurma; metinde geçmiyorsa 'İlan metninde bu bilgi açıkça belirtilmemiş' diye söyle."""


def format_profile_for_prompt(profile: UserProfile) -> str:
    kpss_str = (
        ", ".join(f"{k}: {v}" for k, v in profile.kpss_scores.items() if v)
        if profile.kpss_scores
        else "Yok / Belirtilmedi"
    )
    cats = ", ".join(_CAT_LABEL.get(c, c) for c in profile.target_categories) or "Hepsi"
    lines = [
        f"- Eğitim Düzeyi: {_EDU_LABEL.get(profile.education_level, profile.education_level)}",
        f"- Mezun Olunan Bölüm(ler): {', '.join(profile.departments) or 'Belirtilmedi'}",
        f"- KPSS Puanları: {kpss_str}",
        f"- ALES Puanı: {profile.ales_score if profile.ales_score is not None else 'Yok'}",
        f"- YDS / YÖKDİL Puanı: {profile.yds_score if profile.yds_score is not None else 'Yok'}",
        f"- Yaş: {profile.age if profile.age is not None else 'Belirtilmedi'}",
        f"- Cinsiyet: {profile.gender}",
        f"- Askerlik Durumu: {profile.military_status}",
        f"- Tercih Edilen Şehirler: {', '.join(profile.preferred_cities) or 'Tüm Türkiye'}",
        f"- Takip Edilen Kadro Türleri: {cats}",
        f"- Ehliyet / Sertifikalar: {', '.join(profile.certificates_and_licenses) or 'Yok'}",
        f"- Mesleki Deneyim: {profile.experience_years} yıl",
        f"- Engelli Kadrosuna Başvuru Hakkı: {'Evet' if profile.eligible_for_disabled_quota else 'Hayır'}",
        f"- Eski Hükümlü / TMY Kadrosuna Başvuru Hakkı: {'Evet' if profile.eligible_for_exconvict_quota else 'Hayır'}",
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
        "7 şartı tek tek denetle. Adayın GERÇEKTEN başvurabileceği en az bir pozisyon varsa eligible=true, tek bir şart bile tutmuyorsa eligible=false döndür."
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
                    return True, f"Ollama aktif ({len(models)} model yüklü: {', '.join(models[:3])}).", models
                return True, "Ollama aktif ancak yüklü model bulunamadı (`ollama pull qwen3.5:9b`).", []
        except httpx.ConnectError:
            return False, f"Ollama sunucusuna bağlanılamadı ({self.base_url}). `systemctl start ollama` veya `ollama serve` çalıştırın.", []
        except Exception as exc:
            return False, f"Ollama bağlantı hatası: {exc}", []

    def _post_chat_with_fallbacks(
        self, client: httpx.Client, payload: dict[str, Any]
    ) -> dict[str, Any]:
        """Call /api/chat while tolerating older Ollama servers that reject `think` or JSON schema `format`."""
        resp = client.post(f"{self.base_url}/api/chat", json=payload)
        if resp.status_code == 400 and "think" in payload:
            retry_payload = {k: v for k, v in payload.items() if k != "think"}
            resp = client.post(f"{self.base_url}/api/chat", json=retry_payload)
            if resp.status_code == 400 and isinstance(retry_payload.get("format"), dict):
                retry_payload["format"] = "json"
                resp = client.post(f"{self.base_url}/api/chat", json=retry_payload)
        elif resp.status_code == 400 and isinstance(payload.get("format"), dict):
            retry_payload = dict(payload)
            retry_payload["format"] = "json"
            resp = client.post(f"{self.base_url}/api/chat", json=retry_payload)
        resp.raise_for_status()
        return resp.json()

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
        # Disable slow chain-of-thought mode on qwen3 / qwen3.5 / deepseek-r1 for fast reliable JSON
        payload: dict[str, Any] = {
            "model": model,
            "messages": messages,
            "stream": False,
            "think": False,
            "format": RESPONSE_JSON_SCHEMA,
            "options": {
                "temperature": 0.0,
                "num_ctx": 8192,
            },
        }

        with httpx.Client(timeout=httpx.Timeout(self.timeout_sec, connect=8.0)) as client:
            body = self._post_chat_with_fallbacks(client, payload)

        msg_obj = body.get("message") or {}
        raw_content = str(msg_obj.get("content") or "").strip()
        if not raw_content and msg_obj.get("thinking"):
            raw_content = str(msg_obj.get("thinking") or "").strip()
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

        payload: dict[str, Any] = {
            "model": model,
            "messages": messages,
            "stream": False,
            "think": False,
            "options": {
                "temperature": 0.2,
                "num_ctx": 8192,
            },
        }
        with httpx.Client(timeout=httpx.Timeout(self.timeout_sec, connect=8.0)) as client:
            body = self._post_chat_with_fallbacks(client, payload)

        msg_obj = body.get("message") or {}
        raw = str(msg_obj.get("content") or "").strip()
        if not raw and msg_obj.get("thinking"):
            raw = str(msg_obj.get("thinking") or "").strip()
        return _THINK_TAG_RE.sub("", raw).strip() or "Yanıt üretilemedi."


_THINK_TAG_RE = re.compile(r"<think>.*?</think>", re.DOTALL | re.IGNORECASE)
_CODE_FENCE_RE = re.compile(r"```(?:json)?\s*(.*?)\s*```", re.DOTALL | re.IGNORECASE)

_CHECK_KEYS = (
    "education_ok",
    "department_ok",
    "kpss_ok",
    "age_ok",
    "yds_ales_ok",
    "special_conditions_ok",
    "city_ok",
)


def parse_llm_json(raw_text: str) -> dict[str, Any]:
    """Parse strict binary eligibility JSON returned by Ollama."""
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

    def _str_list(val: Any) -> list[str]:
        if isinstance(val, list):
            return [str(x).strip() for x in val if str(x).strip()]
        if isinstance(val, str) and val.strip():
            return [val.strip()]
        return []

    raw_checks = obj.get("checks") if isinstance(obj.get("checks"), dict) else {}
    checks: dict[str, bool] = {}
    for key in _CHECK_KEYS:
        if key in raw_checks:
            checks[key] = bool(raw_checks[key])

    # Support both new strict schema (`eligible`) and any older model output (`verdict`)
    if "eligible" in obj:
        eligible = bool(obj["eligible"])
    else:
        eligible = str(obj.get("verdict") or "").strip().lower() == "uygun"

    blocking = _str_list(obj.get("blocking_reasons") or obj.get("reasons_against"))
    matched_positions = _str_list(obj.get("matched_positions"))

    raw_interview = str(obj.get("interview_status") or "").strip().lower()
    if raw_interview in ("var", "evet", "yes", "sozlu", "sözlü", "mulakat", "mülakat"):
        interview_status = "var"
    elif raw_interview in ("yok", "hayir", "hayır", "no", "mulakatsiz", "mülakatsız"):
        interview_status = "yok"
    else:
        interview_status = ""

    return {
        "eligible": eligible,
        "checks": checks,
        "matched_positions": matched_positions,
        "evidence_quote": str(obj.get("evidence_quote") or "").strip()[:500],
        "summary": str(obj.get("summary") or "").strip(),
        "reasons_for": _str_list(obj.get("reasons_for")),
        "blocking_reasons": blocking,
        "required_documents": _str_list(obj.get("required_documents")),
        "extracted_deadline": str(obj.get("extracted_deadline") or "").strip(),
        "extracted_kpss": str(obj.get("extracted_kpss") or "").strip(),
        "interview_status": interview_status,
        "quota_count": str(obj.get("quota_count") or "").strip()[:80],
        "application_channel": str(obj.get("application_channel") or "").strip()[:80],
        "salary_or_contract": str(obj.get("salary_or_contract") or "").strip()[:80],
    }
