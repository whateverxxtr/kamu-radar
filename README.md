# KamuRadar — Türkiye Kamu İlanları Takip & Yerel Ollama AI Masaüstü Uygulaması

**KamuRadar**, Türkiye'deki resmi kamu personel alım portallarını (memur, 4/B sözleşmeli, sürekli/geçici işçi, akademik personel) periyodik olarak tarayan, yerel **Ollama** yapay zeka modeli ile senin profiline uygunluğunu inceleyen ve uygun ilan çıktığında **Linux masaüstü bildirimi** gönderen açık kaynaklı bir Qt6 (`PySide6`) masaüstü uygulamasıdır.

## Özellikler (v0.2.0)

- **Yalnızca Aktif / Başlamamış İlanlar:** Başvuru tarihi geçmiş ilanlar varsayılan olarak otomatik gizlenir ve bildirim atmaz; yalnızca başvurusu devam eden veya henüz başlamamış ilanlar listelenir (kalan gün sayısı ile).
- **7 Resmi Kamu Kaynağı (Hepsi Dahil):**
  - **Kariyer Kapısı (`kariyerkapisi.gov.tr`)** — resmi RSS akışı + detay ve alt pozisyon API'si
  - **T.C. Resmî Gazete (`resmigazete.gov.tr`)** — Çeşitli İlanlar PDF duyuruları + otomatik ihale/imar elemesi
  - **İŞKUR Kamu İş İlanları (`esube.iskur.gov.tr`)** — daimi/geçici kamu işçi ve büro işçisi ilanları
  - **ÖSYM KPSS (`osym.gov.tr`)** — merkezi yerleştirme, tercih kılavuzu ve başvuru duyuruları
  - **YÖK Personel & Akademik (`personel.yok.gov.tr`)** — YÖK personel/akademik duyuruları
  - **SBB Kamu İlan Portalı (`kamuilan.sbb.gov.tr`)** ve **Basın İlan Kurumu (`ilan.gov.tr`)** — Türkiye IP'si ile aktif
- **Türkçe OCR & ÖSYM Nitelik Kodu Çözümleyici:**
  - Taranmış (görsel) PDF ilanlarında `pypdf` boş döndüğünde otomatik `tesseract -l tur` + `pdftoppm` devreye girer.
  - `4001`, `4531`, `3249`, `6225`, `6551`, `7304` gibi ÖSYM KPSS nitelik kodlarını otomatik tespit edip profille eşleştirir ve Ollama bağlamına ekler.
- **Ollama Yapay Zeka, İlanla Sohbet & Evrak Takibi:**
  - Pozisyon bazlı yapısal JSON değerlendirme (`Uygun`, `Kısmen Uygun`, `Uygun Değil`, `İncelenmeli`, 0–100 skor)
  - **"İlana Sor (AI)"** sekmesi: seçili ilan veya 20 sayfalık PDF hakkında yerel Ollama'ya doğrudan soru sor (*"Mülakat var mı?"*, *"Hangi belgeler lazım?"*, *"Maaş katsayısı ne?"*)
  - **Evrak & Takip** sekmesi: otomatik çıkarılan evrak kontrol listesi (tiklenebilir), başvuru aşaması (*Hazırlık → Başvuruldu → Evrak Teslim → Mülakat → Asil/Yedek*) ve kişisel notlar
  - **Son 3 Gün & 1 Gün Hatırlatıcısı:** Favori ve uygun ilanların son başvuru tarihine 3 gün ve 1 gün kala öncelikli COSMIC bildirimi
- **CachyOS COSMIC / Wayland & Mobil Uygulama Hazırlığı:**
  - COSMIC (`cosmic-comp` Wayland + tiling), KDE Plasma ve Hyprland uyumlu koyu tema Qt6 arayüzü, SNI sistem tepsisi ve `QLocalServer` tek-örnek pencere koruması
  - `cosmic-notifications` uyumlu `libnotify` bildirimleri + isteğe bağlı **`ntfy`** telefon bildirimi
  - **`.ics` Takvim (3g/1g alarmlı)** ve **`.csv` (Excel/LibreOffice)** dışa aktarma
  - Mobil uygulama entegrasyonu için yerel **REST API sunucusu (`kamuradar serve`)**

---

## CachyOS COSMIC Kurulumu

### 1. İndir ve Kur

```bash
git clone https://github.com/whateverxxtr/kamu-radar.git
cd kamu-radar
./install_cachyos.sh
```

*(Opsiyonel — taranmış görsel PDF'ler için Türkçe OCR)*:
```bash
sudo pacman -S --needed tesseract tesseract-data-tur poppler
```

### 2. Ollama Kurulumu (henüz kurulu değilse)

```bash
sudo pacman -S --needed ollama   # NVIDIA: ollama-cuda | AMD: ollama-rocm
sudo systemctl enable --now ollama
ollama pull qwen2.5:7b
```

---

## CLI Komutları

```bash
kamuradar                                         # Masaüstü uygulamasını açar
kamuradar gui --minimized                         # Sistem tepsisinde gizli başlatır
kamuradar scan                                    # Aktif ilanları tarar, analiz eder ve bildirim/hatırlatma atar
kamuradar list --eligible                         # Yalnızca aktif + uygun ilanları listeler
kamuradar export --format ics --out ilanlar.ics   # Son başvuru tarihlerini takvime (.ics) aktarır
kamuradar export --format csv --out ilanlar.csv   # İlanları CSV olarak dışa aktarır
kamuradar serve --host 0.0.0.0 --port 8765        # Mobil uygulama için yerel REST API'yi başlatır
kamuradar status                                  # Veritabanı, Ollama ve OCR durumunu gösterir
```
