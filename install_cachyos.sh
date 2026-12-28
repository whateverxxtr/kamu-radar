#!/usr/bin/env bash
set -euo pipefail

PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
APP_HOME="${XDG_DATA_HOME:-$HOME/.local/share}/kamuradar-app"
DATA_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/kamuradar"
BIN_DIR="$HOME/.local/bin"
DESKTOP_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/applications"
ICON_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/icons/hicolor/scalable/apps"

PURGE_DATA=0
SKIP_OLLAMA=0
SKIP_MODEL=0

for arg in "$@"; do
    case "$arg" in
        --purge-data) PURGE_DATA=1 ;;
        --skip-ollama) SKIP_OLLAMA=1 ;;
        --skip-model) SKIP_MODEL=1 ;;
    esac
done

echo "==> KamuRadar Linux / CachyOS Otomatik Kurulumu"

# 0. Eski sürümü durdur ve temizle (profil ve ilan veritabanı varsayılan olarak korunur)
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

# 1. Gerekli tüm Linux sistem paketlerini otomatik kur (Wayland/XCB, bildirim, Türkçe OCR, PDF, Ollama)
install_arch_packages() {
    local want=(
        python
        git
        curl
        libnotify
        xdg-utils
        qt6-wayland
        xcb-util-cursor
        tesseract
        tesseract-data-tur
        poppler
    )

    if [[ "$SKIP_OLLAMA" -eq 0 ]] && ! command -v ollama >/dev/null 2>&1; then
        local gpu_info=""
        gpu_info="$(lspci 2>/dev/null | grep -iE 'vga|3d|display' || true)"
        if { [[ -e /dev/nvidia0 ]] || echo "$gpu_info" | grep -qi 'nvidia'; } && pacman -Si ollama-cuda >/dev/null 2>&1; then
            echo "==> NVIDIA GPU algılandı: ollama-cuda kurulacak."
            want+=(ollama-cuda)
        elif echo "$gpu_info" | grep -qiE 'amd|radeon|ati' && pacman -Si ollama-rocm >/dev/null 2>&1; then
            echo "==> AMD GPU algılandı: ollama-rocm kurulacak."
            want+=(ollama-rocm)
        elif pacman -Si ollama >/dev/null 2>&1; then
            want+=(ollama)
        fi
    fi

    local missing=()
    local pkg
    for pkg in "${want[@]}"; do
        if ! pacman -Qi "$pkg" >/dev/null 2>&1; then
            if pacman -Si "$pkg" >/dev/null 2>&1; then
                missing+=("$pkg")
            fi
        fi
    done

    if [[ ${#missing[@]} -gt 0 ]]; then
        echo "==> Gerekli CachyOS / Arch paketleri kuruluyor: ${missing[*]}"
        sudo pacman -S --needed --noconfirm "${missing[@]}"
    else
        echo "==> Tüm gerekli CachyOS / Arch sistem paketleri zaten kurulu."
    fi
}

install_debian_packages() {
    local want=(
        python3
        python3-venv
        python3-pip
        git
        curl
        libnotify-bin
        xdg-utils
        libxcb-cursor0
        libegl1
        libgl1
        tesseract-ocr
        tesseract-ocr-tur
        poppler-utils
    )
    local missing=()
    local pkg
    for pkg in "${want[@]}"; do
        dpkg -s "$pkg" >/dev/null 2>&1 || missing+=("$pkg")
    done
    if [[ ${#missing[@]} -gt 0 ]]; then
        echo "==> Gerekli Debian / Ubuntu paketleri kuruluyor: ${missing[*]}"
        sudo apt-get update -qq
        sudo apt-get install -y "${missing[@]}"
    else
        echo "==> Tüm gerekli Debian / Ubuntu paketleri zaten kurulu."
    fi
}

install_fedora_packages() {
    local want=(
        python3
        python3-pip
        git
        curl
        libnotify
        xdg-utils
        xcb-util-cursor
        qt6-qtwayland
        tesseract
        tesseract-langpack-tur
        poppler-utils
    )
    local missing=()
    local pkg
    for pkg in "${want[@]}"; do
        rpm -q "$pkg" >/dev/null 2>&1 || missing+=("$pkg")
    done
    if [[ ${#missing[@]} -gt 0 ]]; then
        echo "==> Gerekli Fedora paketleri kuruluyor: ${missing[*]}"
        sudo dnf install -y "${missing[@]}"
    else
        echo "==> Tüm gerekli Fedora paketleri zaten kurulu."
    fi
}

install_opensuse_packages() {
    local want=(
        python3
        python3-pip
        git
        curl
        libnotify-tools
        xdg-utils
        libxcb-cursor0
        tesseract-ocr
        tesseract-ocr-traineddata-turkish
        poppler-tools
    )
    echo "==> Gerekli openSUSE paketleri kontrol ediliyor ve kuruluyor..."
    sudo zypper --non-interactive install --no-recommends "${want[@]}" || true
}

if command -v pacman >/dev/null 2>&1; then
    install_arch_packages
elif command -v apt-get >/dev/null 2>&1; then
    install_debian_packages
elif command -v dnf >/dev/null 2>&1; then
    install_fedora_packages
elif command -v zypper >/dev/null 2>&1; then
    install_opensuse_packages
else
    echo "[Uyarı] Bilinen bir paket yöneticisi (pacman/apt/dnf/zypper) bulunamadı; Python 3, tesseract ve poppler manuel kurulu olmalıdır."
fi

# Non-Arch dağıtımlarda (veya pacman deposunda yoksa) Ollama eksikse resmi kurucu ile kur
if [[ "$SKIP_OLLAMA" -eq 0 ]] && ! command -v ollama >/dev/null 2>&1; then
    if command -v curl >/dev/null 2>&1; then
        echo "==> Ollama kurulu değil; resmi Ollama Linux kurucusu çalıştırılıyor..."
        curl -fsSL https://ollama.com/install.sh | sh || echo "[Uyarı] Ollama otomatik kurulamadı, daha sonra manuel kurabilirsiniz."
    fi
fi

# 2. Temiz izole Python sanal ortamı oluştur ve KamuRadar'ı kur
echo "==> İzole Python sanal ortamı kuruluyor: $APP_HOME/.venv"
mkdir -p "$APP_HOME" "$BIN_DIR" "$DESKTOP_DIR" "$ICON_DIR"
python3 -m venv "$APP_HOME/.venv"
"$APP_HOME/.venv/bin/pip" install --upgrade pip >/dev/null
"$APP_HOME/.venv/bin/pip" install --no-cache-dir "$PROJECT_DIR"

# Yüklü sürüm ve git commit bilgisini kaydet (uygulama içi tek tıkla güncelleme için)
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

# 5. Ollama servisini başlat ve hiç model yoksa ilk Türkçe modeli indir
if [[ "$SKIP_OLLAMA" -eq 0 ]] && command -v ollama >/dev/null 2>&1; then
    if command -v systemctl >/dev/null 2>&1 && systemctl list-unit-files ollama.service >/dev/null 2>&1; then
        if ! systemctl is-active --quiet ollama.service 2>/dev/null; then
            echo "==> Ollama servisi etkinleştiriliyor ve başlatılıyor..."
            sudo systemctl enable --now ollama.service || true
        fi
    fi

    # Ollama API'nin hazır olmasını kısa süre bekle
    for _ in 1 2 3 4 5 6; do
        ollama list >/dev/null 2>&1 && break
        sleep 1
    done

    if [[ "$SKIP_MODEL" -eq 0 ]] && ollama list >/dev/null 2>&1; then
        if ollama list 2>/dev/null | tail -n +2 | grep -q '[^[:space:]]'; then
            echo "==> Ollama'da yüklü model bulundu; mevcut modelin kullanılacak."
        else
            MEM_GB="$(awk '/MemTotal:/ {printf "%d", $2/1024/1024}' /proc/meminfo 2>/dev/null || echo 8)"
            if [[ -n "${KAMURADAR_MODEL:-}" ]]; then
                TARGET_MODEL="$KAMURADAR_MODEL"
            elif [[ "$MEM_GB" -ge 14 ]]; then
                TARGET_MODEL="qwen3.5:9b"
            else
                TARGET_MODEL="qwen2.5:7b"
            fi
            echo "==> Ollama'da model yok; Türkçe ilan analizi için '$TARGET_MODEL' indiriliyor..."
            if ! ollama pull "$TARGET_MODEL"; then
                if [[ "$TARGET_MODEL" != "qwen2.5:7b" ]]; then
                    echo "==> Alternatif model 'qwen2.5:7b' indiriliyor..."
                    ollama pull qwen2.5:7b || true
                fi
            fi
        fi
    fi
fi

echo ""
echo "Kurulum tamamlandı! (KamuRadar v${INSTALLED_VER})"
echo "  • Sistem paketleri (Wayland, bildirim, Türkçe OCR, PDF) ve Ollama hazırlandı."
echo "  • Masaüstünden 'KamuRadar' uygulamasını açabilirsin."
if [[ ":$PATH:" != *":$BIN_DIR:"* ]]; then
    echo "  • [Not] Terminalde doğrudan 'kamuradar' yazabilmek için ~/.local/bin yolunu PATH'e ekleyebilirsin."
fi
echo "  • Bundan sonraki güncellemeler için uygulama içindeki yeşil '↑ Güncelleme Var' tuşuna tıklaman yeterli!"
