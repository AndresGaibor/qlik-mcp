"""`script_pivot`: genera el fragmento LOAD RESIDENT ... GROUP BY que sustituye a un nodo Pivot.

Solo produce texto: no toca el tenant ni necesita dobles. Se prueba la forma exacta de la salida y
que las entradas que podrian romper el script (corchetes, `$(`, comillas, duplicados, funciones no
permitidas) se rechazan o se citan.
"""
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from emulator import mcp  # noqa: E402


def pivot(**kw):
    base = {"source": "ventas", "dimensions": ["Region"], "field": "Mes", "value": "Ventas",
            "columns": ["Ene", "Feb"]}
    base.update(kw)
    return mcp.Tools(root=ROOT).script_pivot(**base)


def test_genera_load_resident_con_agregacion_condicional_y_group_by():
    assert pivot() == (
        "LOAD\n"
        "    [Region],\n"
        "    Sum(If([Mes] = 'Ene', [Ventas])) AS [Ene],\n"
        "    Sum(If([Mes] = 'Feb', [Ventas])) AS [Feb]\n"
        "RESIDENT [ventas]\n"
        "GROUP BY [Region];\n"
    )


def test_agregacion_se_normaliza_a_la_forma_de_qlik():
    assert "Avg(If(" in pivot(aggregation="avg")
    assert "Count(If(" in pivot(aggregation="COUNT")


def test_agregacion_fuera_de_la_lista_se_rechaza():
    for mala in ("Sum(x)", "Only", "Sum; DROP", "", "Sum)"):
        with pytest.raises(mcp.Failed, match="aggregation"):
            pivot(aggregation=mala)


def test_varias_dimensiones_y_nombres_con_espacios_se_citan_con_corchetes():
    salida = pivot(dimensions=["Pais", "Ventas netas"], source="tabla con espacios")
    assert salida.startswith("LOAD\n    [Pais],\n    [Ventas netas],\n")
    assert salida.endswith("RESIDENT [tabla con espacios]\nGROUP BY [Pais], [Ventas netas];\n")


def test_comilla_simple_en_columna_se_dobla_y_no_escapa_del_literal():
    salida = pivot(columns=["O'Neil"])
    assert "Sum(If([Mes] = 'O''Neil', [Ventas])) AS [O'Neil]" in salida


def test_comilla_no_permite_cerrar_el_literal_e_inyectar_sentencias():
    salida = pivot(columns=["x') ; DROP"])
    assert "If([Mes] = 'x'') ; DROP', [Ventas])) AS [x') ; DROP]" in salida


@pytest.mark.parametrize("caso", [
    {"columns": ["$(vTabla)"]},
    {"columns": ["Ene$"]},
    {"source": "ventas$(x)"},
    {"value": "Ventas$"},
    {"dimensions": ["Region\n;DROP"]},
    {"columns": ["Ene\rFeb"]},
    {"columns": ["Ene\x00"]},
])
def test_dolar_y_caracteres_de_control_se_rechazan(caso):
    with pytest.raises(mcp.Failed):
        pivot(**caso)


@pytest.mark.parametrize("caso", [
    {"dimensions": ["Region]"]},
    {"dimensions": ["[Region"]},
    {"source": "ven]tas"},
    {"field": "Me[s"},
    {"columns": ["Ene]"]},
])
def test_corchetes_en_nombres_se_rechazan(caso):
    with pytest.raises(mcp.Failed):
        pivot(**caso)


@pytest.mark.parametrize("caso", [
    {"columns": [""]},
    {"dimensions": [""]},
    {"columns": [" Ene"]},
    {"dimensions": ["Region "]},
    {"source": ""},
])
def test_vacios_y_espacios_en_los_bordes_se_rechazan(caso):
    with pytest.raises(mcp.Failed):
        pivot(**caso)


def test_columnas_duplicadas_se_rechazan_sin_distinguir_mayusculas():
    with pytest.raises(mcp.Failed, match="repetido"):
        pivot(columns=["Ene", "ene"])


def test_dimensiones_duplicadas_se_rechazan_sin_distinguir_mayusculas():
    with pytest.raises(mcp.Failed, match="repetido"):
        pivot(dimensions=["Region", "REGION"])


def test_columna_que_colisiona_con_dimension_se_rechaza():
    with pytest.raises(mcp.Failed, match="repetido"):
        pivot(columns=["Region"])


def test_field_o_value_como_dimension_se_rechazan():
    with pytest.raises(mcp.Failed, match="dimension"):
        pivot(dimensions=["Mes"])
    with pytest.raises(mcp.Failed, match="dimension"):
        pivot(dimensions=["ventas"], value="Ventas")


def test_dimensiones_y_columnas_vacias_se_rechazan():
    with pytest.raises(mcp.Failed):
        pivot(dimensions=[])
    with pytest.raises(mcp.Failed):
        pivot(columns=[])


def test_tipos_no_lista_se_rechazan_en_lugar_de_recorrer_caracteres():
    with pytest.raises(mcp.Failed):
        pivot(dimensions="Region")
    with pytest.raises(mcp.Failed):
        pivot(columns="Ene")
