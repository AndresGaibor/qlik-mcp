"""Los instaladores se pueden parsear (no se ejecutan: descargan e instalan)."""
import shutil
import subprocess
from pathlib import Path

import pytest

INSTALL = Path(__file__).resolve().parent.parent / "scripts" / "install"


@pytest.mark.parametrize("nombre", ["install.sh", "uninstall.sh"])
def test_los_scripts_sh_tienen_sintaxis_valida(nombre):
    sh = shutil.which("sh")
    if sh is None:
        pytest.skip("no hay sh")
    p = subprocess.run([sh, "-n", str(INSTALL / nombre)], capture_output=True, text=True, check=False)
    assert p.returncode == 0, p.stderr


@pytest.mark.parametrize("nombre", ["install.ps1", "uninstall.ps1"])
def test_los_scripts_ps1_tienen_sintaxis_valida(nombre):
    ps = shutil.which("pwsh") or shutil.which("powershell")
    if ps is None:
        pytest.skip("no hay PowerShell")
    orden = ("$e=$null; [System.Management.Automation.Language.Parser]::ParseFile("
             f"'{INSTALL / nombre}', [ref]$null, [ref]$e) | Out-Null; if ($e) {{ exit 1 }}")
    p = subprocess.run([ps, "-NoProfile", "-Command", orden], capture_output=True, text=True, check=False)
    assert p.returncode == 0, p.stdout + p.stderr


@pytest.mark.parametrize("nombre", ["install.ps1", "uninstall.ps1", "install.sh", "uninstall.sh"])
def test_los_mensajes_son_ascii(nombre):
    """PowerShell 5 lee un .ps1 sin BOM como ANSI: una tilde rompe el texto."""
    (INSTALL / nombre).read_bytes().decode("ascii")
