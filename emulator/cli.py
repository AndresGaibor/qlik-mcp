import argparse
import collections
import contextlib
import glob
import json
import os
import re
import sys
import unicodedata
import uuid

from . import __version__
from .console import utf8_stdout as _utf8_stdout
from . import calibrate, compare, coverage, dfw, jsonio, oracle, reload, scriptnode, tasks
from . import script as qvs
from .bridge import PREFIX, SANDBOX_SPACE_ID, Bridge, BridgeError, DryRun, SafetyError
from .remote import BASE_APP_ID, Remote, UnsupportedGraph


def _load_json(path: str) -> dict:
    """Lee un JSON del disco (workspace de una automatizacion, conexiones del .dfw)."""
    return jsonio.read_object(path)


def make_bridge(apply: bool) -> Bridge:
    return Bridge(apply=apply)


def _sanitize(s: str) -> str:
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode()
    return re.sub(r"[^A-Za-z0-9]+", "_", s).strip("_")


def _write_pull(data: dict, out: str) -> str:
    os.makedirs(out, exist_ok=True)
    base = _sanitize(data["dataflow"].get("name") or "") or _sanitize(data["appId"])
    text = json.dumps(data, ensure_ascii=False, indent=2)
    path = os.path.join(out, base + ".pull.json")
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            if f.read() != text:  # no sobrescribir un flujo distinto con el mismo nombre
                path = os.path.join(out, f"{base}_{data['appId'][:8]}.pull.json")
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)
    return path


def _validate_remote(files: list[str], apply: bool, base_app: str | None = None) -> int:
    remote = Remote(make_bridge(apply))
    bad = 0
    for pat in files:
        for f in sorted(glob.glob(pat)):
            res = remote.validity_of(dfw.load(f)["dataflow"]["graph"], base_app or BASE_APP_ID)
            status = res.validity["status"]
            print(f"{f}: {status}")
            for m in res.validity.get("nodesConstraintViolations") or []:
                print(f"   - {m['code']}: {m['title']}")
            if status == "REJECTED":
                print(f"   - {res.validity['label']}")
            bad += status in ("INVALID", "REJECTED")
    return bad


def _pull(a: argparse.Namespace) -> None:
    remote = Remote(make_bridge(False))  # pull es solo lectura
    try:
        if a.app_id:
            apps = [a.app_id]
        else:
            apps = [r.app_id for r in remote.list_dataflows(None if a.all_spaces else SANDBOX_SPACE_ID)]
    except (BridgeError, SafetyError) as e:
        sys.exit(f"error: {e}")
    failed = 0
    for app in apps:
        try:
            print(_write_pull(remote.pull(app), a.out))
        except (BridgeError, SafetyError) as e:
            failed += 1
            print(f"error en {app}: {e}", file=sys.stderr)
    if failed:
        sys.exit(1)


def _read_script(path: str) -> str:
    """El script de un `.qvs`, o el campo `script` de un `.json` (un .dfw o un volcado)."""
    with open(path, encoding="utf-8") as f:
        text = f.read()
    if path.endswith(".json"):
        return jsonio.texto(jsonio.loads_object(text, path).get("script"), f"{path}: campo `script`")
    return text


def _translate(a: argparse.Namespace) -> int:
    sql, reasons = qvs.translate(_read_script(a.file), a.data)
    if sql is None:
        print("no traducible:")
        for r in reasons:
            print(f"  - {r}")
        return 1
    print(sql)
    if a.run:
        rows, cols = qvs.run(sql)
        print(f"{len(rows)} filas, {len(cols)} columnas: {', '.join(cols)}")
    if a.compare:
        return _compare_translation(a, sql)
    return 0


def _compare_translation(a: argparse.Namespace, sql: str) -> int:
    """Ejecuta el script original en el tenant y lo compara con el resultado de la traduccion."""
    text = _read_script(a.file)
    stem = qvs.store_stem(text)
    if stem is None:
        print("error: el script no tiene STORE; no hay resultado que comparar")
        return 1
    path = os.path.join(a.out, "translated", stem + ".csv")
    qvs.write_csv(sql, path)
    local = {compare.stem_of(path): compare.fingerprint_of(f"({sql})")}  # en memoria: el CSV no distingue vacio de NULL
    try:
        remote = oracle.run_script(make_bridge(a.apply), text, uuid.uuid4().hex[:8])
    except DryRun as e:
        print(f"[simulación] {e.method} {e.path}")
        return 0
    except (BridgeError, SafetyError, oracle.OracleError) as e:
        print(f"error: {e}")
        return 1
    diffs = compare.compare(local, remote)
    for m in diffs:
        print(m)
    print("OK: sin diferencias" if not diffs else f"{len(diffs)} diferencias")
    return 1 if diffs else 0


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


def _cleanup(a: argparse.Namespace) -> None:
    for prefijo in a.keep:
        if not prefijo.startswith(PREFIX):
            sys.exit(f"error: --keep {prefijo}: el prefijo debe empezar por {PREFIX}")
    remote = Remote(make_bridge(a.apply))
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
        return
    if not a.apply:
        print("[simulación] usa --apply para borrar")
        return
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


def _compare(a: argparse.Namespace) -> None:
    d = dfw.load(a.file)
    errs = dfw.validate(d)
    if errs:
        sys.exit("error: el .dfw no es valido: " + "; ".join(errs))
    from . import runner
    try:
        targets = runner.run(d, a.data, a.out)
    except runner.Unsupported as e:
        sys.exit(f"no soportado por el emulador: {e}")
    try:
        local = compare.local_fingerprints([t["dest"] for t in targets], head=a.rows)
    except ValueError as e:
        sys.exit(f"error: {e}")
    bridge = make_bridge(a.apply)
    try:
        if a.app:
            script = Remote(bridge).script_of(a.app)  # solo lectura del original
        else:
            res = Remote(bridge).validity_of(d["dataflow"]["graph"], a.base_app or BASE_APP_ID)  # clon descartable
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


def _script_node(a: argparse.Namespace) -> int:
    with open(a.script, encoding="utf-8") as fh:
        text = fh.read()
    try:
        res = scriptnode.push_script_node(Remote(make_bridge(a.apply)), a.base_app or BASE_APP_ID, a.source, a.node, text, a.target)
    except DryRun as e:
        print(f"[simulación] {e.method} {e.path}")
        return 0
    except (BridgeError, SafetyError, UnsupportedGraph) as e:
        print(f"error: {e}")
        return 1
    status = res.validity.get("status")
    print(f"validez: {status}")
    for v in res.validity.get("nodesConstraintViolations") or []:
        print(f"   - {v.get('code')}: {v.get('title')}")
    if res.script:
        os.makedirs(os.path.dirname(a.out) or ".", exist_ok=True)
        with open(a.out, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(res.script.split("///$tab Generated", 1)[-1])
        print(f"script generado en {a.out}; para ejecutarlo en el tenant y compararlo con la traduccion: "
              f"dfemu translate {a.out} --compare --apply")
    return 0 if status in ("VALID", "UNCHANGED") else 1


def _reload(a: argparse.Namespace) -> int:
    b = make_bridge(a.apply)
    app = a.app
    try:
        if not re.fullmatch(r"[0-9a-f]{24}", app):  # 24 hex = id; si no, puede ser el nombre de un flujo
            try:
                app = Remote(make_bridge(False)).find(app).app_id
            except (BridgeError, SafetyError):
                # `valid_id` solo garantiza que la cadena se puede poner en una ruta: un nombre
                # como `no-es-un-id` lo pasaba y acababa en `v1/reloads` como si fuera una app.
                if not re.fullmatch(r"[A-Za-z0-9]{24}", app):
                    print(f"error: ni id de app ni flujo `{app}`")
                    return 1
        r = reload.run(b, app, wait_for=not a.no_wait, timeout=a.timeout, interval=a.interval)
    except DryRun as e:
        print(f"[simulación] {e.method} {e.path}")
        return 0
    except (BridgeError, SafetyError, ValueError) as e:
        print(f"error: {e}")
        return 1
    print(reload.summary(r))
    return 0 if r.get("ok") is not False else 1


def _task(a: argparse.Namespace) -> int:
    b = make_bridge(a.apply)
    try:
        if a.action == "ls":
            for t in tasks.list_tasks(b, a.app):
                print(f"{t.get('id')}  {'habilitada' if t.get('enabled') else 'deshabilitada'}  {t.get('name')}")
        elif a.action == "schedule":
            t = tasks.schedule(b, a.app, a.name, a.recurrence, a.timezone, a.enable)
            print(f"tarea {t.get('id')} creada ({'habilitada' if t.get('enabled') else 'deshabilitada'})")
        elif a.action == "chain":
            t = tasks.chain(b, a.app, a.name, a.after, a.on, a.enable)
            print(f"tarea {t.get('id')} creada: se ejecuta cuando {a.after} termina ({a.on})")
        elif a.action == "start":
            print(tasks.start(b, a.task).get("message", "iniciada"))
        elif a.action == "runs":
            for r in tasks.runs(b, a.task):
                print(f"{r.get('id')}  {r.get('status')}  {r.get('startedAt', '')}  {r.get('endedAt', '')}")
        elif a.action in ("enable", "disable"):
            tasks.set_enabled(b, a.task, a.action == "enable")
            print(f"tarea {'habilitada' if a.action == 'enable' else 'deshabilitada'}")
        elif a.action == "rm":
            tasks.delete(b, a.task)
            print("tarea borrada")
    except DryRun as e:
        print(f"[simulación] {e.method} {e.path}")
    except (BridgeError, SafetyError, ValueError) as e:
        print(f"error: {e}")
        if "CHO-012" in str(e):
            print("la tarea esta deshabilitada: habilitela con `task enable TAREA --apply`")
        return 1
    return 0


def utf8_stdout() -> None:
    """Fuerza UTF-8 en stdout/stderr (ver `emulator.console`); se llama al entrar en el CLI."""
    _utf8_stdout()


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
        from . import flowctl
        return flowctl.main(args[1:])
    if args[:1] == ["ui"]:
        from . import uictl
        return uictl.main(args[1:])
    ap = argparse.ArgumentParser(prog="dfemu", epilog="flow: control compacto de flujos para agentes (dfemu flow -h)")
    ap.add_argument("--version", action="version", version=f"dfemu {__version__}")
    sub = ap.add_subparsers(dest="cmd", required=True)
    v = sub.add_parser("validate")
    v.add_argument("files", nargs="+")
    v.add_argument("--remote", action="store_true", help="sube el grafo a un clon en el tenant y lee su validez")
    v.add_argument("--apply", action="store_true", help="ejecutar la subida (sin esto solo simula)")
    v.add_argument("--base-app", help="flujo a clonar (por omision DFEMU_BASE_APP); para grafos con subflows, el flujo del que vienen")
    c = sub.add_parser("calibrate", help="compara el validador local con el servidor sobre mutaciones")
    c.add_argument("--base", default="samples/fundamentos.dfw")
    c.add_argument("--apply", action="store_true", help="consultar al tenant (sin esto solo simula)")
    r = sub.add_parser("run", help="valida y ejecuta un .dfw")
    r.add_argument("file")
    r.add_argument("--data", default="data/practica", help="carpeta con los CSV de los datasets")
    r.add_argument("--out", default="out")
    r.add_argument("--connections", help="json: {conexion: {type: duckdb|sqlite|postgres, path|dsn}}")
    r.add_argument("--s3", action="store_true", help="escribir a S3/MinIO real (env S3_ENDPOINT, S3_KEY, S3_SECRET)")
    p = sub.add_parser("pull", help="descarga flujos del tenant (solo lectura) a un .pull.json")
    p.add_argument("app_id", nargs="?", help="id de la app del flujo")
    p.add_argument("--all", action="store_true", help="todos los flujos del espacio permitido")
    p.add_argument("--all-spaces", action="store_true", help="todos los flujos de todos los espacios")
    p.add_argument("--out", default="out/corpus")
    cp = sub.add_parser("compare", help="ejecuta el emulador y compara sus salidas con el tenant")
    cp.add_argument("file")
    origen = cp.add_mutually_exclusive_group(required=True)
    origen.add_argument("--app", help="id de la app del flujo original (solo lectura)")
    origen.add_argument("--push", action="store_true", help="sube el grafo a un clon descartable")
    cp.add_argument("--data", default="data/practica", help="carpeta con los CSV de los datasets")
    cp.add_argument("--out", default="out")
    cp.add_argument("--base-app", help="con --push: flujo a clonar (por omision DFEMU_BASE_APP)")
    cp.add_argument("--rows", type=int, default=0, metavar="N", help="compara tambien el texto de las primeras N filas (orden y formato)")
    cp.add_argument("--apply", action="store_true", help="ejecutar en el tenant (sin esto solo simula)")
    tk = sub.add_parser("task", help="programa, encadena, arranca y borra tareas de recarga de apps emu_")
    ap_apply = argparse.ArgumentParser(add_help=False)
    ap_apply.add_argument("--apply", action="store_true", help="ejecutar en el tenant (sin esto solo simula)")
    tsub = tk.add_subparsers(dest="action", required=True)
    t = tsub.add_parser("ls", help="lista las tareas de una app", parents=[ap_apply])
    t.add_argument("app")
    t = tsub.add_parser("schedule", help="recarga la app segun una regla RRULE", parents=[ap_apply])
    t.add_argument("app")
    t.add_argument("--name", required=True)
    t.add_argument("--recurrence", required=True, help="p. ej. RRULE:FREQ=DAILY;BYHOUR=3;BYMINUTE=0;BYSECOND=0")
    t.add_argument("--timezone", default="UTC")
    t.add_argument("--enable", action="store_true", help="crear habilitada (por omision queda deshabilitada)")
    t = tsub.add_parser("chain", help="recarga la app cuando termina otra tarea", parents=[ap_apply])
    t.add_argument("app")
    t.add_argument("--name", required=True)
    t.add_argument("--after", required=True, help="id de la tarea previa")
    t.add_argument("--on", default="succeeded", choices=tasks.STATUSES)
    t.add_argument("--enable", action="store_true")
    t = tsub.add_parser("start", help="arranca una tarea habilitada", parents=[ap_apply])
    t.add_argument("task")
    t = tsub.add_parser("runs", help="ultimas ejecuciones de una tarea", parents=[ap_apply])
    t.add_argument("task")
    for act, txt in (("enable", "habilita una tarea (hace falta para arrancarla)"), ("disable", "deshabilita una tarea")):
        t = tsub.add_parser(act, help=txt, parents=[ap_apply])
        t.add_argument("task")
    t = tsub.add_parser("rm", help="borra una tarea", parents=[ap_apply])
    t.add_argument("task")
    sn = sub.add_parser("script-node", help="crea un nodo `script` por API (copia de un flujo que ya tiene nodos script) y guarda el script que genera Qlik")
    sn.add_argument("--base-app", help="flujo con nodos script que se copia (por omision DFEMU_BASE_APP)")
    sn.add_argument("--source", required=True, help="etiqueta de la fuente de la que cuelga el nodo script")
    sn.add_argument("--node", required=True, help="etiqueta del nodo script a reutilizar")
    sn.add_argument("--script", required=True, help="archivo con el nuevo texto del script")
    sn.add_argument("--target", default="emu_script_node", help="nombre del archivo de salida (debe empezar por emu_)")
    sn.add_argument("--out", default="out/script_node.qvs", help="donde guardar el script generado por Qlik")
    sn.add_argument("--apply", action="store_true", help="ejecutar en el tenant (sin esto solo simula)")
    su = sub.add_parser("setup", help="instala la CLI de Qlik, crea el contexto (pide la API key) y fija el espacio de pruebas")
    su.add_argument("--yes", action="store_true", help="descargar la CLI sin preguntar")
    su.add_argument("--space", help="id del espacio de pruebas (si no, se elige de una lista)")
    su.add_argument("--base-app", help="id del flujo base (si no, se elige de una lista)")
    dr = sub.add_parser("doctor", help="comprueba el entorno (Python, CLI de Qlik, contexto, espacio, datos, escritura) sin tocar el tenant")
    dr.add_argument("--online", action="store_true", help="ademas prueba una lectura minima contra el tenant")
    cl = sub.add_parser("cleanup", help="borra apps, archivos y automatizaciones emu_* de los espacios permitidos")
    cl.add_argument("--apply", action="store_true", help="borrar de verdad (sin esto solo lista)")
    cl.add_argument("--keep", action="append", default=[], metavar="PREFIJO",
                    help="conserva los objetos cuyo nombre empieza por PREFIJO (repetible; debe empezar por emu_)")
    co = sub.add_parser("coverage", help="mide que processors usa el corpus y que se puede ejecutar")
    co.add_argument("files", nargs="*", help="archivos .dfw (por omision, samples/**/*.dfw)")
    co.add_argument("--stub", action="store_true", help="sirve las fuentes de base de datos con 20 filas de relleno para ver si el resto del flujo ejecuta")
    co.add_argument("--data", default="data/practica", help="carpeta con los CSV de los datasets")
    rl = sub.add_parser("reload", help="recarga una app emu_ por la API y sigue su estado")
    rl.add_argument("app", help="id de la app emu_ (o nombre de un flujo emu_)")
    rl.add_argument("--no-wait", action="store_true", help="lanza la recarga y no espera")
    rl.add_argument("--timeout", type=float, default=300, help="segundos de espera (por omision 300)")
    rl.add_argument("--interval", type=float, default=2, help="segundos entre consultas (por omision 2)")
    rl.add_argument("--apply", action="store_true", help="ejecutar en el tenant (sin esto solo simula)")
    mc = sub.add_parser("mcp", help="servidor MCP (stdio): herramientas para asistentes, permisos por riesgo y auditoria")
    mc.add_argument("--list", action="store_true", help="lista las herramientas con su riesgo y sale")
    mc.add_argument("--markdown", action="store_true", help="tabla del catalogo en Markdown (la de docs/MCP.md)")
    sc = sub.add_parser("script", help="lee, escribe y valida el script de una app")
    scs = sc.add_subparsers(dest="action", required=True)
    scg = scs.add_parser("get", help="imprime el script actual de la app (lectura)")
    scg.add_argument("app")
    scs_ = scs.add_parser("set", help="sube un .qvs como script de la app emu_")
    scs_.add_argument("app")
    scs_.add_argument("file")
    scs_.add_argument("--apply", action="store_true", help="escribir en el tenant (sin esto solo simula)")
    scv = scs.add_parser("validate", help="pide al servidor que valide un .qvs (no escribe)")
    scv.add_argument("file")
    au = sub.add_parser("automate", help="Qlik Automate: lista, crea, modifica, borra y ejecuta automatizaciones")
    aus = au.add_subparsers(dest="action", required=True)
    aus.add_parser("ls", help="lista automatizaciones").add_argument("--json", action="store_true")
    aus.add_parser("show", help="definicion completa de una automatizacion").add_argument("automation")
    aun = aus.add_parser("new", help="crea una automatizacion emu_ (dossier: JSON de workspace opcional)")
    aun.add_argument("name")
    aun.add_argument("--workspace", help="archivo JSON con el workspace del editor")
    aun.add_argument("--description", default="")
    aun.add_argument("--apply", action="store_true", help="escribir en el tenant (sin esto solo simula)")
    aur = aus.add_parser("rm", help="borra una automatizacion emu_")
    aur.add_argument("automation")
    aur.add_argument("--apply", action="store_true", help="escribir en el tenant (sin esto solo simula)")
    for action, text in (("enable", "habilita"), ("disable", "deshabilita"), ("run", "lanza una ejecucion de")):
        ap_ = aus.add_parser(action, help=f"{text} una automatizacion emu_")
        ap_.add_argument("automation")
        ap_.add_argument("--apply", action="store_true", help="escribir en el tenant (sin esto solo simula)")
    auc = aus.add_parser("copy", help="duplica una automatizacion emu_ con otro nombre")
    auc.add_argument("automation")
    auc.add_argument("name")
    auc.add_argument("--apply", action="store_true", help="escribir en el tenant (sin esto solo simula)")
    aus.add_parser("runs", help="ejecuciones de una automatizacion").add_argument("automation")
    tr = sub.add_parser("translate", help="traduce un script de Qlik (qvs o .pull.json) a SQL de DuckDB")
    tr.add_argument("file")
    tr.add_argument("--data", default="data/practica", help="carpeta con los CSV de los datasets")
    tr.add_argument("--run", action="store_true", help="ejecutar el SQL traducido")
    tr.add_argument("--compare", action="store_true", help="ejecutar el script en el tenant y comparar las huellas con la traduccion")
    tr.add_argument("--apply", action="store_true", help="con --compare: ejecutar en el tenant (sin esto solo simula)")
    tr.add_argument("--out", default="out")
    a = ap.parse_args(argv)
    if a.cmd == "validate":
        if a.remote:
            try:
                sys.exit(1 if _validate_remote(a.files, a.apply, a.base_app) else 0)
            except DryRun as e:
                print(f"[simulación] {e.method} {e.path}")
                sys.exit(0)
            except (BridgeError, SafetyError, UnsupportedGraph) as e:
                sys.exit(f"error: {e}")
        sys.exit(1 if _validate(a.files) else 0)
    if a.cmd == "calibrate":
        remote = Remote(make_bridge(a.apply))
        try:
            rows = calibrate.run_battery(dfw.load(a.base), lambda g: remote.validity_of(g).validity["status"])
        except DryRun as e:
            print(f"[simulación] {e.method} {e.path}")
            sys.exit(0)
        except (BridgeError, SafetyError, UnsupportedGraph) as e:
            sys.exit(f"error: {e}")
        print(calibrate.format_rows(rows))
        sys.exit(1 if calibrate.disagreements(rows) else 0)
    if a.cmd == "compare":  # sale con 1 si hay diferencias; 0 si no
        _compare(a)
        return 0
    if a.cmd == "reload":
        return _reload(a)
    if a.cmd == "mcp":
        from . import mcp as mcp_mod
        return mcp_mod.main(["--list"] if a.list else ["--markdown"] if a.markdown else [])
    if a.cmd == "script-node":
        sys.exit(_script_node(a))
    if a.cmd == "automate":
        from . import automate as au_mod
        b = make_bridge(getattr(a, "apply", False))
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
    if a.cmd == "script":
        b = make_bridge(getattr(a, "apply", False))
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
    if a.cmd == "task":
        sys.exit(_task(a))
    if a.cmd == "setup":
        from . import setup
        try:
            return setup.run(a.yes, a.space, a.base_app)
        except (setup.SetupError, BridgeError, EOFError) as e:
            sys.exit(f"error: {e}")
    if a.cmd == "doctor":
        from . import doctor

        return doctor.run(online=a.online)
    if a.cmd == "cleanup":
        _cleanup(a)
        return 0
    if a.cmd == "coverage":
        sys.exit(_coverage(a))
    if a.cmd == "translate":
        sys.exit(_translate(a))
    if a.cmd == "pull":
        if not (a.app_id or a.all or a.all_spaces):
            ap.error("pull requiere APP_ID, --all o --all-spaces")
        _pull(a)
        return 0
    if _validate([a.file]):
        sys.exit("no se ejecuta: el .dfw no es valido")
    from . import runner
    conns = _load_json(a.connections) if a.connections else {}
    s3 = {"endpoint": os.environ["S3_ENDPOINT"], "key": os.environ["S3_KEY"], "secret": os.environ["S3_SECRET"]} if a.s3 else None
    try:
        for destino in runner.run(dfw.load(a.file), a.data, a.out, conns, s3):
            emulado = "  [qvd emulado como parquet]" if destino["emulated_qvd"] else ""
            print(f"  -> {destino['dest']}  ({destino['rows']} filas){emulado}")
    except runner.Unsupported as e:
        sys.exit(f"no soportado por el emulador: {e}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
