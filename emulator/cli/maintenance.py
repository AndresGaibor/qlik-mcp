"""`dfemu cleanup|coverage|compare|validate`: diagnostico y validacion local."""
from __future__ import annotations

import argparse
import collections
import contextlib
import glob
import os
import sys
import uuid
from .. import compare, coverage, dfw, oracle
from ..bridge import BridgeError, DryRun, PREFIX, SafetyError
from ..remote import BASE_APP_ID, UnsupportedGraph
from . import common


def _coverage(a: argparse.Namespace) -> int:
    paths = a.files or coverage.default_paths()
    rows = coverage.report(paths, a.data, a.stub)
    counts: collections.Counter = collections.Counter()
    for path in paths:
        with contextlib.suppress(ValueError):  # el estado del archivo ya lo reporta coverage.report
            counts.update(coverage.processors_of(dfw.load(path)))
    print("processors usados en el corpus:")
    for (t, v), n in sorted(counts.items()):
        print(f"  {t}{'.' + v if v else ''}: {n}")
    print("archivos:")
    for path, estado, detalle in rows:
        print(f"  {estado:<18} {path}" + (f"  ({detalle[:90]})" if detalle else ""))
    resumen = collections.Counter(e for _, e, _ in rows)
    print("resumen: " + ", ".join(f"{k}={v}" for k, v in sorted(resumen.items())))
    return 1 if resumen.get(coverage.FALLA) else 0


def _conservado(nombre: str, prefijos: tuple[str, ...]) -> bool:
    return nombre.startswith(prefijos)


def _marca(nombre: str, prefijos: tuple[str, ...]) -> str:
    return " (conservado por --keep)" if _conservado(nombre, prefijos) else ""


def _cleanup(a: argparse.Namespace) -> int:
    for prefijo in a.keep:
        if not prefijo.startswith(PREFIX):
            sys.exit(f"error: --keep {prefijo}: el prefijo debe empezar por {PREFIX}")
    remote = common.Remote(common.make_bridge(a.apply))
    try:
        flows, files, autos = remote.list_emu()
    except (BridgeError, SafetyError) as e:
        sys.exit(f"error: {e}")
    prefijos = tuple(a.keep)
    for r in flows:
        print(f"app {r.name} ({r.app_id}){_marca(r.name, prefijos)}")
    for n in files:
        print(f"archivo {n}{_marca(n, prefijos)}")
    for x in autos:
        print(f"automatización {x['name']} ({x['id']}){_marca(x['name'], prefijos)}")
    flows = [r for r in flows if not _conservado(r.name, prefijos)]
    files = [n for n in files if not _conservado(n, prefijos)]
    autos = [x for x in autos if not _conservado(x["name"], prefijos)]
    if not flows and not files and not autos:
        print("nada que limpiar")
        return 0
    if not a.apply:
        print("[simulación] usa --apply para borrar")
        return 0
    gone = 0
    for r in flows:
        try:
            remote.discard(r.app_id)
        except BridgeError as e:  # el indice de items puede listar una app ya borrada (404): no hay nada que borrar
            if "404" not in str(e) and "Not Found" not in str(e):
                raise
            gone += 1
            print(f"ya no existe (entrada obsoleta del indice de Qlik): {r.name} ({r.app_id})")
    remote.discard_files(files)
    for x in autos:
        remote.discard_automation(x["id"])
    print(f"borrados: {len(flows) - gone} app(s), {len(files)} archivo(s), {len(autos)} automatización(es)")
    return 0


def _compare(a: argparse.Namespace) -> None:
    d = dfw.load(a.file)
    errs = dfw.validate(d)
    if errs:
        sys.exit("error: el .dfw no es valido: " + "; ".join(errs))
    from .. import runner
    try:
        targets = runner.run(d, a.data, a.out)
    except runner.Unsupported as e:
        sys.exit(f"no soportado por el emulador: {e}")
    try:
        local = compare.local_fingerprints([t["dest"] for t in targets], head=a.rows)
    except ValueError as e:
        sys.exit(f"error: {e}")
    bridge = common.make_bridge(a.apply)
    try:
        if a.app:
            script = common.Remote(bridge).script_of(a.app)  # solo lectura del original
        else:
            res = common.Remote(bridge).validity_of(d["dataflow"]["graph"], a.base_app or BASE_APP_ID)  # clon descartable
            if res.validity["status"] == "REJECTED" or not res.script:
                sys.exit(f"error: el servidor no generó script: {res.validity.get('label', '')}")
            script = res.script
        remote = oracle.run_script(bridge, script, uuid.uuid4().hex[:8], head=a.rows)
    except DryRun as e:
        print(f"[simulación] {e.method} {e.path}")
        sys.exit(0)
    except (BridgeError, SafetyError, UnsupportedGraph, oracle.OracleError) as e:
        sys.exit(f"error: {e}")
    diffs = compare.compare(local, remote)
    for m in diffs:
        print(m)
    if diffs:
        sys.exit(1)
    print("OK: sin diferencias")


def _validate(files: list[str]) -> int:
    """Valida los .dfw de cada patron; un patron sin archivos es un fallo, no un OK vacio."""
    bad = 0
    for pat in files:
        encontrados = sorted(glob.glob(pat)) or ([pat] if os.path.isfile(pat) else [])
        if not encontrados:
            print(f"FAIL {pat}: no existe")
            bad += 1
            continue
        for f in encontrados:
            errs = dfw.validate(dfw.load(f))
            print(("OK   " if not errs else "FAIL ") + f)
            for m in errs:
                print("   -", m)
            bad += bool(errs)
    return bad
