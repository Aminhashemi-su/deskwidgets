"""Build an unsigned MSIX package ready for Microsoft Store upload.

Bundles the signed Python 3.14 runtime (with tkinter/Tcl/Tk), pymsalruntime,
and the deskwidgets app (v1: Outlook Calendar + Microsoft To Do only).
Microsoft Store signs the MSIX during certification.
"""

import compileall
import glob
import hashlib
import json
import os
import py_compile
import shutil
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MANIFEST_SRC = ROOT / "packaging" / "msix" / "AppxManifest.xml"
DIST_DIR = ROOT / "dist"
STAGE_DIR = DIST_DIR / "msix_stage"
DEV = False

# Standard-library packages and modules the app never imports (keeps the MSIX small).
# The smoke tests below import everything the app needs from the trimmed runtime.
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
    # packages
    "__phello__", "_pyrepl", "asyncio", "concurrent", "curses", "dbm", "html", "http",
    "multiprocessing", "pathlib", "sqlite3", "tomllib", "unittest", "wsgiref", "xml",
    "xmlrpc", "zipfile", "zoneinfo",
    # modules
    "__hello__.py", "_aix_support.py", "_android_support.py", "_apple_support.py",
    "_ios_support.py", "_osx_support.py", "_pydecimal.py", "_pyio.py", "antigravity.py",
    "bdb.py", "compileall.py", "cProfile.py", "decimal.py", "difflib.py", "doctest.py",
    "ftplib.py", "imaplib.py", "mailbox.py", "modulefinder.py", "pdb.py", "pickletools.py",
    "poplib.py", "profile.py", "pstats.py", "py_compile.py", "pyclbr.py", "pydoc.py", "ssl.py",
    "smtplib.py", "tabnanny.py", "tarfile.py", "this.py", "timeit.py", "trace.py",
    "tracemalloc.py", "turtle.py", "webbrowser.py", "zipapp.py",
})

# Extension modules and DLLs the app never loads. TLS goes through WinHTTP, so OpenSSL is
# not needed; hashlib falls back to its built-in implementations.
_SKIP_DLLS = frozenset({
    "libcrypto-3.dll", "libssl-3.dll", "_ssl.pyd", "_hashlib.pyd",
    "_sqlite3.pyd", "sqlite3.dll", "_decimal.pyd", "_elementtree.pyd", "pyexpat.pyd",
    "_multiprocessing.pyd", "_overlapped.pyd", "_asyncio.pyd", "_lzma.pyd", "_bz2.pyd",
    "_zstd.pyd", "_remote_debugging.pyd", "winsound.pyd", "_uuid.pyd", "_zoneinfo.pyd",
    "python.cat",
})

# Local test build: its own identity and COM class, so it installs beside the Store copy.
DEV_NAME_SUFFIX = ".Dev"
DEV_CLASS_ID = "86e89e67-4b7f-4cd4-aa13-1ec3e87d451e"
# Windows App Runtime 1.8 (8000.994.2142.0) Microsoft.Windows.Widgets.winmd.
WIDGETS_WINMD_SHA256 = "08f4676e4440e48f4a46567e802c59f09aa8f7b7d64a0b7a71a60a888befc382"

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

    # Python's license also carries the Tcl/Tk, libffi, zlib and mpdecimal notices.
    shutil.copy2(py_base / "LICENSE.txt", dst_py / "LICENSE.txt")

    # Copy DLLs/ (pyd extensions including _tkinter.pyd and the Tcl/Tk DLLs), minus unused ones.
    shutil.copytree(
        py_base / "DLLs",
        dst_py / "DLLs",
        ignore=lambda d, names: [
            n for n in names if n in _SKIP_DLLS or n == "__pycache__" or n.endswith(".pyc")
        ],
    )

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
    _patch_pymsalruntime_platform(dst_site / "pymsalruntime" / "__init__.py")


def _patch_pymsalruntime_platform(init_py: Path):
    """pymsalruntime only asks platform.system() whether it runs on Linux.

    On Windows that is a WMI query at every launch, and if WMI is broken it falls back to
    running `cmd /c ver`, which flashes a console under pythonw and is blocked in S mode.
    sys.platform answers the same question for free. Fail loudly if a new pymsalruntime
    changes this code, so the patch gets reviewed.
    """
    text = init_py.read_text(encoding="utf-8")
    if 'sys.platform.startswith("linux")' in text and "import platform" not in text:
        return  # already patched (staged copy reused as the source)
    if "import platform" not in text or 'platform.system() == "Linux"' not in text:
        raise RuntimeError(f"pymsalruntime changed; review the platform patch in {init_py}")
    text = text.replace("import platform", "import sys", 1)
    text = text.replace('platform.system() == "Linux"', 'sys.platform.startswith("linux")')
    if "import platform" in text or "platform.system" in text:
        raise RuntimeError(f"pymsalruntime still uses platform after patching: {init_py}")
    init_py.write_text(text, encoding="utf-8")


def stage(site_packages_src: Path):
    if STAGE_DIR.exists():
        shutil.rmtree(STAGE_DIR)
    STAGE_DIR.mkdir(parents=True, exist_ok=True)

    # 1. Manifest
    shutil.copy2(MANIFEST_SRC, STAGE_DIR / "AppxManifest.xml")
    if DEV:
        dev_manifest(STAGE_DIR / "AppxManifest.xml")

    # 2. MSIX visual assets
    msix_assets_src = ROOT / "assets" / "msix"
    msix_assets_dst = STAGE_DIR / "assets" / "msix"
    msix_assets_dst.mkdir(parents=True, exist_ok=True)
    for name in _MSIX_MANIFEST_ASSETS:
        src = msix_assets_src / name
        if not src.is_file():
            raise FileNotFoundError(f"Missing {src}; run tools/make_msix_assets.py first")
        shutil.copy2(src, msix_assets_dst / name)

    # 2b. Widgets board icon and picker screenshots, plus the interface metadata the
    # manifest's proxyStub entry points at (from the MIT-licensed Windows App SDK).
    shutil.copytree(ROOT / "assets" / "widgets", STAGE_DIR / "assets" / "widgets")
    winmd = MANIFEST_SRC.parent / "Microsoft.Windows.Widgets.winmd"
    digest = hashlib.sha256(winmd.read_bytes()).hexdigest()
    if digest != WIDGETS_WINMD_SHA256:
        raise RuntimeError(f"{winmd} changed (sha256 {digest}); review it and update the pin")
    shutil.copy2(winmd, STAGE_DIR / winmd.name)
    shutil.copy2(MANIFEST_SRC.parent / "ThirdPartyNotices.txt", STAGE_DIR / "ThirdPartyNotices.txt")

    # 3. Python 3.14 runtime + pymsalruntime (v1: Outlook + To Do only)
    py_base = Path(sys.base_prefix)
    dst_py = STAGE_DIR / "python"
    _copy_python_runtime(py_base, dst_py)
    dst_site = dst_py / "Lib" / "site-packages"
    _copy_pymsalruntime(site_packages_src, dst_site)

    # 4. Application code + tray icon under app/
    dst_app = STAGE_DIR / "app"
    shutil.copytree(
        ROOT / "deskwidgets",
        dst_app / "deskwidgets",
        ignore=lambda d, names: _ignore_pycache(d, names)
        + [n for n in names if n in {"google_client.json", "google_token.bin"}],
    )
    (dst_app / "assets").mkdir(parents=True, exist_ok=True)
    shutil.copy2(ROOT / "assets" / "tray.ico", dst_app / "assets" / "tray.ico")
    _bundle_google_client(dst_app / "deskwidgets" / "google_client.json")

    # 5. Resolve `pythonw.exe -m deskwidgets` from any working directory (e.g. System32)
    (dst_site / "deskwidgets.pth").write_text("..\\..\\..\\app\n", encoding="utf-8")


def dev_manifest(path: Path):
    """Give the staged manifest a dev identity: name, display names, and COM class id.

    Every replacement must hit an exact count, so a manifest edit can never silently
    ship a dev build that collides with the Store install.
    """
    text = path.read_text(encoding="utf-8")
    store_name = 'Name="Norvan.DeskLiteWidgetsCalendarToDoforOutlook"'
    store_class = "992b402b-4e3e-4471-8ff5-6165ad638fac"
    for old, new, count in (
        (store_name, store_name[:-1] + DEV_NAME_SUFFIX + '"', 1),
        (store_class, DEV_CLASS_ID, 2),
        ('DisplayName="Desk Lite"', 'DisplayName="Desk Lite (Dev)"', 1),
        ("<DisplayName>Desk Lite Widgets", "<DisplayName>Desk Lite Widgets (Dev)", 1),
    ):
        found = text.count(old)
        if found != count:
            raise RuntimeError(f"dev manifest: expected {count} x {old!r}, found {found}")
        text = text.replace(old, new)
    path.write_text(text, encoding="utf-8")


def _bundle_google_client(target: Path):
    """Ship the app's Google installed-app client (enables "Connect Google Calendar").

    The client file never lives in the public repo: it comes from DESKLITE_GOOGLE_CLIENT or
    packaging/google_client.json (git-ignored). Google treats an installed app's client
    secret as non-confidential, and the sign-in also uses PKCE. Only the checked fields
    are written, never the rest of the downloaded file.
    """
    sys.path.insert(0, str(ROOT))
    from deskwidgets.googlecal import load_client

    source = os.environ.get("DESKLITE_GOOGLE_CLIENT") or str(ROOT / "packaging" / "google_client.json")
    if not os.path.isfile(source):
        print(f"WARNING: no Google client at {source}; building WITHOUT Google Calendar.")
        return
    client = load_client(source)
    if client is None:
        raise RuntimeError(f"{source} is not a Google 'Desktop app' OAuth client file")
    target.write_text(json.dumps(client, indent=1), encoding="utf-8")
    client_id = client["installed"]["client_id"]
    print(f"Google Calendar: bundled client {client_id[:12]}... ({len(client_id)} chars)")


_SMOKE_CODE = """
import codecs, email.utils, hashlib, json, os, sys, traceback, urllib.parse
import tkinter, pymsalruntime
import deskwidgets.app, deskwidgets.auth, deskwidgets.graph, deskwidgets.googlecal
import deskwidgets.log, deskwidgets.tray, deskwidgets.winapi, deskwidgets.widgethost, deskwidgets.widgetview
r = tkinter.Tk(); r.withdraw(); r.destroy()
assert deskwidgets.winapi._msix_startup_enabled() is False
p = deskwidgets.winapi.icon_path()
assert os.path.isfile(p), p
try:
    1 / 0
except ZeroDivisionError as exc:
    traceback.format_exc()
    deskwidgets.log.error_kind(exc)
urllib.parse.urlsplit("https://b\\u00fccher.example/x").hostname
for cp in ("cp1250", "cp1251", "cp1252", "cp1253", "cp1254", "cp1255", "cp1256", "cp1257",
           "cp1258", "cp874", "cp932", "cp936", "cp949", "cp950", "mbcs", "oem"):
    codecs.lookup(cp)
hashlib.sha256(b"x").hexdigest()
json.loads(json.dumps({"a": 1}))
email.utils.parsedate_to_datetime("Mon, 30 Nov 2026 10:00:00 GMT")
assert "platform" not in sys.modules, "pymsalruntime platform patch missing"
if os.path.isfile(deskwidgets.googlecal._BUNDLED_CLIENT):
    assert deskwidgets.googlecal.GoogleCal(None).client() is not None, "bundled Google client unreadable"
assert "google_auth_oauthlib" not in sys.modules and "ssl" not in sys.modules
if CHECK_PYC:
    stale = [n for n, m in list(sys.modules.items())
             if getattr(m, "__cached__", None) and not os.path.exists(m.__cached__)]
    assert not stale, f"compiled at launch (no shipped .pyc): {stale}"
open(MARKER, "w", encoding="utf-8").write(f"SMOKE_OK {len(sys.modules)}")
"""


def _isolated_env():
    return {
        "SYSTEMROOT": os.environ.get("SYSTEMROOT", r"C:\Windows"),
        "WINDIR": os.environ.get("WINDIR", r"C:\Windows"),
        "LOCALAPPDATA": os.environ.get("LOCALAPPDATA", ""),
        "TEMP": os.environ.get("TEMP", ""),
        "TMP": os.environ.get("TMP", ""),
        "PATH": os.environ.get("SYSTEMROOT", r"C:\Windows") + r"\System32",
        "PYTHONDONTWRITEBYTECODE": "1",
        "PYTHONHOME": r"C:\NonExistentPythonHome",
    }


def smoke_test(exe_name, check_pyc):
    """Run the staged runtime from System32 with -B -I and a hostile PYTHONHOME, as MSIX does."""
    import tempfile

    staged = STAGE_DIR / "python" / exe_name
    with tempfile.TemporaryDirectory() as tmp:
        marker = Path(tmp) / "smoke.txt"
        code = f"CHECK_PYC = {bool(check_pyc)}\nMARKER = {str(marker)!r}\n" + _SMOKE_CODE
        result = subprocess.run(
            [str(staged), "-B", "-I", "-c", code],
            cwd=r"C:\Windows\System32",
            env=_isolated_env(),
            capture_output=True,
            text=True,
            check=False,
            timeout=120,
        )
        ok = result.returncode == 0 and marker.is_file()
        if not ok:
            raise RuntimeError(
                f"Staged smoke test failed ({exe_name}, check_pyc={check_pyc}, "
                f"exit {result.returncode}):\n{result.stdout}\n{result.stderr}"
            )
        print(exe_name, marker.read_text(encoding="utf-8"))


def compile_bytecode():
    """Ship .pyc files so launches do not recompile every module.

    MSIX install rewrites file timestamps and WindowsApps is read-only, so timestamp .pyc
    files would never match and could never be rewritten. Unchecked-hash .pyc files are
    safe because each package version installs its own immutable copy.
    """
    for cache_dir in list(STAGE_DIR.rglob("__pycache__")):
        shutil.rmtree(cache_dir)
    for sub in (STAGE_DIR / "python" / "Lib", STAGE_DIR / "app"):
        ok = compileall.compile_dir(
            str(sub),
            quiet=1,
            workers=1,
            optimize=0,
            stripdir=str(STAGE_DIR),
            invalidation_mode=py_compile.PycInvalidationMode.UNCHECKED_HASH,
        )
        if not ok:
            raise RuntimeError(f"compileall failed in {sub}")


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


def main(argv=None):
    import argparse
    import tempfile

    global DEV, STAGE_DIR
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--dev",
        action="store_true",
        help="stage a side-by-side test copy (own identity) and skip packing",
    )
    args = parser.parse_args(argv)
    DEV = args.dev
    if DEV:
        STAGE_DIR = DIST_DIR / "msix_stage_dev"
    site_src = _find_site_packages()
    with tempfile.TemporaryDirectory() as tmp_site:
        if STAGE_DIR in site_src.parents:
            tmp_path = Path(tmp_site)
            _copy_pymsalruntime(site_src, tmp_path)
            site_src = tmp_path
        print("Staging MSIX payload...")
        stage(site_src)
    print("Running isolated smoke test from System32...")
    smoke_test("python.exe", check_pyc=False)
    print("Compiling bytecode...")
    compile_bytecode()
    smoke_test("python.exe", check_pyc=True)
    smoke_test("pythonw.exe", check_pyc=True)  # the executable the package actually launches
    (STAGE_DIR / "python" / "python.exe").unlink()
    if DEV:
        print("Dev copy staged. Register it (Developer Mode) with:")
        print(f'  Add-AppxPackage -Register "{STAGE_DIR / "AppxManifest.xml"}"')
        return
    makeappx = find_makeappx()
    if not makeappx:
        print("MakeAppx.exe not found yet; staging complete at", STAGE_DIR)
        sys.exit(2)
    pack(makeappx)


if __name__ == "__main__":
    main()
