"""Donde vive el estado de dfemu: el usuario (`~/.dfemu`) o el repositorio (copia de trabajo).

Con el paquete instalado, `Path(__file__).parent.parent` es `site-packages`: el estado, `dfemu.local.json`,
`.tools/qlik` y `out/` acabarian dentro del venv. Aqui se decide una sola vez y todo lo demas lo pide.
No importa nada de `emulator`: lo cargan `emulator/__init__.py` y los modulos mas bajos.
"""
from __future__ import annotations

import os
from collections.abc import Mapping
from pathlib import Path

PACKAGE = Path(__file__).resolve().parent
ASSETS = PACKAGE / "assets"

# Ruta en el repositorio -> ruta dentro de `emulator/assets` (sin carpetas con punto: setuptools no las incluye).
# Son los documentos y skills que sirve el MCP como recursos; `scripts/bundle_assets.py` los copia.
BUNDLED: dict[str, str] = {
    "docs/MCP.md": "docs/MCP.md",
    "docs/banco-de-pruebas/01-hallazgos-api-qlik.md": "docs/01-hallazgos-api-qlik.md",
    "docs/banco-de-pruebas/05-cobertura-script.md": "docs/05-cobertura-script.md",
    "README.md": "README.md",
    ".agents/skills/dfemu/SKILL.md": "skills/dfemu/SKILL.md",
    ".agents/skills/qlik-cloud-mcp/SKILL.md": "skills/qlik-cloud-mcp/SKILL.md",
    ".agents/skills/qlik-aprendido/SKILL.md": "skills/qlik-aprendido/SKILL.md",
}


def repo_root() -> Path | None:
    """La copia de trabajo si el paquete se ejecuta desde ella; `None` si esta instalado."""
    candidato = PACKAGE.parent
    return candidato if (candidato / "pyproject.toml").is_file() else None


def home(env: Mapping[str, str] | None = None) -> Path:
    """Raiz del estado: `DFEMU_HOME`, si no la copia de trabajo, si no `~/.dfemu`."""
    valor = (os.environ if env is None else env).get("DFEMU_HOME", "")
    if valor:
        return Path(valor).expanduser()
    return repo_root() or Path.home() / ".dfemu"


def resource(root: Path, relpath: str) -> Path:
    """`root/relpath` si existe; si es un documento empaquetado y falta, su copia dentro del paquete."""
    destino = root / relpath
    if destino.exists() or relpath not in BUNDLED:
        return destino
    return ASSETS / BUNDLED[relpath]
