"""`dfemu ui` por dentro: cada accion llama al JavaScript correcto y no da por bueno un no-op.

El CLI ya se prueba en `test_uictl.py` (argumentos y el JavaScript con `node --check`). Aqui se
prueba el despachador `run()` con sus guardas: `connect` traduce etiquetas a ids de puerto,
`steps` acepta lista/archivo/texto y falla si algun paso no tuvo efecto, y una accion
desconocida no se inventa.
"""
import argparse
import json

import pytest

from emulator import flowctl, uictl


def ns(**kw) -> argparse.Namespace:
    base = dict(action="state", flow="emu_x", node="", rows=5, steps=None, label="", value="", text="",
                wait=0, palette="", on="", x=0, y=0, tab="", dataset="", dx=0, dy=0, src="", dst="",
                out="DEFAULT", to="DEFAULT", nth=0)
    base.update(kw)
    return argparse.Namespace(**base)


@pytest.fixture
def js(monkeypatch):
    """Captura lo que se manda al navegador y devuelve lo que diga la prueba."""
    visto = {"llamadas": [], "respuesta": "ok"}
    monkeypatch.setattr(uictl, "run_js", lambda action, **a: visto["llamadas"].append((action, a)) or visto["respuesta"])
    return visto


def test_connect_traduce_etiquetas_a_ids_de_puerto(monkeypatch, js):
    grafo = {"nodes": [{"label": "Origen", "id": "a" * 24,
                        "handles": {"outgoing": [{"id": "h-out", "type": "DEFAULT"}]}},
                       {"label": "Destino", "id": "b" * 24,
                        "handles": {"incoming": [{"id": "h-in", "type": "DEFAULT"}]}}]}
    # uictl consume `flowctl.resolve` del paquete (no el submodulo): el parche va al paquete
    monkeypatch.setattr(flowctl, "resolve", lambda flow: {"graph": grafo})
    salida = uictl.run(ns(action="connect", src="Origen", dst="Destino"))
    assert salida == "ok"
    assert js["llamadas"][0] == ("connect", {"src": "h-out", "dst": "h-in"})


def test_handle_id_avisa_cuando_el_puerto_no_existe(monkeypatch):
    grafo = {"nodes": [{"label": "Origen", "id": "a" * 24, "handles": {"outgoing": []}}]}
    monkeypatch.setattr(flowctl, "resolve", lambda flow: {"graph": grafo})
    with pytest.raises(flowctl.FlowError, match="no tiene puerto outgoing DEFAULT"):
        uictl.handle_id("emu_x", "Origen", "outgoing", "DEFAULT")


def test_preview_y_las_acciones_simples(js):
    assert uictl.run(ns(action="preview", node="n", rows=7)) == "ok"
    assert js["llamadas"][-1] == ("preview", {"node": "n", "n": 7})
    for accion, esperada in (("state", "state"), ("panel", "panel"), ("unlink", "unlink"),
                             ("select", "select"), ("rm", "rm"), ("options", "options"),
                             ("rename", "rename"), ("move", "move"), ("add", "add"),
                             ("dataset", "dataset"), ("layout", "tool"), ("fit", "tool"),
                             ("undo", "tool"), ("script", "script")):
        assert uictl.run(ns(action=accion)) == "ok"
        assert js["llamadas"][-1][0] == esperada


def test_cancel_usa_su_boton(js):
    assert uictl.run(ns(action="cancel")) == "ok"
    assert js["llamadas"][-1] == ("button", {"name": "Cancelar"})


def test_steps_con_lista_archivo_y_texto(js, tmp_path):
    receta = [{"accion": "fill", "label": "Campo", "value": "x", "ok": True}]
    js["respuesta"] = receta
    assert "Campo" in uictl.run(ns(action="steps", steps=receta))

    archivo = tmp_path / "receta.json"
    archivo.write_text(json.dumps(receta), encoding="utf-8")
    js["respuesta"] = receta
    assert "Campo" in uictl.run(ns(action="steps", steps=str(archivo)))

    js["respuesta"] = receta
    assert "Campo" in uictl.run(ns(action="steps", steps=json.dumps(receta)))
    # el panel del nodo se abre en la misma sesion de pagina
    pasos = js["llamadas"][-1][1]["steps"]
    assert pasos[0]["accion"] == "fill"


def test_steps_antecede_abrir_cuando_se_indica_nodo(js):
    js["respuesta"] = [{"accion": "fill", "label": "Campo", "ok": True}]
    uictl.run(ns(action="steps", steps=[{"accion": "fill", "label": "Campo"}], node="Pivotar"))
    assert js["llamadas"][-1][1]["steps"][0] == {"accion": "abrir", "node": "Pivotar"}


def test_un_paso_sin_efecto_falla_y_lo_senala(js):
    js["respuesta"] = [{"accion": "fill", "label": "Campo", "pedido": "ciudad", "valor": "", "ok": False}]
    with pytest.raises(flowctl.FlowError, match="pasos sin efecto"):
        uictl.run(ns(action="steps", steps=[{"accion": "fill", "label": "Campo"}]))


def test_una_respuesta_de_pasos_que_no_es_lista_falla(js):
    """Un objeto en vez de la lista de pasos es un JS roto: se dice, no se itera a ciegas."""
    js["respuesta"] = {"ok": True}
    with pytest.raises(flowctl.FlowError, match="respuesta de los pasos no reconocida"):
        uictl.run(ns(action="steps", steps=[{"accion": "fill"}]))


def test_si_el_js_devuelve_texto_plano_se_imprime_tal_cual(js):
    js["respuesta"] = "sin pasos que aplicar"
    assert uictl.run(ns(action="steps", steps=[{"accion": "fill"}])) == "sin pasos que aplicar"


def test_texto_imprime_json_si_no_es_cadena():
    assert uictl._texto("hola") == "hola"
    assert uictl._texto({"a": 1}) == '{"a": 1}'
    assert uictl._texto([1, 2]) == "[1, 2]"


def test_una_accion_desconocida_no_se_inventa(js):
    with pytest.raises(flowctl.FlowError, match="accion desconocida"):
        uictl.run(ns(action="volar"))
