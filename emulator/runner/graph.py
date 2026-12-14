"""Recorrido del grafo: processors, destinos y los STORE del script."""
from __future__ import annotations

import os
from .core import Ctx, Unsupported, lit, q
from .expr import _cond, qexpr
from .sources import _qlik_symbols, _source
from .typed import _typed


def run_processor(ctx: Ctx, t: str, cfg: dict, ins: list[str], node: dict) -> dict[str, str]:
    """devuelve {tipo_de_handle: vista}"""
    if not ins:  # un processor sin entrada es un grafo roto: mejor decirlo que generar SQL con un None dentro
        raise Unsupported(f"processor {t} sin entrada conectada")
    v = ins[0]
    D = lambda sql: {"DEFAULT": ctx.view(sql)}
    if t == "filter":
        conds = [_cond(f) for f in cfg["filters"]]
        w = (" AND " if cfg["logicalOpType"] == "ALL" else " OR ").join(conds)
        return {"DEFAULT": ctx.view(f"SELECT * FROM {v} WHERE {w}"), "REJECT": ctx.view(f"SELECT * FROM {v} WHERE NOT COALESCE({w}, false)")}
    if t == "field-selector":
        s = [x for x in cfg["selectors"] if x.get("selected", True)]
        return D(f"SELECT {'DISTINCT ' if cfg.get('distinct') else ''}{', '.join(q(x['path']) + ' AS ' + q(x['output'] or x['path']) for x in s)} FROM {v}")
    if t == "field-remover":
        drop = [x["path"] for x in cfg["selectors"] if x.get("selected", True)]
        return D(f"SELECT * EXCLUDE ({', '.join(q(x) for x in drop)}) FROM {v}")
    if t == "sort":
        return D(f"SELECT * FROM {v} ORDER BY {', '.join(q(s['fieldPath']) + (' DESC' if s['sortOrder'] == 'DESCENDING' else '') for s in cfg['sortFields'])}")
    if t == "fork":
        return {"DEFAULT": v, **{f"OPTIONAL_{i}": v for i in range(1, 10)}}
    if t == "union":
        return D(" UNION ALL BY NAME ".join(f"SELECT * FROM {i}" for i in ins) if cfg["unionAll"] else " UNION BY NAME ".join(f"SELECT * FROM {i}" for i in ins))
    if t == "join":
        izquierda, derecha = ins
        lc, rc = ctx.cols(izquierda), ctx.cols(derecha)
        quitar = {c["rightKey"] for c in cfg["conditions"] if not c.get("keepBothKeysInOutput")}
        rsel = [f"r.{q(c)} AS {q(c + '_1' if c in lc else c)}" for c in rc if c not in quitar]  # shortcut: colision -> sufijo _1
        kind = {"INNER_JOIN": "INNER", "LEFT_OUTER_JOIN": "LEFT", "RIGHT_OUTER_JOIN": "RIGHT", "FULL_OUTER_JOIN": "FULL"}[cfg["joinFunction"]]
        on = " AND ".join(f"l.{q(c['leftKey'])} = r.{q(c['rightKey'])}" for c in cfg["conditions"])
        # Orden de salida determinista: filas de la izquierda en su orden y al final las que solo estan a la derecha. NO es el orden
        # de Qlik, que no se pudo deducir (con claves unicas y ordenadas coincide; con claves repetidas agrupa por clave y reordena
        # las filas dentro del grupo): por eso la bateria compara los joins por contenido y no por orden.
        # En las filas solo-derecha la clave viene de la derecha (medido en FULL y RIGHT)
        lsel = "l.* EXCLUDE (__ln)"
        if kind in ("FULL", "RIGHT"):
            lsel += " REPLACE (" + ", ".join(f"coalesce(l.{q(c['leftKey'])}, r.{q(c['rightKey'])}) AS {q(c['leftKey'])}"
                                             for c in cfg["conditions"] if c["rightKey"] in quitar) + ")" if quitar else ""
        return D(f"SELECT {lsel}{''.join(', ' + x for x in rsel)} FROM (SELECT *, row_number() OVER () AS __ln FROM {izquierda}) l "
                 f"{kind} JOIN (SELECT *, row_number() OVER () AS __rn FROM {derecha}) r ON {on} "
                 f"ORDER BY l.__ln NULLS LAST, r.__rn")
    if t == "aggregate":
        ops = {"SUM": "sum", "COUNT": "count", "AVG": "avg", "MIN": "min", "MAX": "max", "MEDIAN": "median", "COUNT_DISTINCT": "count(DISTINCT"}
        g = [x["fieldPath"] for x in cfg["groupBy"]]
        sel = [q(x) for x in g]
        for o in cfg["operations"]:
            if o["operation"] not in ops:
                raise Unsupported(f"aggregate {o['operation']}")
            f = q(o["fieldPaths"][0])
            e = f"count(DISTINCT {f})" if o["operation"] == "COUNT_DISTINCT" else f"{ops[o['operation']]}({f})"
            sel.append(f"{e} AS {q(o['outputFieldPath'])}")
        if not g:
            return D(f"SELECT {', '.join(sel)} FROM {v}")
        # Qlik devuelve los grupos en el orden en que aparecen en la tabla de origen (medido); DuckDB no lo garantiza
        return D(f"SELECT {', '.join(sel)} FROM (SELECT *, row_number() OVER () AS __rn FROM {v}) "
                 f"GROUP BY {', '.join(q(x) for x in g)} ORDER BY min(__rn)")
    if t == "calculate-fields":
        return D(f"SELECT *, {', '.join(qexpr(c['expressionStatement']) + ' AS ' + q(c['newColumnName']) for c in cfg['calculateFields'])} FROM {v}")
    if t == "window":
        op = cfg["operationConfiguration"]
        kind = op["operationType"]
        part = ", ".join(q(x) for x in cfg["partitionByConfiguration"]["partitionByFieldList"])
        s = cfg["sortingConfiguration"]
        order = f"ORDER BY {q(s['sortBy'])} {'DESC' if s['sortOrder'] == 'DESCENDING' else ''}"
        over = f"{'PARTITION BY ' + part if part else ''} {order}"
        if kind in ("RANK", "ROW_NUMBER"):
            fn = f"{kind.lower()}()"
        else:
            # Window(agg(c), particion, 'ASC'|'DESC', orden[, 1, inicio, fin]) en el script de Qlik; sin rango, toda la particion
            f = q(op["operationFields"][0])
            num = f"TRY_CAST({f} AS DOUBLE)"
            fns = {"SUM": f"sum({num})", "AVG": f"avg({num})", "MIN": f"min({num})", "MAX": f"max({num})",
                   "COUNT": f"count({f})", "FIRST": f"first_value({f})", "LAST": f"last_value({f})",
                   "COUNT_DISTINCT": f"list({f})", "CONCATENATE": f"string_agg(CAST({f} AS VARCHAR), {lit(op.get('delimiter', ','))} ORDER BY CAST({f} AS VARCHAR))"}  # Concat ordena por el texto, no por el orden de la ventana (medido)
            if kind not in fns:
                raise Unsupported(f"window {kind}")
            r = cfg["rangeConfiguration"]
            bound = lambda t, n, unl: {"UNLIMITED": unl, "CURRENT": "CURRENT ROW", "PRECEDING": f"{n} PRECEDING", "FOLLOWING": f"{n} FOLLOWING"}[t]
            frame = (f"ROWS BETWEEN {bound(r['windowStartType'], r['windowStartValue'], 'UNBOUNDED PRECEDING')} AND "
                     f"{bound(r['windowEndType'], r['windowEndValue'], 'UNBOUNDED FOLLOWING')}")
            fn, over = fns[kind], f"{over} {frame}"
        # Qlik devuelve las filas en el orden de origen con la columna de la ventana (medido); no las reordena por ella
        expr = f"{fn} OVER ({over})"
        if kind == "COUNT_DISTINCT":  # DuckDB no admite DISTINCT con orden ni marco: se cuentan los distintos de la lista del marco
            expr = f"len(list_distinct({expr}))"
        if kind == "AVG":
            expr = f"CAST(printf('%.8g', {expr}) AS DOUBLE)"  # medido: Window(Avg()) llega con 8 cifras significativas
        return D(f"SELECT * EXCLUDE (__rn) FROM (SELECT *, {expr} AS {q(op['outputFieldName'])} "
                 f"FROM (SELECT *, row_number() OVER () AS __rn FROM {v})) ORDER BY __rn")
    if t == "unpivot":
        # CROSSTABLE(atributo, valor, n) de Qlik: las columnas no seleccionadas quedan como claves (en su orden), cada columna
        # seleccionada pasa a una fila por cada fila de origen, y los NULL se omiten. Los valores se mezclan como texto
        cols = cfg["unpivotColumns"]
        keys = [c for c in ctx.cols(v) if c not in cols]
        ksql = ", ".join(q(c) for c in keys)
        parts = [f"SELECT {ksql + ', ' if keys else ''}{lit(c)} AS {q(cfg['attributeColumn'])}, CAST({q(c)} AS VARCHAR) AS "
                 f"{q(cfg['valueColumn'])}, __rn, {i} AS __ord FROM (SELECT *, row_number() OVER () AS __rn FROM {v}) WHERE {q(c)} IS NOT NULL"
                 for i, c in enumerate(cols)]
        out = ", ".join([q(c) for c in keys] + [q(cfg["attributeColumn"]), q(cfg["valueColumn"])])
        return D(f"SELECT {out} FROM ({' UNION ALL '.join(parts)}) ORDER BY __rn, __ord")
    if t == "pivot":
        raise Unsupported("pivot: no se pudo crear por API (necesita un schemaEntityId que crea la interfaz), asi que no se verifico contra el tenant")
    if t == "sample":
        k = cfg["type"]
        if k == "SAMPLE_FIRST_ROWS":
            return D(f"SELECT * FROM {v} LIMIT {int(cfg['sampleFirstRowsConfiguration']['rowCount'])}")
        if k == "SAMPLE_RANDOM_ROWS":  # semilla fija: ejecuciones repetibles
            return D(f"SELECT * FROM {v} USING SAMPLE {float(cfg['sampleRandomRowsConfiguration']['rowShare'])}% (bernoulli, 42)")
        if k == "SAMPLE_N_RANDOM_ROWS":
            return D(f"SELECT * FROM {v} USING SAMPLE {int(cfg['sampleNRandomRowsConfiguration']['rowCount'])} ROWS (reservoir, 42)")
        raise Unsupported(f"sample {k}")
    if t == "edit-column":
        c = cfg["renameColumnConfiguration"]
        return D(f"SELECT * RENAME ({q(c['columnsToProcess'][0])} AS {q(c['newColumnName'])}) FROM {v}")
    if t == "subflow":
        sf = next(s for s in ctx.subflows if s["id"] == cfg["dataflowId"])
        return {"DEFAULT": next(iter(run_graph(ctx, sf["graph"], [], {"linkedSource": v}).values()))}
    if t == "script":
        raise Unsupported("script de Qlik: validado pero no ejecutable en el emulador")
    return _typed(ctx, t, cfg, v)


def run_graph(ctx: Ctx, graph: dict, sources: list[dict], bind: dict) -> dict:
    """ejecuta un grafo en orden topologico; devuelve {id_target: vista}. bind: {'linkedSource': vista} para subflows"""
    nodes = {n["id"]: n for n in graph["nodes"]}
    src_of = {e["targetHandle"]: e["sourceHandle"] for e in graph["edges"]}
    produced: dict[str, str] = {}
    targets: dict = {}
    pending = list(nodes.values())
    while pending:
        progress = False
        for n in list(pending):
            inc = n.get("handles", {}).get("incoming", [])
            if not all(h["id"] in src_of and src_of[h["id"]] in produced for h in inc if h["id"] in src_of or h["type"] == "DEFAULT"):
                continue
            ins = [produced[src_of[h["id"]]] for h in inc if h["id"] in src_of]
            ct, cfg = n["component"]["type"], n["component"]["properties"].get("configuration", {})
            if n["type"] == "source":
                out = {"DEFAULT": bind["linkedSource"] if ct == "linkedSource" else _source(ctx, n, sources)}
            elif n["type"] == "processor":
                out = run_processor(ctx, ct, cfg, ins, n)
            else:
                targets[n["id"]] = (n, ins[0])
                out = {}
            for h in n.get("handles", {}).get("outgoing", []):
                if h["type"] in out:
                    produced[h["id"]] = out[h["type"]]
            pending.remove(n)
            progress = True
        if not progress:
            raise RuntimeError("no se pudo resolver el orden de ejecucion (nodos sin conectar)")
    return {k: v[1] for k, v in targets.items()} if bind else targets


def _qlik_text_format(ctx: Ctx, view: str) -> str:
    """Formato de las celdas de un CSV como las escribe Qlik (medido en el tenant, ver 9 quater):
    un numero entero no lleva `.0`, y una fecha convertida usa el SET del script (en-US: M/D/YYYY y M/D/YYYY h:mm:ss TT).
    shortcut: solo en-US; otras configuraciones regionales conservan el formato ISO, y los decimales de segundo no se emulan."""
    swaps = []
    en = ctx.locale.lower().startswith("en")
    for name, typ in ((r[0], r[1].split("(")[0]) for r in ctx.con.execute(f"DESCRIBE SELECT * FROM {view}").fetchall()):
        c = q(name)
        if typ in ("DOUBLE", "FLOAT") and name in ctx.fixed_decimals:
            swaps.append(f"format('{{:.{ctx.fixed_decimals[name]}f}}', {c}) AS {c}")
        elif typ in ("DOUBLE", "FLOAT"):
            # Qlik escribe los numeros con 14 cifras significativas (medido: sqrt(2) -> 1.4142135623731) y sin `.0`;
            # shortcut: a partir de 1e14 se conserva el texto de DuckDB (no se midio como escribe Qlik esos valores)
            swaps.append(f"CASE WHEN abs({c}) < 1e14 THEN printf('%.14g', {c}) "
                         f"ELSE regexp_replace(CAST({c} AS VARCHAR), '[.]0$', '') END AS {c}")
        elif en and ctx.converted_dates.get(name) == "date" and typ == "DATE":
            swaps.append(f"strftime({c}, '%-m/%-d/%Y') AS {c}")
        elif en and ctx.converted_dates.get(name) == "timestamp" and typ.startswith("TIMESTAMP"):
            swaps.append(f"strftime({c}, '%-m/%-d/%Y %-I:%M:%S %p') AS {c}")
    return ctx.view(f"SELECT * REPLACE ({', '.join(swaps)}) FROM {view}") if swaps else view


def _write(ctx: Ctx, n: dict, view: str) -> dict:
    cfg = n["component"]["properties"]["configuration"]
    s = cfg["settings"]
    if s["format"] not in ("txt", "qvd", "parquet"):  # el servidor acepta otros valores; el emulador no los escribe
        raise Unsupported(f"target {s['format']}: validado pero no ejecutable en el emulador")
    name = s["fileName"].lstrip("/")
    s3 = "AmazonS3" in cfg.get("$datasourceId", "")
    emulated = s["format"] == "qvd"  # qvd es propietario: se escribe parquet
    fmt = "parquet" if s["format"] in ("qvd", "parquet") else "csv"
    suffix = ".qvd.parquet" if emulated else f".{s['extension']}"
    if s3 and ctx.s3:
        dest = f"s3://{name}{suffix}"
    else:
        dest = os.path.join(ctx.out_dir, "s3" if s3 else s.get("connectionName", "files"), name + suffix)
        os.makedirs(os.path.dirname(dest), exist_ok=True)
    opts = "FORMAT parquet" if fmt == "parquet" else "FORMAT csv, HEADER"
    if fmt == "csv":
        # lo que mide el oraculo es la recarga del CSV: ahi Qlik unifica los textos que son el mismo numero o fecha. Las expresiones
        # del flujo ven el texto de cada fila (medido: CUT sobre '09/09/2026' conserva '09/09/2026'), por eso se unifica al escribir.
        cols = ctx.cols(view)
        types = {r[0]: r[1].split("(")[0] for r in ctx.con.execute(f"DESCRIBE SELECT * FROM {view}").fetchall()}
        view = _qlik_symbols(ctx, view, [c for c in cols if types.get(c) == "VARCHAR"], cols)
        view = _qlik_text_format(ctx, view)
    ctx.con.execute(f"COPY (SELECT * FROM {view}) TO {lit(dest)} ({opts})")
    cuenta = ctx.con.execute(f"SELECT count(*) FROM {view}").fetchone()
    rows = cuenta[0] if cuenta else 0
    return {"target": n["label"], "dest": dest, "rows": rows, "emulated_qvd": emulated}


def run(d: dict, data_dir: str, out_dir: str, connections: dict | None = None,
        s3: dict | None = None) -> list[dict]:
    ctx = Ctx(data_dir, out_dir, connections, s3)
    ctx.subflows = d.get("subflows", [])
    ctx.locale = d.get("collationLocale") or ""
    targets = run_graph(ctx, d["dataflow"]["graph"], d["sources"], {})
    return [_write(ctx, n, v) for n, v in targets.values()]
