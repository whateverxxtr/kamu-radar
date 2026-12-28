#!/usr/bin/env bash
set -euo pipefail

PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
APP_HOME="${XDG_DATA_HOME:-$HOME/.local/share}/kamuradar-app"
DATA_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/kamuradar"
BIN_DIR="$HOME/.local/bin"
DESKTOP_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/applications"
ICON_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/icons/hicolor/scalable/apps"
PURGE_DATA=0

for arg in "$@"; do
    [[ "$arg" == "--purge-data" ]] && PURGE_DATA=1
done

echo "==> KamuRadar CachyOS / Arch Linux Temiz Kurulumu"

# 0. Eski sürümü durdur ve tamamen temizle (profil/veritabanı varsayılan olarak korunur)
echo "==> Eski sürüm kontrol ediliyor ve temizleniyor..."
pkill -f "kamuradar-app/.venv/bin/kamuradar" >/dev/null 2>&1 || true
pkill -f "python.*-m kamuradar" >/dev/null 2>&1 || true
sleep 0.4

if command -v pacman >/dev/null 2>&1 && pacman -Qi kamuradar >/dev/null 2>&1; then
    echo "==> Eski pacman kamuradar paketi kaldırılıyor..."
    sudo pacman -Rns --noconfirm kamuradar || true
fi

rm -rf "$APP_HOME"
rm -f "$BIN_DIR/kamuradar" "$DESKTOP_DIR/kamuradar.desktop" "$ICON_DIR/kamuradar.svg"

if [[ "$PURGE_DATA" -eq 1 ]]; then
    echo "==> --purge-data seçildi: eski profil ve veritabanı siliniyor ($DATA_DIR)"
    rm -rf "$DATA_DIR"
else
    echo "==> Profil ve kayıtlı ilan veritabanı korunuyor: $DATA_DIR"
fi

# 1. Sistem bağımlılıklarını kontrol et (CachyOS / COSMIC Wayland uyumlu)
if command -v pacman >/dev/null 2>&1; then
    MISSING=()
    command -v notify-send >/dev/null 2>&1 || MISSING+=(libnotify)
    command -v xdg-open >/dev/null 2>&1 || MISSING+=(xdg-utils)
    command -v python3 >/dev/null 2>&1 || MISSING+=(python)
    if [[ ${#MISSING[@]} -gt 0 ]]; then
        echo "==> Eksik sistem paketleri kuruluyor: ${MISSING[*]}"
        sudo pacman -S --needed --noconfirm "${MISSING[@]}"
    fi
fi

# 2. Temiz izole Python sanal ortamı oluştur ve yeni sürümü kur
echo "==> Yeni sanal ortam kuruluyor: $APP_HOME/.venv"
mkdir -p "$APP_HOME" "$BIN_DIR" "$DESKTOP_DIR" "$ICON_DIR"
python3 -m venv "$APP_HOME/.venv"
"$APP_HOME/.venv/bin/pip" install --upgrade pip >/dev/null
"$APP_HOME/.venv/bin/pip" install --no-cache-dir "$PROJECT_DIR"

# Yüklü sürüm ve git commit bilgisini kaydet (uygulama içi güncelleme kontrolü için)
INSTALLED_COMMIT="$(git -C "$PROJECT_DIR" rev-parse HEAD 2>/dev/null || echo "")"
INSTALLED_VER="$("$APP_HOME/.venv/bin/python" -c "import kamuradar; print(kamuradar.__version__)" 2>/dev/null || echo "")"
"$APP_HOME/.venv/bin/python" - "$APP_HOME/install_meta.json" "$INSTALLED_VER" "$INSTALLED_COMMIT" <<'PY'
import json, sys
from datetime import datetime, timezone
from pathlib import Path
Path(sys.argv[1]).write_text(
    json.dumps(
        {
            "version": sys.argv[2],
            "commit": sys.argv[3],
            "installed_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "repo": "whateverxxtr/kamu-radar",
            "branch": "main",
        },
        ensure_ascii=False,
        indent=2,
    ) + "\n",
    encoding="utf-8",
)
PY

# 3. Başlatıcı komut (.local/bin/kamuradar) — COSMIC Wayland + XWayland otomatik geçişli
cat > "$BIN_DIR/kamuradar" <<EOF
#!/usr/bin/env bash
if [[ -n "\${WAYLAND_DISPLAY:-}" && -z "\${QT_QPA_PLATFORM:-}" ]]; then
    export QT_QPA_PLATFORM="wayland;xcb"
fi
exec "$APP_HOME/.venv/bin/kamuradar" "\$@"
EOF
chmod +x "$BIN_DIR/kamuradar"

# 4. Masaüstü kısayolu ve ikon (COSMIC Launcher & Dock)
cp "$PROJECT_DIR/packaging/kamuradar.svg" "$ICON_DIR/kamuradar.svg"
sed "s|^Exec=kamuradar|Exec=$BIN_DIR/kamuradar|" \
    "$PROJECT_DIR/packaging/kamuradar.desktop" > "$DESKTOP_DIR/kamuradar.desktop"
command -v update-desktop-database >/dev/null 2>&1 && update-desktop-database "$DESKTOP_DIR" || true
command -v gtk-update-icon-cache >/dev/null 2>&1 && gtk-update-icon-cache -f -t "${XDG_DATA_HOME:-$HOME/.local/share}/icons/hicolor" >/dev/null 2>&1 || true

# 5. Ollama ve Türkçe OCR kontrolü
if ! command -v ollama >/dev/null 2>&1; then
    echo ""
    echo "[Not] Ollama yüklü görünmüyor. CachyOS'ta kurmak için:"
    echo "      sudo pacman -S ollama   # NVIDIA için ollama-cuda, AMD için ollama-rocm"
    echo "      sudo systemctl enable --now ollama"
    echo "      ollama pull qwen2.5:7b"
else
    echo "==> Ollama bulundu. Türkçe ilan analizi için önerilen model: ollama pull qwen2.5:7b"
fi

if ! command -v tesseract >/dev/null 2>&1 || ! command -v pdftoppm >/dev/null 2>&1; then
    echo "[Not] Taranmış (görsel) PDF ilanları için opsiyonel Türkçe OCR kurmak istersen:"
    echo "      sudo pacman -S tesseract tesseract-data-tur poppler"
fi

echo ""
echo "Kurulum tamamlandı!"
echo "  Masaüstünden 'KamuRadar' uygulamasını açabilir veya terminalde:"
echo "    $BIN_DIR/kamuradar          # Masaüstü arayüzü"
echo "    $BIN_DIR/kamuradar scan     # Tek seferlik tarama + bildirim"
echo ""
echo "Arka planda saatlik otomatik tarama için uygulama içindeki 'Ayarlar & Ollama'"
echo "sekmesinden 'systemd Zamanlayıcıyı Kur / Güncelle' butonuna tıklaman yeterli."
