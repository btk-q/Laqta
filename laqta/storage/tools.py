"""Finding and installing the outside programs Laqta needs (ffmpeg, OBS Studio).

Finding: a program installed a minute ago is on the PATH Windows will give the *next*
program, not on ours, so `which` also asks the registry for the current PATH and looks where
winget puts things. Installing: winget, Microsoft's own package manager, in its own window,
only when the user presses the button. A PC without winget (some Windows 10) gets ffmpeg
downloaded by Laqta itself: the same build winget installs, checked against its published
SHA-256, unpacked into Laqta's own folder.
"""

from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import urllib.request
import winreg
import zipfile
from pathlib import Path

PACKAGES = {"obs": "OBSProject.OBSStudio", "ffmpeg": "Gyan.FFmpeg"}
PAGES = {"obs": "https://obsproject.com/download", "ffmpeg": "https://www.gyan.dev/ffmpeg/builds/"}
# What winget's Gyan.FFmpeg is built from; the server publishes a .sha256 beside it.
FFMPEG_ZIP = "https://www.gyan.dev/ffmpeg/builds/ffmpeg-release-essentials.zip"
OWN = Path(os.environ.get("APPDATA", Path.home())) / "Laqta" / "ffmpeg"  # where Laqta puts the one it downloads
PROGRAMS = ("ffmpeg.exe", "ffprobe.exe")
_found: dict[str, str] = {}


def _registry_path() -> str:
    """PATH as Windows has it now (user and machine), which may be newer than this process's copy."""
    parts = []
    for hive, key in ((winreg.HKEY_CURRENT_USER, "Environment"),
                      (winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Control\Session Manager\Environment")):
        try:
            with winreg.OpenKey(hive, key) as k:
                parts.append(os.path.expandvars(winreg.QueryValueEx(k, "Path")[0]))
        except OSError:
            pass
    return os.pathsep.join(parts)


def _winget_places(name: str) -> list[Path]:
    base = Path(os.environ.get("LOCALAPPDATA", "")) / "Microsoft" / "WinGet"
    return [OWN / f"{name}.exe", base / "Links" / f"{name}.exe",
            *sorted(base.glob(f"Packages/Gyan.FFmpeg*/*/bin/{name}.exe"), reverse=True)]


def which(name: str) -> str | None:
    """Full path of `name` (ffmpeg, ffprobe), or None. A hit is remembered; a miss is looked for again."""
    if name in _found and Path(_found[name]).exists():
        return _found[name]
    found = shutil.which(name) or shutil.which(name, path=_registry_path())
    if not found:
        found = next((str(p) for p in _winget_places(name) if p.exists()), None)
    if found:
        _found[name] = found
    return found


def winget() -> str | None:
    return shutil.which("winget")


def install_command(what: str) -> list[str]:
    """The winget command that installs OBS or ffmpeg. The two --accept flags agree to winget's
    source terms and the package's licence, which the button's text tells the user."""
    return ["winget", "install", "--id", PACKAGES[what], "-e", "--accept-source-agreements", "--accept-package-agreements"]


def install(what: str, popen=subprocess.Popen):
    """Start the install in its own console window, so winget's progress and any Windows
    permission prompt are the user's to see and answer. Returns the process, or None if this
    PC has no winget (the caller opens the download page instead)."""
    if winget() is None:
        return None
    return popen(install_command(what), creationflags=getattr(subprocess, "CREATE_NEW_CONSOLE", 0))


def _get(url: str, timeout: float = 30):
    request = urllib.request.Request(url, headers={"User-Agent": "Laqta"})
    return urllib.request.urlopen(request, timeout=timeout)


def download_ffmpeg(progress=lambda done, total: None, url: str = FFMPEG_ZIP, target: Path = OWN) -> None:
    """Download ffmpeg, check it against the server's SHA-256 (a cut-off or damaged download is
    refused) and put ffmpeg.exe and ffprobe.exe in `target`. Raises OSError or ValueError."""
    with _get(url + ".sha256") as answer:
        expected = answer.read().decode("ascii", "replace").split()[0].strip().lower()
    if len(expected) != 64:
        raise ValueError("no checksum was published for the download")
    target.mkdir(parents=True, exist_ok=True)
    part = target / "download.part"
    digest = hashlib.sha256()
    try:
        with _get(url) as answer, open(part, "wb") as out:
            total, done = int(answer.headers.get("Content-Length") or 0), 0
            while chunk := answer.read(1 << 20):
                out.write(chunk)
                digest.update(chunk)
                done += len(chunk)
                progress(done, total)
        if digest.hexdigest() != expected:
            raise ValueError("the download was damaged (its checksum does not match); try again")
        with zipfile.ZipFile(part) as archive:
            for name in PROGRAMS:
                member = next(m for m in archive.namelist() if m.endswith("/bin/" + name))
                with archive.open(member) as src, open(target / (name + ".new"), "wb") as dst:
                    shutil.copyfileobj(src, dst)
        for name in PROGRAMS:
            os.replace(target / (name + ".new"), target / name)
    except StopIteration:
        raise ValueError("the download did not contain ffmpeg") from None
    finally:
        part.unlink(missing_ok=True)
        for name in PROGRAMS:
            (target / (name + ".new")).unlink(missing_ok=True)
