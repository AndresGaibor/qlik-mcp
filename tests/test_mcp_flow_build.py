"""Pruebas de la construccion declarativa de flujos sin tenant."""
import pytest

from emulator import mcp
from emulator.bridge import SANDBOX_SPACE_ID
from emulator.remote import Clone, FlowRef, PushResult


BASE = "a" * 24
NEW_APP = "b" * 24


class FakeRemote:
    def __init__(self):
        self.pushed = []
        self.discarded = []
        self.template = {"settings": {"fileName": "salidas/base.csv"}, "connectionId": "conn"}

    def space_id(self, value=""):
        assert value in ("", SANDBOX_SPACE_ID)
        return SANDBOX_SPACE_ID

    def spaces(self):
        return [{"id": SANDBOX_SPACE_ID, "name": "Espacio de pruebas"}]

    def find(self, name):
        assert name == "emu_e2e_calidad"
        return FlowRef(name, BASE, SANDBOX_SPACE_ID)

    def target_template(self, app_id):
        assert app_id == BASE
        return dict(self.template)

    def create(self, name, space_id):
        assert name == "emu_nuevo"
        assert space_id == SANDBOX_SPACE_ID
        return Clone(NEW_APP, "c" * 24, name)

    def pull(self, app_id):
        assert app_id == NEW_APP
        return {"dataflow": {"graph": {"nodes": [], "edges": []}}}

    def add_source(self, app_id, dataset, fields=None):
        assert app_id == NEW_APP
        assert dataset == "ventas.csv"
        assert fields is None
        return {"table": "ventas", "sourceId": "source-1", "name": dataset}

    def push_graph(self, clone, graph):
        self.pushed.append((clone, graph))
        return PushResult({"status": "VALID", "nodesConstraintViolations": []}, "")

    def discard(self, app_id):
        self.discarded.append(app_id)


class TemplateRemote(FakeRemote):
    def flow_graph(self, app_id):
        return self.pull(app_id)["dataflow"]["graph"]

    def list_dataflows(self, space_id):
        return [self.find("emu_e2e_calidad")]

    def clone(self, base, name, space_id):
        assert base == BASE
        return self.create(name, space_id)

    def pull(self, app_id):
        assert app_id in (BASE, NEW_APP)
        return {"appId": app_id, "dataflowId": "c" * 24, "dataflow": {"graph": {"nodes": [
            {"id": "p1", "label": "Pivotar", "type": "processor", "component": {
                "type": "pivot", "properties": {"configuration": {
                    "schemaEntityId": app_id, "aggregation": "ONLY", "valueField": "venta"}}}},
            {"id": "s1", "label": "Sub", "type": "processor", "component": {
                "type": "subflow", "properties": {"configuration": {"dataflowId": app_id}}}},
        ], "edges": []}}}


def test_busqueda_incompleta_distingue_plantillas_de_solo_lectura(tmp_path):
    from emulator.bridge import BridgeError

    remote = TemplateRemote()
    remote.list_dataflows = lambda sid: [FlowRef("base", BASE, sid), FlowRef("privado", NEW_APP, sid)]

    def graph(app_id):
        if app_id == NEW_APP:
            raise BridgeError("sin permiso")
        return remote.pull(app_id)["dataflow"]["graph"]

    remote.flow_graph = graph
    server = mcp.Server(tools=mcp.Tools(root=tmp_path, remote_factory=lambda _: remote), env={})
    response = server.call("dfemu_flow_list", {"processor": "pivot"})["content"][0]["text"]
    assert "base" in response and "[solo lectura]" in response and "incompleta" in response
    assert "privado" not in response
    assert server.call("dfemu_flow_list", {"processor": "inventado"})["isError"]


def test_descubre_y_adapta_plantilla_del_clon_sin_interfaz(tmp_path):
    import json

    remote = TemplateRemote()
    tools = mcp.Tools(root=tmp_path, remote_factory=lambda _: remote, env={})
    assert "emu_e2e_calidad" in tools.flow_list(processor="pivot")
    assert "emu_e2e_calidad" not in tools.flow_list(processor="script")
    result = tools.flow_clone("emu_e2e_calidad", "emu_nuevo", configs={"Pivotar": {"aggregation": "SUM"}})
    assert "VALID" in result and NEW_APP in result
    clone, graph = remote.pushed[0]
    assert clone.app_id == NEW_APP
    pivot, sub = graph["nodes"]
    assert pivot["component"]["properties"]["configuration"] == {
        "schemaEntityId": NEW_APP, "aggregation": "SUM", "valueField": "venta"}
    assert sub["component"]["properties"]["configuration"]["dataflowId"] == NEW_APP
    backup = json.loads(next((tmp_path / "out/backups").glob("*.json")).read_text(encoding="utf-8"))
    assert backup["dataflow"]["graph"]["nodes"][0]["component"]["properties"]["configuration"]["aggregation"] == "ONLY"
    assert not remote.discarded


@pytest.mark.parametrize("configs", [{"Pivotar": {"schemaEntityId": "otro"}}, {"Sub": {"dataflowId": BASE}},
                                     {"Pivotar": {"aggregation": "SUM"}, "p1": {"aggregation": "ONLY"}}])
def test_plantilla_no_permite_reasignar_ids_ni_duplicar_nodos(tmp_path, configs):
    remote = TemplateRemote()
    tools = mcp.Tools(root=tmp_path, remote_factory=lambda _: remote)
    with pytest.raises(mcp.Failed):
        tools.flow_clone("emu_e2e_calidad", "emu_nuevo", configs=configs)
    assert not remote.pushed and remote.discarded == [NEW_APP]


@pytest.mark.parametrize("previous", ["VALID", "INVALID", None])
def test_plantilla_sin_cambios_necesita_validez_previa(tmp_path, previous):
    remote = TemplateRemote()
    dump = remote.pull(NEW_APP)
    dump["dataflow"]["validity"] = {"status": previous}
    remote.pull = lambda _: dump
    remote.push_graph = lambda *_: PushResult({"status": "UNCHANGED"}, "")
    tools = mcp.Tools(root=tmp_path, remote_factory=lambda _: remote)
    configs = {"Pivotar": {"aggregation": "ONLY"}}
    if previous == "VALID":
        assert "UNCHANGED" in tools.flow_clone("emu_e2e_calidad", "emu_nuevo", configs=configs)
        assert not remote.discarded
    else:
        with pytest.raises(mcp.Failed, match="UNCHANGED"):
            tools.flow_clone("emu_e2e_calidad", "emu_nuevo", configs=configs)
        assert remote.discarded == [NEW_APP]


def test_plantilla_invalida_descarta_solo_la_copia(tmp_path):
    remote = TemplateRemote()
    remote.push_graph = lambda *_: PushResult({"status": "INVALID"}, "")
    tools = mcp.Tools(root=tmp_path, remote_factory=lambda _: remote)
    with pytest.raises(mcp.Failed, match="INVALID"):
        tools.flow_clone("emu_e2e_calidad", "emu_nuevo", configs={"Pivotar": {"aggregation": "SUM"}})
    assert remote.discarded == [NEW_APP]


def test_flow_build_rechaza_un_pivot_sin_interfaz():
    remote = FakeRemote()
    tools = mcp.Tools(remote_factory=lambda _apply: remote, env={"DFEMU_MCP_STATE_DIR": "out/test-state"})
    with pytest.raises(mcp.Failed, match="necesita la interfaz"):
        tools.flow_build({
            "name": "emu_nuevo",
            "sources": [{"dataset": "ventas.csv"}],
            "steps": [{"type": "pivot"}],
            "target": {"file": "emu_resultado.csv"},
        })
    assert remote.pushed == [] and remote.discarded == []


def test_flow_build_creates_sources_and_rewrites_target_file():
    remote = FakeRemote()
    tools = mcp.Tools(remote_factory=lambda _apply: remote, env={"DFEMU_MCP_STATE_DIR": "out/test-state"})
    result = tools.flow_build({
        "name": "emu_nuevo",
        "sources": [{"dataset": "ventas.csv", "label": "ventas"}],
        "steps": [],
        "target": {"file": "emu_resultado.csv", "label": "Destino", "after": "ventas"},
    })

    assert "emu_nuevo" in result and "VALID" in result and "2 nodos" in result
    assert len(remote.pushed) == 1
    graph = remote.pushed[0][1]
    target = next(n for n in graph["nodes"] if n["label"] == "Destino")
    assert target["component"]["properties"]["configuration"]["settings"]["fileName"] == "salidas/emu_resultado.csv"
    assert len(graph["edges"]) == 1
    assert remote.discarded == []


def test_flow_build_con_destino_datafiles_no_usa_datasource_ni_plantilla():
    remote = FakeRemote()
    remote.target_template = lambda app_id: pytest.fail("no debe leer la plantilla")
    tools = mcp.Tools(remote_factory=lambda _apply: remote, env={"DFEMU_MCP_STATE_DIR": "out/test-state"})
    tools.flow_build({
        "name": "emu_nuevo",
        "sources": [{"dataset": "ventas.csv", "label": "ventas"}],
        "target": {"file": "emu_salida.csv", "label": "Destino", "after": "ventas", "connection": "DataFiles"},
    })
    destino = next(n for n in remote.pushed[0][1]["nodes"] if n["label"] == "Destino")
    config = destino["component"]["properties"]["configuration"]
    assert config["settings"] == {"connectionName": "DataFiles", "extension": "csv", "fileName": "emu_salida",
                                  "format": "txt", "spaceName": "Espacio de pruebas", "treatAsRelative": False}
    assert "$datasourceId" not in config


def test_flow_build_rechaza_otra_conexion_de_destino():
    remote = FakeRemote()
    tools = mcp.Tools(remote_factory=lambda _apply: remote, env={"DFEMU_MCP_STATE_DIR": "out/test-state"})
    with pytest.raises(mcp.Failed, match="DataFiles"):
        tools.flow_build({"name": "emu_nuevo", "sources": [{"dataset": "ventas.csv"}],
                          "target": {"file": "emu_x.csv", "connection": "GDDestino"}})
    assert remote.pushed == [] and remote.discarded == []


def test_flow_build_rejects_non_emulator_name_before_creating():
    remote = FakeRemote()
    tools = mcp.Tools(remote_factory=lambda _apply: remote, env={"DFEMU_MCP_STATE_DIR": "out/test-state"})
    try:
        tools.flow_build({
            "name": "produccion",
            "sources": [{"dataset": "ventas.csv"}],
            "target": {"file": "resultado.csv"},
        })
    except mcp.Denied as exc:
        assert "permit" in str(exc).lower() or "emu_" in str(exc)
    else:
        raise AssertionError("se creó un flujo fuera de la política")
    assert remote.pushed == []


def _build(remote, **destino):
    tools = mcp.Tools(remote_factory=lambda _apply: remote, env={"DFEMU_MCP_STATE_DIR": "out/test-state"})
    spec = {"name": "emu_nuevo", "sources": [{"dataset": "ventas.csv", "label": "ventas"}], **destino}
    return tools.flow_build(spec)


def test_flow_build_varios_destinos_con_parquet_usa_extension_y_formato_reales():
    remote = FakeRemote()
    _build(remote, targets=[
        {"label": "A", "file": "emu_a.parquet", "after": "ventas", "connection": "DataFiles"},
        {"label": "B", "file": "emu_b.csv", "after": "ventas", "connection": "DataFiles"}])
    nodos = [n for n in remote.pushed[0][1]["nodes"] if n["label"] in ("A", "B")]
    assert len(nodos) == 2
    ajustes = [n["component"]["properties"]["configuration"]["settings"] for n in nodos]
    assert ajustes[0]["extension"] == "parquet" and ajustes[0]["format"] == "parquet"
    assert ajustes[1]["extension"] == "csv" and ajustes[1]["format"] == "txt"


def test_flow_build_rechaza_target_y_targets_a_la_vez():
    remote = FakeRemote()
    with pytest.raises(mcp.Failed, match="no ambos"):
        _build(remote, target={"file": "emu_a.csv"}, targets=[{"file": "emu_b.csv"}])
    assert remote.pushed == []


@pytest.mark.parametrize("destino", [{"file": "emu_a.xlsx", "connection": "DataFiles"},
                                     {"file": "emu_a.parquet"}])
def test_flow_build_rechaza_destinos_no_admitidos_antes_de_crear(destino):
    remote = FakeRemote()
    with pytest.raises(mcp.Failed):
        _build(remote, targets=[destino])
    assert remote.pushed == [] and remote.discarded == []


def test_pipeline_create_sobre_un_flujo_sin_prefijo_se_deniega_sin_crear_nada():
    remote = FakeRemote()
    remote.find = lambda name: FlowRef("ventas", BASE, SANDBOX_SPACE_ID)
    tools = mcp.Tools(remote_factory=lambda _apply: remote, env={"DFEMU_MCP_STATE_DIR": "out/test-state"})
    with pytest.raises(mcp.Denied):
        tools.pipeline_create("ventas", dry_run=True)
    assert remote.pushed == []
