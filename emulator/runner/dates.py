"""Fechas: tokens de formato, autocampo y derivadas de fecha."""
from __future__ import annotations

import re
from collections.abc import Callable
from .core import Ctx, Unsupported, lit, q

_DATE_TOKENS = {"year": "year", "month": "month", "day": "day", "quarter": "quarter", "hour24": "hour", "minute": "minute",
                "second": "second", "dayOfWeek": "dayofweek", "dayOfYear": "dayofyear", "weekOfYear": "week"}


def _jfmt(p: str) -> str:  # patron Java/Qlik -> strptime
    for a, b in (("yyyy", "%Y"), ("YYYY", "%Y"), ("MM", "%m"), ("dd", "%d"), ("DD", "%d"), ("HH", "%H"), ("hh", "%H"),
                 ("mm", "%M"), ("ss", "%S"), ("fff", "%g")):
        p = p.replace(a, b)
    return re.sub(r"(?<!%)d", "%-d", re.sub(r"(?<!%)M", "%-m", p))  # M y d sueltos: sin cero a la izquierda (medido: 'M/d/yyyy' lee 9/9/2026)


_TRUNC = {"YEAR": ("year", "date"), "MONTH": ("month", "date"), "DAY": ("day", "date"),
          "HOUR": ("hour", "timestamp"), "MINUTE": ("minute", "timestamp"), "SECOND": ("second", "timestamp")}


def _derived(v: str, c: dict, suffix: str, fn: Callable[[str], str]) -> str:
    """columna nueva `<col>_<suffix>` por cada columna a procesar (el nombre no sale de newColumnName: medido en Qlik)"""
    return f"SELECT *, {', '.join(f'{fn(q(t))} AS {q(t + chr(95) + suffix)}' for t in c['columnsToProcess'])} FROM {v}"


_AUTO_DATES = ("%Y-%m-%d", "%m/%d/%Y", "%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S")


def _date(ctx: Ctx, v: str, k: str, c: dict) -> str:
    col = c["columnsToProcess"][0]
    S = f"CAST({q(col)} AS VARCHAR)"
    if k == "TRUNCATE_DATE":  # YearStart/MonthStart/Floor(x)/Floor(x*24)/24... AS [c_truncated]; WEEK y sub-segundos los rechaza el servidor
        if c["timeUnit"] not in _TRUNC:
            raise Unsupported(f"TRUNCATE_DATE {c['timeUnit']}: el servidor no lo compila")
        unit, kind = _TRUNC[c["timeUnit"]]
        ctx.converted_dates[f"{col}_truncated"] = kind
        return _derived(v, c, "truncated", lambda x: f"CAST(date_trunc('{unit}', TRY_CAST(CAST({x} AS VARCHAR) AS TIMESTAMP)) AS {kind.upper()})")
    if k == "EXTRACT_DATE_PARTS":
        src = S
        if ctx.locale.lower().startswith("en") and ctx.converted_dates.get(col) in ("date", "timestamp"):  # medido: el patron se aplica al texto M/D/YYYY de la fecha
            src = f"strftime({q(col)}, '%-m/%-d/%Y')" if ctx.converted_dates[col] == "date" else f"strftime({q(col)}, '%-m/%-d/%Y %-I:%M:%S %p')"
        ts = f"try_strptime({src}, {lit(_jfmt(c['datePattern']))})"
        prefix = c.get("newColumnRename") or col  # medido: con rename "fecha_" Qlik genera [fecha__day]
        parts = [f"{_DATE_TOKENS[t]}({ts}) AS {q(f'{prefix}_{t}')}" for t in _DATE_TOKENS if c.get(t)]
        for t in c:
            if c[t] is True and t not in _DATE_TOKENS and t not in ("shouldCreateNewColumn", "amPm"):
                raise Unsupported(f"date token {t}")
        return f"SELECT *, {', '.join(parts)} FROM {v}"
    if k in ("FORMAT_DATES", "MODIFY_DATES"):
        name = c.get("newColumnRename") or col
        d = f"TRY_CAST({S} AS DATE)"
        if k == "FORMAT_DATES":  # Date([c], 'YYYY-MM-DD') / Date([c], 'YYYYMMDD') (medido 2026-11-27: el resto de valores da 500)
            fmt = {"YYYYMMDD_DASH": "%Y-%m-%d", "YYYYMMDD": "%Y%m%d"}.get(c["format"])
            if fmt is None:
                raise Unsupported(f"FORMAT_DATES {c['format']}")
            e = f"strftime({d}, '{fmt}')"
        else:  # MODIFY_DATES: AddYears/AddMonths/Date(x + n*7)/Timestamp(x + n/24) segun la unidad (medido 2026-11-27)
            unit = c["timeUnit"]
            if c["useWith"] == "FIELD":
                if not c.get("column"):
                    raise Unsupported("MODIFY_DATES FIELD sin columna")
                n = f"TRY_CAST({q(c['column'])} AS BIGINT)"
            else:
                n = str(int(c["constantValue"]))
            steps = {"DAY": "INTERVAL 1 DAY", "WEEK": "INTERVAL 7 DAY", "MONTH": "INTERVAL 1 MONTH", "YEAR": "INTERVAL 1 YEAR"}
            subs = {"HOUR": "INTERVAL 1 HOUR", "MINUTE": "INTERVAL 1 MINUTE", "SECOND": "INTERVAL 1 SECOND",
                    "MILLISECOND": "INTERVAL 1 MILLISECOND", "MICROSECOND": "INTERVAL 1 MICROSECOND"}
            if unit in steps:
                e = f"CAST({d} + ({n}) * {steps[unit]} AS DATE)"
                ctx.converted_dates[name] = "date"
            elif unit in subs:  # Qlik: IF(...) time(...) Timestamp([c] + (n / 24)); sin parte de fecha devuelve solo la hora
                e = f"CAST({S} AS TIMESTAMP) + ({n}) * {subs[unit]}"
                ctx.converted_dates[name] = "timestamp"
            else:
                raise Unsupported(f"MODIFY_DATES {unit}")
        return f"SELECT *, {e} AS {q(name)} FROM {v}" if c["shouldCreateNewColumn"] and name != col else f"SELECT * REPLACE ({e} AS {q(col)}) FROM {v}"
    cast = "DATE" if k == "CONVERT_TO_DATE" else "TIMESTAMP"
    # auto: solo los formatos que Qlik reconoce con el SET en-US (medido: '2026/09/09', '09-09-2026' y 'M/D/YYYY hh:mm' dan NULL)
    auto = ", ".join(f"CAST(try_strptime({S}, '{fmt}') AS {cast})" for fmt in _AUTO_DATES)
    e = f"coalesce({auto})" if c["format"] == "auto" else f"CAST(try_strptime({S}, {lit(_jfmt(c['datePattern']))}) AS {cast})"
    name = c["newColumnRename"] or col
    ctx.converted_dates[name] = "date" if k == "CONVERT_TO_DATE" else "timestamp"
    return f"SELECT *, {e} AS {q(name)} FROM {v}" if c["shouldCreateNewColumn"] and name != col else f"SELECT * REPLACE ({e} AS {q(col)}) FROM {v}"
