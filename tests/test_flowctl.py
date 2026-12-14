import json
import os
from types import SimpleNamespace

import pytest

from emulator import flowctl


def _node(i, kind, label, ins=(), outs=()):
    return {"type": kind, "id": i, "label": label, "graphical": {"position": {"x": 0, "y": 0}},
            "handles": {"incoming": [{"id": h, "type": "DEFAULT"} for h in ins], "outgoing": [{"id": h, "type": t} for h, t in outs]},
            "component": {"type": "x", "properties": {"configuration": {}}}}


def _graph():
    g = {"nodes": [_node("a1", "source", "src", outs=[("ao", "DEFAULT")]),
                   _node("b1", "target", "dst", ins=["bi"])], "edges": []}
    g["edges"] = [flowctl._edge(g, "ao", "bi")]
    return g


def _links(g):
    own = {h["id"]: n["label"] for n in g["nodes"] for s in n["handles"].values() for h in s}
    return {(own[e["sourceHandle"]], own[e["targetHandle"]]) for e in g["edges"]}


def test_add_inserta_en_la_arista_y_rm_la_repara():
    g = flowctl.add_node(_graph(), "filter", "src", "f", {"filters": []})
    assert _links(g) == {("src", "f"), ("f", "dst")}
    assert [h["type"] for h in g["nodes"][-1]["handles"]["outgoing"]] == ["DEFAULT", "REJECT"]
    assert g["nodes"][-1]["component"]["properties"]["configuration"]["$state"] == "CONFIGURED"
    assert _links(flowctl.remove_node(g, "f")) == {("src", "dst")}


def test_set_mezcla_diccionarios_y_reemplaza_listas():
    g = flowctl.add_node(_graph(), "filter", "src", "f", {"a": {"x": 1, "y": 2}, "l": [1, 2]})
    cfg = flowctl.set_node(g, "f", {"a": {"y": 3}, "l": [9]}, None)["nodes"][-1]["component"]["properties"]["configuration"]
    assert (cfg["a"], cfg["l"]) == ({"x": 1, "y": 3}, [9])


def test_nodo_ambiguo_o_inexistente_falla():
    with pytest.raises(flowctl.FlowError):
        flowctl.find_node(_graph(), "zz")


def test_la_etiqueta_exacta_manda_sobre_un_id_que_empieza_igual():
    # un uuid que empieza por las mismas letras que la etiqueta no puede ganarle (CI fallo asi)
    g = {"nodes": [_node("f9e71392-x", "x", "otro"), _node("zz", "x", "f")], "edges": []}
    assert flowctl.find_node(g, "f")["id"] == "zz"


def test_escritura_solo_en_emu_o_permitidos(monkeypatch):
    monkeypatch.setattr(flowctl.graph, "_allowed_names", lambda: {"ok"})
    monkeypatch.setattr(flowctl.browser, "call", lambda *a: {"attributes": {"name": "fundamentos", "spaceId": "x"}})
    flowctl.check_writable({"name": "ok"})
    with pytest.raises(flowctl.FlowError):
        flowctl.check_writable({"name": "fundamentos", "context": {"dataAppId": "abc"}})


def test_simulacion_no_escribe(monkeypatch, tmp_path):
    monkeypatch.setattr(flowctl.graph, "check_writable", lambda df: None)
    monkeypatch.setattr(flowctl.browser, "call", lambda *a: pytest.fail("no debe llamar al tenant"))
    monkeypatch.setattr(flowctl.config, "ROOT", str(tmp_path))
    df = {"id": "d", "name": "n", "graph": _graph()}
    assert "simulacion" in flowctl.push(df, _graph(), apply=False)


def test_feeds_no_reutiliza_la_entrada_que_ocupa_after():
    g = _graph()
    g["nodes"].append(_node("c1", "source", "otra", outs=[("co", "DEFAULT")]))
    g = flowctl.add_node(g, "script", "src", "s", {}, {"OPTIONAL": "otra"})
    assert ("src", "s") in _links(g)
    assert ("otra", "s") in _links(g)


def test_catalogo_de_procesadores_y_puertos():
    assert len(flowctl.PROCESSORS) == 24
    assert flowctl.PROCESSORS["join"]["in"] == ["DEFAULT", "LOOKUP"]
    g = flowctl.add_node(_graph(), "script", "src", "s", {})  # script: entradas OPTIONAL, sin DEFAULT
    n = g["nodes"][-1]
    assert [h["type"] for h in n["handles"]["incoming"]] == ["OPTIONAL"] * 10
    assert _links(g) == {("src", "s"), ("s", "dst")}
    assert n["component"]["properties"]["configuration"]["$state"] == "UNCONFIGURED"  # sin --cfg conserva el estado inicial


def test_add_sin_cfg_usa_la_configuracion_inicial():
    cfg = flowctl.add_node(_graph(), "sort", "src", "o", {})["nodes"][-1]["component"]["properties"]["configuration"]
    assert cfg["sortFields"] == [{"fieldPath": "", "sortOrder": "ASCENDING"}]


# --- captura de los cuerpos que solo manda la interfaz ---------------------------------------
def test_capture_summary_esconde_el_host_y_filtra():
    items = [
        {"url": "https://tenant.us.qlikcloud.com/api/v1/dataflow-apps/x/datasources", "method": "POST",
         "status": 201, "req": "{}", "res": "ok"},
        {"url": "https://tenant.us.qlikcloud.com/api/v1/items", "method": "GET", "status": 200, "req": None, "res": "[]"},
    ]
    todo = flowctl.capture_summary(items)
    assert "tenant.us" not in todo  # el host no se imprime
    assert "POST   /api/v1/dataflow-apps/x/datasources" in todo
    solo = flowctl.capture_summary(items, only="datasources")
    assert "datasources" in solo and "/api/v1/items" not in solo
    assert flowctl.capture_summary([]) == "sin peticiones capturadas"


def test_capture_start_instala_el_grabador(monkeypatch):
    visto = {}

    def fake_run_js(script):
        visto["script"] = script
        return {"ok": True, "n": 0, "msg": "grabador activo"}

    monkeypatch.setattr(flowctl.browser, "run_js", fake_run_js)
    assert flowctl.capture("start") == "grabador activo"
    assert "XMLHttpRequest.prototype.send" in visto["script"] and "window.fetch" in visto["script"]


def test_capture_start_sin_pestana_no_miente(monkeypatch):
    monkeypatch.setattr(flowctl.browser, "run_js", lambda s: {"ok": False, "msg": "no hay pestana de Qlik Cloud abierta"})
    assert flowctl.capture("start") == "error: no hay pestana de Qlik Cloud abierta"


def test_capture_dump_guarda_el_json(monkeypatch, tmp_path):
    items = [{"url": "/api/v1/dataflows/x", "method": "PUT", "status": 200, "req": '{"graph":{}}', "res": "{}"}]
    monkeypatch.setattr(flowctl.browser, "run_js", lambda s: {"ok": True, "items": items})
    destino = tmp_path / "captura.json"
    salida = flowctl.capture("dump", out=str(destino))
    assert "1 peticiones guardadas" in salida and destino.exists()
    import json as _json
    assert _json.loads(destino.read_text(encoding="utf-8")) == items


def test_capture_dump_falla_si_la_sesion_no_lee(monkeypatch):
    monkeypatch.setattr(flowctl.browser, "run_js", lambda s: {"ok": False, "msg": "sin sesion"})
    with pytest.raises(flowctl.FlowError):
        flowctl.capture("dump")


def test_capture_rechaza_una_accion_desconocida():
    with pytest.raises(flowctl.FlowError):
        flowctl.capture("borrar")


def test_map_fields_sin_lookup_se_rechaza_antes_de_subirlo():
    # medido en el tenant: con la entrada LOOKUP al aire el nodo sale NODE_TOPOLOGY_NOT_FULFILLED
    g = flowctl.add_node(_graph(), "filter", "src", "f", {})
    with pytest.raises(flowctl.FlowError) as e:
        flowctl.add_node(g, "map-fields", "f", "mf", {"columnsToProcess": ["segmento"]})
    assert "LOOKUP" in str(e.value) and "feed" in str(e.value)


def test_la_entrada_extra_se_conecta_por_su_puerto():
    g = flowctl.add_node(flowctl.add_node(_graph(), "filter", "src", "f", {}), "map-fields", "f", "mf",
                         {"columnsToProcess": ["segmento"], "mapFrom": "segmento", "mapTo": "SEG"},
                         {"LOOKUP": "f:REJECT"})
    mf = flowctl.find_node(g, "mf")
    loo = flowctl._handle(mf, "incoming", "LOOKUP")["id"]
    assert ("f", "mf") in _links(g) or ("f", "mf") in _links(g)
    assert any(e["targetHandle"] == loo for e in g["edges"])
    assert {h["type"] for h in mf["handles"]["incoming"]} == {"DEFAULT", "LOOKUP"}


def test_una_entrada_que_el_nodo_no_tiene_falla():
    with pytest.raises(flowctl.FlowError) as e:
        flowctl.add_node(_graph(), "filter", "src", "f", {}, {"LOOKUP": "src"})
    assert str(e.value) == "'f' tiene 0 entradas LOOKUP; pediste 1"


def test_una_lista_conecta_cada_referencia_al_siguiente_puerto_libre():
    g = _graph()
    g["nodes"].append(_node("c1", "source", "otra", outs=[("co", "DEFAULT")]))
    g = flowctl.add_node(g, "union", "src", "u", {}, {"OPTIONAL": ["src", "otra"]})
    u = flowctl.find_node(g, "u")
    opcionales = [h["id"] for h in u["handles"]["incoming"] if h["type"] == "OPTIONAL"]
    enlaces = {(e["sourceHandle"], e["targetHandle"]) for e in g["edges"] if e["targetHandle"] in opcionales}
    assert enlaces == {("ao", opcionales[0]), ("co", opcionales[1])}


def test_una_lista_mas_larga_que_los_puertos_libres_falla_con_el_recuento():
    with pytest.raises(flowctl.FlowError) as e:
        flowctl.add_node(_graph(), "filter", "src", "f", {}, {"DEFAULT": ["src", "src"]})
    assert str(e.value) == "'f' tiene 0 entradas DEFAULT; pediste 2"


def test_un_puerto_de_salida_inexistente_falla():
    g = flowctl.add_node(_graph(), "filter", "src", "f", {})
    with pytest.raises(flowctl.FlowError) as e:
        flowctl.add_node(g, "map-fields", "f", "mf", {"columnsToProcess": ["x"]}, {"LOOKUP": "src:REJECT"})
    assert "no tiene salida REJECT" in str(e.value)


def test_add_source_node_tiene_la_forma_que_deja_la_interfaz():
    # medido: type source, un handle de salida DEFAULT y dataEntity.entityId = sourceId
    g = flowctl.add_source_node({"nodes": _graph()["nodes"], "edges": []}, "cuentas", "src-1", to="dst")
    n = g["nodes"][-1]
    assert (n["type"], n["label"]) == ("source", "cuentas")
    assert n["component"] == {"type": "analyticsSource",
                              "properties": {"configuration": {}, "dataEntity": {"entityId": "src-1"},
                                             "type": "dataset"}}
    assert [h["type"] for h in n["handles"]["outgoing"]] == ["DEFAULT"]
    assert _links(g) == {("cuentas", "dst")}


def test_add_source_node_sin_destino_queda_suelto():
    g = flowctl.add_source_node(_graph(), "cuentas", "src-1")
    assert _links(g) == {("src", "dst")}
    assert len(g["nodes"]) == 3


def test_add_source_node_no_pisa_una_entrada_ocupada():
    with pytest.raises(flowctl.FlowError) as e:
        flowctl.add_source_node(_graph(), "cuentas", "src-1", to="dst")  # dst ya recibe de src
    assert "ya tiene una entrada conectada" in str(e.value)


def test_target_node_tiene_la_forma_real_del_destino():
    # medido: type target, un handle de entrada y NINGUNO de salida (con salida el PUT da 500)
    n = flowctl.target_node("Destino", {"name": "d"})
    assert (n["type"], n["component"]["type"]) == ("target", "analyticsTarget")
    assert [h["type"] for h in n["handles"]["incoming"]] == ["DEFAULT"]
    assert n["handles"]["outgoing"] == []


def test_connect_une_y_no_pisa_una_entrada_ocupada():
    libre = {"nodes": _graph()["nodes"], "edges": []}
    g = flowctl.connect(libre, "src", "dst")
    assert ("src", "dst") in _links(g)
    with pytest.raises(flowctl.FlowError) as e:
        flowctl.connect(g, "src", "dst")  # dst ya recibe de src
    assert "ya tiene una entrada conectada" in str(e.value)


def test_capture_cdp_lanza_el_grabador_de_node(tmp_path, monkeypatch):
    visto = {}

    class P:
        returncode = 0
        stdout = "grabando en /dataflow/x\n"
        stderr = ""

    def falso(args, **kw):
        visto["args"] = args
        return P()

    monkeypatch.setattr("subprocess.run", falso)
    out = flowctl.capture_cdp(5, str(tmp_path / "c.jsonl"))
    assert "cdp_capture.mjs" in " ".join(visto["args"]) and "--seconds" in visto["args"]
    assert "grabando" in out and "(sin peticiones)" in out


def test_capture_adopt_saca_solo_las_peticiones_que_crean_algo(tmp_path):
    volcado = tmp_path / "cdp.jsonl"
    volcado.write_text(
        '{"method":"POST","url":"/api/v1/dataflows/x/actions/schema","req":"{\\"a\\":1}","reqBytes":7}\n'
        '{"method":"GET","url":"/api/v1/reloads","reqBytes":0}\n'
        '{"ts":"2026-01-01T00:00:00Z","status":200,"url":"/api/v1/dataflows/x/actions/schema"}\n',
        encoding="utf-8")
    out = flowctl.capture_adopt(str(volcado))
    assert "1 peticiones utiles de 2" in out
    assert "actions/schema" in out and '"a": 1' in out
    assert "reloads" not in out


def test_capture_adopt_sin_peticiones_utiles_lo_dice(tmp_path):
    volcado = tmp_path / "cdp.jsonl"
    volcado.write_text('{"method":"GET","url":"/api/v1/reloads","reqBytes":0}\n', encoding="utf-8")
    assert "ninguna crea nada" in flowctl.capture_adopt(str(volcado))


def test_capture_adopt_sin_fichero_falla(tmp_path):
    with pytest.raises(flowctl.FlowError):
        flowctl.capture_adopt(str(tmp_path / "no-existe.jsonl"))


# ----- transporte por playwright-cli y despacho del comando -----------------------------------

class _Proc:
    def __init__(self, stdout="", stderr="", returncode=0):
        self.stdout, self.stderr, self.returncode = stdout, stderr, returncode


def test_run_js_decodifica_el_doble_json_y_borra_el_temporal(monkeypatch):
    """El script devuelve JSON.stringify(...) dentro de JSON: se decodifica dos veces y no deja basura."""
    visto = {}

    def falso(args, **kw):
        visto["tmp"] = args[-1].split("=", 1)[1]
        with open(visto["tmp"], encoding="utf-8") as f:
            visto["codigo"] = f.read()
        return _Proc(stdout=json.dumps(json.dumps({"a": 1})))

    monkeypatch.setattr(flowctl.subprocess, "run", falso)
    assert flowctl.run_js("async page => 1") == {"a": 1}
    assert visto["codigo"] == "async page => 1"
    assert not os.path.exists(visto["tmp"]), "el temporal del script se borra siempre"


def test_run_js_sin_sesion_dice_como_engancharla(monkeypatch):
    monkeypatch.setattr(flowctl.subprocess, "run", lambda args, **kw: _Proc(stdout="no soy json"))
    with pytest.raises(flowctl.FlowError) as e:
        flowctl.run_js("x")
    assert "attach" in str(e.value) and flowctl.SESSION in str(e.value)


def test_run_js_si_playwright_no_responde(monkeypatch):
    def revienta(args, **kw):
        raise OSError("playwright-cli no existe")

    monkeypatch.setattr(flowctl.subprocess, "run", revienta)
    with pytest.raises(flowctl.FlowError, match="no responde"):
        flowctl.run_js("x")


def test_call_traduce_el_estado_y_el_cuerpo_de_la_pestana(monkeypatch):
    monkeypatch.setattr(flowctl.browser, "run_js", lambda js: {"status": 400, "body": "VALUE_MISSING_ON_REQUIRED_FIELD"})
    with pytest.raises(flowctl.FlowError, match="400: VALUE_MISSING"):
        flowctl.call("PUT", "v1/dataflows/x")
    monkeypatch.setattr(flowctl.browser, "run_js", lambda js: {"status": 0, "body": "no hay pestana de Qlik"})
    with pytest.raises(flowctl.FlowError, match="no hay pestana"):
        flowctl.call("GET", "v1/items")
    monkeypatch.setattr(flowctl.browser, "run_js", lambda js: {"status": 204, "body": "  "})
    assert flowctl.call("DELETE", "v1/x") is None  # respuesta sin cuerpo
    monkeypatch.setattr(flowctl.browser, "run_js", lambda js: {"status": 200, "body": '{"graph": {}}'})
    assert flowctl.call("GET", "v1/dataflows/x") == {"graph": {}}


def test_cfg_tiene_que_ser_un_objeto_json():
    assert flowctl._json("") == {}
    for malo in ("[1, 2]", "{roto", '"texto"'):
        with pytest.raises(flowctl.FlowError, match="JSON"):
            flowctl._json(malo)


def test_run_types_lista_el_catalogo_completo():
    lineas = flowctl.run(SimpleNamespace(action="types")).splitlines()
    assert len(lineas) == len(flowctl.PROCESSORS) == 24
    assert any(linea.startswith("filter") for linea in lineas)


def test_run_ls_deja_solo_los_flujos(monkeypatch):
    monkeypatch.setattr(flowctl.browser, "call", lambda *a: {"data": [
        {"resourceId": "1" * 24, "name": "emu_uno", "resourceSubType": "dataflow-prep"},
        {"resourceId": "2" * 24, "name": "otra_app", "resourceSubType": "app"}]})
    salida = flowctl.run(SimpleNamespace(action="ls"))
    assert "emu_uno" in salida and "otra_app" not in salida


def _df():
    return {"id": "d", "name": "emu_demo", "graph": _graph()}


def test_run_restore_acepta_la_copia_y_el_volcado(monkeypatch, tmp_path):
    monkeypatch.setattr(flowctl.tenant, "resolve", lambda ref: _df())
    subido = {}

    def falso_push(df, g, apply):
        subido["g"] = g
        return "subido"

    monkeypatch.setattr(flowctl.tenant, "push", falso_push)
    copia = tmp_path / "copia.json"
    copia.write_text(json.dumps({"app": "a", "d": _df()}), encoding="utf-8")
    assert flowctl.run(SimpleNamespace(action="restore", flow="emu_demo", file=str(copia), apply=False)) == "subido"
    assert subido["g"] == _df()["graph"]
    volcado = tmp_path / "volcado.json"
    volcado.write_text(json.dumps({"graph": {"nodes": [], "edges": []}}), encoding="utf-8")
    flowctl.run(SimpleNamespace(action="restore", flow="emu_demo", file=str(volcado), apply=False))
    assert subido["g"] == {"nodes": [], "edges": []}


def test_run_backup_copia_a_disco_sin_llamar_al_tenant(monkeypatch, tmp_path):
    monkeypatch.setattr(flowctl.tenant, "resolve", lambda ref: {**_df(), "name": "emu_demo/flujo raro"})
    monkeypatch.setattr(flowctl.config, "BACKUPS", str(tmp_path / "backups"))
    monkeypatch.setattr(flowctl.browser, "call", lambda *a: pytest.fail("backup no llama al tenant"))
    ruta = flowctl.run(SimpleNamespace(action="backup", flow="emu_demo"))
    assert os.path.isfile(ruta) and "emu_demo_flujo_raro" in os.path.basename(ruta)


def test_run_add_acepta_el_nombre_de_la_paleta_y_valida_el_feed(monkeypatch):
    monkeypatch.setattr(flowctl.tenant, "resolve", lambda ref: _df())
    capturado = {}

    def falso_push(df, g, apply):
        capturado["g"] = g
        return "ok"

    monkeypatch.setattr(flowctl.tenant, "push", falso_push)
    a = SimpleNamespace(action="add", flow="emu_demo", type="Filtro", after="src", label="F", cfg="",
                        feed=[], apply=False)
    flowctl.run(a)
    assert capturado["g"]["nodes"][-1]["component"]["type"] == "filter"
    a.feed = ["LOOKUP"]  # sin PUERTO=NODO
    with pytest.raises(flowctl.FlowError, match="--feed"):
        flowctl.run(a)


# ----- el comando tal como lo llama un agente ------------------------------------------------

def test_main_imprime_el_grafo_y_sale_con_0(monkeypatch, capsys):
    monkeypatch.setattr(flowctl.tenant, "resolve", lambda ref: _df())
    monkeypatch.setattr(flowctl.graph, "render", lambda df, full=False: "src -> dst")
    assert flowctl.main(["show", "emu_demo"]) == 0
    assert "src -> dst" in capsys.readouterr().out


def test_main_types_no_necesita_flujo_ni_navegador(capsys):
    assert flowctl.main(["types"]) == 0
    assert len(capsys.readouterr().out.split()) >= 24


def test_main_un_error_del_flujo_sale_con_el_mensaje(monkeypatch, capsys):
    def falla(ref):
        raise flowctl.FlowError(f"flujo '{ref}': 0 coincidencias; use el id")

    monkeypatch.setattr(flowctl.tenant, "resolve", falla)
    with pytest.raises(SystemExit) as e:
        flowctl.main(["show", "no_existe"])
    assert "0 coincidencias" in str(e.value)
