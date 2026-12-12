import os
import struct
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from emulator import qvd  # noqa: E402
from qvd_writer import write_qvd  # noqa: E402

MUESTRA_COLUMNAS = ["id", "nombre", "importe", "fecha"]
MUESTRA_FILAS = [
    [1, "ana", 10.5, "2026-01-01"],
    [2, None, -3, "2026-01-02"],
    [3, "luis", 7, None],
]


def test_lee_columnas_y_filas_de_la_muestra(tmp_path):
    ruta = tmp_path / "muestra.qvd"
    write_qvd(ruta, MUESTRA_COLUMNAS, MUESTRA_FILAS)

    columnas, filas = qvd.read(ruta)

    assert columnas == MUESTRA_COLUMNAS
    assert filas == MUESTRA_FILAS


def test_cabecera_expone_tabla_registros_y_campos(tmp_path):
    ruta = tmp_path / "muestra.qvd"
    write_qvd(ruta, MUESTRA_COLUMNAS, MUESTRA_FILAS)

    cabecera = qvd.header(ruta)

    assert cabecera.table == "T"
    assert cabecera.records == 3
    assert [campo.name for campo in cabecera.fields] == MUESTRA_COLUMNAS
    assert cabecera.data_start > 0


def test_decodifica_qvd_escrito_a_mano_con_dos_campos_empaquetados(tmp_path):
    # Bytes escritos a mano, sin el escritor de pruebas.
    # Campo x: 2 símbolos (5 y 9) -> índice almacenado 1 y 2, BitWidth 2, Bias -1, en el bit 0.
    # Campo y: 1 símbolo ("x") -> almacenado 1 o 0 (nulo), BitWidth 1, Bias -1, en el bit 2.
    # Registro 0: x=1 | (1 << 2) = 5; registro 1: x=2 | (0 << 2) = 2. RecordByteSize 1.
    simbolos_x = b"\x01" + struct.pack("<i", 5) + b"\x01" + struct.pack("<i", 9)
    simbolos_y = b"\x04x\0"
    tabla = bytes([5, 2])
    cabecera = (
        b'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
        b"<QvdTableHeader><TableName>L</TableName><Fields>"
        b"<QvdFieldHeader><FieldName>x</FieldName><BitOffset>0</BitOffset><BitWidth>2</BitWidth>"
        b"<Bias>-1</Bias><Offset>0</Offset><Length>10</Length></QvdFieldHeader>"
        b"<QvdFieldHeader><FieldName>y</FieldName><BitOffset>2</BitOffset><BitWidth>1</BitWidth>"
        b"<Bias>-1</Bias><Offset>10</Offset><Length>3</Length></QvdFieldHeader>"
        b"</Fields><RecordByteSize>1</RecordByteSize><NoOfRecords>2</NoOfRecords>"
        b"<Offset>13</Offset><Length>2</Length></QvdTableHeader>"
    )
    ruta = tmp_path / "a_mano.qvd"
    ruta.write_bytes(cabecera + b"\r\n\0" + simbolos_x + simbolos_y + tabla)

    columnas, filas = qvd.read(ruta)

    assert columnas == ["x", "y"]
    assert filas == [[5, "x"], [9, None]]


def test_limit_corta_las_filas_y_rechaza_negativos(tmp_path):
    ruta = tmp_path / "muestra.qvd"
    write_qvd(ruta, MUESTRA_COLUMNAS, MUESTRA_FILAS)

    _, filas = qvd.read(ruta, limit=1)

    assert filas == MUESTRA_FILAS[:1]
    with pytest.raises(ValueError, match="negativo"):
        qvd.read(ruta, limit=-1)


@pytest.mark.parametrize("tipo_texto", [4, 5, 6])
def test_textos_con_los_tipos_de_simbolo_de_cadena(tmp_path, tipo_texto):
    ruta = tmp_path / f"texto_{tipo_texto}.qvd"
    write_qvd(ruta, ["nombre"], [["ana"], ["luis"], [None]], tipo_texto=tipo_texto)

    _, filas = qvd.read(ruta)

    assert filas == [["ana"], ["luis"], [None]]


def test_columna_solo_con_nulos_se_lee_como_nulos(tmp_path):
    ruta = tmp_path / "nulos.qvd"
    write_qvd(ruta, ["a", "vacia"], [[1, None], [2, None]])

    assert qvd.read(ruta) == (["a", "vacia"], [[1, None], [2, None]])


def test_tipo_de_simbolo_desconocido_falla(tmp_path):
    ruta = tmp_path / "corrupto.qvd"
    write_qvd(ruta, ["id"], [[1], [2]])
    cabecera = qvd.header(ruta)
    datos = bytearray(ruta.read_bytes())
    datos[cabecera.data_start] = 9  # primer byte de símbolos: tipo inexistente
    ruta.write_bytes(bytes(datos))

    with pytest.raises(ValueError, match="desconocido"):
        qvd.read(ruta)


def test_archivo_que_no_es_qvd_falla(tmp_path):
    ruta = tmp_path / "no.qvd"
    ruta.write_text("id,nombre\n1,ana\n", encoding="utf-8")

    with pytest.raises(ValueError, match="no es un QVD"):
        qvd.header(ruta)
