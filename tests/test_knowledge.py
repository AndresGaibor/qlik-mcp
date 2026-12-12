import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from emulator import knowledge

HOST = "miempresa.us.qlikcloud.com"
ID24 = "65a1b2c3d4e5f60718293a4b"
UUID = "123e4567-e89b-12d3-a456-426614174000"
CORREO = "ana.perez@miempresa.com"


@pytest.fixture
def skill(tmp_path: Path) -> Path:
    ruta = tmp_path / "SKILL.md"
    ruta.write_text(
        "---\nname: qlik-aprendido\n---\n\n## dataflow\n\n(sin entradas)\n\n## script\n\n(sin entradas)\n",
        encoding="utf-8",
    )
    return ruta


def test_firma_ignora_digitos_y_ids_pero_no_la_herramienta():
    a = knowledge.signature("dfemu_flow_add_node", f"nodo 12 en {ID24} falla")
    b = knowledge.signature("dfemu_flow_add_node", f"nodo 99 en {UUID} falla")
    assert a == b
    assert a != knowledge.signature("dfemu_script_get", f"nodo 12 en {ID24} falla")


def test_record_error_deduplica_por_firma_y_cuenta(tmp_path: Path):
    primero = knowledge.record_error(tmp_path, "dfemu_flow_add_node", f"nodo 1 en {ID24} no existe")
    segundo = knowledge.record_error(tmp_path, "dfemu_flow_add_node", f"nodo 2 en {UUID} no existe")
    assert primero["id"] == segundo["id"]
    assert segundo["count"] == 2
    assert primero["topic"] == "dataflow"
    assert len(knowledge.search(tmp_path, "nodo", skill_path=tmp_path / "sin_skill.md")) == 1


def test_record_error_guarda_el_mensaje_redactado(tmp_path: Path):
    entrada = knowledge.record_error(tmp_path, "dfemu_app_create", f"fallo en https://{HOST}/api/v1 con {CORREO}")
    assert HOST not in entrada["body"]
    assert CORREO not in entrada["body"]


def test_add_valida_kind_topic_y_campos_vacios(tmp_path: Path):
    with pytest.raises(ValueError):
        knowledge.add(tmp_path, "inventado", "general", "t", "b")
    with pytest.raises(ValueError):
        knowledge.add(tmp_path, "receta", "inventado", "t", "b")
    with pytest.raises(ValueError):
        knowledge.add(tmp_path, "receta", "general", "   ", "b")
    with pytest.raises(ValueError):
        knowledge.add(tmp_path, "receta", "general", "t", "  ")
    with pytest.raises(ValueError):
        knowledge.add(tmp_path, "receta", "general", "t", "b", tags="no-lista")


def test_add_deduplica_por_titulo_exacto_y_actualiza_el_cuerpo(tmp_path: Path):
    primera = knowledge.add(tmp_path, "receta", "script", "Titulo", "uno")
    segunda = knowledge.add(tmp_path, "receta", "script", "Titulo", "dos")
    assert primera["id"] == segunda["id"]
    assert segunda["body"] == "dos"
    # La skill global también contiene recetas promovidas; este test aísla el almacén local.
    skill = tmp_path / "skill.md"
    skill.write_text("# Qlik aprendido\n\n## script\n\n(sin entradas)\n", encoding="utf-8")
    assert len(knowledge.search(tmp_path, skill_path=skill)) == 1


def test_solution_devuelve_la_entrada_que_declara_fixes(tmp_path: Path):
    firma = knowledge.signature("dfemu_script_set", "POTENTIAL_STALE_EXPRESSION")
    assert knowledge.solution(tmp_path, firma) is None
    knowledge.add(tmp_path, "receta", "script", "PUT identico", "repite el PUT", fixes=firma)
    encontrada = knowledge.solution(tmp_path, firma)
    assert encontrada is not None
    assert encontrada["title"] == "PUT identico"


def test_search_busca_todas_las_palabras_y_ordena_por_coincidencias(tmp_path: Path, skill: Path):
    knowledge.add(tmp_path, "hallazgo", "conexiones", "Postgres", "conexion, mira DataFiles")
    knowledge.add(tmp_path, "hallazgo", "conexiones", "DataFiles", "conexion de archivos, la conexion del espacio")
    knowledge.add(tmp_path, "hallazgo", "archivos", "solo archivos", "nada que ver")
    encontradas = knowledge.search(tmp_path, "conexion datafiles", skill_path=skill)
    assert [e["title"] for e in encontradas] == ["DataFiles", "Postgres"]
    assert knowledge.search(tmp_path, "conexion", topic="archivos", skill_path=skill) == []


def test_search_encuentra_viñetas_promovidas_y_las_marca(tmp_path: Path, skill: Path):
    entrada = knowledge.add(tmp_path, "receta", "script", "Plantilla", "usa la plantilla con nodo script")
    knowledge.promote(tmp_path, [entrada["id"]], skill_path=skill)
    encontradas = knowledge.search(tmp_path, "plantilla", skill_path=skill)
    assert encontradas
    assert all(e["origen"] == "skill" for e in encontradas if e["title"] == "Plantilla")


def test_search_vacio_devuelve_las_mas_recientes(tmp_path: Path, skill: Path, monkeypatch: pytest.MonkeyPatch):
    marcas = iter(["2026-01-01T00:00:00", "2026-01-02T00:00:00", "2026-01-03T00:00:00"])
    monkeypatch.setattr(knowledge, "_ahora", lambda: next(marcas))
    knowledge.add(tmp_path, "receta", "general", "antigua", "a")
    knowledge.add(tmp_path, "receta", "general", "media", "b")
    knowledge.add(tmp_path, "receta", "general", "nueva", "c")
    titulos = [e["title"] for e in knowledge.search(tmp_path, limit=2, skill_path=skill)]
    assert titulos == ["nueva", "media"]


def test_promote_redacta_y_sustituye_el_marcador(tmp_path: Path, skill: Path):
    entrada = knowledge.add(
        tmp_path, "hallazgo", "dataflow", f"Ruta en {ID24}", f"Probado en https://{HOST} con {UUID} y {CORREO}"
    )
    resumen = knowledge.promote(tmp_path, [entrada["id"]], skill_path=skill)
    texto = skill.read_text(encoding="utf-8")
    assert HOST not in texto
    assert ID24 not in texto
    assert UUID not in texto
    assert CORREO not in texto
    assert "(sin entradas)" in texto  # la sección `script` conserva su marcador
    assert texto.count("## dataflow") == 1
    assert "(sin entradas)" not in texto.split("## script")[0]
    assert "push solo si el usuario lo pide" in resumen


def test_promote_sustituye_la_vineta_del_mismo_titulo(tmp_path: Path, skill: Path):
    entrada = knowledge.add(tmp_path, "receta", "script", "Titulo fijo", "primera version")
    knowledge.promote(tmp_path, [entrada["id"]], skill_path=skill)
    knowledge.add(tmp_path, "receta", "script", "Titulo fijo", "segunda version")
    knowledge.promote(tmp_path, [entrada["id"]], skill_path=skill)
    texto = skill.read_text(encoding="utf-8")
    assert texto.count("**Titulo fijo**") == 1
    assert "segunda version" in texto


def test_promote_rechaza_ids_desconocidos(tmp_path: Path, skill: Path):
    with pytest.raises(ValueError):
        knowledge.promote(tmp_path, ["k-00000000"], skill_path=skill)


def test_promote_rechaza_un_error(tmp_path: Path, skill: Path):
    error = knowledge.record_error(tmp_path, "dfemu_script_set", "POTENTIAL_STALE_EXPRESSION")
    with pytest.raises(ValueError, match="un error no se promueve"):
        knowledge.promote(tmp_path, [error["id"]], skill_path=skill)
    assert "POTENTIAL_STALE_EXPRESSION" not in skill.read_text(encoding="utf-8")


def test_promote_guarda_la_firma_arreglada_y_solution_la_lee_de_la_skill(tmp_path: Path, skill: Path):
    firma = knowledge.signature("dfemu_script_set", "POTENTIAL_STALE_EXPRESSION")
    receta = knowledge.add(tmp_path, "receta", "script", "Repetir el PUT", "un PUT identico limpia el stale",
                           fixes=firma)
    knowledge.promote(tmp_path, [receta["id"]], skill_path=skill)
    vineta = next(linea for linea in skill.read_text(encoding="utf-8").splitlines() if "Repetir el PUT" in linea)
    assert f", arregla {firma}): " in vineta
    assert knowledge._VINETA.match(vineta).group("fixes") == firma
    sin_estado = tmp_path / "vacio"
    encontrada = knowledge.solution(sin_estado, firma, skill_path=skill)
    assert encontrada is not None
    assert encontrada["origen"] == "skill" and encontrada["title"] == "Repetir el PUT"


def test_add_rechaza_fixes_que_no_es_una_firma(tmp_path: Path):
    with pytest.raises(ValueError, match="firma"):
        knowledge.add(tmp_path, "receta", "script", "Mala firma", "x", fixes="no-es-firma")


def test_render_markdown_agrupa_por_tema(tmp_path: Path):
    knowledge.add(tmp_path, "receta", "script", "Uno", "a")
    knowledge.add(tmp_path, "receta", "archivos", "Dos", "b")
    texto = knowledge.render_markdown(tmp_path)
    assert texto.index("## archivos") < texto.index("## script")
    assert "**Uno**" in texto and "**Dos**" in texto
