import csv
import json
import re
from types import SimpleNamespace

import duckdb
import pytest

from emulator import datafiles
from emulator.bridge import BridgeError

CONEXION = "a" * 24
SB = "0" * 24
APP = "c" * 24
UUID = "11111111-2222-3333-4444-555555555555"
ESPACIO = "Entrenamiento Dataflow"


class FakeTenant:
    """Doble de `Bridge` para `resolve` y `upload`: registra las peticiones."""

    def __init__(self, respuestas=None):
        self.respuestas = respuestas or {}
        self.llamadas = []
        self.subidas = []

    def get(self, path, query=None):
        self.llamadas.append((path, query))
        return self.respuestas.get(path, [])

    def upload_datafile(self, local_path, name, connection_id, space_id, file_id=""):
        self.subidas.append((local_path, name, connection_id, space_id, file_id))
        return {"id": UUID, "name": name}


class FakeRemote:
    """Doble de `Remote`: un espacio de pruebas con nombre y una app auxiliar ya creada."""

    def __init__(self, app_existente=True):
        self.app_existente = app_existente
        self.creadas = []
        self.llamadas = []

    def spaces(self):
        return [{"id": SB, "name": ESPACIO}]

    def space_id(self, ref):
        return SB if ref in ("", SB, ESPACIO) else ref

    def find_app(self, name):
        if not self.app_existente:
            raise BridgeError("no hay ninguna app llamada emu_dl_export")
        return SimpleNamespace(app_id=APP, name=name)

    def create_app(self, name, space_id):
        self.creadas.append((name, space_id))
        return APP

    def datafiles_connection(self, space_id):
        self.llamadas.append(space_id)
        return CONEXION


class FakeEngine:
    """Doble del `Bridge` del motor: guarda el script y responde `app tables` y `app eval` por páginas."""

    def __init__(self, campos, filas, ok=True):
        self.campos = campos
        self.filas = filas  # lista de (numero_de_fila, [valores]); None = nulo
        self.ok = ok
        self.scripts = []
        self.paginas = []

    def script_set(self, app, script):
        self.scripts.append((app, script))

    def cli_read(self, args):
        if args[:2] == ["app", "tables"]:
            campos = ", ".join(["__rowno", *self.campos, "__page"])
            return f"dfemu_export    {len(self.filas)}    1 KB    {campos}\n"
        pagina = int(args[args.index("is") + 1])
        self.paginas.append(pagina)
        tam = datafiles.PAGE_ROWS
        filas = [f for f in self.filas if (f[0] - 1) // tam + 1 == pagina]
        solicitados = [arg.removeprefix("Only([").removesuffix("])")
                       for arg in args if arg.startswith("Only([") and arg.endswith("])")]
        matriz = []
        for numero, valores in reversed(filas):
            por_campo = dict(zip(self.campos, valores, strict=True))
            matriz.append([{"qText": str(numero)}, *[
                {"qText": "-" if por_campo[campo] is None else por_campo[campo]} for campo in solicitados
            ]])
        return json.dumps([{"qMatrix": matriz}])


def _reload_ok(monkeypatch, ok=True):
    monkeypatch.setattr(datafiles.reload, "run", lambda bridge, app, timeout=300, **kw: {"ok": ok, "state": "x"})


def _meta(nombre="ventas.csv", tamano=10, identificador=UUID, carpeta="/"):
    return {"id": identificador, "name": nombre, "size": tamano, "folderPath": carpeta}


def test_resolve_por_id_pide_el_archivo_directamente():
    tenant = FakeTenant({f"v1/data-files/{UUID}": {"id": UUID, "name": "ventas.csv"}})

    meta = datafiles.resolve(tenant, CONEXION, UUID)

    assert meta["name"] == "ventas.csv"
    assert tenant.llamadas == [(f"v1/data-files/{UUID}", None)]


def test_resolve_por_nombre_filtra_por_conexion_y_nombre_exacto():
    listado = [
        {"id": UUID, "name": "ventas.csv", "folderPath": "/"},
        {"id": "x", "name": "ventas.csv.bak", "folderPath": "/"},
    ]
    tenant = FakeTenant({"v1/data-files": listado})

    meta = datafiles.resolve(tenant, CONEXION, "ventas.csv")

    assert meta["id"] == UUID
    assert tenant.llamadas == [("v1/data-files", {"connectionId": CONEXION, "name": "ventas.csv"})]


def test_resolve_por_nombre_con_dos_coincidencias_lista_los_candidatos():
    listado = [
        {"id": "1" * 8, "name": "datos.csv", "folderPath": "/a/"},
        {"id": "2" * 8, "name": "datos.csv", "folderPath": "/b/"},
    ]
    tenant = FakeTenant({"v1/data-files": listado})

    with pytest.raises(BridgeError, match="2 archivos") as error:
        datafiles.resolve(tenant, CONEXION, "datos.csv")

    assert "/a/datos.csv id=" in str(error.value)
    assert "/b/datos.csv id=" in str(error.value)


def test_resolve_sin_coincidencias_falla():
    tenant = FakeTenant({"v1/data-files": []})

    with pytest.raises(BridgeError, match=r"no hay ningún archivo llamado `falta\.csv`"):
        datafiles.resolve(tenant, CONEXION, "falta.csv")


def test_upload_sin_overwrite_no_reemplaza_un_archivo_existente(tmp_path):
    local = tmp_path / "ventas.csv"
    local.write_text("a\n1\n", encoding="utf-8")
    existente = {"id": "9" * 24, "name": "ventas.csv", "folderPath": "/"}
    tenant = FakeTenant({"v1/data-files": [existente]})

    with pytest.raises(ValueError, match=re.escape("ya existe `ventas.csv`; repite con overwrite=true")):
        datafiles.upload(tenant, FakeRemote(), local, "ventas.csv", SB)

    assert tenant.subidas == []


def test_upload_con_overwrite_actualiza_el_archivo_existente(tmp_path):
    local = tmp_path / "ventas.csv"
    local.write_text("a\n1\n", encoding="utf-8")
    existente = {"id": "9" * 24, "name": "ventas.csv", "folderPath": "/"}
    tenant = FakeTenant({"v1/data-files": [existente]})

    meta = datafiles.upload(tenant, FakeRemote(), local, "ventas.csv", SB, overwrite=True)

    assert tenant.subidas == [(str(local), "ventas.csv", CONEXION, SB, "9" * 24)]
    assert meta["name"] == "ventas.csv"


def test_upload_nuevo_pasa_file_id_vacio(tmp_path):
    local = tmp_path / "ventas.csv"
    local.write_text("a\n1\n", encoding="utf-8")
    tenant = FakeTenant({"v1/data-files": []})

    datafiles.upload(tenant, FakeRemote(), local, "emu_ventas.csv", SB)

    assert tenant.subidas == [(str(local), "emu_ventas.csv", CONEXION, SB, "")]


def test_tamano_sobre_el_maximo_falla_antes_de_cualquier_peticion(tmp_path, monkeypatch):
    monkeypatch.setattr(datafiles, "MAX_MB", 1)
    remote = FakeRemote()

    with pytest.raises(BridgeError, match="supera el máximo"):
        datafiles.download(FakeEngine([], []), remote, _meta(tamano=2 * 1024 * 1024), tmp_path)

    assert remote.llamadas == [] and remote.creadas == []


def test_script_de_lib_carga_con_recno_y_limita_filas():
    script = datafiles._script({"lib": "lib://Entrenamiento Dataflow:DataFiles/x.csv"}, 50)

    assert "[dfemu_src]: LOAD *, RecNo() AS __rowno FROM [lib://Entrenamiento Dataflow:DataFiles/x.csv] (" in script
    assert "WHERE __rowno <= 50;" in script
    assert "Ceil(__rowno / 500) AS __page" in script


def test_sql_export_numbers_rows_after_materializing_odbc_result():
    script = datafiles._script({"sql": "SELECT 1 AS n", "connection": "S:Impala"}, 10)

    assert "[dfemu_raw]: SQL SELECT 1 AS n;" in script
    assert "[dfemu_src]: LOAD *, RowNo() AS __rowno RESIDENT dfemu_raw;" in script
    assert "DROP TABLE dfemu_raw;" in script


def test_script_sql_exige_conexion_sin_comillas_y_una_sola_fuente():
    with pytest.raises(ValueError, match="no válidas"):
        datafiles._script({"sql": "SELECT 1", "connection": "a'b"}, 10)
    with pytest.raises(ValueError, match="no ambos ni ninguno"):
        datafiles._script({"lib": "lib://E:DataFiles/x.csv", "sql": "SELECT 1", "connection": "c"}, 10)


def test_engine_export_csv_lee_las_paginas_en_orden_de_fila(tmp_path, monkeypatch):
    monkeypatch.setattr(datafiles, "PAGE_ROWS", 2)
    _reload_ok(monkeypatch)
    motor = FakeEngine(["ciudad", "monto"], [(1, ["Quito", "10"]), (2, ["Guayaquil", None]), (3, ["Cuenca", "30"])])
    dest = tmp_path / "salida.csv"

    res = datafiles.engine_export(motor, FakeRemote(), {"lib": "lib://E:DataFiles/x.csv"}, dest)

    assert res.rows == 3 and res.columns == ["ciudad", "monto"]
    assert motor.paginas == [1, 2]
    with dest.open(encoding="utf-8", newline="") as f:
        assert list(csv.reader(f)) == [["ciudad", "monto"], ["Quito", "10"], ["Guayaquil", ""], ["Cuenca", "30"]]


class FakeTruncatedEngine(FakeEngine):
    def cli_read(self, args):
        output = super().cli_read(args)
        if args[:2] != ["app", "tables"] and sum(arg.startswith("Only([") for arg in args) > 2:
            result = json.loads(output)
            result[0]["qMatrix"] = result[0]["qMatrix"][:-1]
            return json.dumps(result)
        return output


def test_export_reintenta_matrices_anchas_por_bloques_de_columnas(monkeypatch):
    monkeypatch.setattr(datafiles, "PAGE_ROWS", 3)
    motor = FakeTruncatedEngine(
        ["a", "b", "c", "d"],
        [(1, ["a1", "b1", "c1", "d1"]), (2, ["a2", "b2", "c2", "d2"]),
         (3, ["a3", "b3", "c3", "d3"])],
    )

    registros = datafiles._leer_paginas(motor, APP, motor.campos, len(motor.filas))

    assert registros == {
        1: ["a1", "b1", "c1", "d1"],
        2: ["a2", "b2", "c2", "d2"],
        3: ["a3", "b3", "c3", "d3"],
    }
    assert motor.paginas == [1, 1, 1]


def test_engine_export_parquet_tiene_las_mismas_filas_que_el_motor(tmp_path, monkeypatch):
    monkeypatch.setattr(datafiles, "PAGE_ROWS", 2)
    _reload_ok(monkeypatch)
    motor = FakeEngine(["ciudad", "monto"], [(1, ["Quito", "10"]), (2, ["Guayaquil", "20"]), (3, ["Cuenca", "30"])])
    dest = tmp_path / "salida.parquet"

    datafiles.engine_export(motor, FakeRemote(), {"lib": "lib://E:DataFiles/x.csv"}, dest)

    with duckdb.connect() as con:
        filas = con.execute("SELECT ciudad, monto FROM read_parquet(?) ORDER BY ciudad", [str(dest)]).fetchall()
    assert filas == [("Cuenca", "30"), ("Guayaquil", "20"), ("Quito", "10")]
    assert not (tmp_path / "salida.parquet.csv.tmp").exists()


def test_engine_export_limita_filas_y_no_supera_el_tope(tmp_path, monkeypatch):
    monkeypatch.setattr(datafiles, "PAGE_ROWS", 2)
    monkeypatch.setattr(datafiles, "MAX_ROWS", 5)
    _reload_ok(monkeypatch)
    motor = FakeEngine(["ciudad"], [(1, ["Quito"])])

    datafiles.engine_export(motor, FakeRemote(), {"lib": "lib://E:DataFiles/x.csv"}, tmp_path / "s.csv", max_rows=100)

    assert "WHERE __rowno <= 5;" in motor.scripts[0][1]


def test_engine_export_recarga_fallida_no_escribe(tmp_path, monkeypatch):
    _reload_ok(monkeypatch, ok=False)
    dest = tmp_path / "s.csv"

    with pytest.raises(BridgeError, match="la exportación no terminó bien"):
        datafiles.engine_export(FakeEngine(["a"], []), FakeRemote(), {"lib": "lib://E:DataFiles/x.csv"}, dest)

    assert not dest.exists()


def test_engine_export_crea_la_app_auxiliar_si_no_existe(tmp_path, monkeypatch):
    _reload_ok(monkeypatch)
    remote = FakeRemote(app_existente=False)

    datafiles.engine_export(FakeEngine(["a"], [(1, ["x"])]), remote, {"lib": "lib://E:DataFiles/x.csv"}, tmp_path / "s.csv")

    assert remote.creadas == [(datafiles.EXPORT_APP, SB)]


def test_download_usa_el_nombre_del_espacio_y_la_carpeta_del_archivo(tmp_path, monkeypatch):
    _reload_ok(monkeypatch)
    motor = FakeEngine(["a"], [(1, ["x"])])

    res = datafiles.download(motor, FakeRemote(), _meta(nombre="ventas.csv", carpeta="/a/b/"), tmp_path, "csv", SB)

    assert res.path == tmp_path / "ventas.csv"
    assert "lib://Entrenamiento Dataflow:DataFiles/a/b/ventas.csv" in motor.scripts[0][1]


def test_download_nombre_que_se_queda_sin_caracteres_utiles_falla(tmp_path, monkeypatch):
    _reload_ok(monkeypatch)

    with pytest.raises(BridgeError, match="no utilizable"):
        datafiles.download(FakeEngine(["a"], []), FakeRemote(), _meta(nombre=".."), tmp_path)
