"""Perfil agregado de programas SAS .cpf sin revelar rutas, etiquetas, nombres ni codigo.

Uso: python scripts/sas_perfil.py RUTA [RUTA ...] [--json out/sas_perfil.json]
Las rutas pueden ser ZIP o directorios. El JSON opcional contiene solo conteos agregados.
"""
from __future__ import annotations

import argparse
import json
import re
import statistics
import sys
import zipfile
from collections import Counter
from collections.abc import Iterator
from pathlib import Path
from typing import TypedDict

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from emulator.console import utf8_stdout  # noqa: E402


class EstadisticasPasos(TypedDict):
    media: float
    mediana: float
    maximo: int


class ConteoPatron(TypedDict):
    flujos: int
    ocurrencias: int
    escenario: str


class Perfil(TypedDict):
    flujos: int
    ilegibles: int
    vacios: int
    pasos_por_tipo: dict[str, int]
    pasos: EstadisticasPasos
    patrones: dict[str, ConteoPatron]
    motores: dict[str, int]


MOTORES = ("impala", "odbc", "meta", "oracle", "teradata", "hadoop", "base", "xlsx", "postgres", "sqlsvr")
PATRONES: dict[str, tuple[str, str]] = {
    "proc sql": (r"\bproc\s+sql\b", "todos los de Impala"),
    "connect to impala": (r"\bconnect\s+to\s+impala\b", "todos los de Impala"),
    "macro_var": (r"&\w+", "ultima_ingesta, parametros_usuario"),
    "%let": (r"%let\b", "ultima_ingesta, parametros_usuario"),
    "call symput": (r"call\s+symputx?", "ultima_ingesta, parametros_usuario"),
    "select into": (r"\binto\s*:\w+", "ultima_ingesta, parametros_usuario"),
    "drop table": (r"\bdrop\s+table\b", "ctas_pushdown, cadena_fallo"),
    "ctas parquet": (r"create\s+table\s+[\w.&]+\s+stored\s+as\s+parquet", "ctas_pushdown, cadena_fallo"),
    "compute stats": (r"compute\s+stats", "ctas_pushdown"),
    "partitioned": (r"\bpartitioned\s+by\b", "ctas_pushdown"),
    "today": (r"\b(today|date)\(\)", "fechas_macro"),
    "intnx": (r"\bintnx\(", "fechas_macro"),
    "intck": (r"\bintck\(", "fechas_macro"),
    "left join": (r"\bleft\s+(outer\s+)?join\b", "join_duplicados, lista_in"),
    "inner join": (r"\binner\s+join\b", "join_duplicados, lista_in"),
    "full join": (r"\bfull\s+(outer\s+)?join\b", "sin escenario: requiere validacion especifica"),
    "nodupkey": (r"nodupkey", "join_duplicados"),
    "case when": (r"\bcase\s+when\b", "case_when"),
    "coalesce": (r"\bcoalesce\s*\(", "case_when"),
    "put(": (r"\bput\(", "case_when"),
    "input(": (r"\binput\(", "case_when"),
    "union": (r"\bunion\b", "union_esquemas"),
    "proc export": (r"\bproc\s+export\b", "archivo_sftp, excel_usuario"),
    "proc import": (r"\bproc\s+import\b", "archivo_sftp, excel_usuario"),
    "dbms=csv": (r"dbms\s*=\s*(csv|dlm)", "archivo_sftp"),
    "dbms=xlsx": (r"dbms\s*=\s*xlsx", "excel_usuario"),
    "infile": (r"\binfile\b", "archivo_sftp"),
    "%include": (r"%include\b", "include_compartido"),
    "proc transpose": (r"\bproc\s+transpose\b", "transpose"),
    "insert into": (r"\binsert\s+into\b", "texto_especial, volumen"),
    "email": (r"filename\s+\w+\s+email", "sin escenario: Send Mail no medido"),
    "x cmd": (r"^\s*x\s+[\"']", "sin escenario: Qlik Cloud no ejecuta shell"),
    "rsubmit": (r"\brsubmit\b", "sin escenario: Qlik Cloud no tiene grid SAS"),
    "proc sort": (r"\bproc\s+sort\b", "sin escenario: requiere equivalencia por caso"),
    "data step": (r"^\s*data\s+[\w.&]+", "sin escenario: requiere equivalencia por caso"),
}


def _miembros(ruta: Path) -> Iterator[bytes]:
    if ruta.is_dir():
        for archivo in ruta.rglob("*.cpf"):
            yield archivo.read_bytes()
    elif ruta.suffix.lower() == ".zip":
        with zipfile.ZipFile(ruta) as archivo_zip:
            for miembro in archivo_zip.infolist():
                if not miembro.is_dir() and miembro.filename.lower().endswith(".cpf"):
                    yield archivo_zip.read(miembro)
    elif ruta.suffix.lower() == ".cpf":
        yield ruta.read_bytes()


def _pasos(documento: object) -> Iterator[dict[str, object]]:
    if not isinstance(documento, dict):
        return
    pasos = documento.get("steps")
    if not isinstance(pasos, list):
        return
    for paso in pasos:
        if not isinstance(paso, dict):
            continue
        yield paso
        yield from _pasos(paso)


def perfilar(rutas: list[Path]) -> Perfil:
    total = ilegibles = vacios = 0
    pasos_por_tipo: Counter[str] = Counter()
    pasos_por_flujo: list[int] = []
    ocurrencias: Counter[str] = Counter()
    flujos_con_patron: Counter[str] = Counter()
    motores: Counter[str] = Counter()
    patron_compilado = {nombre: re.compile(regex, re.IGNORECASE | re.MULTILINE)
                        for nombre, (regex, _) in PATRONES.items()}
    motor_permitido = set(MOTORES)
    for ruta in rutas:
        for contenido in _miembros(ruta):
            total += 1
            if not contenido:
                vacios += 1
                continue
            try:
                documento = json.loads(contenido.decode("utf-8", errors="replace"))
            except (json.JSONDecodeError, UnicodeError):
                ilegibles += 1
                continue
            pasos = list(_pasos(documento))
            pasos_por_flujo.append(len(pasos))
            codigo: list[str] = []
            for paso in pasos:
                tipo = paso.get("type")
                pasos_por_tipo[str(tipo or "sin tipo")] += 1
                texto = paso.get("code")
                parametros = paso.get("parameters")
                if not isinstance(texto, str) and isinstance(parametros, dict):
                    texto = parametros.get("code")
                if isinstance(texto, str):
                    codigo.append(texto)
            texto_flujo = "\n".join(codigo)
            for nombre, regex in patron_compilado.items():
                encontrados = len(regex.findall(texto_flujo))
                ocurrencias[nombre] += encontrados
                if encontrados:
                    flujos_con_patron[nombre] += 1
            for motor in re.findall(r"\blibname\s+\w+\s+(\w+)", texto_flujo, re.IGNORECASE):
                clave = motor.lower()
                motores[clave if clave in motor_permitido else "otro"] += 1
            for motor in re.findall(r"\bconnect\s+to\s+(\w+)", texto_flujo, re.IGNORECASE):
                clave = motor.lower()
                motores[clave if clave in motor_permitido else "otro"] += 1

    media = statistics.mean(pasos_por_flujo) if pasos_por_flujo else 0
    mediana = statistics.median(pasos_por_flujo) if pasos_por_flujo else 0
    maximo = max(pasos_por_flujo, default=0)
    return {
        "flujos": total,
        "ilegibles": ilegibles,
        "vacios": vacios,
        "pasos_por_tipo": dict(sorted(pasos_por_tipo.items())),
        "pasos": {"media": media, "mediana": mediana, "maximo": maximo},
        "patrones": {nombre: {"flujos": flujos_con_patron[nombre], "ocurrencias": ocurrencias[nombre],
                              "escenario": PATRONES[nombre][1]} for nombre in PATRONES},
        "motores": {nombre: motores[nombre] for nombre in (*MOTORES, "otro")},
    }


def _markdown(resultado: Perfil) -> str:
    pasos = resultado["pasos"]
    lineas = [
        "# Perfil agregado del corpus SAS",
        "",
        f"Flujos: {resultado['flujos']} · ilegibles: {resultado['ilegibles']} · vacíos: {resultado['vacios']}",
        f"Pasos por flujo: media {pasos['media']:.2f} · mediana {pasos['mediana']:.1f} · máximo {pasos['maximo']}",
        "",
        "## Pasos",
        "",
        "| Tipo | Pasos |",
        "|---|---:|",
    ]
    lineas.extend(f"| {tipo} | {cuenta} |" for tipo, cuenta in resultado["pasos_por_tipo"].items())
    lineas += ["", "## Patrones", "", "| Patrón | Flujos | Ocurrencias | Escenario |", "|---|---:|---:|---|"]
    lineas.extend(f"| {nombre} | {dato['flujos']} | {dato['ocurrencias']} | {dato['escenario']} |"
                  for nombre, dato in resultado["patrones"].items())
    lineas += ["", "## Motores LIBNAME / CONNECT", "", "| Motor | Ocurrencias |", "|---|---:|"]
    lineas.extend(f"| {nombre} | {cuenta} |" for nombre, cuenta in resultado["motores"].items())
    return "\n".join(lineas) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("rutas", nargs="+", type=Path)
    parser.add_argument("--json", dest="salida_json", type=Path)
    args = parser.parse_args(argv)
    if any(not ruta.exists() for ruta in args.rutas):
        parser.error("una ruta no existe")
    try:
        resultado = perfilar(args.rutas)
    except (OSError, zipfile.BadZipFile):
        parser.error("no se pudo leer una entrada")
    utf8_stdout()
    print(_markdown(resultado), end="")
    if args.salida_json:
        args.salida_json.parent.mkdir(parents=True, exist_ok=True)
        args.salida_json.write_text(json.dumps(resultado, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
