#!/usr/bin/env python3
"""Builds the SAP gateway bundle for a computer WITHOUT administrator rights (2026-12-15).

One zip, ``mgmg-sap.zip``: unzipped into the user's own folder on the computer that pushes SAP data, ``setup.ps1``
there sets everything up (START-HERE.txt). Inside, under ``mgmg-sap/``:

* ``setup.ps1``, ``run.ps1``, ``schedule.ps1``, ``lib.ps1``, ``START-HERE.txt`` (this folder);
* ``gateway/`` -- the SAP gateway (``sap-gateway/``: src, package.json, package-lock.json) with its packages already
  installed from the lock file; the HANA driver for Windows x64 only, which needs nothing but Windows' own DLLs
  (checked here), so nothing is installed on that computer but node.exe, which setup.ps1 fetches from nodejs.org;
* ``push/`` -- push-ar-aging.ps1, its settings example, check-push.ps1, install-task.ps1 (the administrator one).

No secret goes in: ``gateway/.env`` and ``push/push-settings.ps1`` are made on that computer by setup.ps1.

    python scripts/sap-gateway-push/no-admin/make_bundle.py ~/Downloads

Needs node and npm here (``npm ci`` from the gateway's lock file, install scripts off).
"""
from __future__ import annotations

import hashlib
import shutil
import struct
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
TOP = "mgmg-sap"
ZIP_NAME = "mgmg-sap.zip"
OWN_FILES = ("lib.ps1", "setup.ps1", "run.ps1", "schedule.ps1", "START-HERE.txt")
GATEWAY_FILES = ("package.json", "package-lock.json", ".env.example", "README.md")
PUSH_FILES = ("push-ar-aging.ps1", "push-settings.example.ps1", "check-push.ps1", "install-task.ps1", "README.md")
SECRETS = (".env", "push-settings.ps1")  # made on the computer itself, never bundled
KEEP_PLATFORM = "ntamd64"  # the HANA driver's Windows x64 build
DRIVER = Path("node_modules/@sap/hana-client/prebuilt") / KEEP_PLATFORM / "hana-client.node"
# What the Windows HANA driver may load: Windows' own DLLs and node.exe (N-API). A C++ runtime DLL here would need
# an installation (administrator) on that computer, so the build stops.
WINDOWS_DLLS = {
    "advapi32.dll", "bcrypt.dll", "crypt32.dll", "dbghelp.dll", "gdi32.dll", "iphlpapi.dll", "kernel32.dll",
    "ncrypt.dll", "netapi32.dll", "ntdll.dll", "ole32.dll", "oleaut32.dll", "psapi.dll", "rpcrt4.dll",
    "secur32.dll", "shell32.dll", "shlwapi.dll", "user32.dll", "userenv.dll", "version.dll", "winhttp.dll",
    "wldap32.dll", "ws2_32.dll", "node.exe",
}


def plan(root: Path = ROOT, here: Path = HERE) -> list[tuple[Path, str]]:
    """(source file, path in the zip) for everything except the installed packages."""
    gateway = root / "sap-gateway"
    push = root / "scripts" / "sap-gateway-push"
    items = [(here / name, f"{TOP}/{name}") for name in OWN_FILES]
    items += [(gateway / name, f"{TOP}/gateway/{name}") for name in GATEWAY_FILES]
    items += [(p, f"{TOP}/gateway/src/{p.name}") for p in sorted((gateway / "src").glob("*.js"))]
    items += [(push / name, f"{TOP}/push/{name}") for name in PUSH_FILES]
    for _, arcname in items:
        if arcname.rsplit("/", 1)[-1] in SECRETS:
            raise SystemExit(f"refusing to bundle a secret: {arcname}")
    return items


def prune_platforms(gateway: Path) -> list[str]:
    """Removes the HANA driver's other platforms (about 85 MB); returns their names."""
    prebuilt = gateway / DRIVER.parent.parent
    removed = []
    for folder in sorted(prebuilt.iterdir()):
        if folder.is_dir() and folder.name != KEEP_PLATFORM:
            shutil.rmtree(folder)
            removed.append(folder.name)
    if not (gateway / DRIVER).is_file():
        raise SystemExit(f"no Windows x64 HANA driver at {DRIVER}")
    return removed


def pe_imports(data: bytes) -> list[str]:
    """DLL names a Windows PE32+ file imports, delay-loaded ones included (lower case)."""
    if data[:2] != b"MZ":
        raise ValueError("not a Windows executable")
    pe = struct.unpack_from("<I", data, 0x3C)[0]
    if data[pe:pe + 4] != b"PE\0\0":
        raise ValueError("not a Windows executable")
    coff = pe + 4
    sections, optional_size = struct.unpack_from("<H", data, coff + 2)[0], struct.unpack_from("<H", data, coff + 16)[0]
    optional = coff + 20
    if struct.unpack_from("<H", data, optional)[0] != 0x20B:
        raise ValueError("not a 64-bit Windows file")
    directories = optional + 112
    table = []
    for i in range(sections):
        _, vsize, vaddr, rsize, rptr = struct.unpack_from("<8sIIII", data, optional + optional_size + 40 * i)
        table.append((vaddr, max(vsize, rsize), rptr))

    def offset(rva: int) -> int:
        for vaddr, size, rptr in table:
            if vaddr <= rva < vaddr + size:
                return rptr + rva - vaddr
        raise ValueError(f"address {rva:#x} is in no section")

    def name_at(rva: int) -> str:
        start = offset(rva)
        return data[start:data.index(b"\0", start)].decode("ascii").lower()

    names = []
    for index, size, name_field in ((1, 20, 12), (13, 32, 4)):  # imports, delay-load imports
        rva = struct.unpack_from("<I", data, directories + 8 * index)[0]
        if not rva:
            continue
        at = offset(rva)
        while True:
            name_rva = struct.unpack_from("<I", data, at + name_field)[0]
            if not name_rva:
                break
            names.append(name_at(name_rva))
            at += size
    return names


def build(out_dir: Path) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    target = out_dir / ZIP_NAME
    with tempfile.TemporaryDirectory(prefix="mgmg-sap-") as tmp:
        stage = Path(tmp)
        for source, arcname in plan():
            dest = stage / arcname
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, dest)
        gateway = stage / TOP / "gateway"
        subprocess.run(["npm", "ci", "--ignore-scripts", "--omit=dev", "--no-audit", "--no-fund"],
                       cwd=gateway, check=True, stdout=subprocess.DEVNULL)
        removed = prune_platforms(gateway)
        needs = set(pe_imports((gateway / DRIVER).read_bytes())) - WINDOWS_DLLS
        if needs:
            raise SystemExit(f"the Windows HANA driver needs more than Windows' own DLLs: {sorted(needs)}")
        files = sorted(p for p in stage.rglob("*") if p.is_file())
        if any(p.name in SECRETS for p in files):
            raise SystemExit("a secret file ended up in the bundle -- stopped")
        partial = target.with_suffix(".zip.part")
        with zipfile.ZipFile(partial, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
            for path in files:
                archive.write(path, path.relative_to(stage).as_posix())
        partial.replace(target)
    digest = hashlib.sha256(target.read_bytes()).hexdigest()
    print(f"{target}: {len(files)} files, {target.stat().st_size / 1e6:.1f} MB, sha256 {digest}")
    print(f"HANA driver: Windows x64 only (removed {', '.join(removed)}); it loads Windows' own DLLs only")
    return target


if __name__ == "__main__":
    build(Path(sys.argv[1]).expanduser() if len(sys.argv) > 1 else Path.cwd())
