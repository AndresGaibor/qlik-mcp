import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from emulator import datafiles  # noqa: E402
from emulator.bridge import BridgeError  # noqa: E402

CONEXION = "a" * 24
UUID = "11111111-2222-3333-4444-555555555555"


class FakeTenant:
    """Dobles de `Bridge` para lectura y descarga: registra las peticiones."""

    def __init__(self, respuestas=None):
        self.respuestas = respuestas or {}
        self.llamadas = []
        self.descargas = []

    def get(self, path, query=None):
        self.llamadas.append((path, query))
        return self.respuestas.get(path, [])

    def download(self, path, dest, query=None):
        self.descargas.append((path, dest))
        with open(dest, "wb") as archivo:
            archivo.write(b"contenido")


def _meta(nombre="ventas.csv", tamano=10, identificador=UUID):
    return {"id": identificador, "name": nombre, "size": tamano}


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


def test_descargar_sin_ruta_medida_pide_la_pestaña_y_no_llama_al_tenant(tmp_path):
    tenant = FakeTenant()

    with pytest.raises(datafiles.NecesitaNavegador, match="pestaña de Qlik Cloud"):
        datafiles.download(tenant, _meta(), tmp_path)

    assert tenant.descargas == []


def test_tamano_sobre_el_maximo_falla_antes_de_cualquier_peticion(tmp_path, monkeypatch):
    monkeypatch.setattr(datafiles, "MAX_MB", 1)
    tenant = FakeTenant()

    with pytest.raises(BridgeError, match="supera el máximo"):
        datafiles.download(tenant, _meta(tamano=2 * 1024 * 1024), tmp_path)

    assert tenant.descargas == []


def test_con_ruta_medida_descarga_al_directorio_con_el_nombre_saneado(tmp_path, monkeypatch):
    # Ruta de prueba: solo verifica el mecanismo (formato de la ruta y destino), no una ruta medida.
    monkeypatch.setattr(datafiles, "DOWNLOAD_NEEDS_BROWSER", False)
    monkeypatch.setattr(datafiles, "DOWNLOAD_ROUTE", "v1/data-files/{id}/content")
    tenant = FakeTenant()

    destino = datafiles.download(tenant, _meta(nombre="../../x.qvd"), tmp_path)

    assert destino == tmp_path / "x.qvd"
    assert destino.read_bytes() == b"contenido"
    assert tenant.descargas == [(f"v1/data-files/{UUID}/content", str(destino))]


def test_nombre_que_se_queda_sin_caracteres_utiles_falla(tmp_path, monkeypatch):
    monkeypatch.setattr(datafiles, "DOWNLOAD_NEEDS_BROWSER", False)
    monkeypatch.setattr(datafiles, "DOWNLOAD_ROUTE", "v1/data-files/{id}/content")

    with pytest.raises(BridgeError, match="no utilizable"):
        datafiles.download(FakeTenant(), _meta(nombre=".."), tmp_path)
