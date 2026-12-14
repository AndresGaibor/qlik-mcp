"""Conversion de tipos de cada processor (SQL por columna)."""
from __future__ import annotations

from .. import dfw
from .core import BS, Ctx, Unsupported, lit, q
from .dates import _date, _derived
from .sources import _per_col

_ROUND = {"ROUND": "round", "CEIL": "ceil", "FLOOR": "floor"}


_FMT = {"THOUSAND_WITHOUT_DECIMAL": (0, False), "THOUSAND_WITH_1_DECIMAL": (1, False), "THOUSAND_WITH_2_DECIMAL": (2, False),
        "PERCENTAGE_WITHOUT_DECIMAL": (0, True), "PERCENTAGE_WITH_1_DECIMAL": (1, True), "PERCENTAGE_WITH_2_DECIMAL": (2, True)}


def _format_number(c: dict, x: str) -> str:
    """num([c], '#,##0.00', dec, mil) / num([c], '0.0%', ...); shortcut: sin formato personalizado (CUSTOM)"""
    if c["outputFormat"] not in _FMT:
        raise Unsupported(f"FORMAT_NUMBER {c['outputFormat']}")
    d, pct = _FMT[c["outputFormat"]]
    if pct:  # el porcentaje no lleva separador de miles
        return f"replace(format('{{:.{d}f}}', round({x} * 100, {d})), '.', {lit(c['decimalSeparator'])}) || '%'"
    body = f"format('{{:,.{d}f}}', round({x}, {d}))"
    return f"replace(replace(replace({body}, ',', chr(1)), '.', {lit(c['decimalSeparator'])}), chr(1), {lit(c['thousandSeparator'])})"


def _typed(ctx: Ctx, t: str, cfg: dict, v: str) -> dict[str, str]:
    k, D = str(cfg.get("type") or ""), (lambda sql: {"DEFAULT": ctx.view(sql)})
    if t == "math":
        c = cfg[dfw.TYPED["math"][k]]
        # Qlik: Sin, Cos, Tan, Log10, Log; el logaritmo de un no positivo es NULL (DuckDB daria error)
        unary = {"ABSOLUTE": "abs({x})", "NEGATE_NUMBERS": "(-{x})", "SQUARE_ROOT_NUMBERS": "sqrt({x})", "SIN_NUMBERS": "sin({x})",
                 "COS_NUMBERS": "cos({x})", "TAN_NUMBERS": "tan({x})", "EXPONENTIEL_NUMBERS": "exp({x})",
                 "LOGARITHM_NUMBERS": "CASE WHEN {x} > 0 THEN log10({x}) END", "NATURAL_LOGARITHM_NUMBERS": "CASE WHEN {x} > 0 THEN ln({x}) END"}
        if k in unary:
            return D(_per_col(ctx, v, c, lambda x: unary[k].format(x=x)))
        # operaciones con otro campo (mode WITH_FIELD) o con un valor fijo; hipotesis contrastada con el tenant en la bateria
        binary = {"MULTIPLY": "({x} * {r})", "ADD": "({x} + {r})", "SUBTRACT": "({x} - {r})", "DIVIDE": "({x} / {r})",
                  "MODULO": "({x} % {r})", "POW_NUMBERS": "pow({x}, {r})", "MIN_NUMBERS": "least({x}, {r})",
                  "MAX_NUMBERS": "greatest({x}, {r})"}
        if k not in binary:
            raise Unsupported(f"math {k}")
        rhs = q(c["selectedColumn"]) if c["mode"] == "WITH_FIELD" else str(c["constantValue"])
        return D(_per_col(ctx, v, c, lambda x: binary[k].format(x=x, r=rhs)))
    if t == "strings":
        c = cfg[dfw.TYPED["strings"][k]]
        S = lambda x: f"CAST({x} AS VARCHAR)"
        if k == "TRIM":
            return D(_per_col(ctx, v, c, lambda x: f"trim({S(x)})"))
        if k == "PROPERCASE":
            return D(_per_col(ctx, v, c, lambda x: f"array_to_string(list_transform(string_split(lower({S(x)}), ' '), lambda w: upper(w[1:1]) || w[2:]), ' ')"))
        if k == "REMOVE_NON_NUM_CHARS":
            return D(_per_col(ctx, v, c, lambda x: f"regexp_replace({S(x)}, '[^0-9]', '', 'g')"))
        if k == "UPPERCASE":
            return D(_per_col(ctx, v, c, lambda x: f"upper({S(x)})"))
        if k == "LOWERCASE":
            return D(_per_col(ctx, v, c, lambda x: f"lower({S(x)})"))
        # expresiones leidas en el script que genera Qlik (2026-11-23); los parametros finos (ancho del relleno, posiciones de
        # SUBSTRING) no se descubrieron: se emulan los valores por defecto del servidor (5)
        if k == "COMPUTE_LENGTH":  # Len([c]) AS [c_length]
            return D(_derived(v, c, "length", lambda x: f"length({S(x)})"))
        if k == "CONTAINS":  # IF(Index([c], 'v'), Dual('TRUE', -1), Dual('FALSE', 0)) AS [c_contains_v]
            val = lit(c["constantValue"])
            return D(_derived(v, c, f"contains_{c['constantValue']}",
                              lambda x: f"CASE WHEN strpos({S(x)}, {val}) > 0 THEN 'TRUE' ELSE 'FALSE' END"))
        if k == "PADDING":  # Repeat('0', 5 - Len([c])) & [c] | [c] & Repeat(...) segun paddingPosition (medido 2026-11-27)
            size = int(c.get("size", 5) or 5)
            ch = str(c.get("paddingCharacter", "0") or "0").replace("'", "''")
            rep = f"repeat('{ch}', greatest({size} - length({S('%s')}), 0))"
            if str(c.get("paddingPosition", "LEFT")).upper() == "RIGHT":
                return D(_per_col(ctx, v, c, lambda x: f"{S(x)} || " + rep % x))
            return D(_per_col(ctx, v, c, lambda x: rep % x + f" || {S(x)}"))
        if k == "SUBSTRING":  # Mid([c], desde[, largo]) con los argumentos que genera Qlik (medido 2026-11-27)
            cfg_sub = c

            def _sub(x: str) -> str:
                frm = cfg_sub.get("fromType", "FROM_BEGINNING")
                to = cfg_sub.get("toType", "TO_INDEX")  # sin claves Qlik genera Mid(c, 1, 5)
                idx = int(cfg_sub.get("fromIndex", 0) or 0)
                if frm == "FROM_BEGINNING":
                    start = "1"
                elif frm == "FROM_INDEX":
                    start = f"{idx + 1}"
                elif frm == "FROM_N_BEFORE_END":  # medido: Mid(c, Len(c) - (n-1))
                    n_end = int(cfg_sub.get("fromNBeforeEnd", 0) or 0)
                    start = f"(length({x}) - {max(n_end - 1, 0)})"
                else:
                    raise Unsupported(f"SUBSTRING {frm}")
                if to == "TO_END":  # todo el texto desde `start`
                    if frm == "FROM_BEGINNING":
                        return x  # Qlik no emite nada: el campo pasa igual
                    if frm == "FROM_N_BEFORE_END":  # Qlik: Coalesce(EmptyIsNull(Mid(...)),[c])
                        return f"coalesce(nullif(substr({x}, {start}), ''), {x})"
                    return f"substr({x}, {start})"
                if to == "TO_INDEX":
                    n = int(cfg_sub.get("toIndex", 5) or 5)
                    return f"substr({x}, {start}, {n if frm == 'FROM_BEGINNING' else n - idx + 1})"
                if to == "TO_N_BEFORE_END":  # Qlik: Mid([c], start, Len([c]) - n)
                    return f"substr({x}, {start}, length({x}) - {int(cfg_sub.get('toNBeforeEnd', 0) or 0)})"
                raise Unsupported(f"SUBSTRING {to}")

            return D(_per_col(ctx, v, c, _sub))
        if k == "CONVERT_TO_STRING":  # Text([c])
            return D(_per_col(ctx, v, c, S))
        if k == "REMOVE_NON_ALPHA_NUM_CHARS":  # KeepChar([c], ALPHA_NUM_CHARS); shortcut: solo letras ASCII y digitos
            return D(_per_col(ctx, v, c, lambda x: f"regexp_replace({S(x)}, '[^A-Za-z0-9]', '', 'g')"))
        if k == "MATCHES_PATTERN":  # IF(CountRegEx([c], regex), Dual('TRUE',-1), Dual('FALSE',0)) AS [c_matching] (medido 2026-11-27)
            pats = {"ANY_WORD_CASE_INSENSITIVE": "^[a-zA-Z]+$", "ANY_LITERAL_WITH_ALPHA_NUMERIC_CHARACTERS": "^[a-zA-Z0-9]+$",
                    "NUMBER": "^[0-9]+$", "A_WORD_IN_LOWERCASE": "^[a-z]+$", "A_WORD_IN_UPPERCASE": "^[A-Z]+$"}
            pat = pats.get(str(c.get("proposedPattern", "ANY_WORD_CASE_INSENSITIVE")))
            if pat is None:  # OTHER: el servidor responde 500 y no hay regex que copiar
                raise Unsupported(f"matches pattern {c.get('proposedPattern')}")
            return D(_derived(v, c, "matching", lambda x: f"CASE WHEN regexp_matches({S(x)}, '{pat}') THEN 'TRUE' ELSE 'FALSE' END"))
        if k == "REMOVE_CONSECUTIVE_CHARACTERS":  # ReplaceRegEx([c], '(\Q\\s\E){2,}', ' '): con el patron por defecto no cambia nada util
            return D(_per_col(ctx, v, c, S))
        if k == "CUT":  # EQUALS: IF(Match([c], 'a'), '', [c]); CONTAINS: Replace([c], 'a', ''); STARTS_WITH/ENDS_WITH: corta el borde; shortcut: sin regex
            c = cfg["cutConfiguration"]
            op, val = c["pattern"]["operator"], lit(c["pattern"]["value"])
            if op == "EQUALS":
                return D(_per_col(ctx, v, c, lambda x: f"CASE WHEN {S(x)} = {val} THEN '' ELSE {S(x)} END"))
            if op == "CONTAINS":
                return D(_per_col(ctx, v, c, lambda x: f"replace({S(x)}, {val}, '')"))
            if op == "STARTS_WITH":  # corta el prefijo cuando coincide
                return D(_per_col(ctx, v, c, lambda x: f"CASE WHEN starts_with({S(x)}, {val}) THEN substr({S(x)}, length({val}) + 1) ELSE {S(x)} END"))
            if op == "ENDS_WITH":  # corta el sufijo cuando coincide
                return D(_per_col(ctx, v, c, lambda x: f"CASE WHEN ends_with({S(x)}, {val}) THEN substr({S(x)}, 1, length({S(x)}) - length({val})) ELSE {S(x)} END"))
            raise Unsupported(f"strings CUT {op}")
        if k == "REPLACE_ON_VALUE":
            op, val, rep = c["cellValue"]["operator"], lit(c["cellValue"]["value"]), lit(c["replaceValue"])
            # matriz operador x metodo medida en el tenant (scripts de Qlik: Match, Left/Right con Len, Index)
            cond = {"EQUALS": lambda x: f"{S(x)} = {val}", "STARTS_WITH": lambda x: f"starts_with({S(x)}, {val})",
                    "ENDS_WITH": lambda x: f"ends_with({S(x)}, {val})", "CONTAINS": lambda x: f"contains({S(x)}, {val})"}.get(op)
            if cond and c["replaceMethod"] == "REPLACE_CELL_WITH_VALUE":  # toda la celda
                return D(_per_col(ctx, v, c, lambda x: f"CASE WHEN {cond(x)} THEN {rep} ELSE {S(x)} END"))
            if cond and c["replaceMethod"] == "REPLACE_MATCHING_WITH_VALUE":  # solo la parte que coincide (EQUALS: toda la celda)
                if op == "CONTAINS":
                    return D(_per_col(ctx, v, c, lambda x: f"replace({S(x)}, {val}, {rep})"))
                new = {"EQUALS": lambda x: rep, "STARTS_WITH": lambda x: f"{rep} || substr({S(x)}, length({val}) + 1)",
                       "ENDS_WITH": lambda x: f"substr({S(x)}, 1, length({S(x)}) - length({val})) || {rep}"}[op]
                return D(_per_col(ctx, v, c, lambda x: f"CASE WHEN {cond(x)} THEN {new(x)} ELSE {S(x)} END"))
        raise Unsupported(f"strings {k} {c.get('replaceMethod', '')}")
    if t == "numbers":
        if k == "REMOVE_NEGATIVE_VALUES":  # IF([c] < 0, Null(), [c]) AS [c]: siempre en sitio, aunque pida columna nueva
            c = cfg["removeNegativeValuesConfiguration"]
            return D(_per_col(ctx, v, {**c, "shouldCreateNewColumn": False},
                              lambda x: f"CASE WHEN TRY_CAST({x} AS DOUBLE) < 0 THEN NULL ELSE {x} END"))
        if k == "COMPARE_NUMBERS":  # IF([c] op valor, Dual('TRUE',-1), Dual('FALSE',0)) (medido 2026-11-27)
            cn = cfg["compareNumbersConfiguration"]
            ops = {"EQUALS": "=", "EQUAL": "=", "NOT_EQUALS": "<>", "GREATER_THAN": ">", "GREATER_OR_EQUAL": ">=",
                   "LESS_THAN": "<", "LESS_OR_EQUAL": "<=", "GREATER_THAN_OR_EQUAL": ">=", "LESS_THAN_OR_EQUAL": "<="}
            op = ops.get(cn.get("comparisonOperator", "EQUALS"))
            if op is None:
                raise Unsupported(f"compare numbers {cn.get('comparisonOperator')}")
            if cn.get("comparisonType") in ("FIELD", "OTHER_COLUMN") and cn.get("column"):
                rhs = f"TRY_CAST({q(cn['column'])} AS DOUBLE)"
            else:
                rhs = str(cn.get("constantValue", 0))
            return D(_per_col(ctx, v, cn, lambda x: f"CASE WHEN TRY_CAST({x} AS DOUBLE) {op} {rhs} THEN 'TRUE' ELSE 'FALSE' END"))
        if k == "ROUND_DOWN_REAL":  # IF([c] > 0, Floor([c]), Ceil([c])): hacia cero
            return D(_per_col(ctx, v, cfg["roundDownRealConfiguration"], lambda x: f"trunc(TRY_CAST({x} AS DOUBLE))"))
        if k in _ROUND:  # ROUND([c], 0.01) / CEIL([c], 0.1) / FLOOR([c], 0.1): paso 10^-precision (ROUND(x) si es 0)
            c, fn = cfg[dfw.TYPED["numbers"][k]], _ROUND[k]
            p = int(c.get("precision") or 0)

            def rnd(x: str) -> str:
                x = f"TRY_CAST({x} AS DOUBLE)"
                if p == 0:
                    return f"{fn}({x})"
                # medido con saldos de .x5: Qlik divide por el paso (ROUND([c], 0.1)), round(x, 1) daria otro resultado
                return f"{fn}({x} / {10.0 ** -p}) * {10.0 ** -p}"
            # medido: con precision > 0 Qlik escribe siempre `p` decimales (-35.00, -35.0); sigue siendo un numero. Con 0 el formato
            # tambien alcanza a las filas de otra rama con el mismo nombre de columna tras un UNION (45.75 sale como 46)
            tg = c["columnsToProcess"]
            for t in tg:
                name = (c.get("newColumnName") if len(tg) == 1 and c.get("newColumnName") else t + "_new") if c.get("shouldCreateNewColumn") else t
                ctx.fixed_decimals[name] = p
            return D(_per_col(ctx, v, c, rnd))
        if k == "ROUND_DOWN":  # IF([c] > 0, Floor([c]), CEIL([c])): igual que ROUND_DOWN_REAL
            return D(_per_col(ctx, v, cfg["removeFractionalPartConfiguration"], lambda x: f"trunc(TRY_CAST({x} AS DOUBLE))"))
        if k == "FORMAT_NUMBER":
            c = cfg["formatNumberConfiguration"]
            return D(_per_col(ctx, v, c, lambda x: _format_number(c, f"TRY_CAST({x} AS DOUBLE)")))
        c = cfg["convertToNumberConfiguration"]
        # num(num#([c], '#', dec, mil)): solo un numero bien formado (miles en grupos de 3); '10,5', '1.200,50' o 'NaN' dan NULL (medido)
        dec, mil = c["decimalSeparator"] or ".", c["thousandSeparator"]
        e = lambda ch: "[" + ch.replace(BS, BS * 2) + "]"
        whole = f"DIGITS+|DIGITS{{1,3}}({e(mil)}DIGITS{{3}})+" if mil else "DIGITS+"
        pat = f"^[+-]?({whole})({e(dec)}DIGITS+)?$".replace("DIGITS", BS + "d")
        return D(_per_col(ctx, v, c, lambda x: f"CASE WHEN regexp_matches(trim(CAST({x} AS VARCHAR)), {lit(pat)}) THEN "
                                              f"TRY_CAST(replace(replace(trim(CAST({x} AS VARCHAR)), {lit(mil)}, ''), {lit(dec)}, '.') AS DOUBLE) END"))
    if t == "masking":
        return D(_per_col(ctx, v, cfg["hashDataConfiguration"], lambda x: f"md5(CAST({x} AS VARCHAR))"))
    if t == "data-cleansing":
        if k == "REPLACE_WITH_VALUE":
            c = cfg["replaceWithValueConfiguration"]
            return D(_per_col(ctx, v, c, lambda x: f"CASE WHEN {x} IS NULL OR trim(CAST({x} AS VARCHAR)) = '' THEN {lit(c['defaultValue'])} ELSE {x} END"))
        c = cfg["fillWithValueConfiguration"]
        if c.get("mode") != "WITH_VALUE":
            raise Unsupported(f"data-cleansing FILL_WITH_VALUE modo {c.get('mode')}")
        # "Fill cells with value" rellena TODAS las celdas (Qlik: 'X' AS [campo]); las vacias son REPLACE_WITH_VALUE
        return D(_per_col(ctx, v, {**c, "shouldCreateNewColumn": False}, lambda x: lit(c['defaultValue'])))
    if t == "split-field":
        c = cfg["splitTextInPartsConfiguration"]
        sep = " " if c["separator"] == "SPACE" else c["customSeparatorValue"]
        col = c["columnsToProcess"][0]
        n, col_sql = c["parts"], f"CAST({q(col)} AS VARCHAR)"
        # Qlik: SubField(c, sep, i) AS [c-split_i]; la ultima parte conserva el resto (Mid(c, Index(c, sep, n-1) + 1)), '' si falta.
        # shortcut: para parts > 2 se supone la misma regla (solo se midio parts = 2); verificar con un flujo de 3 partes
        # una parte que no existe es NULL, no '' (SubField fuera de rango y Mid(c, '') dan NULL; medido en una cadena con REPLACE_ON_VALUE)
        parts = [f"CASE WHEN len(string_split({col_sql}, {lit(sep)})) >= {i} "
                 f"THEN split_part({col_sql}, {lit(sep)}, {i}) END AS {q(f'{col}-split_{i}')}"
                 for i in range(1, n)]
        parts.append(f"CASE WHEN len(string_split({col_sql}, {lit(sep)})) >= {n} THEN "
                     f"array_to_string(list_slice(string_split({col_sql}, {lit(sep)}), {n}, 1000000), {lit(sep)}) "
                     f"END AS {q(f'{col}-split_{n}')}")
        return D(f"SELECT *, {', '.join(parts)} FROM {v}")
    if t == "field-concatenator":
        c = cfg["concatConfiguration"]
        col_a, col_b = q(c["columnsToProcess"][0]), q(c["selectedColumn"])
        sep = (f"CASE WHEN coalesce(CAST({col_a} AS VARCHAR),'') <> '' AND coalesce(CAST({col_b} AS VARCHAR),'') <> '' "
               f"THEN {lit(c['separator'])} ELSE '' END"
               if c["separatorCondition"] == "BOTH_VALUES_NOT_EMPTY" else lit(c["separator"]))
        expr = (f"{lit(c['prefix'])} || coalesce(CAST({col_a} AS VARCHAR),'') || {sep} || "
                f"coalesce(CAST({col_b} AS VARCHAR),'') || {lit(c['suffix'])}")
        name = c["newColumnName"] or f"{c['columnsToProcess'][0]}_{c['selectedColumn']}"  # shortcut: nombre por defecto supuesto
        return (D(f"SELECT *, {expr} AS {q(name)} FROM {v}") if c["shouldCreateNewColumn"]
                else D(f"SELECT * REPLACE ({expr} AS {col_a}) FROM {v}"))
    if t == "date":
        return D(_date(ctx, v, k, cfg[dfw.TYPED["date"][k]]))
    raise Unsupported(f"processor {t}")
