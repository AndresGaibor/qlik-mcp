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

import itertools
import json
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


def variable(nombre: str, valor: str) -> Bloque:
    return _bloque("VariableBlock", nombre, nombre, variableGuid=_id(),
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


def si_recarga_ok(nombre_recarga: str) -> Bloque:
    """Condición que deja seguir la cadena solo si la recarga terminó `SUCCEEDED`.

    Medido: `Throw Error On Failed Reload` (con `Yes`, `yes`, `true`, `True`) no detiene el run, así que
    el corte se hace con una rama: la rama `no` queda vacía y el run termina sin ejecutar el resto.
    """
    return _bloque("IfElseBlock", f"si_{nombre_recarga}", "Condition",
                   inputs=[{"id": "conditions", "type": "custom", "structure": {},
                            "value": {"mode": "all", "conditions": [
                                {"input1": f"{{ $.{nombre_recarga}.status }}", "operator": "=",
                                 "input2": "SUCCEEDED"}]}}],
                   collapsed=[{"isCollapsed": False, "name": n} for n in ("both", "yes", "no")])


def raw_api(metodo: str, ruta: str, cuerpo: str = "") -> Bloque:
    if metodo not in HTTP_METODOS:
        raise ValueError(f"método HTTP no admitido: {metodo} (usa {', '.join(HTTP_METODOS)})")
    return _bloque("EndpointBlock", "rawAPIRequest", "Qlik Cloud Services - Raw API Request",
                   endpoint_guid=ENDPOINT_RAW, datasourcetype_guid=CONECTOR, endpoint_role="create",
                   inputs=[{"id": ENTRADA_RAW_RUTA, "type": "string", "value": ruta},
                           {"id": ENTRADA_RAW_METODO, "type": "select", "value": HTTP_OPCIONES.get(metodo, metodo),
                            "displayValue": metodo},
                           {"id": ENTRADA_RAW_CUERPO, "type": "object",
                            "mode": "raw" if cuerpo else "keyValue", "value": cuerpo or []},
                           {"id": ENTRADA_RAW_QUERY, "type": "object", "mode": "keyValue", "value": []}])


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
    for i, b in enumerate(bloques):
        b["id"] = _id()
        b["x"] = 0
        b["y"] = 120 * i
    for anterior, siguiente in itertools.pairwise(bloques):
        if anterior["type"] == "IfElseBlock":
            anterior["childId"] = None
            anterior["childTrueId"] = siguiente["id"]
            anterior["childFalseId"] = None
        else:
            anterior["childId"] = siguiente["id"]
    variables: list[dict[str, str]] = []
    vistos: set[str] = set()
    for b in bloques:
        if b["type"] == "VariableBlock" and b["variableGuid"] not in vistos:
            vistos.add(b["variableGuid"])
            variables.append({"guid": b["variableGuid"], "name": b["name"], "type": "string"})
    return {"blocks": bloques, "variables": variables}


def _valida_valor(clave: str, valor: object) -> str:
    if not isinstance(valor, str):
        raise ValueError(f"el parámetro `{clave}` debe ser texto")
    if clave == "app" and not valid_id(valor):
        raise ValueError("`app` debe ser un id de aplicación")
    base = re.sub(r"_\d+$", "", clave)
    if base == "mode" and valor not in impala.MODES:
        raise ValueError(f"modo no válido: {valor} (usa {', '.join(impala.MODES)})")
    if base == "database":
        impala.check_database(valor)
    if base == "source":
        impala.check_source(valor)
    if base not in {"app", "mode", "database", "source", "table"} and not re.fullmatch(r"[\w.:/-]*", valor):
        raise ValueError(f"el parámetro `{clave}` solo admite letras, dígitos y . : / - _")
    if base == "table":
        prefijos = policy.load().prefixes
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
    base = impala.writer_script(connection, MARCA_TABLA, MARCA_FUENTE, mode=mode, table_var=True)
    marca_tabla = f"SET vTable = '{MARCA_TABLA}';"
    if base.count(marca_tabla) != 1 or base.count(f"[{MARCA_FUENTE}]") != 1:
        raise ValueError("el script de Impala no tiene las marcas de tabla y fuente esperadas")
    script = base.replace(marca_tabla, "SET vTable = '{{table}}';").replace(f"[{MARCA_FUENTE}]", "[{{source}}]")
    return script_reload({"app": params["app"], "source": params["source"], "table": params["table"]}, script)


def _destinos(params: dict[str, str]) -> list[tuple[str, dict[str, str]]]:
    """Destinos de `dataflow_to_impala`: `targets` (JSON, varios) o `table`/`source` sueltos (uno, sin sufijo)."""
    if "targets" in params:
        try:
            lista = json.loads(params["targets"])
        except ValueError as e:
            raise ValueError(f"`targets` debe ser JSON: {e}") from None
        if not isinstance(lista, list) or not lista or not all(isinstance(d, dict) for d in lista):
            raise ValueError("`targets` debe ser una lista no vacía de {table, source, mode?, database?}")
        destinos = []
        for i, d in enumerate(lista, 1):
            if set(d) - {"table", "source", "mode", "database"} or not {"table", "source"} <= set(d):
                raise ValueError("cada destino acepta table, source, mode y database (table y source son obligatorios)")
            destinos.append((f"_{i}", {k: str(v) for k, v in d.items()}))
        return destinos
    return [("", {k: params[k] for k in ("table", "source", "mode", "database") if k in params})]


def dataflow_to_impala(params: dict[str, str]) -> list[Bloque]:
    """Data Flow -> archivo(s) -> tabla(s) de Impala, todo desde una automatización configurable.

    Recarga el Data Flow (`dataflow_app`), reescribe el script de la app auxiliar `app` con un escritor de Impala
    por destino y la recarga. Un destino = `table`, `source` (archivo `lib://` que escribe el Data Flow), `mode`
    (`create`, `replace`, `truncate`, `append`; la tabla se crea si no existe en todos) y `database` (esquema,
    `default` por omisión). Varios destinos: `targets` = JSON `[{"table":..,"source":..,"mode":..,"database":..}]`;
    las variables quedan numeradas (`table_1`, `mode_2`, ...) y `set_params` cambia cada una. La conexión se
    fija al crear la plantilla.
    """
    params = dict(params)
    connection = params.pop("connection", "")
    resto = set(params) - {"app", "dataflow_app", "table", "source", "mode", "database", "targets"}
    if resto:
        raise ValueError("parámetros admitidos: app, dataflow_app, connection, targets o table/source/mode/database")
    faltan = sorted({"app", "dataflow_app"} - set(params))
    if faltan or ("targets" in params) == ("table" in params or "source" in params):
        raise ValueError("faltan parámetros: `app`, `dataflow_app` y los destinos (`targets` o `table` + `source`)")
    if not valid_id(params["dataflow_app"]):
        raise ValueError("`dataflow_app` debe ser un id de aplicación")
    huecos = {"app": params["app"]}
    partes: list[str] = []
    for sufijo, d in _destinos(params):
        if not {"table", "source"} <= set(d):
            raise ValueError("faltan `table` y `source`")
        mode = d.get("mode", "append")
        db = d.get("database", "default")
        if mode not in impala.MODES:
            raise ValueError(f"modo no válido: {mode} (usa {', '.join(impala.MODES)})")
        base = impala.writer_script(connection, MARCA_TABLA, MARCA_FUENTE, mode=mode, database=db,
                                    table_var=True, mode_var=True, database_var=True,
                                    label=f"dfemu{sufijo}" if sufijo else "dfemu")
        cambios = {f"SET vTable = '{MARCA_TABLA}';": f"SET vTable = '{{{{table{sufijo}}}}}';",
                   f"SET vMode = '{mode}';": f"SET vMode = '{{{{mode{sufijo}}}}}';",
                   f"SET vDb = '{db}';": f"SET vDb = '{{{{database{sufijo}}}}}';",
                   f"[{MARCA_FUENTE}]": f"[{{{{source{sufijo}}}}}]"}
        for antes, despues in cambios.items():
            if base.count(antes) != 1:
                raise ValueError("el script de Impala no tiene las marcas esperadas")
            base = base.replace(antes, despues)
        partes.append(base)
        huecos |= {f"table{sufijo}": d["table"], f"source{sufijo}": d["source"], f"mode{sufijo}": mode,
                   f"database{sufijo}": db}
    script = "\n".join(partes)
    pasos = script_reload(huecos, script)
    # la recarga del Data Flow va antes de reescribir y recargar el script del escritor
    return [*_variables_p({"dataflow_app": params["dataflow_app"]}), *pasos[:-3],
            do_reload("{ $.p_dataflow_app }", wait=True).copy() | {"name": "DoReloadDataflow"},
            si_recarga_ok("DoReloadDataflow"),
            *pasos[-3:]]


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
