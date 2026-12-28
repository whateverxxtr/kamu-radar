"""Self-update service for KamuRadar (GitHub version & main-branch commit tracking + fast venv upgrade)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
from typing import Any, Callable

import httpx

import kamuradar
from kamuradar import __version__
from kamuradar.core.paths import get_app_home, get_data_dir

REPO_OWNER = "whateverxxtr"
REPO_NAME = "kamu-radar"
DEFAULT_BRANCH = "main"

GITHUB_REPO_URL = f"https://github.com/{REPO_OWNER}/{REPO_NAME}"
GITHUB_COMMIT_API = f"https://api.github.com/repos/{REPO_OWNER}/{REPO_NAME}/commits/{DEFAULT_BRANCH}"
GITHUB_RAW_INIT_URL = (
    f"https://raw.githubusercontent.com/{REPO_OWNER}/{REPO_NAME}/{DEFAULT_BRANCH}/src/kamuradar/__init__.py"
)
GITHUB_TARBALL_URL = f"https://github.com/{REPO_OWNER}/{REPO_NAME}/archive/refs/heads/{DEFAULT_BRANCH}.tar.gz"

_VERSION_RE = re.compile(r'__version__\s*=\s*["\']([^"\']+)["\']')
ProgressCallback = Callable[[str], None]

_LAST_COMMIT_ETAG: str = ""
_LAST_COMMIT_DATA: dict[str, Any] | None = None


@dataclass
class UpdateCheckResult:
    current_version: str
    remote_version: str = ""
    current_commit: str = ""
    remote_commit: str = ""
    commit_message: str = ""
    commit_date: str = ""
    release_url: str = GITHUB_REPO_URL
    update_available: bool = False
    error: str = ""

    @property
    def short_current_commit(self) -> str:
        return self.current_commit[:7] if self.current_commit else ""

    @property
    def short_remote_commit(self) -> str:
        return self.remote_commit[:7] if self.remote_commit else ""


@dataclass
class UpdateApplyResult:
    ok: bool
    old_version: str
    new_version: str = ""
    new_commit: str = ""
    message: str = ""
    restart_required: bool = False


def parse_version(ver: str) -> tuple[int, ...]:
    """Parse a semantic version string like '0.4.0' or 'v0.4.1' into an integer tuple."""
    cleaned = (ver or "").strip().lstrip("vV")
    nums = [int(p) for p in re.findall(r"\d+", cleaned)]
    return tuple(nums) if nums else (0,)


def _find_local_git_repo() -> Path | None:
    """Return local git repository root if kamuradar is running directly from a git checkout."""
    try:
        pkg_file = Path(kamuradar.__file__).resolve()
        # Layout: <repo>/src/kamuradar/__init__.py
        for parent in pkg_file.parents:
            if (parent / ".git").exists() and (parent / "pyproject.toml").exists():
                return parent
    except Exception:
        pass
    return None


def _read_git_head(repo_dir: Path) -> str:
    try:
        proc = subprocess.run(
            ["git", "-C", str(repo_dir), "rev-parse", "HEAD"],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
        if proc.returncode == 0:
            return proc.stdout.strip()
    except Exception:
        pass
    return ""


def get_meta_path() -> Path:
    app_home = get_app_home()
    if app_home.exists():
        return app_home / "install_meta.json"
    return get_data_dir() / "install_meta.json"


def get_installed_meta() -> dict[str, Any]:
    """Read local installation metadata (version + commit SHA)."""
    meta: dict[str, Any] = {
        "version": __version__,
        "commit": "",
        "installed_at": "",
        "repo": f"{REPO_OWNER}/{REPO_NAME}",
        "branch": DEFAULT_BRANCH,
    }
    for candidate in (get_app_home() / "install_meta.json", get_data_dir() / "install_meta.json"):
        if candidate.exists():
            try:
                loaded = json.loads(candidate.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    meta.update(loaded)
                    break
            except Exception:
                pass

    # If running directly from an editable git checkout, prefer live HEAD SHA
    repo_dir = _find_local_git_repo()
    if repo_dir is not None:
        head_sha = _read_git_head(repo_dir)
        if head_sha:
            meta["commit"] = head_sha
            meta["install_mode"] = "git-editable"
    meta["version"] = __version__
    return meta


def save_installed_meta(version: str, commit: str, *, meta_path: Path | None = None) -> Path:
    target = meta_path or get_meta_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "version": version or __version__,
        "commit": commit or "",
        "installed_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "repo": f"{REPO_OWNER}/{REPO_NAME}",
        "branch": DEFAULT_BRANCH,
    }
    target.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return target


def _git_ls_remote_head(timeout: float = 10.0) -> str:
    """Fallback commit lookup using `git ls-remote` (immune to GitHub REST API rate limits)."""
    if not shutil.which("git"):
        return ""
    try:
        proc = subprocess.run(
            ["git", "ls-remote", f"{GITHUB_REPO_URL}.git", f"refs/heads/{DEFAULT_BRANCH}"],
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
        if proc.returncode == 0 and proc.stdout.strip():
            return proc.stdout.strip().split()[0]
    except Exception:
        pass
    return ""


def check_for_updates(timeout: float = 10.0) -> UpdateCheckResult:
    """Check GitHub main branch for a newer semantic version or newer commit (ETag cached)."""
    global _LAST_COMMIT_ETAG, _LAST_COMMIT_DATA

    meta = get_installed_meta()
    cur_ver = __version__
    cur_commit = str(meta.get("commit") or "").strip()

    remote_ver = ""
    remote_commit = ""
    commit_msg = ""
    commit_date = ""
    release_url = GITHUB_REPO_URL

    headers = {
        "User-Agent": f"KamuRadar/{cur_ver}",
        "Accept": "application/vnd.github+json",
    }

    try:
        with httpx.Client(timeout=timeout, follow_redirects=True, headers=headers) as client:
            # 1. Fetch remote __version__ from raw __init__.py (no REST API rate limit)
            try:
                r_init = client.get(GITHUB_RAW_INIT_URL)
                if r_init.status_code == 200:
                    m = _VERSION_RE.search(r_init.text)
                    if m:
                        remote_ver = m.group(1).strip()
            except Exception:
                pass

            # 2. Fetch latest commit metadata using conditional ETag (304 costs 0 GitHub quota!)
            commit_headers: dict[str, str] = {}
            if _LAST_COMMIT_ETAG and _LAST_COMMIT_DATA is not None:
                commit_headers["If-None-Match"] = _LAST_COMMIT_ETAG

            r_commit = (
                client.get(GITHUB_COMMIT_API, headers=commit_headers)
                if commit_headers
                else client.get(GITHUB_COMMIT_API)
            )
            data: dict[str, Any] | None = None
            if r_commit.status_code == 304 and _LAST_COMMIT_DATA is not None:
                data = _LAST_COMMIT_DATA
            elif r_commit.status_code == 200:
                parsed = r_commit.json()
                if isinstance(parsed, dict):
                    data = parsed
                    _LAST_COMMIT_DATA = parsed
                    etag = ""
                    if hasattr(r_commit, "headers") and r_commit.headers:
                        etag = str(r_commit.headers.get("etag") or r_commit.headers.get("ETag") or "")
                    if etag:
                        _LAST_COMMIT_ETAG = etag
            elif r_commit.status_code == 403:
                # Rate-limited: fall back to git ls-remote
                remote_commit = _git_ls_remote_head(timeout=timeout)
            else:
                remote_commit = _git_ls_remote_head(timeout=timeout)
                if not remote_commit and not remote_ver:
                    return UpdateCheckResult(
                        current_version=cur_ver,
                        current_commit=cur_commit,
                        error=f"GitHub erişim hatası (HTTP {r_commit.status_code}).",
                    )

            if data is not None:
                remote_commit = str(data.get("sha") or "").strip()
                c_obj = data.get("commit") or {}
                raw_msg = str(c_obj.get("message") or "").strip()
                commit_msg = raw_msg.splitlines()[0].strip() if raw_msg else ""
                committer = c_obj.get("committer") or c_obj.get("author") or {}
                commit_date = str(committer.get("date") or "")[:10]
                release_url = str(data.get("html_url") or GITHUB_REPO_URL)
    except Exception as exc:
        return UpdateCheckResult(
            current_version=cur_ver,
            current_commit=cur_commit,
            error=f"Güncelleme kontrol edilemedi: {exc}",
        )

    if not remote_ver and not remote_commit:
        return UpdateCheckResult(
            current_version=cur_ver,
            current_commit=cur_commit,
            error="GitHub'dan sürüm bilgisi alınamadı.",
        )

    update_available = False
    if remote_ver and parse_version(remote_ver) > parse_version(cur_ver):
        update_available = True
    elif (
        remote_commit
        and cur_commit
        and remote_commit[:7] != cur_commit[:7]
        and (not remote_ver or parse_version(remote_ver) >= parse_version(cur_ver))
    ):
        update_available = True

    return UpdateCheckResult(
        current_version=cur_ver,
        remote_version=remote_ver or cur_ver,
        current_commit=cur_commit,
        remote_commit=remote_commit,
        commit_message=commit_msg,
        commit_date=commit_date,
        release_url=release_url,
        update_available=update_available,
    )


def _safe_extract_tar(tar_path: Path, dest_dir: Path) -> Path:
    """Safely extract a GitHub source tarball preventing path traversal."""
    dest_resolved = dest_dir.resolve()
    with tarfile.open(tar_path, "r:gz") as tf:
        for member in tf.getmembers():
            member_path = (dest_resolved / member.name).resolve()
            if not str(member_path).startswith(str(dest_resolved) + os.sep) and member_path != dest_resolved:
                raise RuntimeError(f"Güvensiz arşiv yolu tespit edildi: {member.name}")
            if member.issym() or member.islnk():
                raise RuntimeError(f"Arşivde beklenmeyen sembolik bağlantı: {member.name}")
        if sys.version_info >= (3, 12):
            tf.extractall(dest_resolved, filter="data")
        else:
            tf.extractall(dest_resolved)

    for child in sorted(dest_resolved.iterdir()):
        if child.is_dir() and (child / "pyproject.toml").exists():
            return child
    if (dest_resolved / "pyproject.toml").exists():
        return dest_resolved
    raise RuntimeError("İndirilen arşiv içinde pyproject.toml bulunamadı.")


def _sync_desktop_assets(src_dir: Path) -> None:
    """Refresh launcher, .desktop shortcut, and SVG icon for standard user installs."""
    app_home = get_app_home()
    venv_bin = app_home / ".venv" / "bin" / "kamuradar"
    if not venv_bin.exists():
        return

    bin_dir = Path.home() / ".local" / "bin"
    xdg_data = Path(os.environ.get("XDG_DATA_HOME") or (Path.home() / ".local" / "share"))
    desktop_dir = xdg_data / "applications"
    icon_dir = xdg_data / "icons" / "hicolor" / "scalable" / "apps"

    bin_dir.mkdir(parents=True, exist_ok=True)
    desktop_dir.mkdir(parents=True, exist_ok=True)
    icon_dir.mkdir(parents=True, exist_ok=True)

    launcher = bin_dir / "kamuradar"
    launcher_body = (
        "#!/usr/bin/env bash\n"
        'if [[ -n "${WAYLAND_DISPLAY:-}" && -z "${QT_QPA_PLATFORM:-}" ]]; then\n'
        '    export QT_QPA_PLATFORM="wayland;xcb"\n'
        "fi\n"
        f'exec "{venv_bin}" "$@"\n'
    )
    launcher.write_text(launcher_body, encoding="utf-8")
    launcher.chmod(0o755)

    svg_src = src_dir / "packaging" / "kamuradar.svg"
    if svg_src.exists():
        shutil.copy2(svg_src, icon_dir / "kamuradar.svg")

    desk_src = src_dir / "packaging" / "kamuradar.desktop"
    if desk_src.exists():
        desk_txt = desk_src.read_text(encoding="utf-8")
        desk_txt = re.sub(r"^Exec=kamuradar", f"Exec={launcher}", desk_txt, flags=re.MULTILINE)
        (desktop_dir / "kamuradar.desktop").write_text(desk_txt, encoding="utf-8")

    if shutil.which("update-desktop-database"):
        subprocess.run(["update-desktop-database", str(desktop_dir)], capture_output=True, check=False)


def _is_writable_venv() -> bool:
    """Return True if the active Python interpreter lives inside a writable virtualenv."""
    in_venv = sys.prefix != sys.base_prefix or (Path(sys.prefix) / "pyvenv.cfg").exists()
    if not in_venv:
        return False
    return os.access(sys.prefix, os.W_OK)


def _run_pip(args: list[str], *, timeout: int = 300) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "pip", *args],
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )


def apply_update(
    *,
    progress: ProgressCallback | None = None,
    force: bool = False,
    check_result: UpdateCheckResult | None = None,
) -> UpdateApplyResult:
    """Download and apply the latest KamuRadar version from GitHub without touching user data/DB."""
    old_ver = __version__

    if progress:
        progress("GitHub'dan son sürüm kontrol ediliyor...")
    info = check_result or check_for_updates()
    if info.error and not force:
        return UpdateApplyResult(ok=False, old_version=old_ver, message=info.error)

    if not force and not info.update_available:
        short_c = f" ({info.short_current_commit})" if info.short_current_commit else ""
        return UpdateApplyResult(
            ok=True,
            old_version=old_ver,
            new_version=old_ver,
            new_commit=info.current_commit,
            message=f"KamuRadar zaten güncel (v{old_ver}{short_c}).",
            restart_required=False,
        )

    # Mode A: Editable local git repository checkout (not inside ~/.local/share/kamuradar-app)
    repo_dir = _find_local_git_repo()
    app_home_resolved = get_app_home().resolve()
    running_in_app_home = str(Path(sys.prefix).resolve()).startswith(str(app_home_resolved))

    if repo_dir is not None and not running_in_app_home:
        if progress:
            progress(f"Yerel git deposu güncelleniyor ({repo_dir})...")
        status_proc = subprocess.run(
            ["git", "-C", str(repo_dir), "status", "--porcelain"],
            capture_output=True,
            text=True,
            check=False,
        )
        if status_proc.stdout.strip():
            return UpdateApplyResult(
                ok=False,
                old_version=old_ver,
                message=(
                    "Yerel git deposunda kaydedilmemiş değişiklikler var; otomatik git pull iptal edildi. "
                    "Önce değişiklikleri commit/stash edip tekrar deneyin."
                ),
            )
        pull_proc = subprocess.run(
            ["git", "-C", str(repo_dir), "pull", "--ff-only", "origin", DEFAULT_BRANCH],
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        if pull_proc.returncode != 0:
            err_tail = (pull_proc.stderr or pull_proc.stdout or "").strip()[-300:]
            return UpdateApplyResult(ok=False, old_version=old_ver, message=f"git pull başarısız: {err_tail}")

        if progress:
            progress("Bağımlılıklar senkronize ediliyor...")
        pip_res = _run_pip(["install", "--no-cache-dir", "-e", str(repo_dir)])
        if pip_res.returncode != 0:
            err_tail = (pip_res.stderr or pip_res.stdout or "").strip()[-300:]
            return UpdateApplyResult(ok=False, old_version=old_ver, message=f"pip kurulumu başarısız: {err_tail}")

        new_sha = _read_git_head(repo_dir) or info.remote_commit
        new_ver = info.remote_version or old_ver
        init_file = repo_dir / "src" / "kamuradar" / "__init__.py"
        if init_file.exists():
            m = _VERSION_RE.search(init_file.read_text(encoding="utf-8"))
            if m:
                new_ver = m.group(1).strip()
        save_installed_meta(new_ver, new_sha)
        return UpdateApplyResult(
            ok=True,
            old_version=old_ver,
            new_version=new_ver,
            new_commit=new_sha,
            message=f"v{new_ver} ({new_sha[:7]}) sürümüne güncellendi.",
            restart_required=True,
        )

    # Mode C: Read-only / pacman system Python install
    if not _is_writable_venv():
        return UpdateApplyResult(
            ok=False,
            old_version=old_ver,
            message=(
                "KamuRadar sistem Python ortamına (ör. pacman/PKGBUILD) kurulu görünüyor; "
                "uygulama içinden doğrudan güncellenemez. Güncellemek için terminalde "
                "`./install_cachyos.sh` veya `makepkg -si` çalıştırın."
            ),
        )

    # Mode B: Standard isolated venv install (~/.local/share/kamuradar-app/.venv)
    with tempfile.TemporaryDirectory(prefix="kamuradar-update-") as tmp_str:
        tmp_dir = Path(tmp_str)
        tar_path = tmp_dir / "kamuradar.tar.gz"

        if progress:
            progress("GitHub'dan yeni sürüm paketi indiriliyor...")
        try:
            with httpx.Client(timeout=60.0, follow_redirects=True, headers={"User-Agent": f"KamuRadar/{old_ver}"}) as client:
                with client.stream("GET", GITHUB_TARBALL_URL) as resp:
                    resp.raise_for_status()
                    with tar_path.open("wb") as fh:
                        for chunk in resp.iter_bytes(chunk_size=65536):
                            fh.write(chunk)
        except Exception as exc:
            return UpdateApplyResult(ok=False, old_version=old_ver, message=f"İndirme başarısız: {exc}")

        if progress:
            progress("Arşiv açılıyor ve doğrulanıyor...")
        try:
            src_dir = _safe_extract_tar(tar_path, tmp_dir / "src")
        except Exception as exc:
            return UpdateApplyResult(ok=False, old_version=old_ver, message=str(exc))

        new_ver = info.remote_version or old_ver
        init_file = src_dir / "src" / "kamuradar" / "__init__.py"
        if init_file.exists():
            m = _VERSION_RE.search(init_file.read_text(encoding="utf-8"))
            if m:
                new_ver = m.group(1).strip()

        if progress:
            progress("Bağımlılıklar kontrol ediliyor...")
        dep_proc = _run_pip(["install", "--no-cache-dir", str(src_dir)])
        if dep_proc.returncode != 0:
            err_tail = (dep_proc.stderr or dep_proc.stdout or "").strip()[-350:]
            return UpdateApplyResult(ok=False, old_version=old_ver, message=f"Bağımlılık kurulumu hatası: {err_tail}")

        if progress:
            progress(f"KamuRadar v{new_ver} yükleniyor...")
        pkg_proc = _run_pip(["install", "--no-cache-dir", "--no-deps", "--force-reinstall", str(src_dir)])
        if pkg_proc.returncode != 0:
            err_tail = (pkg_proc.stderr or pkg_proc.stdout or "").strip()[-350:]
            return UpdateApplyResult(ok=False, old_version=old_ver, message=f"Paket kurulumu hatası: {err_tail}")

        if progress:
            progress("Masaüstü kısayolu ve sürüm bilgisi güncelleniyor...")
        try:
            _sync_desktop_assets(src_dir)
        except Exception:
            pass

        save_installed_meta(new_ver, info.remote_commit)

    short_sha = f" ({info.remote_commit[:7]})" if info.remote_commit else ""
    return UpdateApplyResult(
        ok=True,
        old_version=old_ver,
        new_version=new_ver,
        new_commit=info.remote_commit,
        message=f"KamuRadar v{new_ver}{short_sha} başarıyla kuruldu! Profilin ve ilan veritabanın korundu.",
        restart_required=True,
    )


def relaunch_app(*, db_path: str | None = None) -> bool:
    """Spawn a detached fresh instance of KamuRadar after self-update."""
    launcher = Path.home() / ".local" / "bin" / "kamuradar"
    if launcher.exists() and os.access(launcher, os.X_OK):
        cmd = [str(launcher)]
    else:
        cmd = [sys.executable, "-m", "kamuradar"]
    if db_path:
        cmd.extend(["--db", str(db_path)])
    cmd.append("gui")

    try:
        subprocess.Popen(
            cmd,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
            close_fds=True,
        )
        return True
    except Exception:
        return False
