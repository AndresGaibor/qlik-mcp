"""Origenes: simbolos del script de Qlik al frente y lectura de CSV o de una conexion."""
from __future__ import annotations

import os
from collections.abc import Callable
from .core import Ctx, Unsupported, _NUM_RE, lit, q


def _qlik_symbols(ctx: Ctx, view: str, text_cols: list[str], fields: list[str]) -> str:
    """Qlik guarda cada valor distinto de un campo una sola vez: los textos que interpreta como el mismo numero o la misma fecha
    quedan con el primer texto leido (medido: '1,200.50' sale como '1200.50' si ya habia un '1200.50'; '09/09/2026' como
    '2026-09-09'). Numeros: `_NUM_RE`; fechas: YYYY-MM-DD, M/D/YYYY, con hora o con T.
    shortcut: solo configuracion regional en-US; no se unifica un numero con una fecha ni se conocen todos los formatos de fecha."""
    if not text_cols:
        return view
    keys = []
    for f in text_cols:
        c = q(f)
        dt = ", ".join(f"try_strptime({c}, '{fmt}')" for fmt in ("%Y-%m-%d", "%m/%d/%Y", "%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S"))
        keys.append(f"CASE WHEN regexp_matches({c}, {lit(_NUM_RE)}) THEN 'n' || CAST(CAST(replace({c}, ',', '') AS DOUBLE) AS VARCHAR) "
                    f"ELSE 'd' || CAST(coalesce({dt}) AS VARCHAR) END AS {q('__k_' + f)}")
    inner = ctx.view(f"SELECT *, row_number() OVER () AS __rn, {', '.join(keys)} FROM {view}")
    cols = [f"CASE WHEN {q('__k_' + f)} IS NULL THEN {q(f)} ELSE first_value({q(f)}) OVER (PARTITION BY {q('__k_' + f)} ORDER BY __rn) END AS {q(f)}"
            if f in text_cols else q(f) for f in fields]
    return ctx.view(f"SELECT {', '.join(cols)} FROM {inner} ORDER BY __rn")  # la ventana reordena: se conserva el orden del archivo


def _source(ctx: Ctx, node: dict, sources: list[dict]) -> str:
    p = node["component"]["properties"]
    meta = next((s for s in sources if s["sourceId"] == (p.get("dataEntity") or {}).get("entityId")), None)
    if meta is None:
        # las fuentes de tipo connection no traen tablas en el .dfw: no se pueden emular
        raise Unsupported(f"fuente '{node.get('label')}' sin metadatos de tabla (conexion no emulable)")
    t = meta["tables"][0]
    fields = [f["name"] for f in t["fields"] if f.get("selected", True)]
    sel = ", ".join(q(f) for f in fields)
    if p["type"] == "dataset":
        path = os.path.join(ctx.data_dir, t["databaseName"])
        if not os.path.exists(path):
            raise FileNotFoundError(f"dataset {t['databaseName']} no esta en {ctx.data_dir}")
        raw = ctx.view(f"SELECT {sel} FROM read_csv({lit(path)}, header=true)")
        # Qlik recorta los espacios de los textos al leer un CSV y una celda vacia es texto vacio (cuenta como valor,
        # medido en el tenant); DuckDB no recorta y la lee como NULL. Las columnas numericas con vacios siguen con NULL.
        types = {r[0]: r[1].split("(")[0] for r in ctx.con.execute(f"DESCRIBE SELECT * FROM {raw}").fetchall()}
        trimmed = [f"coalesce(trim({q(f)}), '') AS {q(f)}" if types.get(f) == "VARCHAR" else q(f) for f in fields]
        return ctx.view(f"SELECT {', '.join(trimmed)} FROM {raw}")
    conn = t["dataconnectorName"]
    cfg = ctx.connections.get(conn)
    if not cfg:
        raise Unsupported(f"conexion '{conn}' sin configurar en connections.json")
    if cfg["type"] == "stub":
        # relleno para probar la forma de un flujo sin su base de datos: pocas filas enteras; el .dfw desidentificado no trae tipos,
        # asi que los textos, fechas y decimales no se ejercitan (shortcut: usar un duckdb/sqlite real si importan)
        cols = [f"((i * {n + 3}) % 97 + 1) AS {q(f)}" for n, f in enumerate(fields)]
        return ctx.view(f"SELECT {', '.join(cols)} FROM range({int(cfg.get('rows', 20))}) t(i)")
    if conn not in ctx.attached:
        kind = cfg["type"]  # duckdb | sqlite | postgres
        ctx.con.execute(f"INSTALL {kind}; LOAD {kind}") if kind != "duckdb" else None
        arg = cfg.get("path") or cfg["dsn"]
        ctx.con.execute(f"ATTACH {lit(arg)} AS {q(conn)} (TYPE {kind}, READ_ONLY)")
        ctx.attached.add(conn)
    schema, _, table = t["databaseName"].rpartition(".")
    if cfg["type"] != "postgres":
        schema = ""  # shortcut: sqlite/duckdb ignoran el esquema
    ref = ".".join(q(x) for x in [conn, schema, table] if x)
    return ctx.view(f"SELECT {sel} FROM {ref}")


def _per_col(ctx: Ctx, v: str, c: dict, fn: Callable[[str], str], token: str | None = None) -> str:
    """aplica fn(expr_sql) a columnsToProcess; en sitio o como columna nueva"""
    targets, new = c["columnsToProcess"], c.get("shouldCreateNewColumn")
    name = c.get("newColumnName") or c.get("newColumnRename")
    out = [f"{fn(q(x))} AS {q(x)}" if x in targets and not new else q(x) for x in ctx.cols(v)]
    if new:
        out += [f"{fn(q(t))} AS {q(name if name and len(targets) == 1 else t + '_new')}" for t in targets]
    return f"SELECT {', '.join(out)} FROM {v}"
