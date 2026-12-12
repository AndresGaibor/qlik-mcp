"""`dfemu doctor`: comprueba el entorno antes de usar el tenant, sin imprimir secretos ni el host.

Cada comprobación devuelve un `Resultado` y el informe separa lo que **falta** (rompe el uso) de lo
que es un **aviso** (opcional: navegador para `dfemu ui`, conexión con el tenant para `--online`).
Regla de seguridad del repo: aquí nunca se imprime la API key, ni el host del tenant, ni ids.
"""
from __future__ import annotations

import os
import shutil
import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from . import __version__, bridge, policy, redact

OK, FALTA, AVISO = "ok", "falta", "aviso"
_PLACEHOLDER_SPACE = "000000000000000000000000"
_PLACEHOLDER_BASE = "00000000-0000-0000-0000-000000000001"


@dataclass(frozen=True)
class Resultado:
    """Una comprobación: `estado` dice si está bien, falta o es opcional; `arreglo` cómo resolverlo."""

    nombre: str
    estado: str
    detalle: str = ""
    arreglo: str = ""

    @property
    def rompe(self) -> bool:
        return self.estado == FALTA


def _sin_host(texto: str) -> str:
    """Quita URL y host: el mismo filtro que usan los errores del MCP (`emulator/redact.py`)."""
    return redact.texto(texto, limite=len(texto))


def check_python() -> Resultado:
    v = sys.version_info
    actual = f"{v.major}.{v.minor}.{v.micro}"
    if (v.major, v.minor) >= (3, 11):
        return Resultado("python", OK, actual)
    return Resultado("python", FALTA, actual, "instale Python 3.11 o superior")


def check_paquete() -> Resultado:
    try:
        from importlib.metadata import PackageNotFoundError, version

        instalada = version("dfemu")
    except PackageNotFoundError:
        return Resultado("paquete", AVISO, f"{__version__} sin instalar (se usa el repo)",
                         "pip install -e .  (o el wheel de release)")
    if instalada == __version__:
        return Resultado("paquete", OK, instalada)
    return Resultado("paquete", AVISO, f"codigo {__version__}, instalado {instalada}",
                     "pip install --upgrade --force-reinstall <wheel>")


def check_qlik(runner: bridge.Runner = bridge.qlik_runner) -> Resultado:
    exe = bridge._qlik_exe()
    if not (shutil.which(exe) or os.path.isfile(exe)):
        return Resultado("qlik-cli", FALTA, "no encontrada", "python -m emulator.cli setup")
    rc, _, err = runner(["version"])
    if rc != 0:
        # el binario de Chocolatey sin firma se bloquea en Windows (ver apartado 10 bis)
        return Resultado("qlik-cli", FALTA, _sin_host(err.strip())[:120],
                         "dfemu setup, o defina DFEMU_QLIK con el binario firmado")
    return Resultado("qlik-cli", OK, os.path.basename(exe))


def check_contexto(runner: bridge.Runner = bridge.qlik_runner) -> Resultado:
    """Cuenta los contextos de la CLI sin imprimir sus nombres (llevan el host del tenant)."""
    rc, out, err = runner(["context", "list"])
    if rc != 0:
        return Resultado("contexto", FALTA, _sin_host(err.strip())[:120], "dfemu setup")
    lineas = [ln for ln in out.splitlines() if ln.strip()]
    if not lineas:
        return Resultado("contexto", FALTA, "ninguno configurado", "dfemu setup")
    return Resultado("contexto", OK, f"{len(lineas)} entrada(s)")


def check_config(env: dict[str, str] | None = None) -> list[Resultado]:
    env = dict(os.environ if env is None else env)
    espacio = env.get("DFEMU_SPACE_ID", "")
    base = env.get("DFEMU_BASE_APP", "")
    if not espacio or espacio == _PLACEHOLDER_SPACE:
        estado_espacio = Resultado("espacio de pruebas", FALTA, "sin configurar", "dfemu setup")
    else:
        estado_espacio = Resultado("espacio de pruebas", OK, "configurado (solo objetos emu_)")
    if not base or base == _PLACEHOLDER_BASE:
        estado_base = Resultado("flujo base", AVISO, "sin configurar: no se podra clonar",
                                "dfemu setup --base-app <id>")
    else:
        estado_base = Resultado("flujo base", OK, "configurado")
    return [estado_espacio, estado_base]


def check_datos(root: Path) -> Resultado:
    csvs = [p for p in (root / "data").rglob("*") if p.suffix.lower() in (".csv", ".json")]
    dfws = sorted((root / "samples").glob("*.dfw"))
    if not dfws:
        return Resultado("corpus", AVISO, f"{len(csvs)} archivo(s) en data/, ningun .dfw",
                         "copie sus flujos en samples/ o use --file")
    return Resultado("corpus", OK, f"{len(csvs)} archivo(s) en data/, {len(dfws)} .dfw")


def check_escritura(root: Path) -> Resultado:
    destino = root / "out"
    try:
        destino.mkdir(parents=True, exist_ok=True)
        prueba = destino / ".dfemu-doctor"
        prueba.write_text("ok", encoding="utf-8")
        prueba.unlink()
    except OSError as e:
        return Resultado("escritura", FALTA, str(e)[:120], "de permiso de escritura a la carpeta out/")
    return Resultado("escritura", OK, "out/ escribible (ahí van los backups y la auditoría)")


def check_politica(root: Path) -> Resultado:
    """Qué espacios y prefijos puede escribir dfemu (dfemu.local.json). Sin host ni ids de espacio."""
    config = str(root / "dfemu.local.json")
    pol = policy.load(config)
    ignoradas = policy.avisos(config)
    if ignoradas:
        return Resultado("escritura-tenant", AVISO, pol.describe(),
                         arreglo=f"{len(ignoradas)} entrada(s) de write_spaces/write_prefixes ignoradas: revisa dfemu.local.json")
    return Resultado("escritura-tenant", OK, pol.describe())


def check_navegador(env: dict[str, str] | None = None) -> Resultado:
    """`dfemu ui` y `flow` necesitan playwright-cli y una sesión atada al Chrome del usuario."""
    env = dict(os.environ if env is None else env)
    if shutil.which("playwright-cli") is None:
        return Resultado("navegador", AVISO, "playwright-cli no instalado (solo hace falta para ui/flow)",
                         "python scripts/browser_setup.py")
    return Resultado("navegador", OK, f"sesion '{env.get('DFEMU_BROWSER_SESSION', 'chrome')}'")


def check_tenant(remote: Any = None) -> Resultado:
    """Lectura mínima contra el tenant: demuestra credenciales y permisos sin escribir nada."""
    if remote is None:
        from .remote import Remote

        remote = Remote(bridge.Bridge(apply=False))
    try:
        remote.list_dataflows()
    except Exception as e:  # noqa: BLE001 - cualquier fallo se informa igual, sin traza ni host
        return Resultado("tenant (lectura)", FALTA, _sin_host(f"{type(e).__name__}: {e}")[:160],
                         "revise la API key y el espacio: dfemu setup")
    return Resultado("tenant (lectura)", OK, "credenciales y listado funcionan")


def run(online: bool = False, root: Path | None = None, env: dict[str, str] | None = None,
        runner: bridge.Runner = bridge.qlik_runner, echo: Callable[[str], None] = print) -> int:
    """Imprime el informe y devuelve 0 si no falta nada obligatorio (los avisos no fallan)."""
    root = Path(root) if root else Path(bridge.ROOT)
    resultados = [check_python(), check_paquete(), check_qlik(runner), check_contexto(runner),
                  *check_config(env), check_datos(root), check_escritura(root), check_politica(root),
                  check_navegador(env)]
    if online:
        resultados.append(check_tenant())
    ancho = max(len(r.nombre) for r in resultados)
    for r in resultados:
        marca = {OK: "[ok]  ", FALTA: "[FALTA] ", AVISO: "[aviso] "}[r.estado]
        echo(f"{marca}{r.nombre:<{ancho}}  {r.detalle}")
        if r.arreglo and r.estado != OK:
            echo(f"        -> {r.arreglo}")
    faltan = [r.nombre for r in resultados if r.rompe]
    if faltan:
        echo(f"\nfalta: {', '.join(faltan)}")
        return 1
    echo("\ntodo lo obligatorio en orden" + ("" if online else " (sin comprobar el tenant: use --online)"))
    return 0
