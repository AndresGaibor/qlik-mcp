"""Diagnóstico de errores: patrones, orden y códigos. El texto que llega ya viene redactado."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from emulator import diagnose


def test_conexion_inexistente_pide_al_usuario_con_pregunta_concreta():
    hallados = diagnose.diagnose("LIB CONNECT: Connection not found: Cloudera_Impala")
    assert [d.necesita_usuario for d in hallados] == [True]
    assert hallados[0].pregunta.startswith("falta una conexión")


def test_error_transitorio_se_reintenta_sin_pedir_al_usuario():
    hallados = diagnose.diagnose("RELOADS-010 al recargar la app")
    assert len(hallados) == 1
    assert not hallados[0].necesita_usuario
    assert "reintentar" in hallados[0].arreglo


def test_texto_sin_patron_no_diagnostica():
    assert diagnose.diagnose("el flujo tiene 3 nodos") == []


def test_las_coincidencias_siguen_el_orden_de_known_sin_repetir():
    hallados = diagnose.diagnose("Connection not found tras RELOADS-010")
    assert hallados == sorted(hallados, key=diagnose.KNOWN.index)
    assert len(set(hallados)) == len(hallados)


def test_codigos_extrae_los_codigos_sin_repetir():
    texto = "RELOADS-010 y otra vez RELOADS-010, HTTP-403 y POTENTIAL_STALE_EXPRESSION; ODBC solo"
    assert diagnose.codigos(texto) == ["RELOADS-010", "HTTP-403", "POTENTIAL_STALE_EXPRESSION"]


def test_sftp_sin_upload_apunta_a_la_ruta_medida():
    hallados = diagnose.diagnose("emu_prod_sftp: recarga X: RELOADING / FAILED\n  Resource not found. (Connector error: Not found)")
    assert [d.arreglo for d in hallados if "//upload/" in d.arreglo]


def test_automate_sin_acceso_a_dataflows_remite_a_flow_set_node():
    hallados = diagnose.diagnose("rawAPIRequest GET v1/dataflows/abc: 404 Unknown Service")
    assert any("dataflow_reload" in d.arreglo for d in hallados)
