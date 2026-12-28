"""ÖSYM KPSS Nitelik Kodu sözlüğü ve profil eşleştirici."""

from __future__ import annotations

from dataclasses import dataclass
import re

from kamuradar.core.models import UserProfile
from kamuradar.core.text_utils import tr_fold


@dataclass(frozen=True)
class NitelikKodu:
    code: str
    title: str
    kind: str  # "education", "department", "special"
    education_level: str = ""  # lise, onlisans, lisans
    keywords: tuple[str, ...] = ()


# Sık kullanılan resmi ÖSYM KPSS nitelik kodları (Genel, Lisans, Ön Lisans, Ortaöğretim, Özel Şartlar)
OSYM_NITELIK_KODLARI: dict[str, NitelikKodu] = {
    # --- Genel Eğitim Kodları ---
    "2001": NitelikKodu("2001", "Ortaöğretim (Lise) herhangi bir alandan mezun olmak", "education", "lise", ("lise", "ortaogretim")),
    "3001": NitelikKodu("3001", "Herhangi bir ön lisans programından mezun olmak", "education", "onlisans", ("onlisans", "on lisans")),
    "4001": NitelikKodu("4001", "Herhangi bir lisans programından mezun olmak", "education", "lisans", ("lisans",)),
    # --- Lisans Mühendislik / Bilişim / Fen ---
    "4531": NitelikKodu("4531", "Bilgisayar Mühendisliği / Yazılım Mühendisliği / Bilişim Sistemleri Müh.", "department", "lisans", ("bilgisayar muhendisligi", "yazilim muhendisligi", "bilisim sistemleri")),
    "4611": NitelikKodu("4611", "Elektrik-Elektronik / Elektrik / Elektronik ve Haberleşme Mühendisliği", "department", "lisans", ("elektrik", "elektronik", "haberlesme")),
    "4639": NitelikKodu("4639", "Makine Mühendisliği", "department", "lisans", ("makine muhendisligi",)),
    "4669": NitelikKodu("4669", "İnşaat Mühendisliği", "department", "lisans", ("insaat muhendisligi",)),
    "4677": NitelikKodu("4677", "Çevre Mühendisliği", "department", "lisans", ("cevre muhendisligi",)),
    "4679": NitelikKodu("4679", "Jeoloji Mühendisliği", "department", "lisans", ("jeoloji muhendisligi",)),
    "4685": NitelikKodu("4685", "Harita / Geomatik / Jeodezi ve Fotogrametri Mühendisliği", "department", "lisans", ("harita muhendisligi", "geomatik")),
    "4689": NitelikKodu("4689", "Maden Mühendisliği", "department", "lisans", ("maden muhendisligi",)),
    "4691": NitelikKodu("4691", "Kimya Mühendisliği", "department", "lisans", ("kimya muhendisligi",)),
    "4703": NitelikKodu("4703", "Endüstri Mühendisliği", "department", "lisans", ("endustri muhendisligi",)),
    "4747": NitelikKodu("4747", "Mimarlık", "department", "lisans", ("mimarlik",)),
    "4751": NitelikKodu("4751", "Şehir ve Bölge Planlama", "department", "lisans", ("sehir ve bolge planlama",)),
    "4825": NitelikKodu("4825", "Gıda Mühendisliği", "department", "lisans", ("gida muhendisligi",)),
    "4845": NitelikKodu("4845", "Ziraat Mühendisliği", "department", "lisans", ("ziraat",)),
    "4855": NitelikKodu("4855", "Orman Mühendisliği", "department", "lisans", ("orman muhendisligi",)),
    "4503": NitelikKodu("4503", "Matematik / Matematik-Bilgisayar", "department", "lisans", ("matematik",)),
    "4507": NitelikKodu("4507", "İstatistik / İstatistik ve Bilgisayar Bilimleri", "department", "lisans", ("istatistik",)),
    "4515": NitelikKodu("4515", "Fizik", "department", "lisans", ("fizik",)),
    "4519": NitelikKodu("4519", "Kimya", "department", "lisans", ("kimya",)),
    "4523": NitelikKodu("4523", "Biyoloji", "department", "lisans", ("biyoloji",)),
    # --- Lisans İİBF / Hukuk / Sosyal ---
    "4419": NitelikKodu("4419", "Hukuk", "department", "lisans", ("hukuk",)),
    "4421": NitelikKodu("4421", "Ekonomi / İktisat", "department", "lisans", ("iktisat", "ekonomi")),
    "4425": NitelikKodu("4425", "Kamu Yönetimi / Siyaset Bilimi ve Kamu Yönetimi", "department", "lisans", ("kamu yonetimi", "siyaset bilimi")),
    "4427": NitelikKodu("4427", "Uluslararası İlişkiler", "department", "lisans", ("uluslararasi iliskiler",)),
    "4429": NitelikKodu("4429", "Çalışma Ekonomisi ve Endüstri İlişkileri", "department", "lisans", ("calisma ekonomisi",)),
    "4431": NitelikKodu("4431", "İşletme / İşletmecilik", "department", "lisans", ("isletme",)),
    "4437": NitelikKodu("4437", "İnsan Kaynakları Yönetimi", "department", "lisans", ("insan kaynaklari",)),
    "4459": NitelikKodu("4459", "Maliye", "department", "lisans", ("maliye",)),
    "4463": NitelikKodu("4463", "Ekonometri", "department", "lisans", ("ekonometri",)),
    "4177": NitelikKodu("4177", "Psikoloji", "department", "lisans", ("psikoloji",)),
    "4148": NitelikKodu("4148", "Sosyoloji", "department", "lisans", ("sosyoloji",)),
    "4155": NitelikKodu("4155", "Sosyal Hizmet", "department", "lisans", ("sosyal hizmet",)),
    "4099": NitelikKodu("4099", "Türk Dili ve Edebiyatı", "department", "lisans", ("turk dili ve edebiyati",)),
    "4259": NitelikKodu("4259", "İngiliz Dili ve Edebiyatı / Mütercim-Tercümanlık", "department", "lisans", ("ingiliz dili", "mutercim", "tercumanlik")),
    "4351": NitelikKodu("4351", "Tarih", "department", "lisans", ("tarih",)),
    "4487": NitelikKodu("4487", "Radyo, Televizyon ve Sinema / İletişim", "department", "lisans", ("radyo", "televizyon", "iletisim")),
    "4493": NitelikKodu("4493", "Halkla İlişkiler ve Tanıtım", "department", "lisans", ("halkla iliskiler",)),
    # --- Lisans Sağlık ---
    "4587": NitelikKodu("4587", "Hemşirelik", "department", "lisans", ("hemsirelik",)),
    "4605": NitelikKodu("4605", "Fizyoterapi ve Rehabilitasyon", "department", "lisans", ("fizyoterapi",)),
    "4571": NitelikKodu("4571", "Beslenme ve Diyetetik", "department", "lisans", ("beslenme", "diyetetik")),
    "4577": NitelikKodu("4577", "Ebelik", "department", "lisans", ("ebelik",)),
    "4583": NitelikKodu("4583", "Eczacılık", "department", "lisans", ("eczacilik",)),
    "4585": NitelikKodu("4585", "Veterinerlik", "department", "lisans", ("veteriner",)),
    # --- Ön Lisans ---
    "3003": NitelikKodu("3003", "Adalet (Ön Lisans)", "department", "onlisans", ("adalet",)),
    "3005": NitelikKodu("3005", "Tıbbi Dokümantasyon ve Sekreterlik", "department", "onlisans", ("tibbi dokumantasyon", "sekreterlik")),
    "3007": NitelikKodu("3007", "Anestezi (Ön Lisans)", "department", "onlisans", ("anestezi",)),
    "3011": NitelikKodu("3011", "İlk ve Acil Yardım / Paramedik", "department", "onlisans", ("ilk ve acil yardim", "paramedik")),
    "3023": NitelikKodu("3023", "Tıbbi Görüntüleme Teknikleri", "department", "onlisans", ("tibbi goruntuleme", "radyoloji")),
    "3025": NitelikKodu("3025", "Tıbbi Laboratuvar Teknikleri", "department", "onlisans", ("tibbi laboratuvar",)),
    "3047": NitelikKodu("3047", "Sağlık Kurumları İşletmeciliği", "department", "onlisans", ("saglik kurumlari",)),
    "3149": NitelikKodu("3149", "Halkla İlişkiler ve Tanıtım (Ön Lisans)", "department", "onlisans", ("halkla iliskiler",)),
    "3155": NitelikKodu("3155", "Turizm ve Otel İşletmeciliği", "department", "onlisans", ("turizm", "otel isletmeciligi")),
    "3163": NitelikKodu("3163", "Büro Yönetimi ve Yönetici Asistanlığı", "department", "onlisans", ("buro yonetimi",)),
    "3173": NitelikKodu("3173", "Muhasebe ve Vergi Uygulamaları", "department", "onlisans", ("muhasebe",)),
    "3179": NitelikKodu("3179", "İşletme Yönetimi (Ön Lisans)", "department", "onlisans", ("isletme yonetimi",)),
    "3225": NitelikKodu("3225", "Harita ve Kadastro", "department", "onlisans", ("harita", "kadastro")),
    "3248": NitelikKodu("3248", "Bilgisayar Operatörlüğü / Bilgisayar Teknolojisi", "department", "onlisans", ("bilgisayar operatorlugu", "bilgisayar teknolojisi")),
    "3249": NitelikKodu("3249", "Bilgisayar Programcılığı", "department", "onlisans", ("bilgisayar programciligi",)),
    "3289": NitelikKodu("3289", "Elektrik (Ön Lisans)", "department", "onlisans", ("elektrik",)),
    "3290": NitelikKodu("3290", "Elektronik Teknolojisi", "department", "onlisans", ("elektronik",)),
    "3293": NitelikKodu("3293", "Makine (Ön Lisans)", "department", "onlisans", ("makine",)),
    "3319": NitelikKodu("3319", "İnşaat Teknolojisi", "department", "onlisans", ("insaat",)),
    "3366": NitelikKodu("3366", "Özel Güvenlik ve Koruma", "department", "onlisans", ("ozel guvenlik",)),
    "3389": NitelikKodu("3389", "Sivil Savunma ve İtfaiyecilik", "department", "onlisans", ("itfaiyecilik", "sivil savunma")),
    # --- Ortaöğretim / Lise ---
    "2023": NitelikKodu("2023", "Bilişim Teknolojileri Alanı (Lise)", "department", "lise", ("bilisim teknolojileri",)),
    "2025": NitelikKodu("2025", "Elektrik-Elektronik Teknolojisi Alanı (Lise)", "department", "lise", ("elektrik", "elektronik")),
    "2033": NitelikKodu("2033", "İnşaat Teknolojisi Alanı (Lise)", "department", "lise", ("insaat",)),
    "2047": NitelikKodu("2047", "Makine Teknolojisi Alanı (Lise)", "department", "lise", ("makine",)),
    "2061": NitelikKodu("2061", "Motorlu Araçlar Teknolojisi Alanı (Lise)", "department", "lise", ("motorlu araclar",)),
    "2077": NitelikKodu("2077", "Tesisat Teknolojisi ve İklimlendirme (Lise)", "department", "lise", ("tesisat", "iklimlendirme")),
    # --- Özel Şart Kodları ---
    "1101": NitelikKodu("1101", "Cinsiyeti Erkek olmak", "special", "", ("erkek",)),
    "1103": NitelikKodu("1103", "Cinsiyeti Kadın olmak", "special", "", ("kadin",)),
    "6225": NitelikKodu("6225", "M.E.B. onaylı Bilgisayar İşletmeni Sertifikası (veya okulda bilgisayar dersi)", "special", "", ("bilgisayar",)),
    "6551": NitelikKodu("6551", "B Sınıfı Sürücü Belgesine sahip olmak", "special", "", ("b sinifi", "ehliyet", "surucu")),
    "6519": NitelikKodu("6519", "C/CE Sınıfı Sürücü Belgesine sahip olmak", "special", "", ("c sinifi", "ce sinifi")),
    "6525": NitelikKodu("6525", "D Sınıfı Sürücü Belgesine sahip olmak", "special", "", ("d sinifi",)),
    "7225": NitelikKodu("7225", "Güvenlik tahkikatının olumlu sonuçlanması", "special", "", ()),
    "7257": NitelikKodu("7257", "Seyahate ve arazide çalışmaya uygun olmak", "special", "", ()),
    "7300": NitelikKodu("7300", "Vardiyalı çalışmaya engel durumu olmamak", "special", "", ()),
    "7302": NitelikKodu("7302", "YDS en az D düzeyi (60+ puan)", "special", "", ("yds",)),
    "7304": NitelikKodu("7304", "YDS en az C düzeyi (70+ puan)", "special", "", ("yds",)),
    "7306": NitelikKodu("7306", "YDS en az B düzeyi (80+ puan)", "special", "", ("yds",)),
    "7308": NitelikKodu("7308", "YDS en az A düzeyi (90+ puan)", "special", "", ("yds",)),
    "7322": NitelikKodu("7322", "Boy ve kilo şartını taşımak", "special", "", ()),
}

_FOUR_DIGIT_RE = re.compile(r"\b(\d{4})\b")
_CODE_CONTEXT_RE = re.compile(r"(?:nitelik|kodu|kodlar|kpss|aranan|şart|ösym)", re.IGNORECASE)
_YEAR_RANGE = set(str(y) for y in range(1950, 2036))


def extract_osym_codes(text: str) -> list[NitelikKodu]:
    """Detect known ÖSYM KPSS qualification codes inside announcement text."""
    if not text:
        return []
    found: list[NitelikKodu] = []
    seen: set[str] = set()
    for m in _FOUR_DIGIT_RE.finditer(text):
        code = m.group(1)
        if code in seen or code not in OSYM_NITELIK_KODLARI:
            continue
        # Avoid false positives on calendar years (e.g. 2023, 2025) unless nearby qualification context exists
        if code in _YEAR_RANGE:
            window = text[max(0, m.start() - 50) : min(len(text), m.end() + 50)]
            if not _CODE_CONTEXT_RE.search(window):
                continue
        seen.add(code)
        found.append(OSYM_NITELIK_KODLARI[code])
    return found


def match_osym_codes(
    codes: list[NitelikKodu], profile: UserProfile
) -> tuple[list[NitelikKodu], list[NitelikKodu]]:
    """Return (matched_codes, conflicting_codes) against the user's profile."""
    matched: list[NitelikKodu] = []
    conflicting: list[NitelikKodu] = []

    profile_depts_f = [tr_fold(d) for d in profile.departments if d.strip()]
    profile_certs_f = tr_fold(" ".join(profile.certificates_and_licenses + [profile.extra_notes]))
    edu_level = profile.education_level  # lise, onlisans, lisans, yuksek_lisans, doktora
    is_lisans_plus = edu_level in ("lisans", "yuksek_lisans", "doktora")

    for item in codes:
        if item.kind == "education":
            if (
                (item.code == "4001" and is_lisans_plus)
                or (item.code == "3001" and edu_level == "onlisans")
                or (item.code == "2001" and edu_level == "lise")
            ):
                matched.append(item)
        elif item.kind == "department":
            dept_hit = any(
                any(kw in pd or pd in kw for kw in item.keywords)
                for pd in profile_depts_f
            )
            if dept_hit:
                matched.append(item)
        elif item.kind == "special":
            if item.code == "1101" and profile.gender == "kadin":
                conflicting.append(item)
            elif item.code == "1103" and profile.gender == "erkek":
                conflicting.append(item)
            elif item.code in ("7302", "7304", "7306", "7308") and profile.yds_score is not None:
                min_yds = {"7302": 60, "7304": 70, "7306": 80, "7308": 90}[item.code]
                if profile.yds_score >= min_yds:
                    matched.append(item)
                else:
                    conflicting.append(item)
            elif item.keywords and any(kw in profile_certs_f for kw in item.keywords):
                matched.append(item)

    return matched, conflicting


def format_osym_codes_for_prompt(codes: list[NitelikKodu]) -> str:
    if not codes:
        return ""
    lines = [f"- {c.code}: {c.title}" for c in codes[:20]]
    return "### TESPİT EDİLEN ÖSYM NİTELİK KODLARI\n" + "\n".join(lines)
