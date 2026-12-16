"""Data Flow -> Impala sin esquema: detección de destinos, nombres de tabla y conexión (sin tenant)."""
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from emulator import pipeline  # noqa: E402

SCRIPT = """// STORE [Comentado] INTO [lib://E:DataFiles/no_cuenta.csv] (txt);
STORE [Por ciudad] INTO [lib://Entrenamiento Dataflow:DataFiles/Ventas Mensuales.csv] (txt);
STORE Otra
  INTO [lib://E:DataFiles/emu_resumen.parquet] (parquet);
STORE [Repetida] INTO [lib://E:DataFiles/emu_resumen.parquet] (parquet);
STORE x INTO [lib://E:DataFiles/imagen.png] (txt);
"""


def test_stores_lee_destinos_sin_comentarios_ni_repetidos_ni_formatos_ajenos():
    assert pipeline.stores(SCRIPT) == ["lib://Entrenamiento Dataflow:DataFiles/Ventas Mensuales.csv",
                                       "lib://E:DataFiles/emu_resumen.parquet"]


def test_table_for_normaliza_y_pone_el_prefijo():
    assert pipeline.table_for("lib://E:DataFiles/Ventas Mensuales.csv", ("emu_",)) == "emu_ventas_mensuales"
    assert pipeline.table_for("lib://E:DataFiles/emu_resumen.parquet", ("emu_",)) == "emu_resumen"
    assert pipeline.table_for("lib://E:DataFiles/Año-2026.csv", ("emu_",)) == "emu_ano_2026"


def test_plan_propone_una_tabla_por_archivo_y_permite_renombrar():
    destinos = pipeline.plan(SCRIPT, {"emu_resumen": "emu_final"}, mode="truncate", database="analitica")
    assert [d["table"] for d in destinos] == ["emu_ventas_mensuales", "emu_final"]
    assert {d["mode"] for d in destinos} == {"truncate"} and {d["database"] for d in destinos} == {"analitica"}


def test_plan_rechaza_nombre_unico_con_varios_archivos_sin_destinos_y_modo_invalido():
    with pytest.raises(ValueError, match="2 archivos"):
        pipeline.plan(SCRIPT, "emu_x")
    with pytest.raises(ValueError, match="no escribe"):
        pipeline.plan("LOAD 1 AS a;")
    with pytest.raises(ValueError, match="modo"):
        pipeline.plan(SCRIPT, mode="upsert")


def test_impala_connection_elige_la_unica_y_pide_elegir_si_hay_varias():
    c1 = {"datasourceID": "impala", "qName": "A", "space": "s1"}
    c2 = {"datasourceID": "impala", "qName": "B", "space": "s1"}
    otra = {"datasourceID": "postgres", "qName": "P", "space": "s1"}
    espacios = {"s1": "Corp"}
    assert pipeline.impala_connection([otra, c1], espacios) == "Corp:A"
    with pytest.raises(ValueError, match="Corp:A, Corp:B"):
        pipeline.impala_connection([c1, c2], espacios)
    assert pipeline.impala_connection([c1, c2], espacios, "B") == "Corp:B"
    with pytest.raises(ValueError, match="no hay una conexión"):
        pipeline.impala_connection([otra], espacios)


def test_plan_usa_replace_por_omision_y_rechaza_dos_archivos_en_la_misma_tabla():
    assert {d["mode"] for d in pipeline.plan(SCRIPT)} == {"replace"}
    duplicado = "STORE a INTO [lib://E:DataFiles/x.csv] (txt);\nSTORE b INTO [lib://E:DataFiles/emu_x.parquet] (parquet);"
    with pytest.raises(ValueError, match="misma tabla"):
        pipeline.plan(duplicado)


def test_automation_name_y_prefijo_solo_el_primero():
    assert pipeline.automation_name("Ventas Diarias", ("emu_",)) == "emu_ventas_diarias_a_impala"
    assert pipeline.table_for("lib://E:DataFiles/poc_x.csv", ("emu_", "poc_")) == "emu_poc_x"
