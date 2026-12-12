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
