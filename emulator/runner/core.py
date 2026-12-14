"""Piezas comunes de la ejecucion: contexto de DuckDB, literales y el error de soporte."""
from __future__ import annotations

import duckdb

BS = chr(92)


q = lambda c: '"' + str(c).replace('"', '""') + '"'


lit = lambda s: "'" + str(s).replace("'", "''") + "'"


class Unsupported(Exception):
    pass


class Ctx:
    def __init__(self, data_dir: str, out_dir: str, connections: dict | None = None,
                 s3: dict | None = None) -> None:
        self.con = duckdb.connect()
        self.data_dir = data_dir
        self.out_dir = out_dir
        self.connections: dict = {} if connections is None else connections
        self.s3 = s3
        self.n = 0
        self.attached: set[str] = set()
        self.report: list[dict] = []
        self.locale = ""  # collationLocale del flujo; de el salen los SET de formato de fecha del script de Qlik
        self.subflows: list = []  # subflows del .dfw, para resolver los nodos `subflow` (los rellena `run`)
        self.fixed_decimals: dict[str, int] = {}  # columna -> decimales fijos al escribir (ROUND/CEIL/FLOOR con precision > 0)
        self.converted_dates: dict[str, str] = {}  # columna -> 'date' | 'timestamp' (salida de CONVERT_TO_DATE / CONVERT_TO_TIMESTAMP)
        if s3:  # {"endpoint","key","secret"} -> MinIO/S3 real
            self.con.execute("INSTALL httpfs; LOAD httpfs")
            self.con.execute(f"SET s3_endpoint={lit(s3['endpoint'])}; SET s3_access_key_id={lit(s3['key'])}; "
                             f"SET s3_secret_access_key={lit(s3['secret'])}; SET s3_use_ssl=false; SET s3_url_style='path'")

    def view(self, sql: str) -> str:
        self.n += 1
        name = f"v{self.n}"
        self.con.execute(f"CREATE VIEW {name} AS {sql}")
        return name

    def cols(self, v: str) -> list[str]:
        return [r[0] for r in self.con.execute(f"DESCRIBE SELECT * FROM {v}").fetchall()]


_NUM_RE = r"^[+-]?(DIGITS+|DIGITS{1,3}(,DIGITS{3})+)([.]DIGITS+)?$".replace("DIGITS", BS + "d")
