"""Lectura de flujos del tenant (solo GET, a través de Bridge)."""
import copy
import json
import os
import re
import sys
import uuid
from typing import Any, NamedTuple
from urllib.parse import parse_qsl, urlsplit

from . import automate, impala, policy
from .bridge import PREFIX, SANDBOX_SPACE_ID, Bridge, BridgeError, SafetyError, valid_id

# Flujo base que solo se lee y se clona; se configura con DFEMU_BASE_APP.
BASE_APP_ID = os.environ.get("DFEMU_BASE_APP", "00000000-0000-0000-0000-000000000001")
PAGE_SIZE = 100  # elementos por página de los listados del tenant
MAX_PAGES = 50  # tope por listado: al alcanzarlo se corta y se avisa en stderr
DATAFLOW_SUBTYPE = "dataflow-prep"  # resourceSubType de los flujos (apps de Data Flow)
_ID_ESPACIO = re.compile(r"[0-9a-fA-F]{24}")  # id de espacio de Qlik Cloud


class FlowRef(NamedTuple):
    name: str
    app_id: str
    space_id: str


class UnsupportedGraph(Exception):
    pass


class Clone(NamedTuple):
    app_id: str
    dataflow_id: str
    name: str


class PushResult(NamedTuple):
    validity: dict
    script: str


REJECT_CODE = "DATAFLOW_STRUCTURAL_ERROR"  # el servidor rechaza el PUT con error HTTP, sin validity
STALE_EXPRESSION = "POTENTIAL_STALE_EXPRESSION"  # nodo calculate-fields nuevo: se limpia repitiendo el PUT
MAX_STALE_PUTS = 6  # un PUT por cada nivel de expresiones encadenadas, con tope


def _rejection_label(stderr: str) -> str:
    """detail (o title) del primer error del JSON que sigue a 'Error:'; si no se lee, el inicio de stderr."""
    try:
        body, _ = json.JSONDecoder().raw_decode(stderr, stderr.index("{"))
        err = body["errors"][0]
        return err.get("detail") or err.get("title") or stderr[:200]
    except (ValueError, KeyError, IndexError, TypeError):
        return stderr[:200]


def _is_subflow(node: dict) -> bool:
    return (node.get("component") or {}).get("type") == "subflow"


def _check(x: object) -> str:
    """Id del tenant ya validado; si la respuesta no lo trae, error claro en vez de un id vacio."""
    if not isinstance(x, str) or not valid_id(x):
        raise SafetyError(f"id inválido: {x!r}")
    return x


def _pagina(resp: Any, path: str) -> tuple[list[dict[str, Any]], dict[str, str] | None]:
    """Elementos de una página y los parámetros de la siguiente (None en la última).

    Un listado llega como `{"data": [...], "links": {"next": {"href": ...}}}` o como lista sin enlaces.
    El cursor va en la query del `href` y se reenvía tal cual (el nombre lo pone el endpoint: `next`,
    `page`...). El `href` lleva el host del tenant: nunca se imprime.
    """
    datos: object
    enlaces: object = None
    if isinstance(resp, list):
        datos = resp
    elif isinstance(resp, dict):
        datos, enlaces = resp.get("data") or [], resp.get("links")
    else:
        raise BridgeError(f"respuesta sin datos válidos de {path}")
    if not isinstance(datos, list):
        raise BridgeError(f"respuesta sin datos válidos de {path}")
    siguiente = enlaces.get("next") if isinstance(enlaces, dict) else None
    href = siguiente.get("href") if isinstance(siguiente, dict) else None
    cursor = dict(parse_qsl(urlsplit(href).query)) if isinstance(href, str) else {}
    return datos, cursor or None


def _ref(it: dict[str, Any]) -> FlowRef | None:
    """Referencia de un item de `v1/items` (None si no tiene id de app)."""
    app_id = (it.get("resourceAttributes") or {}).get("id") or it.get("resourceId")
    if not app_id:
        return None
    return FlowRef(it.get("name") or "", app_id, it.get("spaceId") or "")


def _format_spec(nombre: str) -> str:
    """`formatSpec` de la fuente: CSV como siempre; Parquet/QVD con su formato (`impala.load_format`)."""
    if nombre.lower().endswith((".parquet", ".qvd")):
        return f"({impala.load_format(nombre)})"
    return "(txt, utf8, embedded labels, delimiter is ',', msq)"


class Remote:
    def __init__(self, bridge: Bridge):
        self._b = bridge

    def _get(self, path: str, key: str | None = None) -> Any:
        v = self._b.get(path)
        if not isinstance(v, dict) or (key is not None and key not in v):
            raise BridgeError(f"respuesta sin datos válidos de {path}")
        return v[key] if key is not None else v

    def _get_str(self, path: str, key: str) -> str:
        """Un campo de texto obligatorio de la respuesta: si el servidor manda otra cosa, se dice."""
        valor = self._get(path, key)
        if not isinstance(valor, str):
            raise BridgeError(f"respuesta inesperada de {path}: `{key}` no es texto")
        return valor

    def _recorre(self, path: str, query: dict[str, str | int], max_pages: int = MAX_PAGES) -> list[dict[str, Any]]:
        """Todos los elementos de un listado paginado por `links.next`, hasta `max_pages` páginas."""
        pedido: dict[str, str | int] = {"limit": PAGE_SIZE, **query}
        todos: list[dict[str, Any]] = []
        for _ in range(max_pages):
            datos, cursor = _pagina(self._b.get(path, pedido), path)
            todos.extend(datos)
            if cursor is None:
                return todos
            pedido = {**query, "limit": PAGE_SIZE, **cursor}
        print(f"listado cortado en {len(todos)}", file=sys.stderr)
        return todos

    def items(self, query: dict[str, str | int], max_pages: int = MAX_PAGES) -> list[dict[str, Any]]:
        """Items de `v1/items` que cumplen la consulta (todas las páginas, con tope)."""
        return self._recorre("v1/items", query, max_pages)

    def spaces(self) -> list[dict[str, str]]:
        """Espacios visibles para el usuario, como `{id, name, type}`."""
        return [{"id": str(e.get("id") or ""), "name": str(e.get("name") or ""), "type": str(e.get("type") or "")}
                for e in self._recorre("v1/spaces", {})]

    def space_id(self, ref: str) -> str:
        """Id de un espacio dado por id, por nombre exacto o vacío (sandbox)."""
        if not ref:
            return SANDBOX_SPACE_ID
        if _ID_ESPACIO.fullmatch(ref):
            return ref
        for espacio in self.spaces():
            if espacio["name"] == ref:
                return espacio["id"]
        raise BridgeError(f"no existe el espacio `{ref}`")

    def list_dataflows(self, space_id: str | None = None) -> list[FlowRef]:
        consulta: dict[str, str | int] = {"resourceType": "app"}
        if space_id is not None:
            consulta["spaceId"] = space_id
        refs: list[FlowRef] = []
        for it in self.items(consulta):
            ref = _ref(it)
            if it.get("resourceSubType") != DATAFLOW_SUBTYPE or ref is None:
                continue
            if space_id is None or ref.space_id == space_id:  # el filtro del servidor puede ignorarse
                refs.append(ref)
        return refs

    def find(self, name: str) -> FlowRef:
        """Flujo por nombre exacto."""
        return self._find(name, DATAFLOW_SUBTYPE)

    def find_app(self, name: str) -> FlowRef:
        """App por nombre exacto (de script o de flujo)."""
        return self._find(name, None)

    def _find(self, name: str, subtype: str | None) -> FlowRef:
        """Filtra por nombre en el servidor y, si no aparece, recorre todas las apps."""
        consultas: tuple[dict[str, str | int], ...] = ({"resourceType": "app", "name": name}, {"resourceType": "app"})
        for consulta in consultas:
            match = None
            for it in self.items(consulta):
                if it.get("name") != name or (subtype is not None and it.get("resourceSubType") != subtype):
                    continue
                ref = _ref(it)
                if ref is not None:
                    if match is not None and match.app_id != ref.app_id:
                        raise BridgeError(f"nombre ambiguo `{name}`: hay varias coincidencias; usa el id")
                    match = ref
            if match is not None:
                return match
        raise BridgeError(f"no existe {'un flujo' if subtype else 'una app'} `{name}`")

    def connections(self, space_id: str | None) -> list[dict[str, Any]]:
        """Conexiones de datos, paginadas. Sin `extended`: no se piden los detalles de credenciales."""
        consulta: dict[str, str | int] = {}
        if space_id:
            consulta["spaceId"] = space_id
        return self._recorre("v1/data-connections", consulta)

    def datafiles_connection(self, space_id: str) -> str:
        """Id de la conexión `DataFiles` del espacio."""
        conn = self._datafiles_conn(space_id)
        if conn is None:
            raise BridgeError("no se encontró la conexión DataFiles")
        return conn

    def _datafiles_conn(self, space_id: str) -> str | None:
        """Id de la conexión `DataFiles` del espacio, o `None` si el espacio no la tiene."""
        for conn in self.connections(space_id):
            if (conn.get("qName") or conn.get("name")) == "DataFiles":
                return _check(conn["id"])
        return None

    def create_app(self, name: str, space_id: str) -> str:
        """App de Qlik script vacía en el espacio; devuelve su id."""
        policy.check(name, space_id, "la app")
        creada = self._b.post("v1/apps", {"attributes": {"name": name, "spaceId": space_id}})
        attrs = creada.get("attributes") if isinstance(creada, dict) else None
        app_id = attrs.get("id") if isinstance(attrs, dict) else None
        if not isinstance(app_id, str) or not app_id:
            raise BridgeError("respuesta sin id al crear la app")
        return _check(app_id)

    def dataflow_id(self, app_id: str) -> str:
        return self._get_str(f"v1/dataflow-apps/{_check(app_id)}", "dataflowId")

    # --- fuentes (medido 2026-11-28 con la interfaz y reproducido por API) ---------------------
    def dataset(self, name: str) -> dict:
        """Item del catalogo por nombre (o sin la extension): de ahi salen `datasetId` y `qri`."""
        pedido = name[:-4] if name.lower().endswith(".csv") else name
        for candidato in (f"{pedido}.csv", pedido):
            resp = self._b.get("v1/items", {"resourceType": "dataset", "limit": 20, "name": candidato})
            items = (resp.get("data") or []) if isinstance(resp, dict) else (resp or [])
            for it in items:
                if isinstance(it, dict) and it.get("name", "").lower() in (candidato.lower(), f"{pedido.lower()}.csv"):
                    return it
        raise BridgeError(f"no hay un dataset `{name}` en el catalogo")

    def _connections(self, app_id: str, store_type: str = "", space: str = "") -> dict:
        """Bloque `connections` de una fuente ya registrada: lo pone el conector del espacio, no se inventa.

        Se busca primero en el propio flujo y, si aun no tiene fuentes, en cualquier otro legible del
        espacio (el conector es del espacio, no del flujo).
        """
        candidatos = [app_id] + [ref.app_id for ref in self.list_dataflows()]
        for app in dict.fromkeys(candidatos):
            try:
                ds = self._get(f"v1/dataflow-apps/{_check(app)}/datasources")
            except BridgeError:
                continue
            for s in ds.get("sources") or []:
                for conns in (s.get("connections") or {}).values():
                    if not isinstance(conns, dict) or not conns.get("dataconnectorPrefix"):
                        continue
                    mismo_tipo = not store_type or conns.get("typeName") == store_type
                    mismo_espacio = not space or conns.get("space") == space
                    if mismo_tipo and mismo_espacio:
                        return {conns.get("name", "DataFiles"): conns}
        raise BridgeError("no hay ninguna fuente legible de la que copiar el conector del espacio; "
                          "registra una a mano en algun flujo emu_")

    def _local_fields(self, name: str) -> list:
        """Columnas del CSV local con el mismo nombre: la API no expone las del catalogo.

        Shortcut: solo sirve para los datasets de `data/practica`. Para otro, pasa `fields` a mano.
        """
        ruta = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data", "practica", name)
        try:
            with open(ruta, encoding="utf-8-sig") as f:
                cabecera = f.readline().strip()
        except OSError:
            return []
        return [c.strip().strip('"') for c in cabecera.split(",") if c.strip()]

    def add_source(self, app_id: str, dataset: str, fields: list | None = None) -> dict:
        """Registra un dataset del espacio como fuente del flujo y devuelve su `sourceId`.

        El cuerpo lo manda la interfaz al pulsar «Cargar en el flujo de datos»: `{"datasources": [...]}`
        con `datasetId`, `qri`, el conector y la tabla; los `fields` los resuelve el servidor (`[]` vale).
        """
        it = self.dataset(dataset)
        attrs = it.get("resourceAttributes") or {}
        conns = self._connections(app_id, attrs.get("dataStoreType", ""), it.get("spaceId") or "")
        tabla = (it.get("name") or "").rsplit(".", 1)[0]
        prefijo = next(iter(conns.values())).get("dataconnectorPrefix", "") if conns else ""
        columnas = fields or self._local_fields(it.get("name") or "")
        if not columnas:
            raise BridgeError(f"no se que columnas tiene '{dataset}'; pasalas a mano (`fields`) — la API no "
                              "publica el esquema del catalogo")
        # La CLAVE del conector lleva el prefijo del espacio ("Entrenamiento Dataflow:DataFiles"): el script
        # que genera el servidor escribe `lib://<clave>/...`, y con la clave corta el motor no encuentra la
        # conexion al recargar (medido: `lib://DataFiles/...` -> recarga FAILED en la seccion generada)
        clave = f"{prefijo}{next(iter(conns))}"
        conns = {clave: next(iter(conns.values()))}
        cuerpo = {"datasources": [{
            "connections": conns,
            # el nombre lleva el prefijo del conector: el script generado usa `lib://<nombre>/...` y sin el
            # prefijo el motor no encuentra la conexion al recargar (medido: falla en la seccion generada)
            "tables": [{"databaseName": it.get("name"), "dataconnectorName": clave,
                        "dataconnectorPrefix": prefijo, "fields": [{"name": c} for c in columnas],
                        "tableName": tabla, "tableAlias": tabla,
                        "formatSpec": _format_spec(it.get("name") or ""), "ownerName": "TYPE9_CSV"}],
            "qri": attrs.get("secureQri") or attrs.get("qri"), "datasetId": it.get("resourceId")}]}
        res = self._b.post(f"v1/dataflow-apps/{_check(app_id)}/datasources", cuerpo) or {}
        source_id = res.get("id") or next((s.get("sourceId") for s in
                                           (self._get(f"v1/dataflow-apps/{_check(app_id)}/datasources").get("sources") or [])
                                           if s.get("datasetId") == it.get("resourceId")), None)
        if not source_id:
            raise BridgeError("el servidor aceptó la fuente pero no devolvió su id")
        return {"sourceId": source_id, "datasetId": it.get("resourceId"), "name": it.get("name"),
                "table": tabla, "fields": columnas}


    def script_of(self, app_id: str) -> str:
        return self._get_str(f"v1/apps/{_check(app_id)}/scripts/current", "script")

    def clone(self, base_app_id: str, name: str, space_id: str = SANDBOX_SPACE_ID) -> Clone:
        policy.check(name, space_id, "el flujo")
        resp = self._b.post(f"v1/dataflow-apps/{_check(base_app_id)}/actions/copy",
                            {"name": name, "usage": "DATAFLOW_PREP", "spaceId": space_id})
        if not isinstance(resp, dict) or "id" not in resp or "dataflowId" not in resp:
            raise BridgeError("respuesta sin datos válidos de la copia")
        return Clone(_check(resp["id"]), _check(resp["dataflowId"]), name)

    def create(self, name: str, space_id: str = SANDBOX_SPACE_ID) -> Clone:
        """Flujo nuevo y vacio (no es una copia): la app nace con su dataflow y sin nodos."""
        policy.check(name, space_id, "el flujo")
        resp = self._b.post("v1/dataflow-apps", {"name": name, "usage": "DATAFLOW_PREP",
                                                 "spaceId": space_id})
        if not isinstance(resp, dict) or "dataflowId" not in resp:
            raise BridgeError("respuesta sin dataflowId al crear el flujo")
        app_id = ((resp.get("details") or {}).get("attributes") or {}).get("id") or resp.get("id")
        return Clone(_check(app_id), _check(resp["dataflowId"]), name)

    def flow_graph(self, app_id: str) -> dict[str, Any]:
        """Solo el grafo: buscar plantillas no requiere leer el script de cada app."""
        graph = self._get(f"v1/dataflows/{_check(self.dataflow_id(app_id))}", "graph")
        if not isinstance(graph, dict):
            raise BridgeError("respuesta sin grafo legible")
        return graph

    def target_template(self, base_app_id: str) -> dict:
        """Configuracion del destino de otro flujo, para no inventar el conector de salida.

        Shortcut: el destino de un flujo nuevo se clona del base (conector, formato y espacio); lo unico
        que se cambia es el nombre del archivo.
        """
        for n in self._get(f"v1/dataflows/{_check(self.dataflow_id(base_app_id))}").get("graph", {}).get("nodes", []):
            comp = n.get("component") or {}
            if comp.get("type") == "analyticsTarget":
                return copy.deepcopy((comp.get("properties") or {}).get("configuration") or {})
        raise BridgeError(f"`{base_app_id}` no tiene destino del que copiar la plantilla")

    def push_graph(self, clone: Clone, graph: dict) -> PushResult:
        for attempt in range(1, MAX_STALE_PUTS + 1):
            df = self._get(f"v1/dataflows/{_check(clone.dataflow_id)}")
            body = {k: v for k, v in df.items() if k != "validity"}
            body["graph"] = graph
            try:
                resp = self._b.put(f"v1/dataflows/{clone.dataflow_id}", body)
            except BridgeError as e:
                if REJECT_CODE not in (e.stderr or ""):
                    raise
                return PushResult({"status": "REJECTED", "label": _rejection_label(e.stderr),
                                   "nodesConstraintViolations": []}, "")
            if not isinstance(resp, dict) or "validity" not in resp:
                raise BridgeError("respuesta del PUT sin validity")
            codes = {v.get("code") for v in resp["validity"].get("nodesConstraintViolations") or []}
            # un nodo calculate-fields nuevo sale INVALID con POTENTIAL_STALE_EXPRESSION y un PUT identico lo limpia
            # (medido): el servidor evalua las expresiones al ver el nodo. Con calculate-fields encadenados cada PUT
            # evalua un nivel mas (dos niveles: INVALID, INVALID, VALID), asi que se repite mientras solo queden esas
            if attempt < MAX_STALE_PUTS and codes == {STALE_EXPRESSION}:
                continue
            break
        return PushResult(resp["validity"], self.script_of(clone.app_id))

    def discard(self, app_id: str) -> None:
        self._b.delete(f"v1/apps/{_check(app_id)}")

    def list_emu(self) -> tuple[list[FlowRef], list[str], list[dict[str, str]]]:
        """Apps, archivos y automatizaciones `emu_*` de todos los espacios permitidos (`policy.load().spaces`).

        No usa `list_dataflows`: tambien hay que borrar apps `emu_*` que no son de flujo. Los archivos viven en la
        conexión `DataFiles` de cada espacio; un espacio sin ella no tiene archivos que listar. Las automatizaciones
        no llevan espacio en su listado: se filtran solo por prefijo.
        """
        espacios = policy.load().spaces
        flows = []
        for it in self.items({"resourceType": "app"}):
            app_id = (it.get("resourceAttributes") or {}).get("id") or it.get("resourceId")
            if app_id and it.get("spaceId") in espacios and str(it.get("name", "")).startswith(PREFIX):
                flows.append(FlowRef(it.get("name") or "", app_id, it["spaceId"]))
        files: set[str] = set()
        for conn_id in self._datafiles_conns(espacios):
            found = self._b.get("v1/data-files", {"connectionId": conn_id, "limit": 100}) or []
            files.update(f["name"] for f in found if str(f.get("name", "")).startswith(PREFIX))
        autos = [{"id": str(a["id"]), "name": str(a["name"])} for a in automate.ls(self._b)
                 if str(a.get("name", "")).startswith(PREFIX)]
        return flows, sorted(files), sorted(autos, key=lambda a: a["name"])

    def _datafiles_conns(self, espacios: frozenset[str]) -> list[str]:
        """Conexiones `DataFiles` de los espacios dados, en orden fijo; los que no la tienen se saltan."""
        ids = (self._datafiles_conn(espacio) for espacio in sorted(espacios))
        return [i for i in ids if i is not None]

    def discard_files(self, names: list[str]) -> None:
        if not names:
            return
        ids = []
        for conn_id in self._datafiles_conns(policy.load().spaces):
            for name in names:
                found = self._b.get("v1/data-files", {"connectionId": conn_id, "name": name}) or []
                ids += [f["id"] for f in found if f.get("name") == name]  # coincidencia exacta
        if ids:
            self._b.post("v1/data-files/actions/delete", {"delete": [{"id": i} for i in ids]})

    def discard_automation(self, automation_id: str) -> None:
        automate.rm(self._b, automation_id)

    def validity_of(self, graph: dict, base_app_id: str = BASE_APP_ID) -> PushResult:
        clone = self.clone(base_app_id, "emu_v_" + uuid.uuid4().hex[:8])
        try:
            return self.push_graph(clone, self._with_clone_subflows(clone, graph))
        finally:
            try:
                self.discard(clone.app_id)
            except (BridgeError, SafetyError) as e:  # no ocultar el error original
                print(f"aviso: no se pudo descartar el clon {clone.app_id}: {e}", file=sys.stderr)

    def _with_clone_subflows(self, clone: Clone, graph: dict) -> dict:
        """Apunta cada nodo subflow al subflow que el clon tiene como propio.

        Clonar un flujo copia sus subflows con ids nuevos; subir un grafo que apunta a los subflows
        del original daña el clon (SUBFLOW_CREATION_ERROR). El nodo se empareja por su id, que se
        conserva en la copia. Un subflow que el flujo base no tiene no se puede crear: se rechaza.
        """
        nodes = [n for n in graph.get("nodes", []) if isinstance(n, dict) and _is_subflow(n)]
        if not nodes:
            return graph
        own = {n["id"]: ((n["component"].get("properties") or {}).get("configuration") or {}).get("dataflowId")
               for n in self._get(f"v1/dataflows/{_check(clone.dataflow_id)}")["graph"]["nodes"] if _is_subflow(n)}
        for n in nodes:
            if not own.get(n.get("id")):  # el base no lo tiene, o su subflow no trae dataflowId
                raise UnsupportedGraph(f"el flujo base no tiene el subflow del nodo {n.get('id')}; "
                                       "use --base-app con el flujo del que viene el grafo")
        graph = copy.deepcopy(graph)
        for n in graph["nodes"]:
            if _is_subflow(n):
                cfg = n["component"].setdefault("properties", {}).setdefault("configuration", {})
                cfg["dataflowId"] = own[n["id"]]
        return graph

    def pull(self, app_id: str) -> dict:
        df_id = _check(self.dataflow_id(app_id))
        return {
            "appId": app_id,
            "dataflowId": df_id,
            "dataflow": self._get(f"v1/dataflows/{df_id}"),
            "script": self.script_of(app_id),
        }
