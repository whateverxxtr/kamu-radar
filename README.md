# KamuRadar — Türkiye Kamu İlanları Takip & Yerel Ollama AI Masaüstü Uygulaması

**KamuRadar**, Türkiye'deki resmi kamu personel alım portallarını (memur, 4/B sözleşmeli, sürekli/geçici işçi, akademik personel) periyodik olarak tarayan, yerel **Ollama** yapay zeka modeli ile senin profiline uygunluğunu inceleyen ve uygun ilan çıktığında **Linux masaüstü bildirimi** gönderen açık kaynaklı bir Qt6 (`PySide6`) masaüstü uygulamasıdır.

## Özellikler (v0.7.0)

- **Fotoğraf / Taranmış PDF & Görsel İlanlar İçin Sayfa Bazlı OCR + Ollama Vision Yedeği:** Sadece ilk sayfası metin olup kalan sayfaları fotoğraf tablo olan karma PDF'lerde her sayfa ayrı ayrı taranır (`pdftoppm -gray -r 240`, Ghostscript veya `poppler` kurulu olmasa bile `pypdf` gömülü resim çıkarımı + `tesseract -l tur+eng` + yerel Ollama Vision yedeği). Mevcut `Metin Eksik` ilanlar için **`PDF / OCR Tekrar Oku`** butonuyla tek tıkla yeniden çekip analiz et.
- **Tam Metin / PDF İçinde `Ctrl+F` Arama:** Çekilen ilan veya 30 sayfalık PDF metninde `Ctrl+F` ile Türkçe karakter uyumlu (`muhendis` → `MÜHENDİSLİĞİ`) anlık arama yap, tüm eşleşmeleri renkli vurgula ve `Enter` / `Shift+Enter` (`F3`) ile eşleşmeler arasında atla.
- **Düzeltme / Ek Süre İlanlarını Geçmiş ve Aktif İlanlarla Birleştirme:** Düzeltme, zeyilname veya süre uzatımı ilanları tarama sırasında eşleşen geçmiş veya aktif asıl ilanla otomatik birleştirilir (son başvuru uzatıldıysa geçmiş ilan otomatik canlanır ve birleşik metin yeniden analiz edilir). Ayrıca **`Birleştir`** butonuyla dilediğin düzeltmeyi geçmiş/aktif herhangi bir ilanla manuel de birleştirebilirsin.
- **Türkiye Mezuniyet Bölümleri Kataloğu & Listeden Seçerek Ekleme (510 Bölüm):** `Profilim` sekmesinde tüm Lise, Ön Lisans (MYO) ve Lisans bölümlerinden aranabilir açılır liste veya çoklu seçim penceresi (`Tüm Bölümler...`) ile seçip ekle; seçtiğin bölümlere karşılık gelen ÖSYM KPSS nitelik kodları canlı olarak önizlenir.
- **Kapsamlı ÖSYM KPSS Nitelik Kodu Sözlüğü (182 Resmi Kod):** Hem `Kamu İlanları` hem `Profilim` sekmesinden açılan sözlükte ister kod (`4531`, `3249`, `4001`, `6225`), ister bölüm/şart adıyla ara; tek tıkla kodu kopyala, ilanlarda filtrele veya bölümü profiline ekle.
- **12 Resmi Kamu Kaynağı (Hepsi Dahil):**
  - **TÜBİTAK Kariyer (`kariyer.tubitak.gov.tr`)** — AR-GE araştırmacı, uzman ve teknisyen ilanları + duyuru takibi
  - **Sağlık Bakanlığı YHGM (`yhgm.saglik.gov.tr`)** — sözleşmeli sağlık personeli, sürekli işçi, müfettiş ve PDF duyuruları
  - **MSB Personel Temin / PERTEM (`personeltemin.msb.gov.tr`)** — memur, işçi, subay/astsubay temin ilanları ve PDF kılavuzları
  - **Kariyer Kapısı (`kariyerkapisi.gov.tr`)** — resmi RSS akışı + detay ve alt pozisyon API'si
  - **T.C. Resmî Gazete (`resmigazete.gov.tr`)** — Çeşitli İlanlar PDF duyuruları + otomatik ihale/imar elemesi
  - **İŞKUR Kamu İş İlanları (`esube.iskur.gov.tr`)** — daimi/geçici kamu işçi ve büro işçisi ilanları
  - **ÖSYM KPSS (`osym.gov.tr`)** — merkezi yerleştirme, tercih kılavuzu ve başvuru duyuruları
  - **YÖK Personel & Akademik (`personel.yok.gov.tr` + `yok.gov.tr`)** — akademik kadro, sözlü sınav ve yedek duyuruları
  - **ÇŞİDB Yerel Yönetimler (`yerelyonetimler.csb.gov.tr`)** — belediye memur, zabıta, itfaiye ve mühendis alımları
  - **Adalet Bakanlığı PGM (`pgm.adalet.gov.tr`)** — sözleşmeli mühendis, bilişim, zabıt katibi ve mülakat/sonuç duyuruları
  - **SBB Kamu İlan Portalı (`kamuilan.sbb.gov.tr`)** ve **Basın İlan Kurumu (`ilan.gov.tr`)** — doğrudan PDF/OCR destekli
- **Tek Bakışta Kadro Özet Rozetleri:** Her ilanın karar raporunda, bildirimlerinde, karşılaştırma tablosunda ve mobil PWA'da **Mülakat (Yok / Var)**, **Kontenjan**, **Başvuru Kanalı** (Kariyer Kapısı / İŞKUR / ÖSYM / Şahsen) ve **Kadro/Sözleşme Tipi** (4/B, 657 Kadrolu, 4/D Sürekli İşçi, 375 KHK Bilişim, Akademik) renkli rozetler olarak otomatik çıkarılır.
- **Karşılaştırma Matrisi & Aylık Başvuru Takvimi Sekmesi:** Başvurabileceğin ve favorilediğin ilanları mülakat, kontenjan, KPSS, evrak durumu ve kalan güne göre yan yana kıyasla; interaktif aylık takvimde kapanış günlerini renk kodlu gör ve `.ics` olarak dışa aktar.
- **KPSS / Mezuniyet PDF'inden Otomatik Profil Doldurma + Çoklu Profil:** ÖSYM KPSS/ALES/YDS sonuç PDF'ini veya e-Devlet Mezuniyet Belgesi PDF'ini tek tıkla seç (veya sürükleyip bırak) — puanların, bölümün, eğitim düzeyin ve doğum yılın otomatik dolsun. Birden fazla profil oluşturup tek tıkla geçiş yap.
- **Düzeltme / Ek Süre / Mülakat & Sonuç Takip Uyarıları:** Favori veya başvurduğun ilanlarla ilgili yeni bir süre uzatımı, düzeltme, iptal, sözlü sınav veya sonuç listesi yayınlandığında otomatik eşleştirilir, ana pencerede sarı uyarı bandında ve `Evrak & Takip` sekmesinde gösterilir, anında bildirim atılır.
- **Mobil Web Uygulaması (PWA) & Uygulama İçi Canlı Sunucu:** Ayarlar'dan tek tıkla Mobil Web Sunucusunu başlat, aynı Wi-Fi veya Tailscale ağındaki telefondan açıp **Ana Ekrana Ekle** diyerek ilanları, evrak listesini ve AI sohbeti telefonundan yönet.
- **Telegram Bot, Discord Webhook, ntfy ve COSMIC Masaüstü Bildirimleri:** Masaüstü `libnotify` bildirimlerine ek olarak Telegram Bot, Discord Webhook ve `ntfy` kanallarına zengin formatlı uyarılar ve tek tıkla çoklu kanal testi.
- **Tek Tıkla Uygulama İçi Güncelleme (`↑ Güncelleme Var`):** GitHub'dan yeni sürümleri ve `main` commit'lerini otomatik algılar; profilini ve veritabanını koruyarak tek tıkla güncelleyip yeniden başlatır.
- **Kesin İkili Uygunluk (Yüzdelik Skor / "Kısmen Uygun" Yok):** 7 zorunlu şart kapısı + Python sert doğrulamalı yerel Ollama (`qwen3.5:9b`, `qwen3:8b`, `qwen2.5:7b` vb. otomatik seçim + `think: false`) ile yalnızca **✓ Başvurabilirsin**, **✕ Uygun Değil** veya **? Metin Eksik** kararı verir.
- **Türkçe OCR & Evrak/Sohbet Takibi:** Taranmış PDF'lerde otomatik `tesseract -l tur`, tiklenebilir evrak kontrol listesi, **İlana Sor (AI)** sohbeti ve 3g/1g son başvuru hatırlatıcısı.

---

## Linux / CachyOS COSMIC Tek Komutla Kurulum

Kurulum scripti (**CachyOS / Arch**, **Ubuntu / Debian**, **Fedora**, **openSUSE** destekli) eski sürümü temizler, gerekli tüm Linux paketlerini (`qt6-wayland`, `xcb-util-cursor`, `libnotify`, `xdg-utils`, Türkçe PDF OCR için `tesseract` + `tesseract-data-tur` + `poppler` ve GPU algılamalı `ollama` + servis + ilk Türkçe Qwen modeli) **otomatik kurar** ve profil/veritabanını korur:

```bash
rm -rf ~/kamu-radar && git clone https://github.com/whateverxxtr/kamu-radar.git ~/kamu-radar && cd ~/kamu-radar && ./install.sh
```
*(Eski CachyOS kısayolu `./install_cachyos.sh` da aynı şekilde çalışır. Ollama'yı atlamak için `--skip-ollama`, veritabanını sıfırlamak için `--purge-data` kullanabilirsin. İlk kurulumdan sonraki tüm güncellemeler için uygulama içindeki yeşil **`↑ Güncelleme Var`** tuşuna tek tık yeterlidir!)*

---

## CLI Komutları

```bash
kamuradar                                         # Masaüstü uygulamasını açar
kamuradar gui --minimized                         # Sistem tepsisinde gizli başlatır
kamuradar update                                  # GitHub'dan son sürümü indirir ve hızlıca günceller
kamuradar update --check                          # Yalnızca yeni güncelleme olup olmadığını kontrol eder
kamuradar scan                                    # Aktif ilanları tarar, analiz eder ve bildirim/hatırlatma atar
kamuradar list --eligible                         # Yalnızca aktif + uygun ilanları listeler
kamuradar export --format ics --out ilanlar.ics   # Son başvuru tarihlerini takvime (.ics) aktarır
kamuradar export --format csv --out ilanlar.csv   # İlanları CSV olarak dışa aktarır
kamuradar serve --host 0.0.0.0 --port 8765        # Mobil uygulama için yerel REST API'yi başlatır
kamuradar status                                  # Sürüm, veritabanı, Ollama ve OCR durumunu gösterir
```
