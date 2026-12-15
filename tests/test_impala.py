"""Scripts Qlik de Impala: escritura por lotes, lectura y borrado, validados con la guarda SQL de la política."""
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from emulator import impala, mcp, policy  # noqa: E402

CONEXION = "Corp. Favorita:Cloudera_Impala"
FUENTE_CSV = "lib://Entrenamiento Dataflow:DataFiles/emu_prod_trx.csv"
FUENTE_PARQUET = "lib://Entrenamiento Dataflow:DataFiles/emu_prod_trx.parquet"


def test_writer_infiere_bigint_double_y_permite_desactivarlo():
    s = impala.writer_script("S:Impala", "emu_tipos", "lib://S:DataFiles/emu_x.parquet")
    assert "infer" not in s.lower() or "DOUBLE" in s
    assert "Num#(" in s and "Fabs" not in s
    assert "'TIMESTAMP'" in s and "AS TIMESTAMP)" in s  # fechas ISO sin que el usuario declare el tipo
    assert "If(vTy = 'BIGINT', Num(Num#(vVal, '.', ''), '0'" in s  # un entero no se inserta como 1.0000 (DECIMAL)
    assert "chr(39), chr(39) & ', chr(39), '" in s
    assert "'$', chr(39) & ', chr(36), '" in s and "'concat('" in s
    assert "chr(10)" in s and "chr(13)" in s and "chr(9)" in s and "chr(92)" in s
    plain = impala.writer_script("S:Impala", "emu_tipos", "lib://S:DataFiles/emu_x.parquet", infer_types=False)
    assert "LET vType = 'STRING';" in plain


def test_writer_create_pasa_la_guarda_sql_y_crea_la_tabla():
    script = impala.writer_script(CONEXION, "emu_trx", FUENTE_CSV)
    policy.check_sql(script)
    assert "CREATE TABLE `default`.`emu_trx`" in script
    assert "DROP TABLE IF EXISTS" not in script
    assert "[dfemu_check]: SQL SELECT COUNT(*)" in script
    assert "dfemu_verificacion_fallida" in script and "vAntes" in script


def test_writer_con_variable_pasa_la_guarda_y_una_tabla_ajena_se_rechaza():
    script = impala.writer_script(CONEXION, "emu_trx", FUENTE_CSV, table_var=True)
    policy.check_sql(script)
    assert "SET vTable = 'emu_trx';" in script
    assert "IF Left('$(vTable)', 4) <> 'emu_' THEN" in script
    cambiada = script.replace("SET vTable = 'emu_trx';", "SET vTable = 'ventas';")
    with pytest.raises(policy.SafetyError):
        policy.check_sql(cambiada)


def test_tabla_sin_prefijo_permitido_no_se_genera():
    with pytest.raises(ValueError, match="emu_"):
        impala.writer_script(CONEXION, "ventas", FUENTE_CSV)
    with pytest.raises(ValueError, match="emu_"):
        impala.drop_script(CONEXION, "ventas")


def test_replace_borra_antes_de_crear():
    script = impala.writer_script(CONEXION, "emu_trx", FUENTE_CSV, mode="replace")
    policy.check_sql(script)
    assert script.index("DROP TABLE IF EXISTS") < script.index("CREATE TABLE")


def test_append_solo_inserta_sin_crear_la_tabla():
    script = impala.writer_script(CONEXION, "emu_trx", FUENTE_CSV, mode="append")
    policy.check_sql(script)
    assert "CREATE TABLE" not in script
    assert "INSERT INTO `default`.`emu_trx` VALUES" in script


def test_parquet_usa_su_formato_de_carga():
    script = impala.writer_script(CONEXION, "emu_trx", FUENTE_PARQUET)
    assert f"[dfemu_src]: LOAD * FROM [{FUENTE_PARQUET}] (parquet);" in script


@pytest.mark.parametrize("lotes", [0, 5001])
def test_lotes_fuera_de_rango_fallan(lotes):
    with pytest.raises(ValueError):
        impala.writer_script(CONEXION, "emu_trx", FUENTE_CSV, batch_rows=lotes)


def test_modo_desconocido_falla():
    with pytest.raises(ValueError):
        impala.writer_script(CONEXION, "emu_trx", FUENTE_CSV, mode="upsert")


def test_fuente_que_no_es_lib_falla():
    with pytest.raises(ValueError):
        impala.writer_script(CONEXION, "emu_trx", "C:/datos/trx.csv")


def test_conexion_con_comilla_falla():
    with pytest.raises(ValueError):
        impala.writer_script("Corp'X", "emu_trx", FUENTE_CSV)


def test_reader_guarda_parquet_y_pasa_la_guarda_sql():
    script = impala.reader_script(CONEXION, "SELECT * FROM default.ventas LIMIT 1000",
                                  store_to="lib://Entrenamiento Dataflow:DataFiles/emu_ventas.parquet")
    policy.check_sql(script)
    assert script.rstrip().endswith("(parquet);")


def test_reader_solo_admite_seleccion():
    with pytest.raises(ValueError):
        impala.reader_script(CONEXION, "DELETE FROM default.ventas")
    with pytest.raises(ValueError):
        impala.reader_script(CONEXION, "SELECT 1; DROP TABLE default.ventas")


def test_reader_no_guarda_en_un_archivo_sin_prefijo():
    with pytest.raises(ValueError):
        impala.reader_script(CONEXION, "SELECT 1", store_to="lib://Entrenamiento Dataflow:DataFiles/ventas.csv")


def test_drop_solo_emu_y_pasa_la_guarda_sql():
    script = impala.drop_script(CONEXION, "emu_trx")
    policy.check_sql(script)
    assert "DROP TABLE IF EXISTS `default`.`emu_trx`" in script


def test_formato_desconocido_falla():
    with pytest.raises(ValueError):
        impala.load_format("datos.json")


def test_mcp_devuelve_el_script_y_la_herramienta_es_local(tmp_path):
    assert mcp.REGISTRY["dfemu_impala_script"][0] == "local"
    script = mcp.Tools().impala_script("drop", CONEXION, table="emu_trx")
    assert "DROP TABLE IF EXISTS `default`.`emu_trx`" in script


def test_mcp_reader_sin_sql_pide_la_consulta():
    with pytest.raises(mcp.Failed, match="sql"):
        mcp.Tools().impala_script("reader", CONEXION)


def test_mcp_kind_desconocido_falla():
    with pytest.raises(mcp.Failed, match="writer"):
        mcp.Tools().impala_script("upsert", CONEXION)


def test_guia_tiene_modo_impala():
    assert "dfemu_impala_script" in mcp.GUIDE["impala"]
