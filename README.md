# KamuRadar — Türkiye Kamu İlanları Takip & Yerel Ollama AI Masaüstü Uygulaması

**KamuRadar**, Türkiye'deki resmi kamu personel alım portallarını (memur, 4/B sözleşmeli, sürekli/geçici işçi, akademik personel) periyodik olarak tarayan, yerel **Ollama** yapay zeka modeli ile senin profiline uygunluğunu inceleyen ve uygun ilan çıktığında **Linux masaüstü bildirimi** gönderen açık kaynaklı bir Qt6 (`PySide6`) masaüstü uygulamasıdır.

## Özellikler (v0.4.0)

- **Tek Tıkla Uygulama İçi & CLI Güncelleme (`kamuradar update`):**
  - Açılışta GitHub'dan hem yeni sürümleri hem de `main` dalındaki geliştirme commit'lerini otomatik kontrol eder; güncelleme varsa üstte **Şimdi Güncelle** şeridi açılır.
  - Mevcut sanal ortamı (`~/.local/share/kamuradar-app/.venv`) bozmadan ve PySide6'yı tekrar indirmeden saniyeler içinde yalnızca KamuRadar paketini günceller; **profilini ve kayıtlı ilan veritabanını korur**, ardından tek tıkla uygulamayı yeniden başlatır.
  - Terminalden `kamuradar update` veya `kamuradar update --check` ile de kullanılabilir.
- **Kesin İkili Uygunluk (Yüzdelik Skor / "Kısmen Uygun" Yok):**
  - Saçma `%70 uygun` veya `Kısmen Uygun` tahminleri tamamen kaldırıldı. Her ilan için kesin karar verilir: **✓ Başvurabilirsin**, **✕ Uygun Değil** veya detay metni siteden çekilemediyse **? Metin Eksik**.
  - **7 Zorunlu Şart Kapısı (Hepsi Sağlanmazsa Otomatik Ret):** Eğitim Düzeyi (`KPSSP94` lise / `KPSSP93` önlisans / `KPSSP3` lisans kesin ayrımı), Mezuniyet Bölümü / ÖSYM Nitelik Kodu (`4001`/`3001`/`2001` genel mezuniyet hariç bölüm metinde yoksa anında ret), KPSS Türü ve Taban Puanı, Yaş Sınırı, YDS/ALES, Özel Şartlar (Engelli/EKPSS ve Eski Hükümlü/TMY kotası varsayılan kapalı) ve Şehir Tercihi.
  - **Python Tarafında Sert Doğrulama + İlandan Kanıt:** Yerel Ollama `temperature=0.0` ile pozisyon bazlı 7 boolean şartı ve ilandan birebir kanıt alıntısını döndürür; tek bir şart bile `false` ise veya eşleşen pozisyon boşsa Python katmanı kararı zorla `Uygun Değil` yapar.
  - **Sadece Başvurabileceklerim Filtresi & Bildirimi:** Tek tıkla yalnızca gerçekten başvurabileceğin ilanları süz; masaüstü ve `ntfy` bildirimleri yalnızca **✓ Başvurabilirsin** kararı çıkan aktif ilanlar için gider.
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
  - **"İlana Sor (AI)"** sekmesi: seçili ilan veya 20 sayfalık PDF hakkında yerel Ollama'ya doğrudan soru sor (*"Mülakat var mı?"*, *"Hangi belgeler lazım?"*, *"Maaş katsayısı ne?"*)
  - **Evrak & Takip** sekmesi: otomatik çıkarılan evrak kontrol listesi (tiklenebilir), başvuru aşaması (*Hazırlık → Başvuruldu → Evrak Teslim → Mülakat → Asil/Yedek*) ve kişisel notlar
  - **Son 3 Gün & 1 Gün Hatırlatıcısı:** Favori ve uygun ilanların son başvuru tarihine 3 gün ve 1 gün kala öncelikli COSMIC bildirimi
- **CachyOS COSMIC / Wayland & Mobil Uygulama Hazırlığı:**
  - COSMIC (`cosmic-comp` Wayland + tiling), KDE Plasma ve Hyprland uyumlu koyu tema Qt6 arayüzü, SNI sistem tepsisi ve `QLocalServer` tek-örnek pencere koruması
  - `cosmic-notifications` uyumlu `libnotify` bildirimleri + isteğe bağlı **`ntfy`** telefon bildirimi
  - **`.ics` Takvim (3g/1g alarmlı)** ve **`.csv` (Excel/LibreOffice)** dışa aktarma
  - Mobil uygulama entegrasyonu için yerel **REST API sunucusu (`kamuradar serve`)**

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
