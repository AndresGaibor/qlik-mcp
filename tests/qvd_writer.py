"""Escritor mínimo de QVD para las pruebas de `emulator/qvd.py`.

No es un QVD de Qlik: sigue el formato que describe `emulator/qvd.py` (cabecera XML, relleno
`\\r\\n\\0`, símbolos por campo, registros empaquetados con `BitOffset`/`BitWidth`/`Bias`). Sirve para
comprobar el lector sin tenant. Los nulos se guardan como índice almacenado 0 con `Bias = -1`, así
la lectura pasa por el índice negativo.
"""
from __future__ import annotations

import math
import struct
from pathlib import Path
from xml.sax.saxutils import escape

Valor = int | float | str | None


def _simbolo(valor: int | float | str, tipo_texto: int) -> bytes:
    if isinstance(valor, bool):
        raise TypeError("booleanos no se escriben en este formato de prueba")
    if isinstance(valor, int):
        return b"\x01" + struct.pack("<i", valor)
    if isinstance(valor, float):
        return b"\x02" + struct.pack("<d", valor)
    cuerpo = valor.encode("utf-8") + b"\0"
    if tipo_texto == 4:
        return b"\x04" + cuerpo
    if tipo_texto == 5:
        return b"\x05" + struct.pack("<i", 0) + cuerpo
    if tipo_texto == 6:
        return b"\x06" + struct.pack("<d", 0.0) + cuerpo
    raise ValueError(f"tipo de texto no soportado: {tipo_texto}")


def write_qvd(path: str | Path, columns: list[str], rows: list[list[Valor]], *, tipo_texto: int = 4) -> None:
    """Escribe una tabla. `tipo_texto` (4, 5 o 6) elige la codificación de los textos."""
    bloques: list[bytes] = []
    campos_xml: list[str] = []
    cols_almacenadas: list[list[int]] = []
    bit_offsets: list[int] = []
    offset = 0
    bit = 0
    for c, nombre in enumerate(columns):
        valores: list[int | float | str] = []
        mapa: dict[tuple[type, object], int] = {}
        for fila in rows:
            valor = fila[c]
            if valor is None:
                continue
            clave = (type(valor), valor)
            if clave not in mapa:
                mapa[clave] = len(valores)
                valores.append(valor)
        bloque = b"".join(_simbolo(v, tipo_texto) for v in valores)
        bits = len(valores).bit_length()
        almacenado = [0 if fila[c] is None else mapa[(type(fila[c]), fila[c])] + 1 for fila in rows]
        cols_almacenadas.append(almacenado)
        bit_offsets.append(bit)
        campos_xml.append(
            "<QvdFieldHeader>"
            f"<FieldName>{escape(nombre)}</FieldName>"
            f"<BitOffset>{bit}</BitOffset><BitWidth>{bits}</BitWidth><Bias>-1</Bias>"
            f"<Offset>{offset}</Offset><Length>{len(bloque)}</Length>"
            "</QvdFieldHeader>"
        )
        bloques.append(bloque)
        offset += len(bloque)
        bit += bits
    tamano = math.ceil(bit / 8)
    tabla = b"".join(
        sum(cols_almacenadas[c][r] << bit_offsets[c] for c in range(len(columns))).to_bytes(tamano, "little")
        for r in range(len(rows))
    )
    cabecera = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
        "<QvdTableHeader>"
        "<QvdBuildNo>0</QvdBuildNo>"
        "<CreatorDoc>0000000000000000</CreatorDoc>"
        "<CreateUtcTime>2026-01-01 00:00:00</CreateUtcTime>"
        "<TableName>T</TableName>"
        f"<Fields>{''.join(campos_xml)}</Fields>"
        f"<RecordByteSize>{tamano}</RecordByteSize>"
        f"<NoOfRecords>{len(rows)}</NoOfRecords>"
        f"<Offset>{offset}</Offset>"
        f"<Length>{len(tabla)}</Length>"
        "</QvdTableHeader>"
    )
    Path(path).write_bytes(cabecera.encode("utf-8") + b"\r\n\0" + b"".join(bloques) + tabla)
