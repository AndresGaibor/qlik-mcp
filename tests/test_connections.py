import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from emulator import connections  # noqa: E402

SECRETOS = {
    "qConnectStatement": "CUSTOM CONNECT TO 'provider=x;password=s3cr3t'",
    "qConnectionSecret": "tok-123",
    "connectionProperties": {"host": "db.example.internal"},
    "qri": "qri:db:x",
    "qCredentialsID": "cred-1",
    "qUsername": "ana@example.com",
}


def _conexion(**extra):
    base = {
        "id": "c-1",
        "qName": "Pg",
        "qType": "postgres",
        "datasourceID": "postgres",
        "space": "s-1",
        "privileges": ["read"],
    }
    base.update(extra)
    return base


def test_summary_nunca_contiene_campos_con_secretos():
    resumen = connections.summarize(_conexion(**SECRETOS), {"s-1": "Espacio"})

    assert set(resumen) == {*connections.SAFE_FIELDS, "space_name", "reference"}
    texto = str(resumen)
    for valor in ("s3cr3t", "tok-123", "db.example.internal", "qri:db", "cred-1", "ana@example.com"):
        assert valor not in texto


def test_summary_usa_el_id_del_espacio_si_no_es_visible():
    resumen = connections.summarize(_conexion(space="s-9"), {"s-1": "Espacio"})

    assert resumen["space_name"] == "s-9"
    assert resumen["reference"] == "LIB CONNECT TO 's-9:Pg';"


def test_reference_de_archivos_usa_la_forma_lib_con_espacio():
    archivos = _conexion(qName="DataFiles", datasourceID="File_xyz", qType="DataFiles")

    assert connections.reference(archivos, "Espacio") == "lib://Espacio:DataFiles/"


def test_reference_de_base_de_datos_con_espacio_y_sin_espacio():
    assert connections.reference(_conexion(), "Espacio") == "LIB CONNECT TO 'Espacio:Pg';"
    sin_espacio = _conexion()
    del sin_espacio["space"]
    assert connections.reference(sin_espacio, "") == "LIB CONNECT TO 'Pg';"


def test_reference_escapa_las_comillas_del_nombre():
    sin_espacio = _conexion(qName="a'b")
    del sin_espacio["space"]

    assert connections.reference(sin_espacio, "") == "LIB CONNECT TO 'a''b';"


def test_es_archivos_reconoce_por_datasource_o_por_tipo():
    assert connections.es_archivos({"datasourceID": "File_1"})
    assert connections.es_archivos({"qType": "DataFiles"})
    assert not connections.es_archivos({"datasourceID": "postgres", "qType": "postgres"})


def test_guide_pide_no_pegar_credenciales_y_marca_la_forma_sin_medir():
    texto = connections.guide("PostgreSQL", "Espacio", "cargar ventas", "Pg", ["docs/a.md"])

    assert "Qlik Cloud → Crear → Conexión de datos" in texto
    assert "no las pegues en el chat" in texto
    assert "sin medir" in texto
    assert "- docs/a.md" in texto


def test_guide_de_archivos_no_marca_la_forma_como_sin_medir():
    texto = connections.guide("DataFiles", "Espacio", "leer archivos", "DataFiles", [])

    assert "sin medir" not in texto
