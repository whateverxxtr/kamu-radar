# KamuRadar — Türkiye Kamu İlanları Takip & Yerel Ollama AI Masaüstü Uygulaması

**KamuRadar**, Türkiye'deki resmi kamu personel alım portallarını (memur, 4/B sözleşmeli, sürekli/geçici işçi, akademik personel) periyodik olarak tarayan, yerel **Ollama** yapay zeka modeli ile senin profiline uygunluğunu inceleyen ve uygun ilan çıktığında **Linux masaüstü bildirimi** gönderen açık kaynaklı bir Qt6 (`PySide6`) masaüstü uygulamasıdır.

## Özellikler

- **Resmi Kaynaklar (Hepsi Dahil):**
  - **Kariyer Kapısı (`kariyerkapisi.gov.tr`)** — resmi RSS akışı + detay ve alt pozisyon API'si (kontenjan ve şehir bilgisiyle)
  - **T.C. Resmî Gazete (`resmigazete.gov.tr`)** — Çeşitli İlanlar bölümündeki kamu personel/akademik PDF duyurularını otomatik indirir, metne çevirir ve ihale/imar gibi alakasız ilanları eler
  - **SBB Kamu İlan Portalı (`kamuilan.sbb.gov.tr`)** — Türkiye IP'sinden memur, sözleşmeli, akademik ve işçi ilanlarının tamamı
  - **Basın İlan Kurumu (`ilan.gov.tr`)** — Kamu ve akademik personel kategorisi
- **Hibrit Uygunluk Analizi (Ön Eleme + Yerel Ollama):**
  - Türkçe duyarlı (`İ`/`ı`) ön eleme motoru: kadro türü, hariç tutulan kelimeler, mezuniyet bölümü, KPSS puan türü/tabanı, yaş ve şehir kontrolü
  - Uzun PDF ilanlarında profille ilgili paragrafları öne çıkaran akıllı bağlam kırpıcı
  - Yerel **Ollama** modeli ile pozisyon bazlı yapısal JSON değerlendirme (`Uygun`, `Kısmen Uygun`, `Uygun Değil`, `İncelenmeli`, 0–100 skor, uyan/eksik şartlar)
  - Ollama kapalıysa ön eleme ile kesintisiz çalışır; Ollama açıldığında bekleyen ilanları otomatik derin analize yükseltir
- **CachyOS COSMIC / Wayland Masaüstü Entegrasyonu:**
  - COSMIC (`cosmic-comp` Wayland + otomatik döşeme/tiling), KDE Plasma ve Hyprland uyumlu koyu tema Qt6 (`PySide6`) arayüzü ve StatusNotifier (SNI) sistem tepsisi
  - Tek örnek (`QLocalServer`) pencere yönetimi: sistem tepsisinde gizliyken COSMIC Launcher/Dock’tan tekrar açtığında mevcut pencereyi öne getirir
  - `cosmic-notifications` uyumlu `libnotify` (`notify-send`, `desktop-entry:kamuradar`) masaüstü bildirimleri (aynı ilanı tekrar bildirmez)
  - Uygulama içinden tek tıkla kurulabilen `systemd --user` arka plan tarama zamanlayıcısı (uygulama tamamen kapalıyken bile saatlik tarama yapar)

---

## CachyOS / Arch Linux Kurulumu

### 1. Ollama Kurulumu (henüz kurulu değilse)

```bash
# GPU'na göre birini seç:
sudo pacman -S ollama          # CPU
sudo pacman -S ollama-cuda     # NVIDIA GPU
sudo pacman -S ollama-rocm     # AMD GPU

sudo systemctl enable --now ollama
ollama pull qwen2.5:7b         # Türkçe kamu ilanları için önerilen dengeli model
# Daha yüksek doğruluk (güçlü GPU/RAM varsa): ollama pull qwen2.5:14b
```

### 2. KamuRadar Kurulumu

**Yöntem A — Tek Komut Betik (Önerilen):**
```bash
chmod +x install_cachyos.sh
./install_cachyos.sh
```

**Yöntem B — Native Arch/CachyOS Paketi (`PKGBUILD`):**
```bash
cd packaging
makepkg -si
```

**Yöntem C — Geliştirme Ortamında Doğrudan Çalıştırma:**
```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
kamuradar
```

---

## CLI Komutları (Arka Plan & Otomasyon)

```bash
kamuradar                  # Masaüstü uygulamasını açar
kamuradar gui --minimized  # Sistem tepsisinde gizli başlatır
kamuradar scan             # İlanları tarar, Ollama ile analiz eder ve PC bildirimi atar
kamuradar list --eligible  # Yalnızca uygun / kısmen uygun ilanları listeler
kamuradar status           # Veritabanı ve Ollama durumunu gösterir
```

Veritabanı ve ayarlar XDG standardına uygun olarak `~/.local/share/kamuradar/kamuradar.db` dosyasında tutulur. İleride ayrı bir mobil uygulama geliştirdiğinizde aynı çekirdek (`kamuradar.core`, `kamuradar.scrapers`, `kamuradar.analyzer`) doğrudan yeniden kullanılabilir.
