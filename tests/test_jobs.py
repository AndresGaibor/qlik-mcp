"""Lotes en segundo plano: validación, fallos, reintentos, parada, cancelación y persistencia.

Sin tenant: el servidor es un doble con `call`, y las herramientas son reales del REGISTRY
(`dfemu_guide` de lectura, `dfemu_app_reload` de ejecución, que exige `confirm`).
"""

from __future__ import annotations

import json
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from emulator import jobs, mcp


def ok(texto: str = "ok") -> dict[str, Any]:
    return {"content": [{"type": "text", "text": texto}]}


def fallo(texto: str = "boom") -> dict[str, Any]:
    return {"content": [{"type": "text", "text": texto}], "isError": True}


class Fake:
    """Servidor de mentira: registra las herramientas llamadas y responde con `respuesta`."""

    def __init__(self, respuesta: Callable[[str, dict[str, Any]], dict[str, Any]] | None = None) -> None:
        self.llamadas: list[str] = []
        self.respuesta = respuesta or (lambda _n, _a: ok())

    def call(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        self.llamadas.append(name)
        return self.respuesta(name, args)


def lote(n: int, mode: str = "overview") -> list[dict[str, Any]]:
    return [{"tool": "dfemu_guide", "args": {"mode": mode}} for _ in range(n)]


def job_id(texto: str) -> str:
    return texto.split(":", 1)[0]


def arrancar(jb: jobs.Jobs, calls: list[dict[str, Any]], **kw: Any) -> str:
    job = job_id(jb.start(calls, pause_ms=0, **kw))
    jb.wait(job, timeout=10)
    return job


def meta(state_dir: Path, job: str) -> dict[str, Any]:
    return json.loads((state_dir / "jobs" / f"{job}.json").read_text(encoding="utf-8"))


def resultados(state_dir: Path, job: str) -> list[dict[str, Any]]:
    filas = (state_dir / "jobs" / f"{job}.jsonl").read_text(encoding="utf-8").splitlines()
    return [json.loads(f) for f in filas if f.strip()]


def fabrica(servidor: Fake) -> Callable[[], Fake]:
    return lambda: servidor


# ----- validación: nada se ejecuta ni se escribe si algo no cuadra -----


def test_lote_vacio_o_demasiado_grande_se_rechaza(tmp_path: Path) -> None:
    jb = jobs.Jobs(tmp_path, fabrica(Fake()))
    with pytest.raises(ValueError, match="entre 1 y 5000"):
        jb.start([])
    with pytest.raises(ValueError, match="entre 1 y 5000"):
        jb.start(lote(jobs.MAX_CALLS + 1))
    assert not (tmp_path / "jobs").exists()


def test_error_de_validacion_lista_los_indices_y_no_crea_nada(tmp_path: Path) -> None:
    servidor = Fake()
    jb = jobs.Jobs(tmp_path, fabrica(servidor))
    calls = [
        {"tool": "dfemu_guide", "args": {}},
        {"tool": "dfemu_app_reload", "args": {"app": "emu_x"}},  # execute sin confirm
        {"tool": "dfemu_no_existe", "args": {}},
    ]
    with pytest.raises(ValueError) as err:
        jb.start(calls)
    texto = str(err.value)
    assert "#2" in texto and "confirm" in texto
    assert "#3" in texto and "desconocida" in texto
    assert "#1" not in texto
    assert servidor.llamadas == []
    assert not (tmp_path / "jobs").exists()


def test_confirm_true_permite_una_llamada_de_ejecucion(tmp_path: Path) -> None:
    jb = jobs.Jobs(tmp_path, fabrica(Fake()))
    calls = [{"tool": "dfemu_app_reload", "args": {"app": "emu_x", "confirm": True}}]
    job = arrancar(jb, calls)
    assert meta(tmp_path, job)["state"] == "done"


@pytest.mark.parametrize("tool", ["dfemu_batch_start", "dfemu_batch_retry"])
def test_no_se_anidan_lotes(tmp_path: Path, tool: str) -> None:
    jb = jobs.Jobs(tmp_path, fabrica(Fake()))
    with pytest.raises(ValueError, match="no se anidan lotes"):
        jb.start([{"tool": tool, "args": {"job": "j-x"}}])


def test_herramienta_de_interfaz_no_va_en_lotes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(mcp.REGISTRY, "dfemu_ui", ("ui", "interfaz", {"type": "object", "properties": {}}, "ui"))
    jb = jobs.Jobs(tmp_path, fabrica(Fake()))
    with pytest.raises(ValueError, match="la interfaz no va en lotes"):
        jb.start([{"tool": "dfemu_ui", "args": {}}])


def test_argumentos_desconocidos_y_pausa_fuera_de_rango_se_rechazan(tmp_path: Path) -> None:
    jb = jobs.Jobs(tmp_path, fabrica(Fake()))
    with pytest.raises(ValueError, match="argumentos no admitidos"):
        jb.start([{"tool": "dfemu_guide", "args": {"modo": "x"}}])
    with pytest.raises(ValueError, match="pause_ms"):
        jb.start(lote(1), pause_ms=-1)


def test_llamada_mal_formada_se_rechaza(tmp_path: Path) -> None:
    jb = jobs.Jobs(tmp_path, fabrica(Fake()))
    with pytest.raises(ValueError, match="objeto"):
        jb.start(["dfemu_guide"])
    with pytest.raises(ValueError, match="falta `tool`"):
        jb.start([{"args": {}}])


# ----- ejecución: fallos, reintentos y parada -----


def test_fallo_cuenta_y_el_reintento_solo_rehace_lo_fallido(tmp_path: Path) -> None:
    servidor = Fake(lambda _n, a: fallo("no") if a["mode"] == "malo" else ok())
    jb = jobs.Jobs(tmp_path, fabrica(servidor))
    calls = [{"tool": "dfemu_guide", "args": {"mode": m}} for m in ("bien", "malo", "bien")]
    job = arrancar(jb, calls)

    m = meta(tmp_path, job)
    assert (m["total"], m["done"], m["ok"], m["failed"], m["state"]) == (3, 3, 2, 1, "done")
    assert [r["ok"] for r in resultados(tmp_path, job)] == [True, False, True]

    texto = jb.retry(job)
    nuevo = job_id(texto)
    jb.wait(nuevo, timeout=10)
    assert nuevo != job
    assert meta(tmp_path, nuevo)["total"] == 1
    assert meta(tmp_path, nuevo)["retry_of"] == job
    assert [r["i"] for r in resultados(tmp_path, nuevo)] == [1]


def test_reintento_sin_pendientes_no_crea_lote(tmp_path: Path) -> None:
    jb = jobs.Jobs(tmp_path, fabrica(Fake()))
    job = arrancar(jb, lote(2))
    assert "nada que reintentar" in jb.retry(job)
    assert len(list((tmp_path / "jobs").glob("j-*.json"))) == 1


def test_stop_on_error_para_y_el_reintento_recoge_lo_no_ejecutado(tmp_path: Path) -> None:
    servidor = Fake(lambda _n, a: fallo() if a["mode"] == "malo" else ok())
    jb = jobs.Jobs(tmp_path, fabrica(servidor))
    calls = [{"tool": "dfemu_guide", "args": {"mode": m}} for m in ("bien", "malo", "bien")]
    job = arrancar(jb, calls, stop_on_error=True)

    m = meta(tmp_path, job)
    assert (m["state"], m["done"], m["total"]) == ("stopped", 2, 3)
    assert servidor.llamadas == ["dfemu_guide", "dfemu_guide"]

    nuevo = job_id(jb.retry(job))
    jb.wait(nuevo, timeout=10)
    assert meta(tmp_path, nuevo)["total"] == 2  # la fallida y la que nunca corrió


def test_cancelar_antes_de_la_segunda_llamada(tmp_path: Path) -> None:
    entro = threading.Event()
    salir = threading.Event()

    def respuesta(_n: str, _a: dict[str, Any]) -> dict[str, Any]:
        entro.set()
        salir.wait(5)
        return ok()

    servidor = Fake(respuesta)
    jb = jobs.Jobs(tmp_path, fabrica(servidor))
    job = job_id(jb.start(lote(3), pause_ms=0))
    assert entro.wait(5)
    assert "cancelación pedida" in jb.cancel(job)
    salir.set()
    jb.wait(job, timeout=10)

    m = meta(tmp_path, job)
    assert (m["state"], m["done"]) == ("cancelled", 1)
    assert len(servidor.llamadas) == 1


def test_cancelar_un_lote_terminado_lo_dice(tmp_path: Path) -> None:
    jb = jobs.Jobs(tmp_path, fabrica(Fake()))
    job = arrancar(jb, lote(1))
    assert "no está en ejecución" in jb.cancel(job)


def test_error_al_crear_el_servidor_queda_en_el_estado_del_lote(tmp_path: Path) -> None:
    def sin_servidor() -> Fake:
        raise RuntimeError("fallo de arranque")

    jb = jobs.Jobs(tmp_path, sin_servidor)
    job = arrancar(jb, lote(1))
    m = meta(tmp_path, job)
    assert m["state"] == "error"
    assert "fallo de arranque" in m["error"]


def test_resultado_redactado_y_acotado(tmp_path: Path) -> None:
    servidor = Fake(lambda _n, _a: fallo("error en https://tenant.example.qlikcloud.com/api " + "x" * 900))
    jb = jobs.Jobs(tmp_path, fabrica(servidor))
    job = arrancar(jb, lote(1))
    texto = resultados(tmp_path, job)[0]["text"]
    assert len(texto) <= 500
    assert "qlikcloud.com" not in texto


# ----- estado, listado y persistencia -----


def test_status_resume_contadores_y_fallos(tmp_path: Path) -> None:
    servidor = Fake(lambda _n, a: fallo("nope") if a["mode"] == "malo" else ok())
    jb = jobs.Jobs(tmp_path, fabrica(servidor))
    job = arrancar(jb, [{"tool": "dfemu_guide", "args": {"mode": m}} for m in ("bien", "malo")])
    texto = jb.status(job)
    assert "terminado" in texto and "2/2" in texto and "fallidas 1" in texto
    assert "#2 dfemu_guide: nope" in texto


def test_list_muestra_los_mas_recientes_primero(tmp_path: Path) -> None:
    jb = jobs.Jobs(tmp_path, fabrica(Fake()))
    primero = arrancar(jb, lote(1))
    segundo = arrancar(jb, lote(2))
    lineas = jb.list_jobs().splitlines()
    assert lineas[0].startswith(f"- {segundo} ")
    assert lineas[1].startswith(f"- {primero} ")


def test_estado_persiste_entre_instancias(tmp_path: Path) -> None:
    jb = jobs.Jobs(tmp_path, fabrica(Fake()))
    job = arrancar(jb, lote(2))
    otra = jobs.Jobs(tmp_path, fabrica(Fake()))
    assert f"{job}: terminado" in otra.status(job)
    assert job in otra.list_jobs()


def test_lote_running_sin_hilo_se_marca_interrumpido(tmp_path: Path) -> None:
    jb = jobs.Jobs(tmp_path, fabrica(Fake()))
    job = arrancar(jb, lote(2))
    path = tmp_path / "jobs" / f"{job}.json"
    datos = json.loads(path.read_text(encoding="utf-8"))
    datos["state"] = "running"
    path.write_text(json.dumps(datos), encoding="utf-8")

    nuevo = jobs.Jobs(tmp_path, fabrica(Fake()))
    texto = nuevo.status(job)
    assert "interrumpido" in texto
    assert "dfemu_batch_retry" in texto


def test_id_invalido_se_rechaza(tmp_path: Path) -> None:
    jb = jobs.Jobs(tmp_path, fabrica(Fake()))
    with pytest.raises(ValueError, match="id de lote no válido"):
        jb.status("../../secreto")
