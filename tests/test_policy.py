import json
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from emulator import policy  # noqa: E402

SB = "0" * 24
OTRO = "1" * 24
TERCERO = "2" * 24


@pytest.fixture
def cfg(tmp_path, monkeypatch):
    path = tmp_path / "dfemu.local.json"
    monkeypatch.setattr(policy, "CONFIG", str(path))
    monkeypatch.delenv("DFEMU_SPACE_ID", raising=False)
    return path


def escribir(path, datos):
    path.write_text(json.dumps(datos), encoding="utf-8")


def test_por_defecto_solo_sandbox_y_emu(cfg):
    pol = policy.load()
    assert pol.writable("emu_x", SB)
    assert not pol.writable("dfp_x", SB)
    assert not pol.writable("emu_x", OTRO)


def test_el_sandbox_sale_de_DFEMU_SPACE_ID(cfg, monkeypatch):
    monkeypatch.setenv("DFEMU_SPACE_ID", OTRO)
    assert policy.load().writable("emu_x", OTRO)
    assert not policy.load().writable("emu_x", SB)


def test_write_spaces_y_write_prefixes_amplian_la_lista(cfg):
    escribir(cfg, {"write_spaces": [OTRO], "write_prefixes": ["dfp_"]})
    pol = policy.load()
    assert pol.writable("dfp_x", OTRO)
    assert pol.writable("emu_x", OTRO)
    assert pol.writable("dfp_x", SB)
    assert not pol.writable("dfp_x", TERCERO)


def test_los_cambios_del_archivo_valen_sin_reiniciar(cfg):
    assert not policy.load().writable("dfp_x", OTRO)
    escribir(cfg, {"write_spaces": [OTRO], "write_prefixes": ["dfp_"]})
    assert policy.load().writable("dfp_x", OTRO)


def test_prefijos_vacios_o_no_textuales_se_ignoran(cfg):
    escribir(cfg, {"write_prefixes": ["", "   ", 7, "a$b", "dfp_"], "write_spaces": [None, ""]})
    pol = policy.load()
    assert pol.prefixes == ("emu_", "dfp_")
    assert pol.spaces == frozenset({SB})
    assert not pol.writable("cualquiera", SB)
    assert policy.avisos()


def test_json_roto_o_ausente_dan_los_valores_por_defecto(cfg):
    assert policy.load().prefixes == ("emu_",)
    cfg.write_text("{roto", encoding="utf-8")
    assert policy.load().prefixes == ("emu_",)
    assert policy.load().spaces == frozenset({SB})


def test_writable_exige_texto(cfg):
    pol = policy.load()
    assert not pol.writable(None, SB)
    assert not pol.writable("emu_x", None)


def test_check_nombra_lo_que_falta(cfg):
    with pytest.raises(policy.SafetyError, match="no es escribible") as err:
        policy.check("produccion", SB, "el flujo")
    assert "emu_" in str(err.value) and "write_spaces" in str(err.value)
    policy.check("emu_x", SB, "el flujo")
