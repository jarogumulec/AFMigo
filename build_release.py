"""Build the release zips of AFMigo (Windows and macOS).

    uv run python build_release.py

Result: ``dist/afmigo-<version>-windows.zip`` containing

    AFMigo <version>/
        AFMigo.bat                 start (first start installs Python and libraries)
        AFMigo (console).bat       start with a console window for error messages
        Create desktop shortcut.bat
        README.txt
        uv.exe, uvw.exe                    official uv binaries (astral-sh/uv), checksum verified
        app/                               GUI code, manual, pyproject.toml, uv.lock

and ``dist/afmigo-<version>-macos.zip`` with ``AFMigo.command``,
``README.txt``, ``uv-arm64/uv`` and ``uv-x86_64/uv`` (Apple silicon and Intel) and the
same ``app/``. The macOS launcher removes the download quarantine from its folder and
picks the uv binary for the processor; it cannot be tested on the Windows build machine.

The environment is installed by uv into ``app/.venv`` on the first start
(internet needed once, about 300 MB); later starts are offline.
"""

from __future__ import annotations

import hashlib
import shutil
import subprocess
import sys
import tarfile
import tomllib
import urllib.request
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE
DIST = HERE / "dist"
UV_TARGET = "uv-x86_64-pc-windows-msvc.zip"
UV_MAC_TARGETS = {"uv-arm64": "uv-aarch64-apple-darwin.tar.gz", "uv-x86_64": "uv-x86_64-apple-darwin.tar.gz"}
APP_FILES = ["fitting.py", "project.py", "pipeline.py", "report.py", "gui_app.py", "gui_widgets.py", "gui_help.py",
             "pyproject.toml", "uv.lock", ".python-version", "README.md", "CHANGELOG.md", "LICENSE"]

START = r"""@echo off
setlocal
cd /d "%~dp0"
if not exist "app\.venv\Scripts\pythonw.exe" (
    echo AFMigo {version}: first start.
    echo Installing Python and libraries, about 300 MB. Internet is needed once; this takes a few minutes.
    "%~dp0uv.exe" sync --project "%~dp0app" --frozen
    if errorlevel 1 (
        echo Installation failed. Check the internet connection and start again.
        pause
        exit /b 1
    )
)
start "" "%~dp0uvw.exe" run --project "%~dp0app" --frozen pythonw "%~dp0app\gui_app.py" %*
"""

CONSOLE = r"""@echo off
rem Starts the GUI with a console window: use it if the normal start shows nothing or to report errors.
cd /d "%~dp0"
"%~dp0uv.exe" run --project "%~dp0app" --frozen python "%~dp0app\gui_app.py" %*
pause
"""

SHORTCUT = r"""@echo off
rem Creates a desktop shortcut to this copy of AFMigo.
powershell -NoProfile -ExecutionPolicy Bypass -Command ^
 "$s = (New-Object -ComObject WScript.Shell).CreateShortcut([Environment]::GetFolderPath('Desktop') + '\AFMigo {version}.lnk');" ^
 "$s.TargetPath = '%~dp0AFMigo.bat'; $s.WorkingDirectory = '%~dp0'; $s.WindowStyle = 7; $s.Save()"
echo Desktop shortcut created.
pause
"""

README = """AFMigo {version} (test release)
=========================================

AFMigo (AFM Integrated Graph Outcomes): your friend for AFM data analysis.
Evaluates JPK AFM force maps (Young's modulus) of one data set. License: GPL-3.0 (app/LICENSE).

Requirements: Windows 10 or 11 (64 bit). Internet at the first start only.

Start
-----
1. Unzip this folder anywhere you can write (e.g. Documents). Do not run it from inside the zip.
2. Double-click "AFMigo.bat". The first start installs Python and the libraries
   (about 300 MB, a few minutes, window with progress). Later starts take a few seconds.
3. Optional: "Create desktop shortcut.bat".
4. In the program: File > Open data folder... and choose a folder with .jpk-force-map files.
   Help > Manual explains every button and setting.

If nothing appears, start "AFMigo (console).bat" and send the text of its window.

Where things are stored
-----------------------
- Project of a data set (settings, cell outlines, results, report): <data folder>/afm_project/
- Tip list and presets of this computer: %APPDATA%\\afmigo\\
- Raw .jpk-force-map files are never modified.

Updating
--------
Unzip the new version next to the old one and use it; existing projects are read by the new
version, old results are kept. The old folder can then be deleted.

Version {version}, built from commit {commit}. Test release: results must be checked.
Changes between versions: app/CHANGELOG.md.
"""

MAC_START = """#!/bin/bash
# AFMigo {version} (macOS). Double-click to start; the first start installs Python and libraries.
cd "$(dirname "$0")" || exit 1
# Files downloaded from the internet carry a quarantine flag that blocks the bundled uv binary.
xattr -dr com.apple.quarantine . 2>/dev/null
case "$(uname -m)" in
    arm64) UV="./uv-arm64/uv" ;;
    *) UV="./uv-x86_64/uv" ;;
esac
chmod +x "$UV"
if [ ! -x "app/.venv/bin/python" ]; then
    echo "AFMigo {version}: first start."
    echo "Installing Python and libraries, about 300 MB. Internet is needed once; this takes a few minutes."
    if ! "$UV" sync --project app --frozen; then
        echo "Installation failed. Check the internet connection and start again."
        read -r -p "Press Enter to close."
        exit 1
    fi
fi
"$UV" run --project app --frozen python app/gui_app.py "$@"
"""

MAC_README = """AFMigo {version} (test release, macOS)
================================================

AFMigo (AFM Integrated Graph Outcomes): your friend for AFM data analysis.
Evaluates JPK AFM force maps (Young's modulus) of one data set. License: GPL-3.0 (app/LICENSE).

Requirements: macOS 12 or newer, Apple silicon or Intel. Internet at the first start only.

Start
-----
1. Unzip this folder anywhere you can write (e.g. Documents).
2. The first time: right-click (or Control-click) "AFMigo.command", choose Open and
   confirm. macOS asks because the launcher is not signed. If it refuses, open System
   Settings > Privacy & Security and press "Open Anyway" for the launcher.
   The first start installs Python and the libraries (about 300 MB, a few minutes) in a
   Terminal window; later starts take a few seconds. Keep the Terminal window open while
   the program runs; error messages appear there.
3. In the program: File > Open data folder... and choose a folder with .jpk-force-map files.
   Help > Manual explains every button and setting.

Where things are stored
-----------------------
- Project of a data set (settings, cell outlines, results, report): <data folder>/afm_project/
- Tip list and presets of this computer: in the user configuration folder of the program.
- Raw .jpk-force-map files are never modified.

Updating
--------
Unzip the new version next to the old one and use it; existing projects are read by the new
version, old results are kept. The old folder can then be deleted.

Version {version}, built from commit {commit}. Test release: results must be checked.
Changes between versions: app/CHANGELOG.md.
"""


def version() -> str:
    sys.path.insert(0, str(HERE))
    import project

    declared = tomllib.loads((HERE / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]
    if declared != project.CODE_VERSION:
        raise SystemExit(f"Version mismatch: pyproject {declared}, project.CODE_VERSION {project.CODE_VERSION}")
    return declared


def uv_version() -> str:
    return subprocess.run(["uv", "--version"], capture_output=True, text=True, check=True).stdout.split()[1]


def uv_download(asset: str) -> Path:
    """Download a uv release asset matching the local uv and verify its SHA-256 checksum."""
    version_ = uv_version()
    base = f"https://github.com/astral-sh/uv/releases/download/{version_}/{asset}"
    downloads = DIST / "_downloads" / version_
    downloads.mkdir(parents=True, exist_ok=True)
    archive = downloads / asset
    if not archive.exists():
        urllib.request.urlretrieve(base, archive)
    expected = urllib.request.urlopen(base + ".sha256").read().decode().split()[0]
    actual = hashlib.sha256(archive.read_bytes()).hexdigest()
    if actual != expected:
        archive.unlink()
        raise SystemExit(f"Checksum mismatch for {asset}")
    return archive


def uv_binaries(target: Path):
    """uv.exe and uvw.exe for Windows."""
    with zipfile.ZipFile(uv_download(UV_TARGET)) as zf:
        for name in ("uv.exe", "uvw.exe"):
            member = next(m for m in zf.namelist() if m.endswith(name))
            (target / name).write_bytes(zf.read(member))
    return uv_version()


def uv_mac_binaries(target: Path):
    """uv for Apple silicon and Intel, in uv-arm64/ and uv-x86_64/."""
    for folder, asset in UV_MAC_TARGETS.items():
        with tarfile.open(uv_download(asset)) as tf:
            member = next(m for m in tf.getmembers() if m.isfile() and Path(m.name).name == "uv")
            (target / folder).mkdir(parents=True, exist_ok=True)
            (target / folder / "uv").write_bytes(tf.extractfile(member).read())
    return uv_version()


EXECUTABLE = ("AFMigo.command", "uv-arm64/uv", "uv-x86_64/uv")


def write_zip(folder: Path, archive: Path, root_name: str):
    """Zip ``folder``; files in EXECUTABLE get Unix mode 755 so that macOS keeps them executable."""
    archive.unlink(missing_ok=True)
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as zf:
        for path in sorted(folder.rglob("*")):
            if not path.is_file():
                continue
            relative = path.relative_to(folder)
            info = zipfile.ZipInfo.from_file(path, (Path(root_name) / relative).as_posix())
            info.compress_type = zipfile.ZIP_DEFLATED
            if relative.as_posix() in EXECUTABLE:
                info.create_system = 3
                info.external_attr = 0o100755 << 16
            zf.writestr(info, path.read_bytes())


def build_platform(platform: str, ver: str, commit: str) -> Path:
    name = f"AFMigo {ver}"
    folder = DIST / platform / name
    if folder.exists():
        shutil.rmtree(folder)
    app = folder / "app"
    app.mkdir(parents=True)
    for file in APP_FILES:
        shutil.copy2(HERE / file, app / file)
    (app / "docs").mkdir()
    for file in ("manual.html", "manual_standalone.html"):
        shutil.copy2(HERE / "docs" / file, app / "docs" / file)
    shutil.copytree(HERE / "docs" / "manual_images", app / "docs" / "manual_images")
    if platform == "windows":
        uv = uv_binaries(folder)
        texts = {"AFMigo.bat": START, "AFMigo (console).bat": CONSOLE,
                 "Create desktop shortcut.bat": SHORTCUT, "README.txt": README}
        newline = "\r\n"
    else:
        uv = uv_mac_binaries(folder)
        texts = {"AFMigo.command": MAC_START, "README.txt": MAC_README}
        newline = "\n"
    for file, text in texts.items():
        content = text.format(version=ver, commit=commit)
        (folder / file).write_bytes(content.replace("\r\n", "\n").replace("\n", newline).encode("utf-8"))
    archive = DIST / f"afmigo-{ver}-{platform}.zip"
    write_zip(folder, archive, name)
    print(f"{archive.name}: {archive.stat().st_size / 1e6:.1f} MB (uv {uv}, commit {commit})")
    return archive


def build() -> list[Path]:
    ver = version()
    subprocess.run([sys.executable, str(HERE / "build_manual.py")], check=True)
    commit = subprocess.run(["git", "rev-parse", "--short", "HEAD"], capture_output=True, text=True,
                            cwd=REPO).stdout.strip() or "unknown"
    return [build_platform(platform, ver, commit) for platform in ("windows", "macos")]


if __name__ == "__main__":
    build()
