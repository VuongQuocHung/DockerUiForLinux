# PyInstaller one-file build: uv run --no-sync pyinstaller scripts/docker-ui.spec
# -*- mode: python -*-
# See https://pyinstaller.org/en/stable/spec-files.html
import re

from PyInstaller.utils.hooks import collect_data_files, copy_metadata
from PyInstaller.utils.hooks.gi import GiModuleInfo

datas = collect_data_files("docker_ui")
for distribution in ("docker", "podman"):
    datas += copy_metadata(distribution)
binaries = []
hiddenimports = []

# PyInstaller has no hook for these two typelibs.
for namespace, version in (("Vte", "3.91"), ("Secret", "1")):
    info = GiModuleInfo(namespace, version)
    if not info.available:
        raise SystemExit(f"Missing the {namespace} {version} typelib")
    found_binaries, found_datas, found_imports = info.collect_typelib_data()
    binaries += found_binaries
    datas += found_datas
    hiddenimports += found_imports

a = Analysis(
    ["entry.py"],
    pathex=["../src"],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hooksconfig={
        "gi": {
            "module-versions": {"Gtk": "4.0", "Gdk": "4.0"},
            "icons": ["Adwaita", "hicolor"],
            "themes": [],
            "languages": [],
        }
    },
)

# Libraries the graphics drivers of the target system also load: an older
# bundled copy would break hardware rendering there.
_FROM_SYSTEM = re.compile(r"^(libstdc\+\+|libgcc_s|libwayland-|libfontconfig|libfreetype)")
a.binaries = [entry for entry in a.binaries if not _FROM_SYSTEM.match(entry[0])]

pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, a.binaries, a.datas, [], name="docker-ui", console=True, upx=False)
