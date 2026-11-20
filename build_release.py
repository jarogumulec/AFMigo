"""Build the Windows release zip of the AFM elasticity GUI.

    uv run python afm_gui/build_release.py

Result: ``dist/afm-elasticity-<version>-windows.zip`` containing

    AFM elasticity <version>/
        AFM elasticity.bat                 start (first start installs Python and libraries)
        AFM elasticity (console).bat       start with a console window for error messages
        Create desktop shortcut.bat
        README.txt
        uv.exe, uvw.exe                    official uv binaries (astral-sh/uv), checksum verified
        app/                               GUI code, manual, pyproject.toml, uv.lock

The environment is installed by uv into ``app/.venv`` on the first start
(internet needed once, about 300 MB); later starts are offline.
"""

from __future__ import annotations

import hashlib
import shutil
import subprocess
import sys
import tomllib
import urllib.request
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
DIST = REPO / "dist"
UV_TARGET = "uv-x86_64-pc-windows-msvc.zip"
APP_FILES = ["fitting.py", "project.py", "pipeline.py", "report.py", "gui_app.py", "gui_widgets.py", "gui_help.py",
             "manual.html", "manual_standalone.html", "pyproject.toml", "uv.lock", ".python-version", "README.md"]

START = r"""@echo off
setlocal
cd /d "%~dp0"
if not exist "app\.venv\Scripts\pythonw.exe" (
    echo AFM elasticity {version}: first start.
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
rem Creates a desktop shortcut to this copy of AFM elasticity.
powershell -NoProfile -ExecutionPolicy Bypass -Command ^
 "$s = (New-Object -ComObject WScript.Shell).CreateShortcut([Environment]::GetFolderPath('Desktop') + '\AFM elasticity {version}.lnk');" ^
 "$s.TargetPath = '%~dp0AFM elasticity.bat'; $s.WorkingDirectory = '%~dp0'; $s.WindowStyle = 7; $s.Save()"
echo Desktop shortcut created.
pause
"""

README = """AFM elasticity {version} (test release)
=========================================

Desktop tool for evaluating JPK AFM force maps (Young's modulus) of one data set.

Requirements: Windows 10 or 11 (64 bit). Internet at the first start only.

Start
-----
1. Unzip this folder anywhere you can write (e.g. Documents). Do not run it from inside the zip.
2. Double-click "AFM elasticity.bat". The first start installs Python and the libraries
   (about 300 MB, a few minutes, window with progress). Later starts take a few seconds.
3. Optional: "Create desktop shortcut.bat".
4. In the program: File > Open data folder... and choose a folder with .jpk-force-map files.
   Help > Manual explains every button and setting.

If nothing appears, start "AFM elasticity (console).bat" and send the text of its window.

Where things are stored
-----------------------
- Project of a data set (settings, cell outlines, results, report): <data folder>/afm_project/
- Tip list and presets of this computer: %APPDATA%\\afm-elasticity\\
- Raw .jpk-force-map files are never modified.

Updating
--------
Unzip the new version next to the old one and use it; existing projects are read by the new
version, old results are kept. The old folder can then be deleted.

Version {version}, built from commit {commit}. Test release: results must be checked.
"""


def version() -> str:
    sys.path.insert(0, str(HERE))
    import project

    declared = tomllib.loads((HERE / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]
    if declared != project.CODE_VERSION:
        raise SystemExit(f"Version mismatch: pyproject {declared}, project.CODE_VERSION {project.CODE_VERSION}")
    return declared


def uv_binaries(target: Path):
    """Download the uv release matching the local uv and verify its SHA-256 checksum."""
    uv_version = subprocess.run(["uv", "--version"], capture_output=True, text=True, check=True).stdout.split()[1]
    base = f"https://github.com/astral-sh/uv/releases/download/{uv_version}/{UV_TARGET}"
    downloads = DIST / "_downloads" / uv_version
    downloads.mkdir(parents=True, exist_ok=True)
    archive = downloads / UV_TARGET
    if not archive.exists():
        urllib.request.urlretrieve(base, archive)
    expected = urllib.request.urlopen(base + ".sha256").read().decode().split()[0]
    actual = hashlib.sha256(archive.read_bytes()).hexdigest()
    if actual != expected:
        archive.unlink()
        raise SystemExit(f"Checksum mismatch for {UV_TARGET}")
    with zipfile.ZipFile(archive) as zf:
        for name in ("uv.exe", "uvw.exe"):
            member = next(m for m in zf.namelist() if m.endswith(name))
            (target / name).write_bytes(zf.read(member))
    return uv_version


def build() -> Path:
    ver = version()
    subprocess.run([sys.executable, str(HERE / "build_manual.py")], check=True)
    commit = subprocess.run(["git", "rev-parse", "--short", "HEAD"], capture_output=True, text=True,
                            cwd=REPO).stdout.strip() or "unknown"
    name = f"AFM elasticity {ver}"
    folder = DIST / name
    if folder.exists():
        shutil.rmtree(folder)
    app = folder / "app"
    app.mkdir(parents=True)
    for file in APP_FILES:
        shutil.copy2(HERE / file, app / file)
    shutil.copytree(HERE / "manual_images", app / "manual_images")
    uv_version = uv_binaries(folder)
    texts = {"AFM elasticity.bat": START, "AFM elasticity (console).bat": CONSOLE,
             "Create desktop shortcut.bat": SHORTCUT, "README.txt": README}
    for file, text in texts.items():
        content = text.format(version=ver, commit=commit)
        newline = "\r\n"
        (folder / file).write_bytes(content.replace("\r\n", "\n").replace("\n", newline).encode("utf-8"))
    archive = DIST / f"afm-elasticity-{ver}-windows.zip"
    archive.unlink(missing_ok=True)
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as zf:
        for path in sorted(folder.rglob("*")):
            zf.write(path, Path(name) / path.relative_to(folder))
    print(f"{archive.name}: {archive.stat().st_size / 1e6:.1f} MB (uv {uv_version}, commit {commit})")
    return archive


if __name__ == "__main__":
    build()
