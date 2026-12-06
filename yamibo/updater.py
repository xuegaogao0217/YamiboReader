"""In-app updater: check manifest, download zip, replace on exit."""

import json
import os
import subprocess
import sys
import tempfile
import time
import urllib.request
import zipfile
from pathlib import Path

DETACHED_PROCESS = 0x00000008
CREATE_NEW_PROCESS_GROUP = 0x00000200


def _log(msg: str):
    try:
        base = os.environ.get("APPDATA") or tempfile.gettempdir()
        d = Path(base) / "YamiboReader"
        d.mkdir(parents=True, exist_ok=True)
        with open(d / "update-log.txt", "a", encoding="utf-8") as f:
            f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {msg}\n")
    except Exception:
        pass


def parse_version(text: str):
    parts = []
    for p in str(text).strip().lstrip("vV").split("."):
        try:
            parts.append(int(p))
        except ValueError:
            parts.append(0)
    return tuple(parts)


def is_newer(remote: str, current: str) -> bool:
    return parse_version(remote) > parse_version(current)


def fetch_manifest(url: str, timeout: int = 15):
    if not url.lower().startswith(("http://", "https://")):
        raise ValueError("更新地址必须是 http/https")
    with urllib.request.urlopen(url, timeout=timeout) as r:
        data = json.loads(r.read().decode("utf-8"))

    # GitHub Releases API: https://api.github.com/repos/<owner>/<repo>/releases/latest
    if "api.github.com/repos/" in url and "/releases/latest" in url:
        if not isinstance(data, dict) or not data.get("tag_name"):
            raise ValueError("GitHub Release 数据不正确")
        assets = data.get("assets") or []
        zips = [a for a in assets if str(a.get("name", "")).endswith(".zip")]
        if not zips:
            raise ValueError("这个 Release 没有上传 zip 附件")
        pick = next((a for a in zips if "-local" in a.get("name", "")), zips[0])
        return {
            "version": str(data["tag_name"]).lstrip("vV"),
            "url": pick.get("browser_download_url"),
            "notes": data.get("body") or "",
        }

    if not isinstance(data, dict) or not data.get("version") or not data.get("url"):
        raise ValueError("version.json 格式不正确")
    return data


def download(url: str, timeout: int = 90, tries: int = 5, progress=None):
    if not url.lower().startswith(("http://", "https://")):
        raise ValueError("下载地址必须是 http/https")
    fd, path = tempfile.mkstemp(prefix="yamibo-update-", suffix=".zip")
    os.close(fd)
    last = None
    total = 0
    for attempt in range(tries):
        try:
            have = os.path.getsize(path) if os.path.exists(path) else 0
            headers = {"User-Agent": "YamiboReader/1.2"}
            if have:
                headers["Range"] = f"bytes={have}-"
            req = urllib.request.Request(url, headers=headers)
            with urllib.request.urlopen(req, timeout=timeout) as r:
                if have and r.status == 206:
                    mode = "ab"
                    cr = r.headers.get("Content-Range") or ""
                    if "/" in cr:
                        try:
                            total = int(cr.rsplit("/", 1)[1])
                        except ValueError:
                            pass
                else:
                    have = 0
                    mode = "wb"
                    try:
                        total = int(r.headers.get("Content-Length") or 0)
                    except ValueError:
                        total = 0
                last_report = have
                with open(path, mode) as f:
                    while True:
                        chunk = r.read(65536)
                        if not chunk:
                            break
                        f.write(chunk)
                        have += len(chunk)
                        if progress and have - last_report >= 262144:
                            progress(have, total)
                            last_report = have
                if progress:
                    progress(have, total)
            if zipfile.is_zipfile(path):
                return path
            last = ValueError("下载文件不完整（zip 校验失败）")
        except Exception as e:  # noqa: BLE001
            last = e
        time.sleep(2)
    raise last or ValueError("下载失败")


def _find_root(tmp: Path):
    if (tmp / "YamiboReader.exe").exists():
        return tmp
    entries = list(tmp.iterdir())
    if len(entries) == 1 and entries[0].is_dir():
        child = entries[0]
        if (child / "YamiboReader.exe").exists():
            return child
    return None


def check_zip(path: str):
    with zipfile.ZipFile(path) as z:
        names = z.namelist()
    if not any(n.endswith("YamiboReader.exe") for n in names):
        raise ValueError("更新包缺少 YamiboReader.exe")
    return True


def apply_update(zip_path: str, app_dir: str = None, wait_seconds: int = 4):
    """Extract update and launch a detached script that replaces files and restarts."""
    if app_dir is None:
        app_dir = str(Path(sys.executable).resolve().parent
                      if getattr(sys, "frozen", False)
                      else Path(__file__).resolve().parent.parent)
    tmp = Path(tempfile.mkdtemp(prefix="yamibo-update-"))
    _log(f"extract {zip_path} -> {tmp}")
    with zipfile.ZipFile(zip_path) as z:
        z.extractall(tmp)
    root = _find_root(tmp)
    if root is None:
        _log("ERROR: no YamiboReader.exe in update")
        raise ValueError("更新包里找不到 YamiboReader.exe")
    exe = Path(app_dir) / "YamiboReader.exe"
    bat = Path(tempfile.gettempdir()) / "yamibo-update.bat"
    log = Path(tempfile.gettempdir()) / "yamibo-update.log"
    script = f"""@echo off
setlocal
echo [%date% %time%] update script start >> "{log}"
:wait
tasklist /FI "IMAGENAME eq YamiboReader.exe" 2>nul | find /I "YamiboReader.exe" >nul
if not errorlevel 1 (
  ping 127.0.0.1 -n 2 >nul
  goto wait
)
echo [%date% %time%] app exited, copying >> "{log}"
robocopy "{root}" "{app_dir}" /E /R:2 /W:2 >> "{log}" 2>&1
echo [%date% %time%] robocopy exit %errorlevel% >> "{log}"
start "" /D "{app_dir}" "{exe}"
echo [%date% %time%] started app >> "{log}"
rmdir /s /q "{root}"
del "%~f0"
"""
    bat.write_text(script, encoding="mbcs")
    _log(f"bat={bat} root={root} app_dir={app_dir}")
    subprocess.Popen(
        ["cmd", "/c", str(bat)],
        creationflags=DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP,
        close_fds=True,
    )
    _log("launcher started")
    return str(bat)
