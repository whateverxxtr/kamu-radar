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


# Kapsamlı resmi ÖSYM KPSS nitelik kodları (Genel, Lisans, Ön Lisans, Ortaöğretim, Özel Şartlar)
OSYM_NITELIK_KODLARI: dict[str, NitelikKodu] = {
    # --- Genel Eğitim Kodları ---
    "2001": NitelikKodu("2001", "Ortaöğretim (Lise) herhangi bir alandan mezun olmak", "education", "lise", ("lise", "ortaogretim", "anadolu lisesi", "fen lisesi")),
    "3001": NitelikKodu("3001", "Herhangi bir ön lisans programından mezun olmak", "education", "onlisans", ("onlisans", "on lisans")),
    "4001": NitelikKodu("4001", "Herhangi bir lisans programından mezun olmak", "education", "lisans", ("lisans",)),
    # --- Lisans Mühendislik / Bilişim / Mimarlık / Fen ---
    "4503": NitelikKodu("4503", "Matematik / Matematik-Bilgisayar", "department", "lisans", ("matematik",)),
    "4507": NitelikKodu("4507", "İstatistik / İstatistik ve Bilgisayar Bilimleri", "department", "lisans", ("istatistik",)),
    "4515": NitelikKodu("4515", "Fizik", "department", "lisans", ("fizik",)),
    "4517": NitelikKodu("4517", "Fizik Mühendisliği", "department", "lisans", ("fizik muhendisligi",)),
    "4519": NitelikKodu("4519", "Kimya", "department", "lisans", ("kimya",)),
    "4523": NitelikKodu("4523", "Biyoloji / Moleküler Biyoloji ve Genetik", "department", "lisans", ("biyoloji", "molekuler biyoloji", "genetik")),
    "4527": NitelikKodu("4527", "Biyokimya", "department", "lisans", ("biyokimya",)),
    "4531": NitelikKodu("4531", "Bilgisayar Mühendisliği / Yazılım Mühendisliği / Bilişim Sistemleri Müh.", "department", "lisans", ("bilgisayar muhendisligi", "yazilim muhendisligi", "bilisim sistemleri", "yapay zeka")),
    "4533": NitelikKodu("4533", "Bilgisayar Bilimleri / Bilgisayar ve Öğretim Teknolojileri (BÖTE)", "department", "lisans", ("bilgisayar bilimleri", "bote", "bilgisayar ve ogretim")),
    "4535": NitelikKodu("4535", "Yönetim Bilişim Sistemleri (YBS)", "department", "lisans", ("yonetim bilisim sistemleri", "ybs")),
    "4611": NitelikKodu("4611", "Elektrik-Elektronik / Elektrik / Elektronik ve Haberleşme Mühendisliği", "department", "lisans", ("elektrik", "elektronik", "haberlesme")),
    "4615": NitelikKodu("4615", "Kontrol ve Otomasyon Mühendisliği", "department", "lisans", ("kontrol ve otomasyon",)),
    "4619": NitelikKodu("4619", "Biyomedikal Mühendisliği", "department", "lisans", ("biyomedikal muhendisligi",)),
    "4623": NitelikKodu("4623", "Mekatronik Mühendisliği", "department", "lisans", ("mekatronik muhendisligi",)),
    "4639": NitelikKodu("4639", "Makine Mühendisliği / İmalat Mühendisliği", "department", "lisans", ("makine muhendisligi", "imalat muhendisligi")),
    "4643": NitelikKodu("4643", "Otomotiv Mühendisliği", "department", "lisans", ("otomotiv muhendisligi",)),
    "4647": NitelikKodu("4647", "Uçak / Havacılık ve Uzay Mühendisliği", "department", "lisans", ("ucak muhendisligi", "havacilik ve uzay", "uzay muhendisligi")),
    "4651": NitelikKodu("4651", "Gemi İnşaatı ve Gemi Makineleri Mühendisliği", "department", "lisans", ("gemi insaati", "gemi makineleri")),
    "4669": NitelikKodu("4669", "İnşaat Mühendisliği", "department", "lisans", ("insaat muhendisligi",)),
    "4677": NitelikKodu("4677", "Çevre Mühendisliği", "department", "lisans", ("cevre muhendisligi",)),
    "4679": NitelikKodu("4679", "Jeoloji / Hidrojeoloji Mühendisliği", "department", "lisans", ("jeoloji muhendisligi", "hidrojeoloji")),
    "4681": NitelikKodu("4681", "Jeofizik Mühendisliği", "department", "lisans", ("jeofizik muhendisligi",)),
    "4685": NitelikKodu("4685", "Harita / Geomatik / Jeodezi ve Fotogrametri Mühendisliği", "department", "lisans", ("harita muhendisligi", "geomatik")),
    "4689": NitelikKodu("4689", "Maden Mühendisliği", "department", "lisans", ("maden muhendisligi",)),
    "4690": NitelikKodu("4690", "Petrol ve Doğalgaz Mühendisliği", "department", "lisans", ("petrol ve dogalgaz",)),
    "4691": NitelikKodu("4691", "Kimya Mühendisliği", "department", "lisans", ("kimya muhendisligi",)),
    "4695": NitelikKodu("4695", "Metalurji ve Malzeme Mühendisliği", "department", "lisans", ("metalurji", "malzeme bilimi")),
    "4703": NitelikKodu("4703", "Endüstri Mühendisliği / Sistem Mühendisliği", "department", "lisans", ("endustri muhendisligi", "sistem muhendisligi", "isletme muhendisligi")),
    "4707": NitelikKodu("4707", "Enerji Sistemleri / Nükleer Enerji Mühendisliği", "department", "lisans", ("enerji sistemleri", "nukleer enerji")),
    "4711": NitelikKodu("4711", "Tekstil Mühendisliği", "department", "lisans", ("tekstil muhendisligi",)),
    "4721": NitelikKodu("4721", "Meteoroloji Mühendisliği", "department", "lisans", ("meteoroloji muhendisligi",)),
    "4747": NitelikKodu("4747", "Mimarlık", "department", "lisans", ("mimarlik",)),
    "4749": NitelikKodu("4749", "İç Mimarlık / İç Mimarlık ve Çevre Tasarımı", "department", "lisans", ("ic mimarlik",)),
    "4751": NitelikKodu("4751", "Şehir ve Bölge Planlama", "department", "lisans", ("sehir ve bolge planlama",)),
    "4755": NitelikKodu("4755", "Peyzaj Mimarlığı", "department", "lisans", ("peyzaj mimarligi",)),
    "4757": NitelikKodu("4757", "Endüstriyel Tasarım", "department", "lisans", ("endustriyel tasarim",)),
    "4825": NitelikKodu("4825", "Gıda Mühendisliği", "department", "lisans", ("gida muhendisligi",)),
    "4835": NitelikKodu("4835", "Su Ürünleri / Balıkçılık Teknolojisi Mühendisliği", "department", "lisans", ("su urunleri", "balikcilik teknolojisi")),
    "4845": NitelikKodu("4845", "Ziraat Mühendisliği / Tarım Bilimleri", "department", "lisans", ("ziraat", "bitki koruma", "bahce bitkileri", "tarla bitkileri", "zootekni", "tarim ekonomisi", "biyosistem")),
    "4855": NitelikKodu("4855", "Orman Mühendisliği", "department", "lisans", ("orman muhendisligi",)),
    "4857": NitelikKodu("4857", "Orman Endüstri Mühendisliği / Ağaç İşleri Endüstri Müh.", "department", "lisans", ("orman endustri", "agac isleri")),
    # --- Lisans İİBF / Hukuk / Sosyal / İletişim / Eğitim ---
    "4419": NitelikKodu("4419", "Hukuk", "department", "lisans", ("hukuk",)),
    "4421": NitelikKodu("4421", "Ekonomi / İktisat", "department", "lisans", ("iktisat", "ekonomi")),
    "4425": NitelikKodu("4425", "Kamu Yönetimi / Siyaset Bilimi ve Kamu Yönetimi", "department", "lisans", ("kamu yonetimi", "siyaset bilimi")),
    "4427": NitelikKodu("4427", "Uluslararası İlişkiler / Siyaset Bilimi ve Uluslararası İlişkiler", "department", "lisans", ("uluslararasi iliskiler", "avrupa birligi")),
    "4429": NitelikKodu("4429", "Çalışma Ekonomisi ve Endüstri İlişkileri", "department", "lisans", ("calisma ekonomisi",)),
    "4431": NitelikKodu("4431", "İşletme / İşletmecilik / Muhasebe ve Finans Yönetimi", "department", "lisans", ("isletme", "muhasebe ve finans")),
    "4433": NitelikKodu("4433", "Bankacılık ve Finans / Bankacılık ve Sigortacılık", "department", "lisans", ("bankacilik", "sigortacilik", "sermaye piyasasi")),
    "4435": NitelikKodu("4435", "Uluslararası Ticaret / Lojistik Yönetimi / Gümrük İşletme", "department", "lisans", ("uluslararasi ticaret", "lojistik", "gumruk")),
    "4437": NitelikKodu("4437", "İnsan Kaynakları Yönetimi", "department", "lisans", ("insan kaynaklari",)),
    "4459": NitelikKodu("4459", "Maliye", "department", "lisans", ("maliye",)),
    "4463": NitelikKodu("4463", "Ekonometri", "department", "lisans", ("ekonometri",)),
    "4469": NitelikKodu("4469", "Sağlık Yönetimi / Sağlık Kurumları İşletmeciliği (Lisans)", "department", "lisans", ("saglik yonetimi",)),
    "4475": NitelikKodu("4475", "Turizm İşletmeciliği / Turizm Rehberliği", "department", "lisans", ("turizm isletmeciligi", "turizm rehberligi")),
    "4479": NitelikKodu("4479", "Havacılık Yönetimi / Denizcilik İşletmeleri Yönetimi", "department", "lisans", ("havacilik yonetimi", "denizcilik isletmeleri")),
    "4481": NitelikKodu("4481", "Gazetecilik / Basın ve Yayın", "department", "lisans", ("gazetecilik", "basin ve yayin")),
    "4487": NitelikKodu("4487", "Radyo, Televizyon ve Sinema / İletişim Bilimleri", "department", "lisans", ("radyo", "televizyon", "sinema", "iletisim")),
    "4493": NitelikKodu("4493", "Halkla İlişkiler ve Tanıtım / Reklamcılık", "department", "lisans", ("halkla iliskiler", "reklamcilik")),
    "4177": NitelikKodu("4177", "Psikoloji", "department", "lisans", ("psikoloji",)),
    "4179": NitelikKodu("4179", "Rehberlik ve Psikolojik Danışmanlık (PDR)", "department", "lisans", ("rehberlik ve psikolojik", "pdr")),
    "4148": NitelikKodu("4148", "Sosyoloji", "department", "lisans", ("sosyoloji",)),
    "4155": NitelikKodu("4155", "Sosyal Hizmet", "department", "lisans", ("sosyal hizmet",)),
    "4161": NitelikKodu("4161", "Felsefe", "department", "lisans", ("felsefe",)),
    "4167": NitelikKodu("4167", "Çocuk Gelişimi (Lisans)", "department", "lisans", ("cocuk gelisimi",)),
    "4099": NitelikKodu("4099", "Türk Dili ve Edebiyatı / Türkçe Öğretmenliği", "department", "lisans", ("turk dili ve edebiyati", "turkce ogretmenligi")),
    "4111": NitelikKodu("4111", "Bilgi ve Belge Yönetimi / Kütüphanecilik / Arşivcilik", "department", "lisans", ("bilgi ve belge yonetimi", "kutuphanecilik", "arsivcilik")),
    "4129": NitelikKodu("4129", "İlahiyat / İslami İlimler", "department", "lisans", ("ilahiyat", "islami ilimler", "din kulturu")),
    "4259": NitelikKodu("4259", "İngiliz Dili ve Edebiyatı / Mütercim-Tercümanlık (İngilizce)", "department", "lisans", ("ingiliz dili", "mutercim", "tercumanlik", "ingilizce ogretmenligi")),
    "4265": NitelikKodu("4265", "Alman Dili ve Edebiyatı / Almanca Mütercim-Tercümanlık", "department", "lisans", ("alman dili", "almanca")),
    "4271": NitelikKodu("4271", "Fransız Dili ve Edebiyatı / Fransızca Mütercim-Tercümanlık", "department", "lisans", ("fransiz dili", "fransizca")),
    "4277": NitelikKodu("4277", "Arap Dili ve Edebiyatı / Arapça Mütercim-Tercümanlık", "department", "lisans", ("arap dili", "arapca")),
    "4283": NitelikKodu("4283", "Rus Dili ve Edebiyatı / Rusça Mütercim-Tercümanlık", "department", "lisans", ("rus dili", "rusca")),
    "4351": NitelikKodu("4351", "Tarih", "department", "lisans", ("tarih",)),
    "4355": NitelikKodu("4355", "Coğrafya", "department", "lisans", ("cografya",)),
    "4361": NitelikKodu("4361", "Arkeoloji / Sanat Tarihi / Kültür Varlıklarını Koruma", "department", "lisans", ("arkeoloji", "sanat tarihi", "kultur varliklarini")),
    "4391": NitelikKodu("4391", "Grafik Tasarımı / Görsel İletişim Tasarımı (Lisans)", "department", "lisans", ("grafik tasarimi", "gorsel iletisim")),
    "4395": NitelikKodu("4395", "Beden Eğitimi ve Spor / Spor Yöneticiliği / Antrenörlük", "department", "lisans", ("beden egitimi", "spor yoneticiligi", "antrenorluk")),
    "4011": NitelikKodu("4011", "Sınıf Öğretmenliği / Okul Öncesi / Özel Eğitim Öğretmenliği", "department", "lisans", ("sinif ogretmenligi", "okul oncesi", "ozel egitim")),
    # --- Lisans Sağlık ---
    "4569": NitelikKodu("4569", "Tıp (Tabip)", "department", "lisans", ("tip",)),
    "4570": NitelikKodu("4570", "Diş Hekimliği", "department", "lisans", ("dis hekimligi",)),
    "4571": NitelikKodu("4571", "Beslenme ve Diyetetik (Diyetisyen)", "department", "lisans", ("beslenme", "diyetetik")),
    "4575": NitelikKodu("4575", "Odyoloji", "department", "lisans", ("odyoloji",)),
    "4577": NitelikKodu("4577", "Ebelik", "department", "lisans", ("ebelik",)),
    "4579": NitelikKodu("4579", "Dil ve Konuşma Terapisi", "department", "lisans", ("dil ve konusma terapisi",)),
    "4581": NitelikKodu("4581", "Ergoterapi", "department", "lisans", ("ergoterapi",)),
    "4583": NitelikKodu("4583", "Eczacılık", "department", "lisans", ("eczacilik",)),
    "4585": NitelikKodu("4585", "Veterinerlik", "department", "lisans", ("veteriner",)),
    "4587": NitelikKodu("4587", "Hemşirelik", "department", "lisans", ("hemsirelik",)),
    "4591": NitelikKodu("4591", "Perfüzyon", "department", "lisans", ("perfuzyon",)),
    "4595": NitelikKodu("4595", "Acil Yardım ve Afet Yönetimi (Lisans)", "department", "lisans", ("acil yardim ve afet",)),
    "4599": NitelikKodu("4599", "İş Sağlığı ve Güvenliği (Lisans)", "department", "lisans", ("is sagligi ve guvenligi",)),
    "4605": NitelikKodu("4605", "Fizyoterapi ve Rehabilitasyon (Fizyoterapist)", "department", "lisans", ("fizyoterapi",)),
    # --- Ön Lisans (MYO) ---
    "3003": NitelikKodu("3003", "Adalet / Mahkeme Büro Hizmetleri (Ön Lisans)", "department", "onlisans", ("adalet", "mahkeme buro")),
    "3005": NitelikKodu("3005", "Tıbbi Dokümantasyon ve Sekreterlik", "department", "onlisans", ("tibbi dokumantasyon", "sekreterlik")),
    "3007": NitelikKodu("3007", "Anestezi (Ön Lisans)", "department", "onlisans", ("anestezi",)),
    "3009": NitelikKodu("3009", "Ağız ve Diş Sağlığı", "department", "onlisans", ("agiz ve dis sagligi",)),
    "3011": NitelikKodu("3011", "İlk ve Acil Yardım / Paramedik", "department", "onlisans", ("ilk ve acil yardim", "paramedik")),
    "3013": NitelikKodu("3013", "Ameliyathane Hizmetleri", "department", "onlisans", ("ameliyathane",)),
    "3015": NitelikKodu("3015", "Diyaliz", "department", "onlisans", ("diyaliz",)),
    "3017": NitelikKodu("3017", "Diş Protez Teknolojisi", "department", "onlisans", ("dis protez",)),
    "3019": NitelikKodu("3019", "Eczane Hizmetleri", "department", "onlisans", ("eczane hizmetleri",)),
    "3021": NitelikKodu("3021", "Fizyoterapi (Ön Lisans)", "department", "onlisans", ("fizyoterapi",)),
    "3023": NitelikKodu("3023", "Tıbbi Görüntüleme Teknikleri (Radyoloji)", "department", "onlisans", ("tibbi goruntuleme", "radyoloji")),
    "3025": NitelikKodu("3025", "Tıbbi Laboratuvar Teknikleri", "department", "onlisans", ("tibbi laboratuvar",)),
    "3027": NitelikKodu("3027", "Odyometri", "department", "onlisans", ("odyometri",)),
    "3029": NitelikKodu("3029", "Optisyenlik", "department", "onlisans", ("optisyenlik",)),
    "3031": NitelikKodu("3031", "Ortopedik Protez ve Ortez (Ön Lisans)", "department", "onlisans", ("ortopedik protez", "ortez")),
    "3033": NitelikKodu("3033", "Patoloji Laboratuvar Teknikleri", "department", "onlisans", ("patoloji laboratuvar",)),
    "3035": NitelikKodu("3035", "Radyoterapi", "department", "onlisans", ("radyoterapi",)),
    "3037": NitelikKodu("3037", "Yaşlı Bakımı / Evde Hasta Bakımı", "department", "onlisans", ("yasli bakimi", "evde hasta bakimi")),
    "3039": NitelikKodu("3039", "Çevre Sağlığı (Ön Lisans)", "department", "onlisans", ("cevre sagligi",)),
    "3043": NitelikKodu("3043", "Biyomedikal Cihaz Teknolojisi", "department", "onlisans", ("biyomedikal cihaz",)),
    "3047": NitelikKodu("3047", "Sağlık Kurumları İşletmeciliği", "department", "onlisans", ("saglik kurumlari",)),
    "3053": NitelikKodu("3053", "Laborant ve Veteriner Sağlık", "department", "onlisans", ("laborant ve veteriner",)),
    "3149": NitelikKodu("3149", "Halkla İlişkiler ve Tanıtım (Ön Lisans)", "department", "onlisans", ("halkla iliskiler",)),
    "3155": NitelikKodu("3155", "Turizm ve Otel İşletmeciliği / Aşçılık", "department", "onlisans", ("turizm", "otel isletmeciligi", "ascilik")),
    "3161": NitelikKodu("3161", "Çocuk Gelişimi (Ön Lisans)", "department", "onlisans", ("cocuk gelisimi",)),
    "3163": NitelikKodu("3163", "Büro Yönetimi ve Yönetici Asistanlığı", "department", "onlisans", ("buro yonetimi",)),
    "3167": NitelikKodu("3167", "Bankacılık ve Sigortacılık (Ön Lisans)", "department", "onlisans", ("bankacilik", "sigortacilik")),
    "3171": NitelikKodu("3171", "Dış Ticaret / Lojistik (Ön Lisans)", "department", "onlisans", ("dis ticaret", "lojistik")),
    "3173": NitelikKodu("3173", "Muhasebe ve Vergi Uygulamaları", "department", "onlisans", ("muhasebe",)),
    "3175": NitelikKodu("3175", "Maliye (Ön Lisans)", "department", "onlisans", ("maliye",)),
    "3179": NitelikKodu("3179", "İşletme Yönetimi (Ön Lisans)", "department", "onlisans", ("isletme yonetimi",)),
    "3183": NitelikKodu("3183", "İnsan Kaynakları Yönetimi (Ön Lisans)", "department", "onlisans", ("insan kaynaklari",)),
    "3185": NitelikKodu("3185", "Yerel Yönetimler (Ön Lisans)", "department", "onlisans", ("yerel yonetimler",)),
    "3187": NitelikKodu("3187", "Sosyal Güvenlik / Sosyal Hizmetler (Ön Lisans)", "department", "onlisans", ("sosyal guvenlik", "sosyal hizmetler")),
    "3193": NitelikKodu("3193", "Emlak Yönetimi / Tapu ve Kadastro (Ön Lisans)", "department", "onlisans", ("emlak yonetimi", "tapu ve kadastro")),
    "3225": NitelikKodu("3225", "Harita ve Kadastro (Ön Lisans)", "department", "onlisans", ("harita", "kadastro")),
    "3248": NitelikKodu("3248", "Bilgisayar Operatörlüğü / Bilgisayar Teknolojisi / Web Tasarımı", "department", "onlisans", ("bilgisayar operatorlugu", "bilgisayar teknolojisi", "web tasarimi", "internet ve ag")),
    "3249": NitelikKodu("3249", "Bilgisayar Programcılığı / Bilgi Güvenliği Teknolojisi", "department", "onlisans", ("bilgisayar programciligi", "bilgi guvenligi")),
    "3255": NitelikKodu("3255", "Coğrafi Bilgi Sistemleri (Ön Lisans)", "department", "onlisans", ("cografi bilgi sistemleri",)),
    "3263": NitelikKodu("3263", "Gıda Teknolojisi / Laboratuvar Teknolojisi (Ön Lisans)", "department", "onlisans", ("gida teknolojisi", "laboratuvar teknolojisi")),
    "3271": NitelikKodu("3271", "Kimya Teknolojisi / Çevre Koruma ve Kontrol (Ön Lisans)", "department", "onlisans", ("kimya teknolojisi", "cevre koruma")),
    "3289": NitelikKodu("3289", "Elektrik / Elektrik Enerjisi Üretim, İletim ve Dağıtımı", "department", "onlisans", ("elektrik",)),
    "3290": NitelikKodu("3290", "Elektronik Teknolojisi / Elektronik Haberleşme / Otomasyon", "department", "onlisans", ("elektronik", "otomasyon", "mekatronik")),
    "3293": NitelikKodu("3293", "Makine / Otomotiv Teknolojisi / İklimlendirme (Ön Lisans)", "department", "onlisans", ("makine", "otomotiv", "iklimlendirme", "dogalgaz")),
    "3319": NitelikKodu("3319", "İnşaat Teknolojisi / Yapı Denetimi / Mimari Restorasyon", "department", "onlisans", ("insaat", "yapi denetimi", "mimari restorasyon")),
    "3331": NitelikKodu("3331", "Tarım / Bahçe Tarımı / Ormancılık ve Orman Ürünleri (Ön Lisans)", "department", "onlisans", ("tarim", "ormancilik", "peyzaj")),
    "3341": NitelikKodu("3341", "Radyo ve Televizyon Programcılığı / Fotoğrafçılık / Grafik Tasarımı", "department", "onlisans", ("radyo ve televizyon", "fotografcilik", "grafik tasarimi")),
    "3355": NitelikKodu("3355", "Raylı Sistemler Teknolojisi / Sivil Hava Ulaştırma / Denizcilik", "department", "onlisans", ("rayli sistemler", "sivil hava", "ucak teknolojisi", "gemi")),
    "3366": NitelikKodu("3366", "Özel Güvenlik ve Koruma / Ceza İnfaz ve Güvenlik", "department", "onlisans", ("ozel guvenlik", "ceza infaz")),
    "3385": NitelikKodu("3385", "İş Sağlığı ve Güvenliği (Ön Lisans)", "department", "onlisans", ("is sagligi ve guvenligi",)),
    "3389": NitelikKodu("3389", "Sivil Savunma ve İtfaiyecilik / Acil Durum ve Afet Yönetimi", "department", "onlisans", ("itfaiyecilik", "sivil savunma", "acil durum ve afet")),
    # --- Ortaöğretim / Lise ---
    "2003": NitelikKodu("2003", "Adalet Alanı (Lise)", "department", "lise", ("adalet",)),
    "2011": NitelikKodu("2011", "Büro Yönetimi / Muhasebe ve Finansman Alanı (Lise)", "department", "lise", ("buro yonetimi", "muhasebe")),
    "2023": NitelikKodu("2023", "Bilişim Teknolojileri Alanı (Lise)", "department", "lise", ("bilisim teknolojileri",)),
    "2025": NitelikKodu("2025", "Elektrik-Elektronik Teknolojisi Alanı (Lise)", "department", "lise", ("elektrik", "elektronik")),
    "2029": NitelikKodu("2029", "Harita-Tapu-Kadastro Alanı (Lise)", "department", "lise", ("harita", "tapu", "kadastro")),
    "2033": NitelikKodu("2033", "İnşaat Teknolojisi Alanı (Lise)", "department", "lise", ("insaat",)),
    "2039": NitelikKodu("2039", "Kimya / Gıda / Laboratuvar Hizmetleri Alanı (Lise)", "department", "lise", ("kimya", "gida", "laboratuvar")),
    "2047": NitelikKodu("2047", "Makine / Metal Teknolojisi Alanı (Lise)", "department", "lise", ("makine", "metal")),
    "2053": NitelikKodu("2053", "Mobilya ve İç Mekan Tasarımı Alanı (Lise)", "department", "lise", ("mobilya",)),
    "2061": NitelikKodu("2061", "Motorlu Araçlar Teknolojisi Alanı (Lise)", "department", "lise", ("motorlu araclar",)),
    "2069": NitelikKodu("2069", "Sağlık Hizmetleri / Hemşirelik / ATT / Radyoloji (Lise)", "department", "lise", ("saglik hizmetleri", "hemsire", "acil saglik", "att", "radyoloji", "anestezi")),
    "2073": NitelikKodu("2073", "Tarım / Hayvan Yetiştiriciliği Alanı (Lise)", "department", "lise", ("tarim", "hayvan yetistiriciligi")),
    "2077": NitelikKodu("2077", "Tesisat Teknolojisi ve İklimlendirme Alanı (Lise)", "department", "lise", ("tesisat", "iklimlendirme")),
    "2081": NitelikKodu("2081", "İtfaiyecilik ve Yangın Güvenliği Alanı (Lise)", "department", "lise", ("itfaiyecilik", "yangin guvenligi")),
    "2085": NitelikKodu("2085", "Raylı Sistemler / Uçak Bakım / Denizcilik Alanı (Lise)", "department", "lise", ("rayli sistemler", "ucak bakim", "denizcilik")),
    "2091": NitelikKodu("2091", "Çocuk Gelişimi ve Eğitimi / Konaklama / Yiyecek İçecek (Lise)", "department", "lise", ("cocuk gelisimi", "konaklama", "yiyecek icecek")),
    # --- Özel Şart Kodları ---
    "1101": NitelikKodu("1101", "Cinsiyeti Erkek olmak", "special", "", ("erkek",)),
    "1103": NitelikKodu("1103", "Cinsiyeti Kadın olmak", "special", "", ("kadin",)),
    "6225": NitelikKodu("6225", "M.E.B. onaylı Bilgisayar İşletmeni Sertifikası (veya okulda bilgisayar dersi)", "special", "", ("bilgisayar",)),
    "6506": NitelikKodu("6506", "A2 / A Sınıfı Motosiklet Sürücü Belgesine sahip olmak", "special", "", ("a2", "motosiklet")),
    "6519": NitelikKodu("6519", "C / CE Sınıfı Sürücü Belgesine sahip olmak", "special", "", ("c sinifi", "ce sinifi")),
    "6525": NitelikKodu("6525", "D Sınıfı Sürücü Belgesine sahip olmak", "special", "", ("d sinifi",)),
    "6551": NitelikKodu("6551", "B Sınıfı Sürücü Belgesine sahip olmak", "special", "", ("b sinifi", "ehliyet", "surucu")),
    "6562": NitelikKodu("6562", "SRC Belgesi ve Psikoteknik Değerlendirme Belgesine sahip olmak", "special", "", ("src", "psikoteknik")),
    "7101": NitelikKodu("7101", "Son başvuru tarihi itibarıyla 30 yaşını doldurmamış olmak", "special", "", ("30 yas",)),
    "7113": NitelikKodu("7113", "Son başvuru tarihi itibarıyla 35 yaşını doldurmamış olmak", "special", "", ("35 yas",)),
    "7205": NitelikKodu("7205", "Özel Güvenlik Görevlisi Kimlik Kartına (Silahlı/Silahsız) sahip olmak", "special", "", ("ozel guvenlik", "silahli")),
    "7225": NitelikKodu("7225", "Güvenlik tahkikatının olumlu sonuçlanması", "special", "", ("guvenlik sorusturmasi",)),
    "7257": NitelikKodu("7257", "Seyahate ve arazide çalışmaya uygun olmak", "special", "", ("arazi", "seyahat")),
    "7300": NitelikKodu("7300", "Vardiyalı çalışmaya engel durumu olmamak", "special", "", ("vardiya",)),
    "7302": NitelikKodu("7302", "YDS en az D düzeyi (60+ puan)", "special", "", ("yds", "yabanci dil")),
    "7304": NitelikKodu("7304", "YDS en az C düzeyi (70+ puan)", "special", "", ("yds", "yabanci dil")),
    "7306": NitelikKodu("7306", "YDS en az B düzeyi (80+ puan)", "special", "", ("yds", "yabanci dil")),
    "7308": NitelikKodu("7308", "YDS en az A düzeyi (90+ puan)", "special", "", ("yds", "yabanci dil")),
    "7322": NitelikKodu("7322", "Boy ve kilo şartını taşımak", "special", "", ("boy", "kilo")),
    "7361": NitelikKodu("7361", "Avukatlık ruhsatına sahip olmak", "special", "", ("avukatlik ruhsati",)),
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


def search_osym_codes(
    query: str = "",
    *,
    level: str = "",
    kind: str = "",
) -> list[NitelikKodu]:
    """Search the ÖSYM qualification code dictionary by code, department name, or keyword."""
    q = tr_fold(query or "").strip()
    norm_level = level.strip().lower()
    if norm_level in ("yuksek_lisans", "doktora"):
        norm_level = "lisans"

    tokens = [t for t in q.split() if t]
    exact_code: list[NitelikKodu] = []
    matches: list[NitelikKodu] = []

    for item in sorted(OSYM_NITELIK_KODLARI.values(), key=lambda x: x.code):
        if kind and item.kind != kind:
            continue
        if norm_level and item.education_level != norm_level:
            continue
        if not tokens:
            matches.append(item)
            continue
        if q == item.code:
            exact_code.append(item)
            continue
        haystack = tr_fold(f"{item.code} {item.title} {' '.join(item.keywords)}")
        if all(tok in haystack for tok in tokens):
            matches.append(item)

    return exact_code + matches


def find_codes_for_departments(
    departments: list[str],
    education_level: str = "",
) -> list[NitelikKodu]:
    """Return matching ÖSYM qualification codes (including general 2001/3001/4001) for given departments."""
    norm_level = (education_level or "").strip().lower()
    if norm_level in ("yuksek_lisans", "doktora"):
        norm_level = "lisans"

    found: list[NitelikKodu] = []
    seen: set[str] = set()

    gen_code = {"lise": "2001", "onlisans": "3001", "lisans": "4001"}.get(norm_level)
    if gen_code and gen_code in OSYM_NITELIK_KODLARI:
        found.append(OSYM_NITELIK_KODLARI[gen_code])
        seen.add(gen_code)

    dept_folds = [tr_fold(d) for d in departments if (d or "").strip()]
    if not dept_folds:
        return found

    for item in sorted(OSYM_NITELIK_KODLARI.values(), key=lambda x: x.code):
        if item.code in seen or item.kind != "department":
            continue
        if norm_level and item.education_level and item.education_level != norm_level:
            continue
        if any(
            any(kw in df or df in kw for kw in item.keywords)
            for df in dept_folds
        ):
            seen.add(item.code)
            found.append(item)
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
