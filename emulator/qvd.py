"""Lector de QVD (formato de Qlik) sin dependencias: cabecera XML, símbolos y tabla de índices.

Formato: una cabecera XML `<QvdTableHeader>` que termina en `</QvdTableHeader>`. Tras ella, los
bytes `\\r`, `\\n` y `\\0` son relleno; los datos empiezan en el primer byte que no lo es. Los
símbolos de cada campo están en `data_start + Offset` (`Length` bytes), y la tabla de índices en
`data_start + <Offset de la tabla>`: `NoOfRecords` registros de `RecordByteSize` bytes, cada uno un
entero little-endian que se trocea en el índice de cada campo (`BitOffset`, `BitWidth`, `Bias`).

Solo lectura. El emulador no usa QVD como fuente: esto sirve a `dfemu_file_preview`.
"""
from __future__ import annotations

import struct
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO

_FIN_CABECERA = b"</QvdTableHeader>"
_RELLENO = frozenset(b"\r\n\0")
_BLOQUE = 64 * 1024
_MAX_CABECERA = 16 * 1024 * 1024


@dataclass(frozen=True)
class QvdField:
    name: str
    bit_offset: int
    bit_width: int
    bias: int
    offset: int
    length: int


@dataclass(frozen=True)
class QvdHeader:
    table: str
    records: int
    record_size: int
    table_offset: int
    fields: tuple[QvdField, ...]
    data_start: int


def _texto(elemento: ET.Element, etiqueta: str) -> str:
    hijo = elemento.find(etiqueta)
    if hijo is None or hijo.text is None:
        raise ValueError(f"cabecera QVD sin <{etiqueta}>")
    return hijo.text


def _entero(elemento: ET.Element, etiqueta: str) -> int:
    try:
        return int(_texto(elemento, etiqueta).strip())
    except ValueError as error:
        raise ValueError(f"cabecera QVD: <{etiqueta}> no es un entero") from error


def _leer_exacto(archivo: BinaryIO, n: int) -> bytes:
    datos = archivo.read(n)
    if len(datos) != n:
        raise ValueError("QVD truncado")
    return datos


def _cabecera(archivo: BinaryIO) -> QvdHeader:
    bruto = b""
    while True:
        bloque = archivo.read(_BLOQUE)
        if not bloque or len(bruto) > _MAX_CABECERA:
            raise ValueError("no es un QVD: falta </QvdTableHeader>")
        bruto += bloque
        fin = bruto.find(_FIN_CABECERA)
        if fin >= 0:
            break
    fin += len(_FIN_CABECERA)
    # Los datos empiezan tras el relleno, que puede cruzar el límite del bloque leído.
    inicio = fin
    while True:
        while inicio < len(bruto) and bruto[inicio] in _RELLENO:
            inicio += 1
        if inicio < len(bruto):
            break
        bloque = archivo.read(_BLOQUE)
        if not bloque:
            break
        bruto += bloque
    try:
        raiz = ET.fromstring(bruto[:fin])
    except ET.ParseError as error:
        raise ValueError("no es un QVD: la cabecera XML no se puede leer") from error
    if raiz.tag != "QvdTableHeader":
        raise ValueError("no es un QVD: la cabecera no es <QvdTableHeader>")
    campos = tuple(
        QvdField(
            name=_texto(campo, "FieldName"),
            bit_offset=_entero(campo, "BitOffset"),
            bit_width=_entero(campo, "BitWidth"),
            bias=_entero(campo, "Bias"),
            offset=_entero(campo, "Offset"),
            length=_entero(campo, "Length"),
        )
        for campo in raiz.findall("Fields/QvdFieldHeader")
    )
    return QvdHeader(
        table=_texto(raiz, "TableName"),
        records=_entero(raiz, "NoOfRecords"),
        record_size=_entero(raiz, "RecordByteSize"),
        table_offset=_entero(raiz, "Offset"),
        fields=campos,
        data_start=inicio,
    )


def header(path: str | Path) -> QvdHeader:
    """Cabecera del QVD: nombre de tabla, nº de registros, tamaño de registro y campos."""
    with Path(path).open("rb") as archivo:
        return _cabecera(archivo)


def _simbolos(bloque: bytes) -> list[object]:
    """Decodifica la tabla de símbolos de un campo: cada uno empieza por un byte de tipo."""
    valores: list[object] = []
    pos = 0
    while pos < len(bloque):
        tipo = bloque[pos]
        pos += 1
        if tipo == 1:
            valores.append(struct.unpack_from("<i", _acotado(bloque, pos, 4))[0])
            pos += 4
        elif tipo == 2:
            valores.append(struct.unpack_from("<d", _acotado(bloque, pos, 8))[0])
            pos += 8
        elif tipo in (4, 5, 6):
            if tipo == 5:
                _acotado(bloque, pos, 4)
                pos += 4
            elif tipo == 6:
                _acotado(bloque, pos, 8)
                pos += 8
            fin = bloque.find(b"\0", pos)
            if fin < 0:
                raise ValueError("símbolo QVD sin terminador")
            valores.append(bloque[pos:fin].decode("utf-8"))
            pos = fin + 1
        else:
            raise ValueError(f"tipo de símbolo QVD desconocido: {tipo}")
    return valores


def _acotado(bloque: bytes, pos: int, n: int) -> bytes:
    if pos + n > len(bloque):
        raise ValueError("símbolos QVD truncados")
    return bloque[pos : pos + n]


def _indice(registro: int, campo: QvdField) -> int | None:
    """Índice del símbolo del campo en un registro; `None` si es negativo (valor nulo)."""
    if campo.bit_width == 0:
        indice = campo.bias
    else:
        indice = ((registro >> campo.bit_offset) & ((1 << campo.bit_width) - 1)) + campo.bias
    return indice if indice >= 0 else None


def read(path: str | Path, limit: int | None = None) -> tuple[list[str], list[list[object]]]:
    """Columnas y filas del QVD. `limit` corta a las primeras N filas (las que lee del disco)."""
    if limit is not None and limit < 0:
        raise ValueError("limit no puede ser negativo")
    with Path(path).open("rb") as archivo:
        cabecera = _cabecera(archivo)
        simbolos: list[list[object]] = []
        for campo in cabecera.fields:
            archivo.seek(cabecera.data_start + campo.offset)
            simbolos.append(_simbolos(_leer_exacto(archivo, campo.length)))
        total = cabecera.records if limit is None else min(limit, cabecera.records)
        archivo.seek(cabecera.data_start + cabecera.table_offset)
        tabla = _leer_exacto(archivo, total * cabecera.record_size)
    filas: list[list[object]] = []
    tamano = cabecera.record_size
    for r in range(total):
        registro = int.from_bytes(tabla[r * tamano : (r + 1) * tamano], "little")
        fila: list[object] = []
        for campo, valores in zip(cabecera.fields, simbolos, strict=True):
            indice = _indice(registro, campo)
            if indice is None:
                fila.append(None)
            elif indice < len(valores):
                fila.append(valores[indice])
            else:
                raise ValueError(f"índice {indice} fuera de los símbolos de `{campo.name}`")
        filas.append(fila)
    return [campo.name for campo in cabecera.fields], filas
