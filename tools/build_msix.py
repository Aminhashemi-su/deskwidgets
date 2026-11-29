"""Build an unsigned MSIX package ready for Microsoft Store upload.

Bundles the signed Python 3.14 runtime (with tkinter/Tcl/Tk), pymsalruntime,
and the deskwidgets app (v1: Outlook Calendar + Microsoft To Do only).
Microsoft Store signs the MSIX during certification.
"""

import glob
import os
import shutil
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MANIFEST_SRC = ROOT / "packaging" / "msix" / "AppxManifest.xml"
DIST_DIR = ROOT / "dist"
STAGE_DIR = DIST_DIR / "msix_stage"

# Standard-library packages not needed at runtime (keeps MSIX small and clean).
_SKIP_STDLIB = frozenset({
    "__pycache__",
    "ensurepip",
    "idlelib",
    "lib2to3",
    "pydoc_data",
    "site-packages",
    "test",
    "turtledemo",
    "venv",
})

_MSIX_MANIFEST_ASSETS = (
    "StoreLogo.png",
    "Square44x44Logo.png",
    "Square150x150Logo.png",
    "Wide310x150Logo.png",
)


def find_makeappx():
    env = os.environ.get("MAKEAPPX")
    if env and os.path.isfile(env):
        return env
    local_hits = sorted(glob.glob(str(ROOT / "tools" / ".sdk" / "**" / "x64" / "makeappx.exe"), recursive=True))
    if local_hits:
        return local_hits[-1]
    hits = sorted(glob.glob(r"C:\Program Files (x86)\Windows Kits\10\bin\*\x64\makeappx.exe"))
    return hits[-1] if hits else shutil.which("makeappx.exe")


def read_version():
    tree = ET.parse(MANIFEST_SRC)
    root = tree.getroot()
    ns = {"m": "http://schemas.microsoft.com/appx/manifest/foundation/windows10"}
    ident = root.find("m:Identity", ns)
    return ident.attrib["Version"]


def _ignore_pycache(_dir, names):
    return [n for n in names if n == "__pycache__" or n.endswith(".pyc")]


def _copy_python_runtime(py_base: Path, dst_py: Path):
    dst_py.mkdir(parents=True, exist_ok=True)
    # Copy top-level executables and DLLs (pythonw.exe, python314.dll, vcruntime*, etc.)
    for item in py_base.iterdir():
        if item.is_file() and item.suffix.lower() in {".exe", ".dll"}:
            if item.name.lower() in {"python.exe", "pythonw.exe"} or item.suffix.lower() == ".dll":
                shutil.copy2(item, dst_py / item.name)

    # Copy DLLs/ (pyd extensions including _tkinter.pyd, tcl86t.dll, tk86t.dll, etc.)
    shutil.copytree(py_base / "DLLs", dst_py / "DLLs", ignore=_ignore_pycache)

    # Copy tcl/ if present (Python 3.14 embeds Tcl/Tk via zipfs inside DLLs/)
    if (py_base / "tcl").is_dir():
        shutil.copytree(py_base / "tcl", dst_py / "tcl", ignore=_ignore_pycache)

    # Copy Lib/ selectively (skip test suites, idlelib, venv, site-packages)
    src_lib = py_base / "Lib"
    dst_lib = dst_py / "Lib"
    dst_lib.mkdir(parents=True, exist_ok=True)
    for item in src_lib.iterdir():
        if item.name in _SKIP_STDLIB:
            continue
        if item.is_dir():
            if item.name == "tkinter":
                shutil.copytree(
                    item,
                    dst_lib / item.name,
                    ignore=lambda d, names: [
                        n for n in names if n in {"__pycache__", "test"} or n.endswith(".pyc")
                    ],
                )
            else:
                shutil.copytree(item, dst_lib / item.name, ignore=_ignore_pycache)
        elif item.is_file() and not item.name.endswith(".pyc"):
            shutil.copy2(item, dst_lib / item.name)


def _copy_pymsalruntime(site_packages_src: Path, dst_site: Path):
    dst_site.mkdir(parents=True, exist_ok=True)
    found = False
    for item in site_packages_src.iterdir():
        if item.name.lower().startswith("pymsalruntime"):
            found = True
            target = dst_site / item.name
            if item.is_dir():
                shutil.copytree(item, target, ignore=_ignore_pycache)
            else:
                shutil.copy2(item, target)
    if not found:
        raise FileNotFoundError(f"pymsalruntime not found in {site_packages_src}")


def stage(site_packages_src: Path):
    if STAGE_DIR.exists():
        shutil.rmtree(STAGE_DIR)
    STAGE_DIR.mkdir(parents=True, exist_ok=True)

    # 1. Manifest
    shutil.copy2(MANIFEST_SRC, STAGE_DIR / "AppxManifest.xml")

    # 2. MSIX visual assets
    msix_assets_src = ROOT / "assets" / "msix"
    msix_assets_dst = STAGE_DIR / "assets" / "msix"
    msix_assets_dst.mkdir(parents=True, exist_ok=True)
    for name in _MSIX_MANIFEST_ASSETS:
        src = msix_assets_src / name
        if not src.is_file():
            raise FileNotFoundError(f"Missing {src}; run tools/make_msix_assets.py first")
        shutil.copy2(src, msix_assets_dst / name)

    # 3. Python 3.14 runtime + pymsalruntime (v1: Outlook + To Do only)
    py_base = Path(sys.base_prefix)
    dst_py = STAGE_DIR / "python"
    _copy_python_runtime(py_base, dst_py)
    dst_site = dst_py / "Lib" / "site-packages"
    _copy_pymsalruntime(site_packages_src, dst_site)

    # 4. Application code + tray icon under app/
    dst_app = STAGE_DIR / "app"
    shutil.copytree(ROOT / "deskwidgets", dst_app / "deskwidgets", ignore=_ignore_pycache)
    (dst_app / "assets").mkdir(parents=True, exist_ok=True)
    shutil.copy2(ROOT / "assets" / "tray.ico", dst_app / "assets" / "tray.ico")

    # 5. Resolve `pythonw.exe -m deskwidgets` from any working directory (e.g. System32)
    (dst_site / "deskwidgets.pth").write_text("..\\..\\..\\app\n", encoding="utf-8")


def smoke_test():
    staged_python = STAGE_DIR / "python" / "python.exe"
    env = {
        "SYSTEMROOT": os.environ.get("SYSTEMROOT", r"C:\Windows"),
        "WINDIR": os.environ.get("WINDIR", r"C:\Windows"),
        "LOCALAPPDATA": os.environ.get("LOCALAPPDATA", ""),
        "TEMP": os.environ.get("TEMP", ""),
        "TMP": os.environ.get("TMP", ""),
        "PATH": os.environ.get("SYSTEMROOT", r"C:\Windows") + r"\System32",
        "PYTHONDONTWRITEBYTECODE": "1",
        "PYTHONHOME": r"C:\NonExistentPythonHome",
    }
    code = (
        "import os, tkinter, pymsalruntime, deskwidgets.app, deskwidgets.winapi; "
        "r = tkinter.Tk(); r.withdraw(); r.destroy(); "
        "assert deskwidgets.winapi._msix_startup_enabled() is False; "
        "p = deskwidgets.winapi.icon_path(); "
        "assert os.path.isfile(p), p; "
        "print('SMOKE_OK', p)"
    )
    # Run from System32 with -B -I and hostile PYTHONHOME to mimic MSIX launch
    result = subprocess.run(
        [str(staged_python), "-B", "-I", "-c", code],
        cwd=r"C:\Windows\System32",
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        raise RuntimeError(f"Staged smoke test failed:\n{result.stdout}\n{result.stderr}")
    print(result.stdout.strip())
    # Remove console python.exe and any stray bytecode before packing
    if staged_python.exists():
        staged_python.unlink()
    for cache_dir in list(STAGE_DIR.rglob("__pycache__")):
        shutil.rmtree(cache_dir, ignore_errors=True)


def pack(makeappx: str):
    version = read_version()
    out_msix = DIST_DIR / f"DeskLiteWidgets-{version}-x64.msix"
    cmd = [makeappx, "pack", "/d", str(STAGE_DIR), "/p", str(out_msix), "/o"]
    result = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if result.returncode != 0:
        raise RuntimeError(f"MakeAppx failed:\n{result.stdout}\n{result.stderr}")
    size_mb = out_msix.stat().st_size / (1024 * 1024)
    print(f"BUILT {out_msix} ({size_mb:.1f} MB)")
    return out_msix


def _find_site_packages():
    import site

    candidates = [Path(sys.prefix) / "Lib" / "site-packages"]
    for getter in (getattr(site, "getsitepackages", None), getattr(site, "getusersitepackages", None)):
        if getter is None:
            continue
        res = getter()
        for entry in ([res] if isinstance(res, str) else res):
            candidates.append(Path(entry))
    candidates.append(STAGE_DIR / "python" / "Lib" / "site-packages")
    for path in candidates:
        if path.is_dir() and any(p.name.lower().startswith("pymsalruntime") for p in path.iterdir()):
            return path
    raise RuntimeError(
        f"Run this script with a Python 3.14 environment containing pymsalruntime (checked {candidates})"
    )


def main():
    import tempfile

    site_src = _find_site_packages()
    with tempfile.TemporaryDirectory() as tmp_site:
        if STAGE_DIR in site_src.parents:
            tmp_path = Path(tmp_site)
            _copy_pymsalruntime(site_src, tmp_path)
            site_src = tmp_path
        print("Staging MSIX payload...")
        stage(site_src)
    print("Running isolated smoke test from System32...")
    smoke_test()
    makeappx = find_makeappx()
    if not makeappx:
        print("MakeAppx.exe not found yet; staging complete at", STAGE_DIR)
        sys.exit(2)
    pack(makeappx)


if __name__ == "__main__":
    main()
