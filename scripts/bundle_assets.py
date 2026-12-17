"""Copia al paquete los documentos y skills que sirve el MCP (y la skill del plugin de Claude Code).

    python scripts/bundle_assets.py            # escribe las copias que cambiaron
    python scripts/bundle_assets.py --check    # no escribe: sale con 1 si alguna esta desactualizada

El wheel no lleva `docs/` ni `.agents/`: sin estas copias, un `dfemu` instalado serviria recursos vacios.
Las copias se commitean; `tests/test_assets.py` corre `--check` para que una skill editada sin copiar
falle en el CI.
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from emulator import paths  # noqa: E402
from emulator.console import utf8_stdout  # noqa: E402

PLUGIN_SKILL = ("plugins/qlik-mcp/skills/qlik-cloud-mcp/SKILL.md", ".agents/skills/qlik-cloud-mcp/SKILL.md")


def _pares() -> list[tuple[str, Path, Path]]:
    """(nombre para mostrar, origen, destino) de cada copia."""
    pares = [(f"emulator/assets/{dest}", ROOT / src, paths.ASSETS / dest) for src, dest in paths.BUNDLED.items()]
    destino, origen = PLUGIN_SKILL
    pares.append((destino, ROOT / origen, ROOT / destino))
    return pares


def _texto(origen: Path) -> bytes:
    """Contenido con saltos de linea LF: el mismo en Windows y en Linux."""
    return origen.read_bytes().replace(b"\r\n", b"\n")


def main(argv: list[str] | None = None) -> int:
    utf8_stdout()
    args = list(sys.argv[1:] if argv is None else argv)
    comprobar = "--check" in args
    if set(args) - {"--check"}:
        print("uso: python scripts/bundle_assets.py [--check]", file=sys.stderr)
        return 2
    viejos = 0
    for nombre, origen, destino in _pares():
        nuevo = _texto(origen)
        if destino.is_file() and destino.read_bytes() == nuevo:
            continue
        viejos += 1
        if comprobar:
            print(f"desactualizado: {nombre}")
            continue
        destino.parent.mkdir(parents=True, exist_ok=True)
        destino.write_bytes(nuevo)
        print(f"copiado: {nombre}")
    return 1 if comprobar and viejos else 0


if __name__ == "__main__":
    raise SystemExit(main())
