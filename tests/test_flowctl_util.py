"""Piezas de `flowctl` que no necesitan tenant: pintar el grafo, resolver nombres, capturas.

Son las que sostienen las respuestas compactas que lee un agente (`dfemu flow show`), el
`resolve` que acepta nombre o id, y el ciclo de reintento del `PUT` cuando el servidor marca
`POTENTIAL_STALE_EXPRESSION`. Todo con dobles y con archivos temporales.
"""
import json
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from emulator import flowctl  # noqa: E402


def handle(hid: str, tipo: str = "DEFAULT") -> dict:
    return {"id": hid, "type": tipo}


def grafo() -> dict:
    return {
        "nodes": [
            {"id": "a" * 24, "type": "source", "label": "Origen",
             "handles": {"outgoing": [handle("h1")]},
             "component": {"type": "analyticsSource", "properties": {"configuration": {}}}},
            {"id": "b" * 24, "type": "processor", "label": "Filtro",
             "handles": {"incoming": [handle("h2")], "outgoing": [handle("h3", "REJECT"), handle("h4")]},
             "component": {"type": "filter", "properties": {"configuration": {"filters": []}}}},
            {"id": "c" * 24, "type": "target", "label": "Destino",
             "handles": {"incoming": [handle("h5")]},
             "component": {"type": "analyticsTarget", "properties": {"configuration": {}}}},
        ],
        "edges": [{"id": "e1", "sourceHandle": "h1", "targetHandle": "h2"},
                  {"id": "e2", "sourceHandle": "h4", "targetHandle": "h5"}],
    }


def dump(nombre: str = "emu_x", status: str = "VALID", violations: list | None = None) -> dict:
    return {"id": "d" * 24, "name": nombre, "graph": grafo(),
            "validity": {"status": status, "nodesConstraintViolations": violations or []}}


# ----- render ---------------------------------------------------------------------------------
def test_render_nombra_a_los_nodos_y_dibuja_las_aristas():
    salida = flowctl.render(dump())
    assert "emu_x  VALID  df=dddddddd  3 nodos" in salida
    assert "Origen" in salida and "Filtro" in salida
    assert "aristas: aaaaaaaa>bbbbbbbb bbbbbbbb>cccccccc" in salida


def test_render_marca_la_salida_de_rechazo_con_tilde():
    g = grafo()
    g["edges"][1]["sourceHandle"] = "h3"  # la salida REJECT
    salida = flowctl.render({"id": "d" * 24, "name": "emu_x", "graph": g,
                             "validity": {"status": "VALID", "nodesConstraintViolations": []}})
    assert "bbbbbbbb~>cccccccc" in salida


def test_render_incluye_las_violaciones():
    salida = flowctl.render(dump(violations=[{"nodeId": "e" * 24, "code": "VALUE_MISSING_ON_REQUIRED_FIELD"}]))
    assert "! eeeeeeee VALUE_MISSING_ON_REQUIRED_FIELD" in salida


def test_render_recorta_la_configuracion_salvo_con_full():
    g = grafo()
    g["nodes"][1]["component"]["properties"]["configuration"] = {"filters": ["x" * 200]}
    df = {"id": "d" * 24, "name": "emu_x", "graph": g,
          "validity": {"status": "VALID", "nodesConstraintViolations": []}}
    assert "..." in flowctl.render(df)
    assert "..." not in flowctl.render(df, full=True)


# ----- resolve --------------------------------------------------------------------------------
def test_resolve_por_id_de_app_pregunta_por_su_dataflow(monkeypatch):
    """El `--help` promete "id (app o dataflow)": un id de app se traducia a una busqueda por nombre."""
    visto = []

    def falso(metodo, ruta, *a, **k):
        visto.append((metodo, ruta))
        if ruta.startswith("v1/dataflow-apps/"):
            return {"dataflowId": "f" * 24}
        return {"graph": {}}

    monkeypatch.setattr(flowctl.browser, "call", falso)
    assert flowctl.resolve("a" * 24) == {"graph": {}}
    assert visto == [("GET", f"v1/dataflow-apps/{'a' * 24}"), ("GET", f"v1/dataflows/{'f' * 24}")]


def test_resolve_con_un_id_de_app_que_no_existe_lo_dice(monkeypatch):
    def falso(metodo, ruta, *a, **k):
        raise flowctl.FlowError("404")

    monkeypatch.setattr(flowctl.browser, "call", falso)
    with pytest.raises(flowctl.FlowError, match="no existe una app"):
        flowctl.resolve("a" * 24)


def test_resolve_por_id_de_dataflow_cae_al_dataflow_directo(monkeypatch):
    import uuid as _uuid

    ref = str(_uuid.uuid4())

    def falso(metodo, ruta, *a, **k):
        if ruta.startswith("v1/dataflow-apps/"):
            raise flowctl.FlowError("404")
        return {"id": "directo"}

    monkeypatch.setattr(flowctl.browser, "call", falso)
    assert flowctl.resolve(ref) == {"id": "directo"}


def test_resolve_por_nombre_exige_una_coincidencia(monkeypatch):
    monkeypatch.setattr(flowctl.browser, "call", lambda metodo, ruta, *a, **k: {"data": []})
    with pytest.raises(flowctl.FlowError, match="0 coincidencias"):
        flowctl.resolve("emu_no_existe")


def test_resolve_por_nombre_ambiguo_no_adivina(monkeypatch):
    fila = {"name": "emu_x", "resourceSubType": "dataflow-prep", "resourceId": "a" * 24}
    monkeypatch.setattr(flowctl.browser, "call", lambda metodo, ruta, *a, **k: {"data": [fila, fila]})
    with pytest.raises(flowctl.FlowError, match="2 coincidencias"):
        flowctl.resolve("emu_x")


def test_resolve_por_nombre_sigue_con_el_id(monkeypatch):
    visto = []

    def falso(metodo, ruta, *a, **k):
        visto.append(ruta)
        if ruta.startswith("v1/items"):
            return {"data": [{"name": "emu_x", "resourceSubType": "dataflow-prep",
                              "resourceAttributes": {"id": "a" * 24}}]}
        if ruta.startswith("v1/dataflow-apps/"):
            return {"dataflowId": "f" * 24}
        return {"graph": {"nodes": []}}

    monkeypatch.setattr(flowctl.browser, "call", falso)
    assert flowctl.resolve("emu_x") == {"graph": {"nodes": []}}
    assert visto[0].startswith("v1/items")


# ----- politica de escritura ------------------------------------------------------------------
def test_allowed_names_lee_allow_flows_y_perdona_que_falte(monkeypatch, tmp_path):
    monkeypatch.setattr(flowctl.config, "ROOT", str(tmp_path))
    assert flowctl._allowed_names() == set()
    (tmp_path / "dfemu.local.json").write_text(json.dumps({"allow_flows": ["mi_flujo"]}), encoding="utf-8")
    assert flowctl._allowed_names() == {"mi_flujo"}
    (tmp_path / "dfemu.local.json").write_text("{roto", encoding="utf-8")
    assert flowctl._allowed_names() == set()


# ----- push -----------------------------------------------------------------------------------
def test_push_sin_apply_solo_simula(monkeypatch, tmp_path):
    monkeypatch.setattr(flowctl.config, "ROOT", str(tmp_path))
    monkeypatch.setattr(flowctl.graph, "check_writable", lambda df: None)
    salida = flowctl.push(dump(), grafo(), apply=False)
    assert "use --apply" in salida
    assert (tmp_path / "out" / "audit.jsonl").exists()  # la simulacion tambien se audita


def test_push_reintenta_mientras_el_servidor_diga_stale(monkeypatch, tmp_path):
    monkeypatch.setattr(flowctl.config, "ROOT", str(tmp_path))
    monkeypatch.setattr(flowctl.graph, "check_writable", lambda df: None)
    monkeypatch.setattr(flowctl.config, "BACKUPS", str(tmp_path / "out" / "backups"))
    monkeypatch.setattr(flowctl.graph, "render", lambda df, full=False: "grafo pintado")
    puestas = []

    def falso(metodo, ruta, cuerpo=None, *a, **k):
        puestas.append(cuerpo)
        if len(puestas) == 1:
            return {**dump(), "validity": {"status": "INVALID", "nodesConstraintViolations": [
                {"code": "POTENTIAL_STALE_EXPRESSION"}]}}
        return dump()

    monkeypatch.setattr(flowctl.browser, "call", falso)
    salida = flowctl.push(dump(), grafo(), apply=True)
    assert len(puestas) == 2
    assert "validity" not in puestas[0]  # el cuerpo que se sube no lleva la validez del anterior
    assert "grafo pintado" in salida and "copia:" in salida


# ----- aristas: los errores que evitan subir un grafo roto ------------------------------------
def test_connect_rechaza_una_entrada_ya_ocupada():
    with pytest.raises(flowctl.FlowError, match="ya tiene una entrada conectada"):
        flowctl.connect(grafo(), "Origen", "Destino")


def test_connect_rechaza_un_nodo_sin_entrada():
    g = grafo()
    g["nodes"][2]["handles"] = {"incoming": []}
    with pytest.raises(flowctl.FlowError, match="no tiene entrada"):
        flowctl.connect(g, "Origen", "Destino")


def test_connect_rechaza_un_puerto_de_salida_que_no_existe():
    with pytest.raises(flowctl.FlowError, match="no tiene salida LOOKUP"):
        flowctl.connect(grafo(), "Origen", "Filtro", port="LOOKUP")


def test_add_node_rechaza_un_nodo_sin_salida():
    g = grafo()
    g["nodes"][2]["handles"] = {"outgoing": []}
    with pytest.raises(flowctl.FlowError, match="no tiene salida"):
        flowctl.add_node(g, "sort", "Destino", "Ordenar", {})


def test_set_node_cambia_la_etiqueta_y_mezcla_la_configuracion():
    g = flowctl.set_node(grafo(), "Filtro", {"logicalOpType": "AND"}, "Filtro nuevo")
    nodo = next(n for n in g["nodes"] if n["label"] == "Filtro nuevo")
    assert nodo["component"]["properties"]["configuration"]["logicalOpType"] == "AND"
    # copia: el grafo original no se toca
    assert next(n for n in grafo()["nodes"] if n["label"] == "Filtro")


def test_add_source_node_rechaza_una_entrada_ocupada():
    with pytest.raises(flowctl.FlowError, match="ya tiene una entrada conectada"):
        flowctl.add_source_node(grafo(), "clientes", "src-1", to="Destino")


def test_add_source_node_sin_conectar_lo_deja_suelto():
    g = flowctl.add_source_node(grafo(), "clientes", "src-1")
    nuevo = next(n for n in g["nodes"] if n["label"] == "clientes")
    assert nuevo["component"]["properties"]["dataEntity"]["entityId"] == "src-1"


# ----- capturas -------------------------------------------------------------------------------
def test_capture_summary_resume_lo_capturado():
    items = [{"method": "PUT", "url": "v1/dataflows/x", "status": 200, "req": "{}", "res": "{}"},
             {"sin": "method"}]
    salida = flowctl.capture_summary(items)
    assert "PUT" in salida and "v1/dataflows/x" in salida


def test_capture_summary_sin_peticiones_lo_dice():
    assert flowctl.capture_summary([]) == "sin peticiones capturadas"


def test_capture_adopt_saca_los_cuerpos_interesantes(tmp_path):
    volcado = tmp_path / "cdp.jsonl"
    lineas = [
        {"method": "PUT", "url": "v1/dataflows/x/actions/schema", "req": json.dumps({"schema": []})},
        {"method": "GET", "url": "v1/items", "req": ""},  # no crea nada: se ignora
        "{roto",
        {"method": "POST", "url": "v1/dataflow-apps/x/datasources", "req": "no-json"},
    ]
    volcado.write_text("\n".join(json.dumps(x) if isinstance(x, dict) else x for x in lineas), encoding="utf-8")
    salida = flowctl.capture_adopt(str(volcado))
    assert "peticiones utiles" in salida
    assert "actions/schema" in salida and "datasources" in salida
    assert "(no es JSON" in salida  # un cuerpo ilegible se muestra truncado, no revienta


def test_capture_adopt_sin_volcado_pide_grabar(tmp_path):
    with pytest.raises(flowctl.FlowError, match="graba antes"):
        flowctl.capture_adopt(str(tmp_path / "no.jsonl"))


def test_capture_adopt_sin_peticiones_utiles_dice_que_repetir(tmp_path):
    volcado = tmp_path / "cdp.jsonl"
    volcado.write_text(json.dumps({"method": "GET", "url": "v1/items", "req": ""}), encoding="utf-8")
    salida = flowctl.capture_adopt(str(volcado))
    assert "ninguna crea nada" in salida and "datasources" in salida


def test_capture_cdp_traduce_el_fallo_del_grabador(monkeypatch, tmp_path):
    import subprocess

    def revienta(*a, **k):
        raise OSError("node no esta")

    monkeypatch.setattr(subprocess, "run", revienta)
    with pytest.raises(flowctl.FlowError, match="no se pudo grabar con CDP"):
        flowctl.capture_cdp(1, str(tmp_path / "x.jsonl"))


def test_capture_cdp_resume_lo_que_dejo_el_grabador(monkeypatch, tmp_path):
    import subprocess

    salida = tmp_path / "cdp.jsonl"
    salida.write_text(json.dumps({"method": "PUT", "url": "v1/dataflows/x", "reqBytes": 12}) + "\n{roto\n",
                      encoding="utf-8")

    class Listo:
        stdout = "grabador: 3 peticiones\n"
        returncode = 0

    monkeypatch.setattr(subprocess, "run", lambda *a, **k: Listo())
    texto = flowctl.capture_cdp(1, str(salida))
    assert texto.startswith("grabador: 3 peticiones")
    assert "PUT" in texto and "v1/dataflows/x" in texto


def test_capture_despacha_sus_acciones(monkeypatch):
    monkeypatch.setattr(flowctl.recording, "capture_adopt", lambda path: f"adopt {path}")
    monkeypatch.setattr(flowctl.recording, "capture_cdp", lambda s, out: f"cdp {s} {out}")
    assert flowctl.capture("adopt", out="x.jsonl") == "adopt x.jsonl"
    assert flowctl.capture("cdp", only="5", out="y.jsonl") == "cdp 5 y.jsonl"
    monkeypatch.setattr(flowctl.recording, "capture_summary", lambda items, only: f"resumen {len(items)}")
    monkeypatch.setattr(flowctl.browser, "run_js", lambda js: {"ok": True, "items": [1, 2]})
    assert flowctl.capture("dump") == "resumen 2"


def test_capture_start_informa_lo_que_diga_el_navegador(monkeypatch):
    monkeypatch.setattr(flowctl.browser, "run_js", lambda js: {"ok": True, "msg": "grabador instalado"})
    assert flowctl.capture("start") == "grabador instalado"
    monkeypatch.setattr(flowctl.browser, "run_js", lambda js: {"ok": False, "msg": "sin sesion"})
    assert flowctl.capture("start") == "error: sin sesion"


def test_capture_dump_falla_si_el_navegador_no_responde(monkeypatch):
    monkeypatch.setattr(flowctl.browser, "run_js", lambda js: {"ok": False, "msg": ""})
    with pytest.raises(flowctl.FlowError, match="no se pudo leer la captura"):
        flowctl.capture("dump")


def test_capture_dump_guarda_el_json_completo(monkeypatch, tmp_path):
    monkeypatch.setattr(flowctl.browser, "run_js", lambda js: {"ok": True, "items": [{"method": "PUT"}]})
    monkeypatch.setattr(flowctl.recording, "capture_summary", lambda items, only: "resumen")
    destino = tmp_path / "captura.json"
    texto = flowctl.capture("dump", out=str(destino))
    assert "1 peticiones guardadas" in texto
    assert json.loads(destino.read_text(encoding="utf-8")) == [{"method": "PUT"}]


def test_capture_con_una_accion_desconocida_falla(monkeypatch):
    with pytest.raises(flowctl.FlowError, match="accion de captura desconocida"):
        flowctl.capture("volar")
