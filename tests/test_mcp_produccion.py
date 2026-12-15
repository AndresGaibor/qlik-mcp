"""Lo que separa al MCP de un juguete: no publicar secretos, no escribir sin copia ni validar.

Cubre las tres areas que usa un asistente de verdad (dataflow, Qlik script y automate) con los
dobles delante: el tenant no se toca y se comprueba lo que el servidor manda y lo que escribe en
disco antes de mandarlo.
"""
import json
import os
import sys
import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from emulator import mcp  # noqa: E402
from emulator.bridge import BridgeError, SafetyError  # noqa: E402

APP = "a" * 24
DF = "c" * 24


class Ref:
    def __init__(self, name: str, app_id: str = APP, space_id: str = "000000000000000000000000"):
        self.name = name
        self.app_id = app_id
        self.space_id = space_id


def grafo() -> dict:
    """Fuente -> destino, con los handles conectados (lo mínimo que valida `flowctl`)."""
    return {
        "nodes": [
            {"id": "1" * 24, "type": "source", "label": "clientes",
             "graphical": {"position": {"x": 60, "y": 100}},
             "handles": {"outgoing": [{"id": "h-out", "type": "DEFAULT"}]},
             "component": {"type": "analyticsSource", "properties": {"configuration": {},
                                                                     "dataEntity": {"entityId": "src-1"}}}},
            {"id": "2" * 24, "type": "target", "label": "Destino",
             "graphical": {"position": {"x": 480, "y": 100}},
             "handles": {"incoming": [{"id": "h-in", "type": "DEFAULT"}], "outgoing": []},
             "component": {"type": "analyticsTarget", "properties": {"configuration": {}}}},
        ],
        "edges": [{"id": "e1", "sourceHandle": "h-out", "targetHandle": "h-in"}],
    }


class Remoto:
    """Doble de `Remote`: apunta lo que se le pide y falla donde diga la prueba."""

    def __init__(self, app_id: str = APP, nombre: str = "emu_demo", falla: str = ""):
        self.app = app_id
        self.nombre = nombre
        self.falla = falla
        self.llamadas: list[str] = []
        self.descartadas: list[str] = []
        self.subidos: list[dict] = []

    # lectura
    def list_dataflows(self):
        return [Ref(self.nombre, self.app)]

    def find(self, nombre):
        if nombre == "no_existe":
            raise BridgeError("no existe un flujo `no_existe`")
        return Ref(self.nombre if nombre in (self.nombre, self.app) else nombre, self.app)

    def find_app(self, nombre):
        return self.find(nombre)

    def space_id(self, value=""):
        return "000000000000000000000000"

    def pull(self, app_id):
        self.llamadas.append("pull")
        if app_id == "e" * 24:  # app recien creada: el grafo llega vacio
            return {"dataflowId": DF, "dataflow": {"graph": {"nodes": [], "edges": []}, "name": self.nombre}}
        return {"dataflowId": DF, "dataflow": {"graph": grafo(), "name": self.nombre}}

    # escritura
    def push_graph(self, clone, graph):
        self.llamadas.append("push")
        self.subidos.append(graph)
        return type("Res", (), {"validity": {"status": "VALID", "nodesConstraintViolations": []}})()

    def clone(self, base_app, nombre, space_id="000000000000000000000000"):
        self.llamadas.append("clone")
        return type("Clone", (), {"app_id": "b" * 24, "dataflow_id": DF, "name": nombre})()

    def create(self, nombre, space_id="000000000000000000000000"):
        self.llamadas.append("create")
        return Ref(nombre, "e" * 24)

    def discard(self, app_id):
        self.llamadas.append("discard")
        self.descartadas.append(app_id)

    def target_template(self, app_id):
        self.llamadas.append("target_template")
        return {"settings": {"fileName": "lib://GDDestino/emu_demo.csv", "extension": "csv", "format": "txt"}}

    def add_source(self, app_id, dataset, campos=None):
        self.llamadas.append("add_source")
        if self.falla == "add_source":
            raise BridgeError("el catalogo no tiene ese dataset")
        return {"table": dataset.rsplit(".", 1)[0], "sourceId": "src-2", "name": dataset}


class Puente:
    """Doble de `Bridge` para el script: valida y escribe, y deja rastro del orden."""

    def __init__(self, errores=None, app_id: str = APP):
        self.errores = errores or []
        self.app_id = app_id
        self.eventos: list[str] = []
        self.escrito = ""

    def script_validate(self, texto):
        self.eventos.append("validate")
        return self.errores

    def script_set(self, app_id, texto):
        self.eventos.append("set")
        self.escrito = texto

    def script_get(self, app_id):
        return "LOAD 1 AS a;"

    def get(self, path, query=None):
        return {"attributes": {"name": "emu_demo", "spaceId": "000000000000000000000000"}}


def tools(remoto=None, puentes=None):
    remoto = remoto or Remoto()
    puentes = puentes if puentes is not None else {False: Puente(), True: Puente()}

    def bridge_factory(apply):
        return puentes.setdefault(apply, Puente())

    return mcp.Tools(root=ROOT, remote_factory=lambda apply: remoto, bridge_factory=bridge_factory), remoto, puentes


# ----- secretos -------------------------------------------------------------------------------
def test_un_error_del_tenant_vuelve_sin_host_ni_url():
    srv = mcp.Server(tools=mcp.Tools(root=ROOT), env={})

    def revienta(**kw):
        raise BridgeError("qlik raw GET falló (rc=6): no resolve host mi-tenant.us.qlikcloud.com "
                          "https://mi-tenant.us.qlikcloud.com/api/v1/items")

    srv.tools.flow_list = revienta
    salida = srv.call("dfemu_flow_list", {})["content"][0]["text"]
    assert "qlikcloud" not in salida
    assert "<host>" in salida and "<tenant>" in salida


def test_redaccion_cubre_ipv4_y_host_compuesto_con_direccion():
    from emulator import redact

    texto = redact.texto("resolución fallida en 127.0.0.1 y Cloudera_Impala_192.0.2.42")
    assert "127.0.0.1" not in texto
    assert "192.0.2.42" not in texto
    assert "Cloudera_Impala" not in texto
    assert texto.count("<host>") == 2


def test_la_redaccion_deja_en_paz_a_los_archivos_y_las_versiones():
    from emulator import redact

    limpio = redact.texto("no existe out/salida.csv (dfemu 1.0.0, rc=2)")
    assert "salida.csv" in limpio and "1.0.0" in limpio


def test_el_limite_de_longitud_corta_los_mensajes_enormes():
    from emulator import redact

    assert len(redact.texto("fallo " * 1000)) == 400
    assert redact.texto("x" * 5000) == "<valor>"  # una cadena larguisima es una clave


# ----- dataflow -------------------------------------------------------------------------------
def test_escribir_guarda_copia_antes_de_subir(tmp_path):
    t, remoto, _ = tools()
    t.root = tmp_path
    (tmp_path / "out").mkdir()
    salida = t.flow_set_node("emu_demo", "Destino", {"settings": {}})
    copias = list((tmp_path / "out" / "backups").glob("emu_demo-*.json"))
    assert len(copias) == 1
    assert json.loads(copias[0].read_text(encoding="utf-8"))["dataflowId"] == DF
    assert "copia previa: out/backups/emu_demo-" in salida


def test_un_processor_inventado_no_llega_al_tenant():
    t, remoto, _ = tools()
    with pytest.raises(mcp.Failed, match="processor `volar` desconocido"):
        t.flow_add_node("emu_demo", "volar", "clientes")
    assert "push" not in remoto.llamadas


def test_pivot_y_script_no_se_crean_sin_interfaz():
    remoto = Remoto()
    t = mcp.Tools(root=ROOT, remote_factory=lambda apply: remoto, env={})
    for tipo in ("pivot", "script"):
        with pytest.raises(mcp.Failed, match=r"07-limitaciones-ui\.md"):
            t.flow_add_node("emu_demo", tipo, "clientes")
    assert "push" not in remoto.llamadas


def test_flow_add_node_traduce_el_nombre_de_la_paleta(monkeypatch):
    from emulator import flowctl

    monkeypatch.setitem(flowctl.PROCESSORS, "sort", {"in": ["DEFAULT"], "out": ["DEFAULT"], "cfg": {},
                                                     "palette": "Ordenar"})
    t, remoto, _ = tools()
    salida = t.flow_add_node("emu_demo", "Ordenar", "clientes", label="Orden")
    assert "VALID" in salida
    assert any(n.get("label") == "Orden" for n in remoto.subidos[-1]["nodes"])


def test_flow_create_con_un_dataset_conecta_y_sube():
    t, remoto, _ = tools()
    salida = t.flow_create("emu_nuevo", "clientes.csv")
    assert "emu_nuevo:" in salida and "VALID" in salida
    assert [n["type"] for n in remoto.subidos[-1]["nodes"]].count("source") == 1


def test_flow_create_limpia_la_app_si_falla_el_resto():
    remoto = Remoto(falla="add_source")
    t, _, _ = tools(remoto)
    with pytest.raises(BridgeError, match="catalogo"):
        t.flow_create("emu_nuevo", "clientes.csv")
    assert "discard" in remoto.llamadas and remoto.descartadas == ["e" * 24]


def test_flow_create_sin_datasets_no_deja_nada_creado():
    t, remoto, _ = tools()
    with pytest.raises(mcp.Failed, match="al menos un dataset"):
        t.flow_create("emu_nuevo", "  ")
    assert remoto.descartadas == []  # la validacion ocurre antes de crear


def test_flow_add_source_anade_el_nodo_y_sube():
    t, remoto, _ = tools()
    salida = t.flow_add_source("emu_demo", "cuentas.csv", label="cuentas")
    assert "fuente cuentas.csv" in salida
    assert any(n.get("label") == "cuentas" for n in remoto.subidos[-1]["nodes"])


# ----- Qlik script ----------------------------------------------------------------------------
def test_script_set_valida_antes_de_escribir():
    t, _, puentes = tools()
    mensaje = t.script_set(APP, script="LOAD 1 AS a;")
    assert "script subido (1 lineas)" in mensaje
    assert puentes[False].eventos == ["validate"]  # lectura: valida
    assert puentes[True].eventos == ["set"]        # escritura: sube


def test_script_set_no_sube_un_script_invalido():
    t, _, puentes = tools()
    puentes[False].errores = [{"qErrorString": "Invalid expression"}]
    with pytest.raises(mcp.Failed, match=r"no valida .*Invalid expression"):
        t.script_set(APP, script="LOAD ;")
    assert puentes[True].eventos == []  # no se escribio nada


def test_script_set_con_force_subes_aunque_no_valide():
    t, _, puentes = tools()
    puentes[False].errores = [{"qErrorString": "Invalid expression"}]
    mensaje = t.script_set(APP, script="LOAD ;", force=True)
    assert "forzado" in mensaje and puentes[True].eventos == ["set"]


def test_el_cerrojo_solo_rechaza_lo_que_el_servidor_rechaza():
    """Medido contra el tenant: `LOAD ;` valida (0 errores) y `( esto no es qlik` da 1.

    El cerrojo no inventa reglas: si el servidor acepta el script, se sube.
    """
    t, _, puentes = tools()
    puentes[False].errores = [{"qErrorString": "unexpected end of input"}]
    with pytest.raises(mcp.Failed, match="no valida"):
        t.script_set(APP, script="( esto no es qlik")
    puentes[False].errores = []
    assert "script subido" in t.script_set(APP, script="LOAD ;")


def test_script_set_exige_el_prefijo_emu():
    t, _, _ = tools(Remoto(nombre="produccion"))
    with pytest.raises(mcp.Denied, match="no es escribible"):
        t.script_set("produccion", script="LOAD 1;")


def test_script_get_trunca_un_script_enorme():
    t, _, puentes = tools()

    class Largo(Puente):
        def script_get(self, app_id):
            return "LOAD 1;\n" * 8000  # 64k caracteres

    puentes[False] = Largo()
    t._bridges.clear()
    salida = t.script_get(APP)
    assert len(salida) < t.MAX_SCRIPT + 1000
    assert "[truncado en 40000 caracteres" in salida
    assert "64000 lineas" in salida or "8000 lineas" in salida


def test_el_esquema_de_script_set_ofrece_force_y_lo_explica():
    riesgo, descripcion, esquema, _metodo = mcp.REGISTRY["dfemu_script_set"]
    assert riesgo == "write"
    assert "force" in esquema["properties"]
    assert "force=true" in descripcion


# ----- automate -------------------------------------------------------------------------------
def test_automation_run_sin_espera_devuelve_el_id(monkeypatch):
    from emulator import automate

    monkeypatch.setattr(automate, "run", lambda b, i, c="api": {"id": "r1", "status": "QUEUED"})
    t, _, _ = tools()
    assert t.automation_run("emu_auto", wait=False) == "ejecucion lanzada: r1 (QUEUED)"


def test_automation_run_espera_y_resume_los_estados(monkeypatch):
    from emulator import automate

    monkeypatch.setattr(automate, "run", lambda b, i, c="api": {"id": "r1", "status": "QUEUED"})
    estados = iter([[{"id": "r1", "status": "RUNNING"}], [{"id": "r1", "status": "COMPLETED"}]])
    monkeypatch.setattr(automate, "runs", lambda b, i: next(estados))
    monkeypatch.setattr(automate, "run_debug", lambda b, i, r: {})
    monkeypatch.setattr(mcp.time, "sleep", lambda s: None)

    t, _, _ = tools()
    visto = []
    t.on_progress = visto.append
    assert t.automation_run("emu_auto", timeout=5) == "ejecucion r1: running / completed"
    assert visto == ["emu_auto: running", "emu_auto: completed"]


def test_automation_run_no_confunde_otra_ejecucion_con_la_actual(monkeypatch):
    from emulator import automate

    monkeypatch.setattr(automate, "run", lambda *_: {"id": "actual", "status": "QUEUED"})
    estados = iter([[{"id": "anterior", "status": "FINISHED"}], [{"id": "actual", "status": "FAILED"}]])
    monkeypatch.setattr(automate, "runs", lambda *_: next(estados))
    monkeypatch.setattr(automate, "run_get", lambda *_: {})
    monkeypatch.setattr(automate, "run_debug", lambda *_: {})
    monkeypatch.setattr(mcp.time, "sleep", lambda _: None)
    t, _, _ = tools()
    salida = t.automation_run("emu_auto", timeout=5)
    assert "failed" in salida and "finished" not in salida


def test_automation_run_timeout_no_informa_exito_ajeno(monkeypatch):
    from emulator import automate

    monkeypatch.setattr(automate, "run", lambda *_: {"id": "actual", "status": "QUEUED"})
    monkeypatch.setattr(automate, "runs", lambda *_: [{"id": "otro", "status": "FINISHED"}])
    t, _, _ = tools()
    with pytest.raises(mcp.Failed, match=r"timeout.*actual"):
        t.automation_run("emu_auto", timeout=0)


def _run_con_estado(monkeypatch, estado: str, debug) -> str:
    from emulator import automate

    monkeypatch.setattr(automate, "run", lambda b, i, c="api": {"id": "r1", "status": "QUEUED"})
    monkeypatch.setattr(automate, "runs", lambda b, i: [{"id": "r1", "status": estado}])
    monkeypatch.setattr(automate, "run_get", lambda b, i, r: {
        "id": r, "status": estado,
        "error": [{"code": "X-1", "title": "Conexion", "detail": "https://mitenant.eu.qlikcloud.com/x"}]})
    monkeypatch.setattr(automate, "run_debug", debug)
    monkeypatch.setattr(mcp.time, "sleep", lambda s: None)
    t, _, _ = tools()
    return t.automation_run("emu_auto", timeout=5)


def test_automation_run_fallido_anade_error_debug_y_diagnostico(monkeypatch):
    log = "\n".join([f"linea {n}" for n in range(1, 21)] + ["RELOADS-010 transitorio"])
    salida = _run_con_estado(monkeypatch, "must stop", lambda b, i, r: {"log": log})
    lineas = salida.splitlines()
    assert lineas[0] == "ejecucion r1: must stop"
    assert "error del run: X-1 - Conexion" in salida
    assert "linea 15" in salida and "linea 16" not in salida  # solo las 15 primeras del log
    assert "qlikcloud" not in salida  # el host sale redactado
    assert any(linea.startswith("diagnostico:") for linea in lineas)
    assert mcp.USER_ACTION not in salida


def test_automation_run_pide_al_usuario_cuando_falta_una_conexion(monkeypatch):
    salida = _run_con_estado(monkeypatch, "exceeded limit", lambda b, i, r: {"log": "connection not found: Impala"})
    assert salida.splitlines()[1].startswith(mcp.USER_ACTION)


def test_automation_run_sin_log_dice_que_no_hay_debug(monkeypatch):
    salida = _run_con_estado(monkeypatch, "failed", lambda b, i, r: {})
    assert "debug: sin log (la API responde 404 para este run)" in salida


def test_automation_run_avisa_si_el_debug_no_se_puede_leer(monkeypatch):
    def sin_permiso(b, i, r):
        raise BridgeError("qlik raw get falló (rc=1): HTTP 403 Forbidden", 1, "HTTP 403 Forbidden")

    salida = _run_con_estado(monkeypatch, "failed", sin_permiso)
    assert "debug: no disponible" in salida


def test_automation_run_finished_sin_recargas_fallidas_no_anade_aviso(monkeypatch):
    log = json.dumps({"block": "DoReload", "out": {"status": "SUCCEEDED", "appId": APP}})
    salida = _run_con_estado(monkeypatch, "finished", lambda b, i, r: {"log": log})
    assert salida == "ejecucion r1: finished"


def test_automation_run_finished_avisa_si_una_recarga_interna_fallo(monkeypatch):
    # Do Reload no hace fallar el run cuando la recarga termina FAILED: sin este aviso parece un exito
    log = "\n".join([json.dumps({"block": "DoReload", "out": {"status": "SUCCEEDED", "appId": APP}}),
                     json.dumps({"block": "DoReload2", "out": {"status": "FAILED", "appId": APP}})])
    salida = _run_con_estado(monkeypatch, "finished", lambda b, i, r: {"log": log})
    assert salida.splitlines()[0] == "ejecucion r1: finished"
    assert "AVISO" in salida and "DoReload2: recarga FAILED" in salida and "DoReload:" not in salida


def test_automation_run_se_detiene_en_must_stop_sin_esperar(monkeypatch):
    from emulator import automate

    monkeypatch.setattr(automate, "run", lambda b, i, c="api": {"id": "r1", "status": "QUEUED"})
    llamadas = []

    def runs(b, i):
        llamadas.append(i)
        return [{"id": "r1", "status": "MUST_STOP"}]

    monkeypatch.setattr(automate, "runs", runs)
    monkeypatch.setattr(automate, "run_get", lambda b, i, r: {})
    monkeypatch.setattr(automate, "run_debug", lambda b, i, r: {})
    monkeypatch.setattr(mcp.time, "sleep", lambda s: pytest.fail("no debió esperar"))
    t, _, _ = tools()
    assert t.automation_run("emu_auto", timeout=300).startswith("ejecucion r1: must stop")
    assert len(llamadas) == 1


def test_el_esquema_de_automation_run_expone_wait_y_timeout():
    _riesgo, _descripcion, esquema, _metodo = mcp.REGISTRY["dfemu_automation_run"]
    assert "wait" in esquema["properties"] and "timeout" in esquema["properties"]


def test_automation_delete_exige_el_prefijo(monkeypatch):
    from emulator import automate

    monkeypatch.setattr(automate, "show", lambda b, i: {"name": "produccion"})
    llamado = []
    monkeypatch.setattr(automate, "rm", lambda b, i: llamado.append(i))
    t, _, _ = tools()
    with pytest.raises(mcp.Denied, match="no es escribible"):
        t.automation_delete("x")
    assert llamado == []


def test_task_start_traduce_el_rechazo_del_puente(monkeypatch):
    from emulator import tasks

    def rechaza(b, t):
        raise SafetyError("el script tiene un STORE que no escribe en un archivo emu_")

    monkeypatch.setattr(tasks, "start", rechaza)
    t, _, _ = tools()
    with pytest.raises(SafetyError, match="STORE"):
        t.task_start("T1")
