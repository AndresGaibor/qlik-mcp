import json
import os
import sys

import pytest
from emulator.remote import _format_spec


def test_format_spec_parquet_y_csv():
    assert _format_spec("x.parquet") == "(parquet)"
    assert _format_spec("x.CSV").startswith("(txt, utf8")

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from emulator import cli, policy  # noqa: E402
from emulator.bridge import Bridge, BridgeError, DryRun, SafetyError  # noqa: E402
from emulator.remote import BASE_APP_ID, Clone, FlowRef, Remote, UnsupportedGraph  # noqa: E402
from fakes import FakeRunner  # noqa: E402

SB = "000000000000000000000000"
OTRO = "otro_espacio"
APP = "00000000-0000-0000-0000-000000000001"
DF = "df-1"

ITEMS = [
    {"name": "fundamentos", "spaceId": SB, "resourceSubType": "dataflow-prep",
     "resourceId": "r1", "resourceAttributes": {"id": "app1"}},
    {"name": "otra", "spaceId": OTRO, "resourceSubType": "dataflow-prep", "resourceId": "r2"},
    {"name": "app normal", "spaceId": SB, "resourceSubType": None,
     "resourceId": "r3", "resourceAttributes": {"id": "app3"}},
]
DATAFLOW = {"id": DF, "name": "fundamentos", "graph": {"nodes": [1, 2, 3]}}
SCRIPT = "LOAD DISTINCT * FROM x;"
AUTO = "00000000-0000-0000-0000-0000000000a1"
AUTO_OTRA = "00000000-0000-0000-0000-0000000000a2"


@pytest.fixture(autouse=True)
def _sin_politica_local(tmp_path, monkeypatch):
    # dfemu.local.json puede traer write_spaces del usuario: estas pruebas fijan solo el espacio de pruebas
    monkeypatch.setattr(policy, "CONFIG", str(tmp_path / "sin-config.json"))


def routes(app_id=APP, items=None):
    return {
        ("GET", "v1/items"): ITEMS if items is None else items,
        ("GET", f"v1/dataflow-apps/{app_id}"): {"dataflowId": DF, "id": app_id, "usage": "DATAFLOW_PREP"},
        ("GET", f"v1/dataflows/{DF}"): DATAFLOW,
        ("GET", f"v1/apps/{app_id}/scripts/current"): {"script": SCRIPT, "versionMessage": ""},
    }


def make_bridge(routes_, tmp_path, apply=False):
    runner = FakeRunner(routes_)
    return Bridge(runner=runner, apply=apply, audit_path=str(tmp_path / "audit.jsonl")), runner


def test_buscar_plantillas_no_requiere_permiso_para_leer_script(tmp_path):
    endpoints = routes()
    del endpoints["GET", f"v1/apps/{APP}/scripts/current"]
    bridge, _ = make_bridge(endpoints, tmp_path)
    assert Remote(bridge).flow_graph(APP) == DATAFLOW["graph"]


def test_no_elige_una_plantilla_homonima_en_otro_espacio(tmp_path):
    items = [ITEMS[0], {**ITEMS[1], "name": "fundamentos"}]
    bridge, _ = make_bridge(routes(items=items), tmp_path)
    with pytest.raises(BridgeError, match="ambiguo"):
        Remote(bridge).find("fundamentos")


def test_list_dataflows_filters_subtype_and_space(tmp_path):
    b, _ = make_bridge(routes(), tmp_path)
    remote = Remote(b)
    assert remote.list_dataflows() == [
        FlowRef("fundamentos", "app1", SB),
        FlowRef("otra", "r2", OTRO),  # sin resourceAttributes: cae a resourceId
    ]
    assert remote.list_dataflows(SB) == [FlowRef("fundamentos", "app1", SB)]


def test_pull_returns_graph_and_script(tmp_path):
    b, _ = make_bridge(routes(), tmp_path)
    data = Remote(b).pull(APP)
    assert set(data) == {"appId", "dataflowId", "dataflow", "script"}
    assert data["appId"] == APP
    assert data["dataflowId"] == DF
    assert data["dataflow"]["graph"]["nodes"] == [1, 2, 3]
    assert data["script"] == SCRIPT


def test_pull_rejects_invalid_app_id(tmp_path):
    b, _ = make_bridge(routes(), tmp_path)
    with pytest.raises(SafetyError):
        Remote(b).pull("../items")


def test_cli_pull_writes_file(tmp_path, monkeypatch):
    b, _ = make_bridge(routes(), tmp_path)
    monkeypatch.setattr(cli.common, "make_bridge", lambda apply: b)
    cli.main(["pull", APP, "--out", str(tmp_path)])
    assert (tmp_path / "fundamentos.pull.json").exists()
    saved = json.loads((tmp_path / "fundamentos.pull.json").read_text(encoding="utf-8"))
    assert saved["script"] == SCRIPT


def test_cli_pull_suffixes_name_when_existing_content_differs(tmp_path, monkeypatch):
    b, _ = make_bridge(routes(), tmp_path)
    monkeypatch.setattr(cli.common, "make_bridge", lambda apply: b)
    (tmp_path / "fundamentos.pull.json").write_text('{"otro": 1}', encoding="utf-8")
    cli.main(["pull", APP, "--out", str(tmp_path)])
    assert json.loads((tmp_path / "fundamentos.pull.json").read_text(encoding="utf-8")) == {"otro": 1}
    assert (tmp_path / "fundamentos_00000000.pull.json").exists()


def test_cli_pull_all_defaults_to_sandbox(tmp_path, monkeypatch):
    b, runner = make_bridge(routes(app_id="app1"), tmp_path)
    monkeypatch.setattr(cli.common, "make_bridge", lambda apply: b)
    cli.main(["pull", "--all", "--out", str(tmp_path)])
    assert [p.name for p in tmp_path.glob("*.pull.json")] == ["fundamentos.pull.json"]
    assert ("GET", "v1/dataflow-apps/r2") not in [(c[0], c[1]) for c in runner.calls]


def test_cli_pull_without_target_is_argparse_error(tmp_path, monkeypatch):
    b, _ = make_bridge(routes(), tmp_path)
    monkeypatch.setattr(cli.common, "make_bridge", lambda apply: b)
    with pytest.raises(SystemExit) as e:
        cli.main(["pull", "--out", str(tmp_path)])
    assert e.value.code == 2


def test_cli_pull_all_continues_after_failure(tmp_path, monkeypatch, capsys):
    items = [
        {"name": "uno", "spaceId": SB, "resourceSubType": "dataflow-prep", "resourceAttributes": {"id": "app1"}},
        {"name": "dos", "spaceId": SB, "resourceSubType": "dataflow-prep", "resourceAttributes": {"id": "app2"}},
    ]
    rt = routes(app_id="app1", items=items)
    rt[("GET", "v1/dataflow-apps/app2")] = (1, "", "boom")
    b, _ = make_bridge(rt, tmp_path)
    monkeypatch.setattr(cli.common, "make_bridge", lambda apply: b)
    with pytest.raises(SystemExit) as e:
        cli.main(["pull", "--all", "--out", str(tmp_path)])
    assert e.value.code == 1
    assert (tmp_path / "fundamentos.pull.json").exists()  # el primero se escribió
    assert "app2" in capsys.readouterr().err


def test_cli_pull_single_failure_exits_1_without_traceback(tmp_path, monkeypatch, capsys):
    rt = routes()
    rt[("GET", f"v1/dataflow-apps/{APP}")] = (1, "", "boom")
    b, _ = make_bridge(rt, tmp_path)
    monkeypatch.setattr(cli.common, "make_bridge", lambda apply: b)
    with pytest.raises(SystemExit) as e:
        cli.main(["pull", APP, "--out", str(tmp_path)])
    assert e.value.code == 1
    assert APP in capsys.readouterr().err


def test_empty_stdout_gives_clear_error(tmp_path, monkeypatch, capsys):
    rt = routes()
    rt[("GET", f"v1/dataflow-apps/{APP}")] = (0, "", "")
    b, _ = make_bridge(rt, tmp_path)
    monkeypatch.setattr(cli.common, "make_bridge", lambda apply: b)
    with pytest.raises(SystemExit) as e:
        cli.main(["pull", APP, "--out", str(tmp_path)])
    assert e.value.code == 1
    assert "respuesta" in capsys.readouterr().err


def test_item_without_space_is_listed_and_skipped_by_all(tmp_path, monkeypatch):
    items = [
        {"name": "personal", "resourceSubType": "dataflow-prep", "resourceAttributes": {"id": "app9"}},
        {"resourceSubType": "dataflow-prep"},  # sin id de app: se omite
    ]
    b, _ = make_bridge(routes(items=items), tmp_path)
    assert Remote(b).list_dataflows() == [FlowRef("personal", "app9", "")]
    monkeypatch.setattr(cli.common, "make_bridge", lambda apply: b)
    cli.main(["pull", "--all", "--out", str(tmp_path)])  # no rompe
    assert list(tmp_path.glob("*.pull.json")) == []


def _pagina_de(datos, href=None):
    resp = {"data": datos}
    if href:
        resp["links"] = {"next": {"href": href}}
    return resp


def _respuestas_en_orden(paginas):
    """Callable de ruta fake: devuelve la página n-ésima en cada petición."""
    llamadas = []

    def responde(_body):
        llamadas.append(1)
        return paginas[len(llamadas) - 1]

    return responde


def test_items_sigue_links_next_sin_imprimir_el_host(tmp_path, capsys):
    paginas = [_pagina_de([{"name": "a"}], "https://tenant.example.com/api/v1/items?limit=100&next=CURSOR1"),
               _pagina_de([{"name": "b"}])]
    r = routes()
    r[("GET", "v1/items")] = _respuestas_en_orden(paginas)
    b, _ = make_bridge(r, tmp_path)
    assert [i["name"] for i in Remote(b).items({"resourceType": "app"})] == ["a", "b"]
    assert "tenant.example.com" not in capsys.readouterr().err


def test_items_corta_al_tope_y_lo_dice(tmp_path, capsys):
    r = routes()
    r[("GET", "v1/items")] = _pagina_de([{"name": "a"}], "https://tenant.example.com/api/v1/items?next=C")
    b, _ = make_bridge(r, tmp_path)
    assert len(Remote(b).items({"resourceType": "app"}, max_pages=2)) == 2
    assert "listado cortado en 2" in capsys.readouterr().err


def test_space_id_resuelve_vacio_id_y_nombre(tmp_path):
    espacio = "a" * 24
    r = routes()
    r[("GET", "v1/spaces")] = _pagina_de([{"id": espacio, "name": "Finanzas", "type": "shared"}])
    b, _ = make_bridge(r, tmp_path)
    remote = Remote(b)
    assert remote.space_id("") == SB
    assert remote.space_id(espacio) == espacio
    assert remote.space_id("Finanzas") == espacio
    with pytest.raises(BridgeError, match="no existe el espacio `Nope`"):
        remote.space_id("Nope")


def test_datafiles_connection_busca_en_todas_las_paginas(tmp_path):
    paginas = [_pagina_de([{"id": "c1", "qName": "Otra"}], "https://tenant.example.com/api/v1/data-connections?page=2"),
               _pagina_de([{"id": "dfid", "qName": "DataFiles"}])]
    r = routes()
    r[("GET", "v1/data-connections")] = _respuestas_en_orden(paginas)
    b, _ = make_bridge(r, tmp_path)
    assert Remote(b).datafiles_connection(SB) == "dfid"


def test_create_app_envia_attributes_y_devuelve_id(tmp_path):
    enviados = []

    def crear(body):
        enviados.append(body)
        return {"attributes": {"id": "b" * 24, "name": body["attributes"]["name"]}}

    r = routes()
    r[("POST", "v1/apps")] = crear
    b, _ = make_bridge(r, tmp_path, apply=True)
    assert Remote(b).create_app("emu_app_nueva", SB) == "b" * 24
    assert enviados == [{"attributes": {"name": "emu_app_nueva", "spaceId": SB}}]


def test_create_app_fuera_de_la_politica_no_llama_al_tenant(tmp_path):
    r = routes()
    b, runner = make_bridge(r, tmp_path, apply=True)
    with pytest.raises(SafetyError):
        Remote(b).create_app("produccion_x", SB)
    assert not [c for c in runner.calls if c[0] == "POST"]


def test_accented_name_and_unicode_script_round_trip(tmp_path, monkeypatch):
    rt = routes()
    rt[("GET", f"v1/dataflows/{DF}")] = {"id": DF, "name": "Ñandú Ventas", "graph": {"nodes": []}}
    script = "// μ-cálculo\nLOAD DISTINCT * FROM x;"
    rt[("GET", f"v1/apps/{APP}/scripts/current")] = {"script": script, "versionMessage": ""}
    b, _ = make_bridge(rt, tmp_path)
    monkeypatch.setattr(cli.common, "make_bridge", lambda apply: b)
    cli.main(["pull", APP, "--out", str(tmp_path)])
    path = tmp_path / "Nandu_Ventas.pull.json"
    assert path.exists()
    assert json.loads(path.read_text(encoding="utf-8"))["script"] == script


# --- Task 3: subir y validar con el servidor -------------------------------
CLONE_APP = "clone-app"
CLONE_DF = "clone-df"
GRAPH = {"nodes": [{"id": "n1", "component": {"type": "load"}}]}


def _put_resp(status, violations=()):
    return {"id": CLONE_DF, "validity": {"status": status, "label": status,
                                          "nodesConstraintViolations": list(violations)}}


def write_routes(put=None):
    names = {"name": "emu_v_x"}

    def copy(body):
        names["name"] = body["name"]
        return {"id": CLONE_APP, "dataflowId": CLONE_DF, "details": {}}

    return {
        ("POST", f"v1/dataflow-apps/{APP}/actions/copy"): copy,
        ("GET", f"v1/dataflows/{CLONE_DF}"): {
            "id": CLONE_DF, "name": "emu_v_x", "graph": {"nodes": []}, "checksum": "c",
            "context": {"dataAppId": CLONE_APP}, "validity": {"status": "UNCHANGED"}},
        ("GET", f"v1/apps/{CLONE_APP}"): lambda _b: {"attributes": {"name": names["name"], "spaceId": SB}},
        ("PUT", f"v1/dataflows/{CLONE_DF}"): put or (lambda _b: _put_resp("VALID")),
        ("DELETE", f"v1/apps/{CLONE_APP}"): {},
        ("GET", f"v1/apps/{CLONE_APP}/scripts/current"): {"script": SCRIPT, "versionMessage": ""},
    }


def apply_bridge(rt, tmp_path):
    runner = FakeRunner(rt)
    return Bridge(runner=runner, apply=True, audit_path=str(tmp_path / "audit.jsonl")), runner


def test_push_graph_put_body_has_no_validity_and_new_graph(tmp_path):
    b, runner = apply_bridge(write_routes(), tmp_path)
    res = Remote(b).push_graph(Clone(CLONE_APP, CLONE_DF, "emu_v_x"), GRAPH)
    put = [c for c in runner.calls if c[0] == "PUT"][0]
    assert "validity" not in put[2]
    assert put[2]["graph"] == GRAPH
    assert put[2]["context"] == {"dataAppId": CLONE_APP}
    assert res.validity["status"] == "VALID"
    assert res.script == SCRIPT


def test_validity_of_discards_clone_when_put_fails(tmp_path):
    rt = write_routes()
    rt[("PUT", f"v1/dataflows/{CLONE_DF}")] = (1, "", "boom")
    b, runner = apply_bridge(rt, tmp_path)
    with pytest.raises(BridgeError):
        Remote(b).validity_of(GRAPH, base_app_id=APP)
    assert ("DELETE", f"v1/apps/{CLONE_APP}") in [(c[0], c[1]) for c in runner.calls]


def _subflow_node(dataflow_id):
    return {"id": "n1", "component": {"type": "subflow", "properties": {"configuration": {"dataflowId": dataflow_id}}}}


def test_validity_of_remaps_subflow_ids_to_the_clones_own(tmp_path):
    rt = write_routes()
    clone_graph = {"nodes": [_subflow_node("SUB_CLONE")]}
    rt[("GET", f"v1/dataflows/{CLONE_DF}")] = {
        "id": CLONE_DF, "name": "emu_v_x", "graph": clone_graph, "checksum": "c",
        "context": {"dataAppId": CLONE_APP}, "validity": {"status": "UNCHANGED"}}
    b, runner = apply_bridge(rt, tmp_path)
    pushed = {"nodes": [_subflow_node("SUB_ORIGINAL")]}
    Remote(b).validity_of(pushed, base_app_id=APP)
    put = next(c for c in runner.calls if c[0] == "PUT")
    assert put[2]["graph"]["nodes"][0]["component"]["properties"]["configuration"]["dataflowId"] == "SUB_CLONE"
    assert pushed["nodes"][0]["component"]["properties"]["configuration"]["dataflowId"] == "SUB_ORIGINAL"  # no se muta


def test_validity_of_rejects_a_subflow_the_base_flow_does_not_have(tmp_path):
    b, runner = apply_bridge(write_routes(), tmp_path)  # el clon no trae subflows
    with pytest.raises(UnsupportedGraph, match="--base-app"):
        Remote(b).validity_of({"nodes": [_subflow_node("SUB_ORIGINAL")]}, base_app_id=APP)
    calls = [(c[0], c[1]) for c in runner.calls]
    assert not [c for c in calls if c[0] == "PUT"]  # nada se sube
    assert ("DELETE", f"v1/apps/{CLONE_APP}") in calls  # y el clon se descarta


def test_validity_of_dry_run_creates_nothing(tmp_path):
    runner = FakeRunner(write_routes())
    b = Bridge(runner=runner, apply=False, audit_path=str(tmp_path / "audit.jsonl"))
    with pytest.raises(DryRun):
        Remote(b).validity_of(GRAPH, base_app_id=APP)
    assert [c for c in runner.calls if c[0] in ("POST", "PUT")] == []


def test_clone_outside_sandbox_impossible(tmp_path):
    b, runner = apply_bridge(write_routes(), tmp_path)
    Remote(b).validity_of(GRAPH, base_app_id=APP)
    copy = [c for c in runner.calls if c[1].endswith("/actions/copy")][0]
    assert copy[2]["spaceId"] == SB
    assert copy[2]["name"].startswith("emu_v_") and len(copy[2]["name"]) == len("emu_v_") + 8


def _patch_bridge(monkeypatch, rt, tmp_path):
    runner = FakeRunner(rt)
    monkeypatch.setattr(cli.common, "make_bridge", lambda apply: Bridge(
        runner=runner, apply=apply, audit_path=str(tmp_path / "audit.jsonl")))
    return runner


def _dfw(tmp_path):
    p = tmp_path / "flow.dfw"
    p.write_text(json.dumps({"dataflow": {"graph": GRAPH}}), encoding="utf-8")
    return str(p)


def test_cli_validate_remote_exit_code(tmp_path, monkeypatch, capsys):
    rt = write_routes(put=lambda _b: _put_resp("INVALID", [
        {"code": "E1", "title": "Falta columna", "level": "ERROR", "nodeId": "n1", "label": "x"}]))
    _patch_bridge(monkeypatch, rt, tmp_path)
    with pytest.raises(SystemExit) as e:
        cli.main(["validate", "--remote", "--apply", _dfw(tmp_path)])
    assert e.value.code == 1
    out = capsys.readouterr().out
    assert "INVALID" in out and "   - E1: Falta columna" in out

    _patch_bridge(monkeypatch, write_routes(), tmp_path)
    with pytest.raises(SystemExit) as e:
        cli.main(["validate", "--remote", "--apply", _dfw(tmp_path)])
    assert e.value.code == 0


def test_cli_validate_remote_simulation_prints_and_exits_0(tmp_path, monkeypatch, capsys):
    _patch_bridge(monkeypatch, write_routes(), tmp_path)
    with pytest.raises(SystemExit) as e:
        cli.main(["validate", "--remote", _dfw(tmp_path)])
    assert e.value.code == 0
    assert f"[simulación] POST v1/dataflow-apps/{BASE_APP_ID}/actions/copy" in capsys.readouterr().out


# --- rechazo estructural del servidor (PUT con error HTTP, no con validity) ---
CYCLE_ERR = ('Error: {"errors": [{"code": "DATAFLOW_STRUCTURAL_ERROR", "title": "Dataflow\'s structure is invalid", '
             '"detail": "Dataflow has at least one cycle"}], "traceId": "t1"}')


def test_validity_of_structural_rejection_is_rejected_and_discards_clone(tmp_path):
    rt = write_routes()
    rt[("PUT", f"v1/dataflows/{CLONE_DF}")] = (1, "", CYCLE_ERR)
    b, runner = apply_bridge(rt, tmp_path)
    res = Remote(b).validity_of(GRAPH, base_app_id=APP)
    assert res.validity["status"] == "REJECTED"
    assert "cycle" in res.validity["label"]
    assert res.validity["nodesConstraintViolations"] == []
    assert res.script == ""
    assert ("DELETE", f"v1/apps/{CLONE_APP}") in [(c[0], c[1]) for c in runner.calls]


def test_structural_rejection_without_json_uses_raw_stderr(tmp_path):
    rt = write_routes()
    rt[("PUT", f"v1/dataflows/{CLONE_DF}")] = (1, "", "DATAFLOW_STRUCTURAL_ERROR sin formato")
    b, _ = apply_bridge(rt, tmp_path)
    res = Remote(b).validity_of(GRAPH, base_app_id=APP)
    assert res.validity["status"] == "REJECTED"
    assert "DATAFLOW_STRUCTURAL_ERROR" in res.validity["label"]


def test_put_other_error_still_raises(tmp_path):
    rt = write_routes()
    rt[("PUT", f"v1/dataflows/{CLONE_DF}")] = (1, "", "boom")
    b, _ = apply_bridge(rt, tmp_path)
    with pytest.raises(BridgeError):
        Remote(b).validity_of(GRAPH, base_app_id=APP)


def test_cli_validate_remote_rejected_exit_1(tmp_path, monkeypatch, capsys):
    rt = write_routes()
    rt[("PUT", f"v1/dataflows/{CLONE_DF}")] = (1, "", CYCLE_ERR)
    _patch_bridge(monkeypatch, rt, tmp_path)
    with pytest.raises(SystemExit) as e:
        cli.main(["validate", "--remote", "--apply", _dfw(tmp_path)])
    assert e.value.code == 1
    out = capsys.readouterr().out
    assert ": REJECTED" in out and "   - " in out and "cycle" in out


# --- Task 7: limpieza de objetos emu_ ---------------------------------------
def emu_routes():
    items = [
        {"name": "emu_probe", "spaceId": SB, "resourceSubType": None,  # app normal, no de flujo
         "resourceAttributes": {"id": "app_emu"}},
        {"name": "fundamentos", "spaceId": SB, "resourceSubType": "dataflow-prep",
         "resourceAttributes": {"id": "app1"}},
        {"name": "emu_otro", "spaceId": OTRO, "resourceSubType": "dataflow-prep",
         "resourceAttributes": {"id": "app_otro"}},
    ]
    return {
        ("GET", "v1/items"): items,
        ("GET", "v1/data-connections"): [{"id": "conn1", "name": "DataFiles"}],
        ("GET", "v1/data-files"): [{"id": "f1", "name": "emu_probe_out.csv"},
                                   {"id": "f2", "name": "otro.csv"}],
        ("GET", "v1/apps/app_emu"): {"attributes": {"name": "emu_probe", "spaceId": SB}},
        ("DELETE", "v1/apps/app_emu"): {},
        ("GET", "workflows/automations"): [{"id": AUTO, "name": "emu_auto"}, {"id": AUTO_OTRA, "name": "otra"}],
        ("GET", f"workflows/automations/{AUTO}"): {"id": AUTO, "name": "emu_auto", "spaceId": SB},
        ("DELETE", f"workflows/automations/{AUTO}"): {},
        ("GET", "v1/data-files/f1"): {"name": "emu_probe_out.csv", "spaceId": SB},
        ("POST", "v1/data-files/actions/delete"): {},
    }


def test_list_emu_ignores_non_emu_and_other_spaces(tmp_path):
    b, _ = make_bridge(emu_routes(), tmp_path)
    flows, files, autos = Remote(b).list_emu()
    assert flows == [FlowRef("emu_probe", "app_emu", SB)]
    assert files == ["emu_probe_out.csv"]
    assert autos == [{"id": AUTO, "name": "emu_auto"}]


def test_list_emu_recorre_todos_los_espacios_permitidos(tmp_path, monkeypatch):
    otro, sin_datafiles = "abcdef0123456789abcdef01", "fedcba9876543210fedcba98"
    cfg = tmp_path / "dfemu.json"
    cfg.write_text(json.dumps({"write_spaces": [otro, sin_datafiles]}), encoding="utf-8")
    monkeypatch.setattr(policy, "CONFIG", str(cfg))
    # cada espacio tiene su conexion DataFiles; el que no la tiene no aporta archivos ni falla
    monkeypatch.setattr(Remote, "_datafiles_conn", lambda self, espacio: None if espacio == sin_datafiles else "c-" + espacio[:4])
    rt = emu_routes()
    rt[("GET", "v1/items")] = [
        {"name": "emu_probe", "spaceId": SB, "resourceSubType": None, "resourceAttributes": {"id": "app_emu"}},
        {"name": "emu_en_otro", "spaceId": otro, "resourceSubType": None, "resourceAttributes": {"id": "app_otro_sp"}},
        {"name": "emu_sin_df", "spaceId": sin_datafiles, "resourceSubType": None, "resourceAttributes": {"id": "app_sin"}},
        {"name": "emu_fuera", "spaceId": OTRO, "resourceSubType": None, "resourceAttributes": {"id": "app_fuera"}},
    ]
    b, runner = make_bridge(rt, tmp_path)
    flows, files, _ = Remote(b).list_emu()
    assert [f.name for f in flows] == ["emu_probe", "emu_en_otro", "emu_sin_df"]
    assert files == ["emu_probe_out.csv"]
    assert [c for c in runner.calls if c[:2] == ("GET", "v1/data-files")] == [
        ("GET", "v1/data-files", None), ("GET", "v1/data-files", None)]  # solo los dos espacios con DataFiles


def test_cleanup_dry_run_deletes_nothing(tmp_path, monkeypatch, capsys):
    runner = _patch_bridge(monkeypatch, emu_routes(), tmp_path)
    cli.main(["cleanup"])
    out = capsys.readouterr().out
    assert "app emu_probe (app_emu)" in out and "archivo emu_probe_out.csv" in out
    assert [c for c in runner.calls if c[0] in ("DELETE", "POST")] == []


def test_cleanup_apply_deletes_only_emu(tmp_path, monkeypatch, capsys):
    runner = _patch_bridge(monkeypatch, emu_routes(), tmp_path)
    cli.main(["cleanup", "--apply"])
    calls = [(c[0], c[1]) for c in runner.calls]
    assert ("DELETE", "v1/apps/app_emu") in calls
    assert ("DELETE", "v1/apps/app1") not in calls
    assert ("DELETE", "v1/apps/app_otro") not in calls
    post = [c for c in runner.calls if (c[0], c[1]) == ("POST", "v1/data-files/actions/delete")][0]
    assert post[2] == {"delete": [{"id": "f1"}]}
    assert ("DELETE", f"workflows/automations/{AUTO}") in calls
    assert "borrados: 1 app(s), 1 archivo(s), 1 automatización(es)" in capsys.readouterr().out


def test_cleanup_keep_conserva_lo_que_empieza_por_el_prefijo(tmp_path, monkeypatch, capsys):
    runner = _patch_bridge(monkeypatch, emu_routes(), tmp_path)
    cli.main(["cleanup", "--apply", "--keep", "emu_probe", "--keep", "emu_auto"])
    out = capsys.readouterr().out
    assert "app emu_probe (app_emu) (conservado por --keep)" in out
    assert "nada que limpiar" in out
    assert [c for c in runner.calls if c[0] in ("DELETE", "POST")] == []


def test_cleanup_keep_borra_el_resto(tmp_path, monkeypatch, capsys):
    runner = _patch_bridge(monkeypatch, emu_routes(), tmp_path)
    cli.main(["cleanup", "--apply", "--keep", "emu_auto"])
    calls = [(c[0], c[1]) for c in runner.calls]
    assert ("DELETE", "v1/apps/app_emu") in calls
    assert ("POST", "v1/data-files/actions/delete") in calls
    assert ("DELETE", f"workflows/automations/{AUTO}") not in calls
    assert "borrados: 1 app(s), 1 archivo(s), 0 automatización(es)" in capsys.readouterr().out


def test_cleanup_keep_rechaza_un_prefijo_que_no_es_emu(tmp_path, monkeypatch):
    runner = _patch_bridge(monkeypatch, emu_routes(), tmp_path)
    with pytest.raises(SystemExit, match="debe empezar por emu_"):
        cli.main(["cleanup", "--apply", "--keep", "demo_"])
    assert runner.calls == []


def test_validate_remote_clones_the_base_app_given(tmp_path, monkeypatch):
    _patch_bridge(monkeypatch, {}, tmp_path)
    sample = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "samples", "synthetic", "s02_estrella_ventas.dfw")
    with pytest.raises(DryRun) as e:
        cli._validate_remote([sample], False, "APP-BASE-1")
    assert e.value.path == "v1/dataflow-apps/APP-BASE-1/actions/copy"


def test_validity_of_rejects_a_clone_subflow_without_dataflow_id(tmp_path):
    rt = write_routes()
    rt[("GET", f"v1/dataflows/{CLONE_DF}")] = {
        "id": CLONE_DF, "name": "emu_v_x", "graph": {"nodes": [{"id": "n1", "component": {"type": "subflow"}}]},
        "checksum": "c", "context": {"dataAppId": CLONE_APP}, "validity": {"status": "UNCHANGED"}}
    b, _ = apply_bridge(rt, tmp_path)
    with pytest.raises(UnsupportedGraph):
        Remote(b).validity_of({"nodes": [_subflow_node("SUB_ORIGINAL")]}, base_app_id=APP)


def test_cleanup_apply_skips_a_listed_app_that_no_longer_exists(tmp_path, monkeypatch, capsys):
    # el indice de items puede listar una app ya borrada (GET v1/apps/{id} da 404): no debe romper el resto del borrado
    rt = emu_routes()
    rt[("GET", "v1/apps/app_emu")] = (1, "", "Error: 404 - Not Found (empty response)")
    runner = _patch_bridge(monkeypatch, rt, tmp_path)
    cli.main(["cleanup", "--apply"])
    out = capsys.readouterr().out
    assert "ya no existe" in out and "app_emu" in out
    assert [c for c in runner.calls if (c[0], c[1]) == ("POST", "v1/data-files/actions/delete")]  # los archivos si se borran
    assert "borrados: 0 app(s), 1 archivo(s)" in out


STALE = {"code": "POTENTIAL_STALE_EXPRESSION", "title": "Expression may be stale", "nodeId": "n1"}


def _puts(runner):
    return [c for c in runner.calls if c[0] == "PUT"]


def test_push_graph_repeats_the_put_when_only_stale_expressions_are_reported(tmp_path):
    # un nodo calculate-fields nuevo sale INVALID (POTENTIAL_STALE_EXPRESSION) en el primer PUT y VALID en el segundo (medido)
    answers = iter([_put_resp("INVALID", [STALE]), _put_resp("VALID")])
    b, runner = apply_bridge(write_routes(put=lambda _b: next(answers)), tmp_path)
    res = Remote(b).push_graph(Clone(CLONE_APP, CLONE_DF, "emu_v_x"), GRAPH)
    assert len(_puts(runner)) == 2 and res.validity["status"] == "VALID"


def test_push_graph_does_not_repeat_the_put_for_other_violations(tmp_path):
    other = {"code": "NODE_TOPOLOGY_NOT_FULFILLED", "title": "x", "nodeId": "n1"}
    b, runner = apply_bridge(write_routes(put=lambda _b: _put_resp("INVALID", [STALE, other])), tmp_path)
    res = Remote(b).push_graph(Clone(CLONE_APP, CLONE_DF, "emu_v_x"), GRAPH)
    assert len(_puts(runner)) == 1 and res.validity["status"] == "INVALID"


def test_push_graph_needs_one_more_put_per_level_of_chained_expressions(tmp_path):
    # dos calculate-fields seguidos: cada subida evalua un nivel mas (medido: INVALID, INVALID, VALID)
    answers = iter([_put_resp("INVALID", [STALE]), _put_resp("INVALID", [STALE]), _put_resp("VALID")])
    b, runner = apply_bridge(write_routes(put=lambda _b: next(answers)), tmp_path)
    res = Remote(b).push_graph(Clone(CLONE_APP, CLONE_DF, "emu_v_x"), GRAPH)
    assert len(_puts(runner)) == 3 and res.validity["status"] == "VALID"


def test_push_graph_stops_repeating_after_the_cap(tmp_path):
    from emulator.remote import MAX_STALE_PUTS
    b, runner = apply_bridge(write_routes(put=lambda _b: _put_resp("INVALID", [STALE])), tmp_path)
    res = Remote(b).push_graph(Clone(CLONE_APP, CLONE_DF, "emu_v_x"), GRAPH)
    assert len(_puts(runner)) == MAX_STALE_PUTS and res.validity["status"] == "INVALID"


DATASET = {"name": "fechas_sucias.csv", "resourceId": "ds-1", "spaceId": SB,
           "resourceAttributes": {"secureQri": "qri:qdf:space://x#y", "type": "DELIMETED"}}
CONNS = {"DataFiles": {"name": "DataFiles", "typeName": "qix-datafiles", "sourceConnectorId": "qix-datafiles",
                       "dataconnectorPrefix": "Entrenamiento Dataflow:", "space": SB}}


def routes_fuente(app_id=APP, con_fuente=True):
    r = routes(app_id)
    r[("GET", "v1/items")] = [DATASET, {**DATASET, "name": "otro.csv", "resourceId": "ds-2"}]
    # el propio flujo no tiene fuentes: el conector se busca en otro emu_
    r[("GET", f"v1/dataflow-apps/{app_id}/datasources")] = {"sources": []}
    r[("GET", f"v1/dataflow-apps/{BASE_APP_ID}/datasources")] = (
        {"sources": [{"sourceId": "s-1", "datasetId": "ds-0", "connections": CONNS}]} if con_fuente else {"sources": []})
    r[("POST", f"v1/dataflow-apps/{app_id}/datasources")] = {"id": "src-nueva"}
    # el Bridge solo deja escribir en una app emu_ del espacio de pruebas
    r[("GET", f"v1/apps/{app_id}")] = {"attributes": {"name": "emu_x", "spaceId": SB}}
    return r


def test_add_source_manda_el_cuerpo_que_usa_la_interfaz(tmp_path):
    # medido 2026-11-28: {"datasources": [{datasetId, qri, connections, tables[]}]} -> 201 {"id": <sourceId>}
    b, runner = make_bridge(routes_fuente(), tmp_path, apply=True)
    fuente = Remote(b).add_source(APP, "fechas_sucias")
    cuerpo = [c for c in runner.calls if c[0] == "POST"][0][2]
    ds = cuerpo["datasources"][0]
    assert (ds["datasetId"], ds["qri"]) == ("ds-1", "qri:qdf:space://x#y")
    assert list(ds["connections"]) == ["Entrenamiento Dataflow:DataFiles"]  # la clave lleva el prefijo
    tabla = ds["tables"][0]
    assert (tabla["databaseName"], tabla["tableName"], tabla["tableAlias"]) == ("fechas_sucias.csv", "fechas_sucias", "fechas_sucias")
    assert [f["name"] for f in tabla["fields"]] == ["id", "fecha_raw"]  # cabecera del CSV local
    assert tabla["dataconnectorName"] == "Entrenamiento Dataflow:DataFiles"
    assert fuente == {"sourceId": "src-nueva", "datasetId": "ds-1", "name": "fechas_sucias.csv",
                      "table": "fechas_sucias", "fields": ["id", "fecha_raw"]}


def test_add_source_acepta_las_columnas_a_mano(tmp_path):
    b, runner = make_bridge(routes_fuente(), tmp_path, apply=True)
    Remote(b).add_source(APP, "fechas_sucias", ["a", "b"])
    cuerpo = [c for c in runner.calls if c[0] == "POST"][0][2]
    assert [f["name"] for f in cuerpo["datasources"][0]["tables"][0]["fields"]] == ["a", "b"]


def test_add_source_sin_columnas_ni_csv_local_lo_dice(tmp_path):
    b, _ = make_bridge(routes_fuente(), tmp_path)
    with pytest.raises(BridgeError) as e:
        Remote(b).add_source(APP, "otro")
    assert "fields" in str(e.value)


def test_add_source_sin_ninguna_fuente_de_donde_copiar_el_conector(tmp_path):
    b, _ = make_bridge(routes_fuente(con_fuente=False), tmp_path)
    with pytest.raises(BridgeError) as e:
        Remote(b).add_source(APP, "fechas_sucias")
    assert "conector" in str(e.value)
