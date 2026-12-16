"""Plantillas de Qlik Automate: bloques, espacio de trabajo y parámetros por variable.

Los bloques se construyen con las formas medidas en el tenant (ids de endpoint, snippet
y entradas de los conectores de Qlik Cloud Services). Lo no medido falla con un mensaje
que lo nombra, en vez de inventar ids:

- Do Reload: `run_mode` es opcional y su valor por omisión es "Wait for reload to complete"
  (descripción del conector), así que esperar es dejar el valor vacío;
- método HTTP: GET y POST se guardan con el id de opción que usa el tenant; los demás
  (`HTTP_METODOS`) se guardan con su nombre (lo que anuncia el conector);
- `Do Reload` no hace fallar el run aunque la recarga termine `FAILED` (`Throw Error On Failed Reload`
  medido sin efecto): `recargas` corta la cadena con un bloque `Condition` tras cada recarga.

`set_params` cambia solo el valor de las variables `p_<clave>`; las claves que no existen
en la automatización se rechazan, y `table` se valida con la misma guarda de prefijo que el
resto de escrituras.
"""

import re
import uuid
from copy import deepcopy
from typing import Any

from . import automate, impala, policy
from .bridge import Bridge, valid_id
from .policy import SafetyError

Bloque = dict[str, Any]

CONECTOR = "61a87510-c7a3-11ea-95da-0fb0c241e75c"  # Qlik Cloud Services
ENDPOINT_SET_LOAD = "916661a0-a12b-11ed-882f-fb01a4e99b0a"  # set load script
ENDPOINT_RAW = "72d48530-bbb0-11f0-875a-b322bf237aeb"  # raw API request
SNIPPET_DO_RELOAD = "b5dbb7a0-e715-11ea-b2bf-43bb35adee19"  # Do reload
SNIPPET_GET_LOAD = "8d2f7da0-5028-11eb-8889-317a6c8ea7fc"  # Get load script (medido en la automatización de Joseph)
ENTRADA_GET_APP = "299dd6e0-7535-11eb-a1b1-8108a69d86b2"
OP_SET_VALUE = "9814E8ED-B40E-4EA2-833B-8C4A3913879D"  # operación "Set value of { variable }"

ENTRADA_SET_APP = "917b8660-a12b-11ed-873f-fd156b9f0ebb"
ENTRADA_SET_SCRIPT = "d31e0400-a12c-11ed-b43b-29c58fb1f869"
ENTRADA_SET_VERSION = "0da08560-a12d-11ed-92bf-6146d9e01e80"
ENTRADA_RAW_RUTA = "734cbcc0-bbb0-11f0-b998-f73920377683"
ENTRADA_RAW_METODO = "7322a550-bbb0-11f0-9c8c-43f143a32456"
ENTRADA_RAW_CUERPO = "73000fe0-bbb0-11f0-8a80-59ece3571bd9"
ENTRADA_RAW_QUERY = "736fae60-bbb0-11f0-ad62-c98a0046f418"
ENTRADA_RELOAD_APP = "29603390-e716-11ea-9e37-05e08ee32111"
ENTRADA_RELOAD_MODO = "2ac9eef0-a677-11eb-aacc-8b755d0fe484"
ENTRADA_RELOAD_TIMEOUT = "6892c0c0-c795-11eb-9860-9dc8cb705e25"
ENTRADA_RELOAD_PARCIAL = "ecebf340-c797-11eb-8671-53658babb1a1"

HTTP_METODOS = ("GET", "PUT", "PATCH", "DELETE", "POST")
HTTP_OPCIONES = {"GET": "7341e840-bbb0-11f0-9bb8-11c201f87b6d", "POST": "7347ee10-bbb0-11f0-8cdc-59311dd108b3"}
MODO_CONTINUAR = "Start reload and continue"

MARCA_TABLA = "emu_plantilla_tabla"
MARCA_FUENTE = "lib://plantilla/fuente.csv"
MARCA_DATAFLOW = "emu_plantilla_dataflow"
_TABLA = re.compile(r"[A-Za-z0-9_]+")
_HUECO = re.compile(r"\{\{(\w+)\}\}")
_CLAVE = re.compile(r"[A-Za-z0-9_]+")


def _id() -> str:
    return str(uuid.uuid4()).upper()


def _bloque(tipo: str, nombre: str, mostrar: str, **campos: Any) -> Bloque:
    base: Bloque = {"type": tipo, "name": nombre, "displayName": mostrar, "comment": None,
                    "disabled": False, "collapsed": [{"isCollapsed": False, "name": "loop"}],
                    "settings": [], "inputs": []}
    base.update(campos)
    return base


def _ajustes_conector() -> list[dict[str, Any]]:
    return [{"id": "blendr_on_error", "type": "select", "value": "stop"},
            {"id": "automations_censor_data", "type": "checkbox", "value": False}]


def start() -> Bloque:
    return _bloque("StartBlock", "start", "Start", inputs=[{"id": "run_mode", "type": "select", "value": "manual"}])


def stop() -> Bloque:
    return _bloque("StopBlock", "stop", "Stop")


def output(ref: str, nombre: str = "output") -> Bloque:
    return _bloque("ShowBlock", nombre, "Output",
                   inputs=[{"id": "input", "type": "string", "value": ref}],
                   settings=[{"id": "display_mode", "type": "select", "value": "add"}])


def variable(nombre: str, valor: str, comentario: str | None = None) -> Bloque:
    return _bloque("VariableBlock", nombre, nombre, variableGuid=_id(), comment=comentario,
                   operations=[{"id": "set_value", "key": OP_SET_VALUE,
                                "name": "Set value of { variable }", "value": valor}])


def set_load_script(app_ref: str, script_ref: str) -> Bloque:
    return _bloque("EndpointBlock", "setLoadScript", "Qlik Cloud Services - Set Load Script",
                   endpoint_guid=ENDPOINT_SET_LOAD, datasourcetype_guid=CONECTOR, endpoint_role="create",
                   inputs=[{"id": ENTRADA_SET_APP, "type": "string", "value": app_ref},
                           {"id": ENTRADA_SET_SCRIPT, "type": "string", "value": script_ref},
                           {"id": ENTRADA_SET_VERSION, "type": "string", "value": ""}],
                   settings=_ajustes_conector())


def get_load_script(app_ref: str) -> Bloque:
    return _bloque("SnippetBlock", "GetLoadScript", "Qlik Cloud Services - Get Load Script",
                   snippet_guid=SNIPPET_GET_LOAD, datasourcetype_guid=CONECTOR,
                   inputs=[{"id": ENTRADA_GET_APP, "type": "string", "value": app_ref}],
                   settings=_ajustes_conector())


def do_reload(app_ref: str, wait: bool = True, nombre: str = "DoReload") -> Bloque:
    modo = None if wait else MODO_CONTINUAR
    return _bloque("SnippetBlock", nombre, "Qlik Cloud Services - Do Reload",
                   snippet_guid=SNIPPET_DO_RELOAD, datasourcetype_guid=CONECTOR,
                   inputs=[{"id": ENTRADA_RELOAD_APP, "type": "string", "value": app_ref},
                           {"id": ENTRADA_RELOAD_MODO, "type": "select", "value": modo},
                           {"id": ENTRADA_RELOAD_TIMEOUT, "type": "select", "value": None},
                           {"id": ENTRADA_RELOAD_PARCIAL, "type": "select", "value": None}])


def condicion(nombre: str, entrada1: str, operador: str, entrada2: str, mensaje_no: str = "") -> Bloque:
    """Bloque `Condition`: la cadena sigue por la rama `sí`; la rama `no` es vacía o, con `mensaje_no`, un Output."""
    bloque = _bloque("IfElseBlock", nombre, "Condition",
                     inputs=[{"id": "conditions", "type": "custom", "structure": {},
                              "value": {"mode": "all", "conditions": [
                                  {"input1": entrada1, "operator": operador, "input2": entrada2}]}}],
                     collapsed=[{"isCollapsed": False, "name": n} for n in ("both", "yes", "no")])
    if mensaje_no:
        bloque["rama_no"] = [output(mensaje_no, nombre=f"aviso_{nombre}")]
    return bloque


def si_recarga_ok(nombre_recarga: str, mensaje: str = "") -> Bloque:
    """Condición que deja seguir la cadena solo si la recarga terminó `SUCCEEDED`.

    Medido: `Throw Error On Failed Reload` (con `Yes`, `yes`, `true`, `True`) no detiene el run, así que
    el corte se hace con una rama: la rama `no` queda vacía (o con un Output con `mensaje`) y el run termina
    sin ejecutar el resto.
    """
    return condicion(f"si_{nombre_recarga}", f"{{ $.{nombre_recarga}.status }}", "=", "SUCCEEDED", mensaje)


def raw_api(metodo: str, ruta: str, cuerpo: str = "", nombre: str = "rawAPIRequest",
            query: dict[str, str] | None = None) -> Bloque:
    if metodo not in HTTP_METODOS:
        raise ValueError(f"método HTTP no admitido: {metodo} (usa {', '.join(HTTP_METODOS)})")
    return _bloque("EndpointBlock", nombre, "Qlik Cloud Services - Raw API Request",
                   endpoint_guid=ENDPOINT_RAW, datasourcetype_guid=CONECTOR, endpoint_role="create",
                   inputs=[{"id": ENTRADA_RAW_RUTA, "type": "string", "value": ruta},
                           {"id": ENTRADA_RAW_METODO, "type": "select", "value": HTTP_OPCIONES.get(metodo, metodo),
                            "displayValue": metodo},
                           {"id": ENTRADA_RAW_CUERPO, "type": "object",
                            "mode": "raw" if cuerpo else "keyValue", "value": cuerpo or []},
                           {"id": ENTRADA_RAW_QUERY, "type": "object", "mode": "keyValue",
                            "value": [{"key": k, "value": v} for k, v in (query or {}).items()]}])


def custom_code(js: str, entradas: dict[str, str]) -> Bloque:
    return _bloque("CustomCodeBlock3", "customCode", "Custom Code",
                   inputs=[{"id": "language", "type": "select", "value": "nodejs", "displayValue": "Node.js 24.0"},
                           {"id": "inputs", "type": "object", "mode": "keyValue",
                            "value": [{"key": k, "value": v} for k, v in entradas.items()]},
                           {"id": "code", "type": "code", "value": js}],
                   settings=_ajustes_conector())


def build_workspace(steps: list[dict[str, Any]]) -> dict[str, Any]:
    """Encadena `start` → pasos → `stop` con ids nuevos y declara las variables de los bloques."""
    bloques = [start(), *(dict(s) for s in steps), stop()]
    ramas: dict[int, list[Bloque]] = {}
    for i, b in enumerate(bloques):
        b["id"] = _id()
        b["x"] = 0
        b["y"] = 120 * i
        ramas[i] = [dict(r) for r in b.pop("rama_no", [])]
    for i, anterior in enumerate(bloques[:-1]):
        siguiente = bloques[i + 1]
        if anterior["type"] == "IfElseBlock":
            anterior["childId"] = None
            anterior["childTrueId"] = siguiente["id"]
            rama = ramas[i]
            for k, r in enumerate(rama):
                r["id"] = _id()
                r["x"] = 320
                r["y"] = anterior["y"] + 120 * (k + 1)
                r["childId"] = rama[k + 1]["id"] if k + 1 < len(rama) else None
            anterior["childFalseId"] = rama[0]["id"] if rama else None
        else:
            anterior["childId"] = siguiente["id"]
    extras = [r for rama in ramas.values() for r in rama]
    variables: list[dict[str, str]] = []
    vistos: set[str] = set()
    for b in [*bloques, *extras]:
        if b["type"] == "VariableBlock" and b["variableGuid"] not in vistos:
            vistos.add(b["variableGuid"])
            variables.append({"guid": b["variableGuid"], "name": b["name"], "type": "string"})
    return {"blocks": [*bloques, *extras], "variables": variables}


def _valida_valor(clave: str, valor: object) -> str:
    if not isinstance(valor, str):
        raise ValueError(f"el parámetro `{clave}` debe ser texto")
    if clave == "app" and not valid_id(valor):
        raise ValueError("`app` debe ser un id de aplicación")
    base = re.sub(r"_\d+$", "", clave)
    prefijos = policy.load().prefixes
    if base == "dataflow":
        if not re.fullmatch(r"[^'\[\]$;{}|=\r\n]{1,200}", valor):
            raise ValueError("el nombre del Data Flow tiene caracteres no admitidos (comillas, corchetes, `$`, `;`, `{}`, `|`, `=`)")
        if not valor.startswith(prefijos):
            raise SafetyError(f"el Data Flow `{valor}` no lleva un prefijo permitido ({', '.join(prefijos)}): "
                              "la automatización recarga ese flujo")
    if base == "tables":
        for par in valor.split("|"):
            tabla = par.partition("=")[2].strip()
            if tabla and not tabla.startswith(prefijos):
                raise SafetyError(f"la tabla `{tabla}` no lleva un prefijo permitido ({', '.join(prefijos)})")
        impala.serializa_tablas(valor)
    if base == "summary":
        impala.check_target(valor)
        if not valor.lower().endswith(".csv"):
            raise ValueError("el resumen debe ser un archivo .csv")
    if base == "mode" and valor not in impala.MODES:
        raise ValueError(f"modo no válido: {valor} (usa {', '.join(impala.MODES)})")
    if base == "database":
        impala.check_database(valor)
    if base == "source":
        impala.check_source(valor)
    if base not in {"app", "mode", "database", "source", "table", "dataflow", "tables", "summary"} \
            and not re.fullmatch(r"[\w.:/-]*", valor):
        raise ValueError(f"el parámetro `{clave}` solo admite letras, dígitos y . : / - _")
    if base == "table":
        if not valor.startswith(prefijos):
            raise SafetyError(f"la tabla `{valor}` no lleva un prefijo permitido ({', '.join(prefijos)})")
        if not _TABLA.fullmatch(valor):
            raise ValueError("la tabla solo admite letras, dígitos y `_`")
    return valor


def _variables_p(params: dict[str, str]) -> list[Bloque]:
    if not params:
        raise ValueError("faltan parámetros")
    bloques: list[Bloque] = []
    for k, v in params.items():
        if not _CLAVE.fullmatch(k):
            raise ValueError(f"nombre de parámetro inválido: {k!r}")
        bloques.append(variable(f"p_{k}", _valida_valor(k, v)))
    return bloques


def script_reload(params: dict[str, str], script_template: str) -> list[Bloque]:
    """Recarga la app `app` con un script donde cada `{{k}}` es la variable `p_<k>`."""
    if "app" not in params:
        raise ValueError("falta `app`: id de la aplicación a recargar")
    if not script_template:
        raise ValueError("falta `script_template`")
    faltan = sorted(set(_HUECO.findall(script_template)) - set(params))
    if faltan:
        raise ValueError(f"el script usa {', '.join('{{' + f + '}}' for f in faltan)} sin valor en `params`")
    script_para_validar = _HUECO.sub(lambda m: params[m.group(1)], script_template)
    if "dfemu:guard-table vTable" in script_template:
        script_para_validar = ""
    policy.check_sql(script_para_validar)
    script = _HUECO.sub(lambda m: "{ $.p_" + m.group(1) + " }", script_template)
    return [*_variables_p(params), variable("Script", script),
            set_load_script("{ $.p_app }", "{ $.Script }"),
            do_reload("{ $.p_app }", wait=True), output("{ $.DoReload }")]


def dataflow_reload(params: dict[str, str]) -> list[Bloque]:
    """Recarga un Data Flow desde Automate y devuelve el resultado de la recarga.

    Una automatización no puede editar el grafo: el Raw API Request de Automate responde 404
    `Unknown Service` para `v1/dataflows` y `v1/dataflow-apps` (medido). El grafo lo cambia dfemu
    (`dfemu_flow_set_node`) antes de lanzar la automatización.
    """
    if set(params) != {"app"}:
        raise ValueError("`dataflow_reload` solo acepta el parámetro `app` (id de la app del Data Flow)")
    return [*_variables_p(params), do_reload("{ $.p_app }", wait=True), output("{ $.DoReload }")]


def dataflow_retarget(params: dict[str, str]) -> list[Bloque]:
    """Cambia el archivo de salida de un Data Flow reescribiendo el script que genera su app y lo recarga.

    Es el patrón de las automatizaciones de ELT del tenant: Get Load Script → `regexreplace` → Set Load
    Script → Do Reload. `from_file` es el nombre actual (sin extensión) y `file` el nuevo. Medido: el
    `regexreplace` de Automate no admite grupos ni `(?<=...)` (devuelve null), solo patrones simples.
    Reemplaza toda aparición de `from_file.`: usa un nombre que solo tenga el destino.
    """
    if set(params) != {"app", "from_file", "file"}:
        raise ValueError("`dataflow_retarget` acepta `app`, `from_file` (nombre actual sin extensión) y `file` (nuevo)")
    for clave in ("from_file", "file"):
        nombre = params[clave]
        if not _TABLA.fullmatch(nombre) or not nombre.startswith(policy.load().prefixes):
            raise SafetyError(f"`{clave}` = `{nombre}` debe empezar por un prefijo permitido y usar letras, dígitos y `_`")
    return [*_variables_p(params), get_load_script("{ $.p_app }"),
            variable("Script", "{regexreplace: { $.GetLoadScript.qScript }, '{ $.p_from_file }\\.', '{ $.p_file }.'}"),
            set_load_script("{ $.p_app }", "{ $.Script }"), do_reload("{ $.p_app }", wait=True),
            output("{ $.DoReload }")]


def impala_writer(params: dict[str, str]) -> list[Bloque]:
    """Escribe `source` en la tabla `table` de Impala con el script de `impala.writer_script`.

    `connection` y `mode` se fijan en el script; `table` y `source` son parámetros (`p_table`,
    `p_source`) que `set_params` cambia sin tocar el resto del script.
    """
    params = dict(params)
    connection = params.pop("connection", "")
    mode = params.pop("mode", "create")
    faltan = sorted({"app", "source", "table"} - set(params))
    if faltan:
        raise ValueError(f"faltan parámetros: {', '.join(faltan)}")
    base = impala.writer_script(connection, MARCA_TABLA, MARCA_FUENTE, mode=mode)
    marca_tabla = f"SET vTable = '{MARCA_TABLA}';"
    marca_fuente = f"SET vFile = '{MARCA_FUENTE}';"
    if base.count(marca_tabla) != 1 or base.count(marca_fuente) != 1:
        raise ValueError("el script de Impala no tiene las marcas de tabla y fuente esperadas")
    script = base.replace(marca_tabla, "SET vTable = '{{table}}';").replace(marca_fuente, "SET vFile = '{{source}}';")
    return script_reload({"app": params["app"], "source": params["source"], "table": params["table"]}, script)


_CONSULTA_DATAFLOW = "v1/items"
_ARCHIVOS = "{implode: {regexparseall: { $.GetLoadScript.qScript }, 'INTO \\[(lib:.*?)\\]'}, '|'}"
_AYUDAS = {
    "dataflow": "Nombre exacto del Data Flow",
    "mode": "replace, append, truncate o create",
    "database": "Base de Impala que ya existe",
    "tables": "Opcional: archivo=tabla|...; vacío = automático",
    "app": "No tocar: app que escribe en Impala",
    "summary": "No tocar: CSV con el resumen",
}
_P_SUSTITUCION = re.compile(r"\{\s*\$\.p_(\w+)\s*\}")


def _marca(script: str, antes: str, despues: str) -> str:
    if script.count(antes) != 1:
        raise ValueError("el script de Impala no tiene las marcas esperadas")
    return script.replace(antes, despues)


def dataflow_to_impala(params: dict[str, str]) -> list[Bloque]:
    """Data Flow -> archivos que escribe -> tablas de Impala, todo desde una automatización configurable.

    Busca el Data Flow por nombre (`dataflow`) en cada ejecución, lee su script para saber qué archivos escribe,
    lo recarga, reescribe el script de la app escritora (`app`) con el escritor genérico de
    `impala.pipeline_writer_script` y la recarga. Parámetros: `app`, `dataflow`, `connection` (se fija en el
    script), `summary` (CSV con el resumen por archivo) y, opcionales, `mode` (`replace`), `database` (`default`) y
    `tables` (`archivo=tabla|...`). `set_params` cambia `dataflow`, `mode`, `database` y `tables`.
    """
    params = dict(params)
    connection = params.pop("connection", "")
    if set(params) - {"app", "dataflow", "summary", "mode", "database", "tables"}:
        raise ValueError("parámetros admitidos: app, dataflow, connection, summary y, opcionales, mode, database, tables")
    faltan = sorted({"app", "dataflow", "summary"} - set(params))
    if faltan:
        raise ValueError(f"faltan parámetros: {', '.join(faltan)}")
    valores = {"mode": "replace", "database": "default", "tables": ""} | params
    for k, v in valores.items():
        _valida_valor(k, v)
    base = impala.pipeline_writer_script(connection, MARCA_FUENTE, valores["summary"], mode=valores["mode"],
                                         database=valores["database"], tables="", dataflow=MARCA_DATAFLOW)
    script = _marca(base, f"SET vFiles = '{MARCA_FUENTE}';", "SET vFiles = '{ $.Archivos }';")
    script = _marca(script, f"SET vMode = '{valores['mode']}';", "SET vMode = '{ $.p_mode }';")
    script = _marca(script, f"SET vDb = '{valores['database']}';", "SET vDb = '{ $.p_database }';")
    script = _marca(script, "SET vTables = '';", "SET vTables = '{ $.p_tables }';")
    script = _marca(script, f"SET vDataflow = '{MARCA_DATAFLOW}';", "SET vDataflow = '{ $.p_dataflow }';")
    ejemplo = _P_SUSTITUCION.sub(lambda m: valores[m.group(1)], script).replace("{ $.Archivos }", MARCA_FUENTE)
    policy.check_sql(ejemplo)
    buscar = raw_api("GET", _CONSULTA_DATAFLOW, nombre="buscarDataflow",
                     query={"resourceType": "app", "resourceSubType": "dataflow-prep", "name": "{ $.p_dataflow }",
                            "sort": "+name", "limit": "100"})
    return [
        *(variable(f"p_{k}", valores[k], _AYUDAS[k]) for k in ("dataflow", "mode", "database", "tables", "app", "summary")),
        buscar,
        condicion("si_dataflow", "{ $.buscarDataflow.data[0].name }", "=", "{ $.p_dataflow }",
                  "No hay un Data Flow llamado «{ $.p_dataflow }» (el nombre debe coincidir exactamente). "
                  "Revisa p_dataflow."),
        variable("DataflowApp", "{ $.buscarDataflow.data[0].resourceId }"),
        get_load_script("{ $.DataflowApp }"),
        variable("Archivos", _ARCHIVOS),
        variable("HayArchivos", "{if: { $.Archivos } = '', 'no', 'si'}"),
        condicion("si_archivos", "{ $.HayArchivos }", "=", "si",
                  "El Data Flow { $.p_dataflow } no escribe archivos: añade un destino CSV, Parquet o QVD."),
        do_reload("{ $.DataflowApp }", nombre="DoReloadDataflow"),
        si_recarga_ok("DoReloadDataflow",
                      "Falló la recarga del Data Flow { $.p_dataflow }: no se escribe nada en Impala."),
        variable("Script", script),
        set_load_script("{ $.p_app }", "{ $.Script }"),
        do_reload("{ $.p_app }", nombre="DoReload"),
        si_recarga_ok("DoReload", "Falló la escritura en Impala. Abre el registro de recarga de la app escritora: "
                                  "las líneas dfemu: dicen qué archivo y por qué."),
        output("Listo: { $.Archivos } → Impala `{ $.p_database }` (modo { $.p_mode }). Estado: { $.DoReload.status }. "
               "Resumen por archivo (filas, tipos y segundos): { $.p_summary }"),
    ]


def recargas(app_ids: list[str]) -> list[Bloque]:
    """Ids fijos: set_params no puede redirigir una recarga a una app sin comprobar."""
    if not app_ids:
        raise ValueError("faltan apps a recargar")
    pasos: list[Bloque] = []
    for n, app_id in enumerate(app_ids, 1):
        pasos += [do_reload(_valida_valor("app", app_id), wait=True, nombre=f"DoReload_{n}"),
                  output(f"{{ $.DoReload_{n} }}", nombre=f"output_{n}"),
                  si_recarga_ok(f"DoReload_{n}")]
    return pasos


PLANTILLAS = ("script_reload", "dataflow_reload", "dataflow_retarget", "impala_writer", "dataflow_to_impala")


def plantilla(nombre: str, params: dict[str, str], script_template: str = "") -> list[Bloque]:
    if nombre == "script_reload":
        return script_reload(params, script_template)
    if nombre == "dataflow_reload":
        return dataflow_reload(params)
    if nombre == "dataflow_retarget":
        return dataflow_retarget(params)
    if nombre == "impala_writer":
        return impala_writer(params)
    if nombre == "dataflow_to_impala":
        return dataflow_to_impala(params)
    raise ValueError(f"plantilla desconocida: {nombre}; usa una de: {', '.join(PLANTILLAS)}")


def aplica_params(workspace: dict[str, Any], params: object) -> dict[str, Any]:
    """Copia de `workspace` con cada `p_<clave>` de `params` cambiado; sin tocar el original ni la red.

    Solo acepta claves que ya existen como `p_` en el workspace y valores de texto validados por `_valida_valor`.
    """
    if not isinstance(params, dict):
        raise ValueError("`params` debe ser un objeto clave-valor")
    ws = deepcopy(workspace)
    bloques: list[Bloque] = ws.get("blocks") or []
    variables = [b for b in bloques if b.get("type") == "VariableBlock" and str(b.get("name", "")).startswith("p_")]
    aceptados = sorted(str(b["name"])[2:] for b in variables)
    desconocidos = sorted(set(params) - set(aceptados))
    if desconocidos:
        raise ValueError(f"parámetros desconocidos: {', '.join(desconocidos)}; la automatización acepta: "
                         f"{', '.join(aceptados) or '(ninguno)'}")
    valores = {k: _valida_valor(k, v) for k, v in params.items()}
    for b in variables:
        clave = str(b["name"])[2:]
        if clave in valores:
            b["operations"][0]["value"] = valores[clave]
    script_block = next((b for b in bloques if b.get("type") == "VariableBlock" and b.get("name") == "Script"), None)
    if script_block is not None:
        script = str(script_block.get("operations", [{}])[0].get("value", ""))
        sustituye = {str(b["name"])[2:]: str(b.get("operations", [{}])[0].get("value", ""))
                     for b in variables}
        sustituye.update(valores)
        script = re.sub(r"\{\s*\$\.p_(\w+)\s*\}",
                        lambda m: sustituye.get(m.group(1), m.group(0)), script)
        policy.check_sql(script)
    return ws


def set_params(bridge: Bridge, automation_id: str, params: dict[str, str]) -> dict[str, Any]:
    """Cambia el valor de `p_<clave>` en la automatización; no toca nada más."""
    ws = automate.show(bridge, automation_id).get("workspace") or {}
    return automate.set(bridge, automation_id, workspace=aplica_params(ws, params))
