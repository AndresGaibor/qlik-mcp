"""`main` y `_dispatch`: punto de entrada y reparto por subcomando.

Cada subcomando tiene aqui su funcion pequena; `_HANDLERS` es la tabla que los ata al nombre
que llega de argparse. Anadir un subcomando es escribir su `_cmd_*` y una linea en la tabla.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from collections.abc import Callable

from .. import calibrate, dfw
from ..bridge import BridgeError, DryRun, SafetyError
from ..remote import UnsupportedGraph
from . import common
from .common import _load_json, utf8_stdout
from .maintenance import _cleanup, _compare, _coverage, _validate
from .parser import build_parser
from .pull import _pull, _validate_remote
from .remote_ops import _reload, _script_node, _task
from .translate import _translate


def main(argv: list[str] | None = None) -> int:
    """Punto de entrada del comando: una entrada invalida sale como `error:` y codigo 2.

    Sin esto, un `.dfw` que no es JSON o una ruta que no existe acababan en una traza de
    Python delante del usuario. Los `SystemExit` de argparse y de los subcomandos pasan
    tal cual: ahi el codigo de salida ya lo decide quien lo levanta.
    """
    utf8_stdout()
    try:
        return _dispatch(argv)
    except (OSError, ValueError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 2


def _dispatch(argv: list[str] | None = None) -> int:
    args = argv if argv is not None else sys.argv[1:]
    # `flow` y `ui` manejan el editor de Qlik Cloud por Chrome: apagados salvo opt-in; `flow types` no usa el navegador
    interfaz = args[:1] in (["flow"], ["ui"]) and args[:2] != ["flow", "types"]
    if interfaz and not any(os.environ.get(v) == "1" for v in ("DFEMU_ALLOW_UI", "DFEMU_MCP_ALLOW_UI")):
        print("error: la interfaz está desactivada; DFEMU_ALLOW_UI=1 la activa "
              "(docs/banco-de-pruebas/07-limitaciones-ui.md)", file=sys.stderr)
        return 2
    if args[:1] == ["flow"]:  # control compacto para agentes; ver flowctl y uictl
        from .. import flowctl
        return flowctl.main(args[1:])
    if args[:1] == ["ui"]:
        from .. import uictl
        return uictl.main(args[1:])
    ap = build_parser()
    a = ap.parse_args(argv)
    if a.cmd == "pull" and not (a.app_id or a.all or a.all_spaces):
        ap.error("pull requiere APP_ID, --all o --all-spaces")
    return _HANDLERS[a.cmd](a)


def _cmd_validate(a: argparse.Namespace) -> int:
    """Valida `.dfw` en local o, con --remote, subiendo el grafo a un clon del tenant."""
    if not a.remote:
        sys.exit(1 if _validate(a.files) else 0)
    try:
        sys.exit(1 if _validate_remote(a.files, a.apply, a.base_app) else 0)
    except DryRun as e:
        print(f"[simulación] {e.method} {e.path}")
        sys.exit(0)
    except (BridgeError, SafetyError, UnsupportedGraph) as e:
        sys.exit(f"error: {e}")


def _cmd_calibrate(a: argparse.Namespace) -> int:
    """Compara el validador local con el del servidor sobre mutaciones del flujo base."""
    remote = common.Remote(common.make_bridge(a.apply))
    try:
        rows = calibrate.run_battery(dfw.load(a.base), lambda g: remote.validity_of(g).validity["status"])
    except DryRun as e:
        print(f"[simulación] {e.method} {e.path}")
        sys.exit(0)
    except (BridgeError, SafetyError, UnsupportedGraph) as e:
        sys.exit(f"error: {e}")
    print(calibrate.format_rows(rows))
    sys.exit(1 if calibrate.disagreements(rows) else 0)


def _cmd_compare(a: argparse.Namespace) -> int:
    # sale con 1 si hay diferencias; 0 si no
    _compare(a)
    return 0


def _cmd_mcp(a: argparse.Namespace) -> int:
    if getattr(a, "mcp_action", None) in ("setup", "remove"):
        from ..mcp import clients
        return clients.run(remove=a.mcp_action == "remove", client=a.client,
                           filtro=getattr(a, "filter", "agent"), read_only=getattr(a, "read_only", False),
                           dry_run=a.dry_run)
    from .. import mcp as mcp_mod
    return mcp_mod.main(["--list"] if a.list else ["--markdown"] if a.markdown else [])


def _cmd_automate(a: argparse.Namespace) -> int:
    from .. import automate as au_mod
    b = common.make_bridge(getattr(a, "apply", False))
    try:
        if a.action == "ls":
            autos = au_mod.ls(b)
            if a.json:
                print(json.dumps(autos, ensure_ascii=False, indent=1))
            else:
                print("\n".join(f"{r.get('name')}  {r.get('id')}" for r in autos) or "sin automatizaciones")
        elif a.action == "show":
            print(json.dumps(au_mod.show(b, a.automation), ensure_ascii=False, indent=1))
        elif a.action == "new":
            workspace = _load_json(a.workspace) if a.workspace else None
            print(json.dumps(au_mod.new(b, a.name, workspace, a.description), ensure_ascii=False))
        elif a.action == "rm":
            au_mod.rm(b, a.automation)
            print("borrada" if a.apply else "lista para borrar (simulación)")
        elif a.action in ("enable", "disable"):
            print(json.dumps(getattr(au_mod, a.action)(b, a.automation), ensure_ascii=False))
        elif a.action == "copy":
            print(json.dumps(au_mod.copy(b, a.automation, a.name), ensure_ascii=False))
        elif a.action == "run":
            print(json.dumps(au_mod.run(b, a.automation), ensure_ascii=False))
        else:
            print(json.dumps(au_mod.runs(b, a.automation), ensure_ascii=False, indent=1))
    except DryRun as e:
        print(f"[simulación] {e.method} {e.path}")
    except (SafetyError, BridgeError) as e:
        sys.exit(f"error: {e}")
    return 0


def _cmd_script(a: argparse.Namespace) -> int:
    b = common.make_bridge(getattr(a, "apply", False))
    try:
        if a.action == "get":
            print(b.script_get(a.app), end="")
        elif a.action == "set":
            with open(a.file, encoding="utf-8", newline="") as f:
                b.script_set(a.app, f.read())
            print("script subido" if a.apply else "script listo (simulación)")
        else:
            with open(a.file, encoding="utf-8", newline="") as f:
                errors = b.script_validate(f.read())
            if errors:
                sys.exit("errores del servidor:\n" + "\n".join(f"  - {e}" for e in errors))
            print("OK: el script valida")
    except DryRun as e:
        print(f"[simulación] {e.method} {e.path}")
    except (SafetyError, BridgeError) as e:
        sys.exit(f"error: {e}")
    return 0


def _cmd_script_node(a: argparse.Namespace) -> int:
    sys.exit(_script_node(a))


def _cmd_task(a: argparse.Namespace) -> int:
    sys.exit(_task(a))


def _cmd_coverage(a: argparse.Namespace) -> int:
    sys.exit(_coverage(a))


def _cmd_translate(a: argparse.Namespace) -> int:
    sys.exit(_translate(a))


def _cmd_setup(a: argparse.Namespace) -> int:
    from .. import setup
    try:
        return setup.run(a.yes, a.space, a.base_app)
    except (setup.SetupError, BridgeError, EOFError) as e:
        sys.exit(f"error: {e}")


def _cmd_doctor(a: argparse.Namespace) -> int:
    from .. import doctor
    return doctor.run(online=a.online)


def _cmd_run(a: argparse.Namespace) -> int:
    """Valida y ejecuta un `.dfw` contra DuckDB (el subcomando por omision)."""
    if _validate([a.file]):
        sys.exit("no se ejecuta: el .dfw no es valido")
    from .. import runner
    conns = _load_json(a.connections) if a.connections else {}
    s3 = {"endpoint": os.environ["S3_ENDPOINT"], "key": os.environ["S3_KEY"],
          "secret": os.environ["S3_SECRET"]} if a.s3 else None
    try:
        for destino in runner.run(dfw.load(a.file), a.data, a.out, conns, s3):
            emulado = "  [qvd emulado como parquet]" if destino["emulated_qvd"] else ""
            print(f"  -> {destino['dest']}  ({destino['rows']} filas){emulado}")
    except runner.Unsupported as e:
        sys.exit(f"no soportado por el emulador: {e}")
    return 0


_HANDLERS: dict[str, Callable[[argparse.Namespace], int]] = {
    "automate": _cmd_automate,
    "calibrate": _cmd_calibrate,
    "cleanup": _cleanup,
    "compare": _cmd_compare,
    "coverage": _cmd_coverage,
    "doctor": _cmd_doctor,
    "mcp": _cmd_mcp,
    "pull": _pull,
    "reload": _reload,
    "run": _cmd_run,
    "script": _cmd_script,
    "script-node": _cmd_script_node,
    "setup": _cmd_setup,
    "task": _cmd_task,
    "translate": _cmd_translate,
    "validate": _cmd_validate,
}
