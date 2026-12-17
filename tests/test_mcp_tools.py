"""Herramientas del MCP que solo se ven con dobles: estado, automatizaciones y tareas.

Complementa a `test_mcp.py` (protocolo, permisos, auditoria): aqui se cubren las herramientas
de lectura y de accion que necesitan un `remote`/`automate` de mentira, y los caminos de error
del servidor (JSON invalido, herramienta que revienta, parametros que faltan).
"""
import io
import json
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from emulator import mcp  # noqa: E402
from emulator.bridge import SANDBOX_SPACE_ID  # noqa: E402

APP = "a" * 24
DF = "c" * 24


class Ref:
    def __init__(self, name, app_id=APP, space=os.environ.get("DFEMU_SPACE_ID", "")):
        self.name = name
        self.app_id = app_id
        self.space_id = space


class Remoto:
    """Doble de `Remote`: solo lo que usan las herramientas que se prueban aqui."""

    def __init__(self, flows=None, emu=None, files=None, graph=None, error=None, autos=None):
        self.flows = flows or []
        self.emu = emu or self.flows
        self.files = files or []
        self.autos = autos or []
        self.graph = graph or {"nodes": [], "edges": []}
        self.error = error
        self.create = Ref

    def list_dataflows(self):
        if self.error:
            raise self.error
        return self.flows

    def list_emu(self):
        return self.emu, self.files, self.autos

    def find(self, name):
        for f in self.flows:
            if f.name == name:
                return f
        raise mcp.Failed(f"no existe un flujo `{name}`")

    def find_app(self, name):
        return self.find(name)

    def pull(self, app_id):
        nombre = next((f.name for f in self.flows if f.app_id == app_id), "emu_uno")
        return {"dataflow": {"graph": self.graph, "name": nombre}}


def tools(**kw):
    remoto = Remoto(**kw)

    class BridgeStub:
        def get(self, path):
            if path.endswith("b" * 24):
                raise mcp.Failed(f"no existe un flujo con id `{path.rsplit('/', 1)[-1]}`")
            return {"attributes": {"name": "emu_uno", "spaceId": SANDBOX_SPACE_ID}}

        def app_writable(self, _app_id):
            return True

    return mcp.Tools(root=ROOT, remote_factory=lambda apply: remoto,
                     bridge_factory=lambda apply: BridgeStub()), remoto


def test_status_cuenta_flujos_archivos_y_automatizaciones():
    t, _ = tools(flows=[Ref("emu_uno")], files=["emu_a.csv"], autos=[{"name": "emu_auto", "id": "x"}])
    salida = t.status()
    assert "emu_uno" in salida and "emu_a.csv" in salida and "automatizaciones: 1" in salida


def test_status_sin_nada_lo_dice():
    t, _ = tools()
    salida = t.status()
    assert "- (ninguno)" in salida and "- (ninguna)" in salida and "archivos:" in salida


def test_flow_por_id_y_por_nombre(monkeypatch):
    t, _ = tools(flows=[Ref("emu_uno", APP)])
    monkeypatch.setattr(t, "_graph_of", lambda flow: (Ref(flow), {}, {"nodes": []}))
    assert t._flow(APP).app_id == APP
    assert t._flow("emu_uno").name == "emu_uno"


def test_flow_por_id_con_guiones_no_depende_del_listado():
    """Medido: el tenant usa ids con guiones; el listado se corta en 100 y el flujo puede no estar."""
    t, remoto = tools(flows=[])
    remoto.pull = lambda app_id: {"dataflow": {"name": "fundamentos"}, "dataflowId": "f" * 24}
    ref = t._flow("5180e677-3d17-49d9-9cba-c1c9ccf9ae41")
    assert ref.name == "emu_uno"
    assert ref.app_id == "5180e677-3d17-49d9-9cba-c1c9ccf9ae41"


def test_flow_por_id_desconocido_falla():
    """Por id se lee el flujo: si no existe, el puente lo dice y el MCP lo traduce a `Failed`."""
    t, remoto = tools(flows=[Ref("emu_uno")])

    def pull(app_id):
        raise mcp.Failed(f"no existe un flujo con id `{app_id}`")

    remoto.pull = pull
    with pytest.raises(mcp.Failed, match="no existe un flujo con id"):
        t._flow("b" * 24)


def test_flow_por_nombre_desconocido_falla():
    t, _ = tools(flows=[Ref("emu_uno")])
    with pytest.raises(mcp.Failed, match="no existe un flujo"):
        t._flow("emu_otro")


def test_automation_set_enabled_y_runs(monkeypatch):
    t, _ = tools()
    monkeypatch.setattr("emulator.automate.enable", lambda b, i: {"name": "emu_auto"})
    monkeypatch.setattr("emulator.automate.disable", lambda b, i: {"name": "emu_auto"})
    assert "habilitada" in t.automation_set_enabled("x", True)
    assert "deshabilitada" in t.automation_set_enabled("x", False)

    monkeypatch.setattr("emulator.automate.runs", lambda b, i: [])
    assert t.automation_runs("x") == "sin ejecuciones"
    monkeypatch.setattr("emulator.automate.runs", lambda b, i: [{"id": "r1", "status": "COMPLETED",
                                                                "startedAt": "2026-01-01"}])
    assert "r1 COMPLETED 2026-01-01" in t.automation_runs("x")


def test_app_reload_resume_el_resultado(monkeypatch):
    t, _ = tools(flows=[Ref("emu_uno")])
    monkeypatch.setattr("emulator.reload.run", lambda b, app, **k: {"ok": True})
    monkeypatch.setattr("emulator.reload.summary", lambda r: "recarga OK")
    assert t.app_reload("emu_uno") == "emu_uno: recarga OK"


def test_task_list_sin_tareas_y_task_delete(monkeypatch):
    t, _ = tools(flows=[Ref("emu_uno", APP)])
    monkeypatch.setattr("emulator.tasks.list_tasks", lambda b, app: [])
    assert t.task_list(APP) == "emu_uno: sin tareas"
    borradas = []
    monkeypatch.setattr("emulator.tasks.delete", lambda b, task: borradas.append(task))
    assert t.task_delete("T1") == "tarea borrada"
    assert borradas == ["T1"]


def test_script_translate_desde_archivo_y_sin_entrada(tmp_path):
    t, _ = tools()
    qvs = tmp_path / "sentencia.qvs"
    qvs.write_text("LOAD 1 as x;", encoding="utf-8")
    # sin FROM ni RESIDENT el traductor no puede: la herramienta lo dice, no lo esconde
    assert "no se pudo traducir" in t.script_translate(path=str(qvs))
    with pytest.raises(mcp.Failed, match="pasa `qvs`"):
        t.script_translate()


def test_docs_search_sin_coincidencias():
    t, _ = tools()
    assert "sin coincidencias" in t.docs_search("zzzz_no_existe_zzzz")


def test_flow_push_exige_grafo(tmp_path):
    t, _ = tools()
    with pytest.raises(mcp.Failed, match="pasa `graph`"):
        t.flow_push("emu_base", "emu_nuevo")


def test_flow_delete_y_automation_delete(monkeypatch):
    t, remoto = tools(flows=[Ref("emu_uno")])
    monkeypatch.setattr(remoto, "discard", lambda app_id: None, raising=False)
    assert "flujo borrado" in t.flow_delete("emu_uno")

    monkeypatch.setattr("emulator.automate.show", lambda b, i: {"name": "emu_auto", "spaceId": SANDBOX_SPACE_ID})
    monkeypatch.setattr("emulator.automate.rm", lambda b, i: None)
    assert "automatizacion borrada" in t.automation_delete("x")


# ----- servidor -------------------------------------------------------------------------------
def servidor(tmp_path, tools_obj=None):
    return mcp.Server(tools=tools_obj or mcp.Tools(root=ROOT), env={"DFEMU_MCP_STATE_DIR": str(tmp_path)},
                      state_dir=tmp_path)


def test_una_herramienta_que_revienta_devuelve_is_error(tmp_path):
    class Rompe:
        def __getattr__(self, name):
            def falla(*a, **k):
                raise RuntimeError("boom")
            return falla

    srv = servidor(tmp_path, tools_obj=Rompe())
    resp = srv.call("dfemu_status", {})
    assert resp["isError"] is True
    assert "error: RuntimeError: boom" in resp["content"][0]["text"]


def test_un_parametro_obligatorio_que_falta_es_un_error_de_herramienta(tmp_path):
    """El esquema declara `flow` como obligatorio: sin el, la llamada vuelve como isError."""
    srv = servidor(tmp_path)
    resp = srv.handle({"jsonrpc": "2.0", "id": 7, "method": "tools/call",
                       "params": {"name": "dfemu_flow_get", "arguments": {}}})
    assert resp["result"]["isError"] is True
    assert "flow" in resp["result"]["content"][0]["text"]


def test_un_recurso_sin_archivo_dice_cual_falta(tmp_path, monkeypatch):
    srv = servidor(tmp_path, tools_obj=mcp.Tools(root=tmp_path))
    monkeypatch.setattr(mcp, "RESOURCES", [("dfemu://nada", "nada", "docs/no-existe.md")])
    resp = srv.handle({"jsonrpc": "2.0", "id": 8, "method": "resources/read", "params": {"uri": "dfemu://nada"}})
    assert resp["error"]["code"] == -32602
    assert resp["error"]["message"].startswith("falta ")
    otro = srv.handle({"jsonrpc": "2.0", "id": 9, "method": "resources/read", "params": {"uri": "eco://no"}})
    assert "recurso desconocido" in otro["error"]["message"]


def test_una_peticion_sin_id_ni_metodo_conocido_no_rompe(tmp_path):
    srv = servidor(tmp_path)
    assert srv.handle({"jsonrpc": "2.0", "method": "notifications/initialized"}) is None
    resp = srv.handle({"jsonrpc": "2.0", "id": 1, "method": "resources/list"})
    assert "result" in resp


def test_la_auditoria_no_tumba_la_llamada_si_no_puede_escribir(tmp_path, monkeypatch):
    srv = servidor(tmp_path)

    def sin_permiso(*a, **k):
        raise OSError("disco lleno")

    monkeypatch.setattr("builtins.open", sin_permiso)
    resp = srv.call("dfemu_guide", {})
    assert "content" in resp


def test_resources_prompts_y_tools_list(tmp_path):
    srv = servidor(tmp_path)
    recursos = srv.handle({"jsonrpc": "2.0", "id": 2, "method": "resources/list"})["result"]["resources"]
    assert recursos and all("uri" in r for r in recursos)
    prompts = srv.handle({"jsonrpc": "2.0", "id": 3, "method": "prompts/list"})["result"]["prompts"]
    assert prompts and all("name" in p for p in prompts)
    plantilla = srv.handle({"jsonrpc": "2.0", "id": 4, "method": "prompts/get",
                            "params": {"name": prompts[0]["name"], "arguments": {}}})
    assert "messages" in plantilla["result"]


def test_main_lista_markdown_y_arranca(capsys, monkeypatch):
    assert mcp.main(["--list"]) == 0
    assert "dfemu_guide" in capsys.readouterr().out
    assert mcp.main(["--markdown"]) == 0
    assert "dfemu_guide" in capsys.readouterr().out

    arrancado = []
    monkeypatch.setattr(mcp.Server, "serve", lambda self: arrancado.append(True))
    assert mcp.main([]) == 0
    assert arrancado == [True]


def test_serve_lee_lineas_y_responde_a_initialize():
    srv = mcp.Server(tools=mcp.Tools(root=ROOT), env={})
    entrada = io.StringIO(json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize"}) + "\n")
    salida = io.StringIO()
    srv.serve(stdin=entrada, stdout=salida)
    respuesta = json.loads(salida.getvalue().strip())
    assert respuesta["result"]["serverInfo"]["version"] == mcp.SERVER["version"]
