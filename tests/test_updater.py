"""Unit tests for GitHub self-updater (version + commit checks, safe tar extraction, venv upgrade)."""

from __future__ import annotations

import io
from pathlib import Path
import subprocess
import tarfile

import pytest

from kamuradar.services import updater


def test_parse_version_ordering() -> None:
    assert updater.parse_version("0.3.0") < updater.parse_version("0.4.0")
    assert updater.parse_version("0.9.0") < updater.parse_version("0.10.0")
    assert updater.parse_version("v1.0.0") > updater.parse_version("0.99.9")


def test_check_for_updates_detects_new_version_and_same_version_dev_commit(monkeypatch) -> None:
    class FakeResp:
        def __init__(self, status_code: int, text: str = "", json_data=None, headers=None) -> None:
            self.status_code = status_code
            self.text = text
            self._json = json_data or {}
            self.headers = headers or {}

        def json(self):
            return self._json

    seen_if_none_match: list[str] = []

    class FakeClientSameVer:
        def __init__(self, **_kwargs) -> None:
            pass

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def get(self, url: str, headers=None):
            if "raw.githubusercontent.com" in url:
                return FakeResp(200, '__version__ = "0.4.1"\n')
            if headers and headers.get("If-None-Match") == '"etag-v1"':
                seen_if_none_match.append(headers["If-None-Match"])
                return FakeResp(304)
            return FakeResp(
                200,
                json_data={
                    "sha": "bbbbbbb999999999999999999999999999999999",
                    "html_url": "https://github.com/whateverxxtr/kamu-radar/commit/bbbbbbb",
                    "commit": {
                        "message": "fix: hotfix scraper\n\ndetails",
                        "committer": {"date": "2026-12-28T16:00:00Z"},
                    },
                },
                headers={"ETag": '"etag-v1"'},
            )

    monkeypatch.setattr(updater, "_LAST_COMMIT_ETAG", "")
    monkeypatch.setattr(updater, "_LAST_COMMIT_DATA", None)
    monkeypatch.setattr(updater, "__version__", "0.4.1")
    monkeypatch.setattr(
        updater,
        "get_installed_meta",
        lambda: {"version": "0.4.1", "commit": "aaaaaaa111111111111111111111111111111111"},
    )
    monkeypatch.setattr(updater.httpx, "Client", FakeClientSameVer)

    res = updater.check_for_updates()
    assert res.error == ""
    assert res.update_available is True
    assert res.short_remote_commit == "bbbbbbb"
    assert res.commit_message == "fix: hotfix scraper"

    # Second call should send If-None-Match and gracefully reuse cached commit on 304 Not Modified
    res_cached = updater.check_for_updates()
    assert seen_if_none_match == ['"etag-v1"']
    assert res_cached.update_available is True
    assert res_cached.short_remote_commit == "bbbbbbb"

    # Case 2: Matching version and matching commit -> already up to date
    monkeypatch.setattr(
        updater,
        "get_installed_meta",
        lambda: {"version": "0.4.1", "commit": "bbbbbbb999999999999999999999999999999999"},
    )
    res_same = updater.check_for_updates()
    assert res_same.update_available is False


def test_safe_extract_tar_blocks_path_traversal(tmp_path: Path) -> None:
    bad_tar = tmp_path / "evil.tar.gz"
    with tarfile.open(bad_tar, "w:gz") as tf:
        info = tarfile.TarInfo(name="../escape.txt")
        data = b"malicious"
        info.size = len(data)
        tf.addfile(info, io.BytesIO(data))

    with pytest.raises(RuntimeError, match="Güvensiz arşiv yolu"):
        updater._safe_extract_tar(bad_tar, tmp_path / "out")


def test_apply_update_venv_tarball_flow(tmp_path: Path, monkeypatch) -> None:
    # Build a minimal valid source tarball
    tar_bytes = io.BytesIO()
    with tarfile.open(fileobj=tar_bytes, mode="w:gz") as tf:
        for rel, content in [
            ("kamu-radar-main/pyproject.toml", b'[project]\nname = "kamuradar"\nversion = "0.5.0"\n'),
            ("kamu-radar-main/src/kamuradar/__init__.py", b'__version__ = "0.5.0"\n'),
        ]:
            ti = tarfile.TarInfo(name=rel)
            ti.size = len(content)
            tf.addfile(ti, io.BytesIO(content))
    tar_payload = tar_bytes.getvalue()

    class FakeStreamResp:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def raise_for_status(self) -> None:
            return None

        def iter_bytes(self, chunk_size: int = 65536):
            yield tar_payload

    class FakeClient:
        def __init__(self, **_kwargs) -> None:
            pass

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def stream(self, _method: str, _url: str):
            return FakeStreamResp()

    pip_calls: list[list[str]] = []

    def fake_run_pip(args: list[str], *, timeout: int = 300):
        pip_calls.append(args)
        return subprocess.CompletedProcess(args=["pip", *args], returncode=0, stdout="ok", stderr="")

    meta_file = tmp_path / "install_meta.json"
    monkeypatch.setattr(updater, "_find_local_git_repo", lambda: None)
    monkeypatch.setattr(updater, "_is_writable_venv", lambda: True)
    monkeypatch.setattr(updater.httpx, "Client", FakeClient)
    monkeypatch.setattr(updater, "_run_pip", fake_run_pip)
    monkeypatch.setattr(updater, "_sync_desktop_assets", lambda _src: None)
    monkeypatch.setattr(updater, "get_meta_path", lambda: meta_file)

    fake_check = updater.UpdateCheckResult(
        current_version="0.4.0",
        remote_version="0.5.0",
        current_commit="1111111",
        remote_commit="2222222abcdef",
        update_available=True,
    )
    progress_msgs: list[str] = []
    res = updater.apply_update(progress=progress_msgs.append, check_result=fake_check)

    assert res.ok is True
    assert res.restart_required is True
    assert res.new_version == "0.5.0"
    assert res.new_commit == "2222222abcdef"
    assert len(pip_calls) == 2
    assert "--force-reinstall" in pip_calls[1]
    assert "--no-deps" in pip_calls[1]
    assert meta_file.exists()
    assert "0.5.0" in meta_file.read_text(encoding="utf-8")
    assert "2222222abcdef" in meta_file.read_text(encoding="utf-8")
