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


GUARDA = (
    "// dfemu:guard-table vTable\n"
    "SET vTable = 'emu_t';\n"
    "IF Left('$(vTable)', 4) <> 'emu_' THEN\n"
    "  CALL dfemu_tabla_no_permitida;\n"
    "END IF\n"
)


def test_write_spaces_solo_acepta_ids_de_espacio(cfg):
    escribir(cfg, {"write_spaces": ["Corp. Favorita", OTRO]})
    pol = policy.load()
    assert OTRO in pol.spaces and "Corp. Favorita" not in pol.spaces
    assert "write_spaces: entrada que no es un id de espacio (24 hex) ignorada" in policy.avisos()


def test_check_sql_bloquea_escritura_en_tabla_sin_prefijo(cfg):
    with pytest.raises(policy.SafetyError, match="la tabla `ventas`"):
        policy.check_sql("SQL INSERT INTO default.ventas VALUES (1);")
    with pytest.raises(policy.SafetyError, match="la tabla `ventas`"):
        policy.check_sql("SQL INSERT INTO `default`.`ventas` VALUES (1);")
    with pytest.raises(policy.SafetyError, match="la tabla `ventas`"):
        policy.check_sql("SQL DROP TABLE IF EXISTS default.ventas;")


def test_check_sql_permite_prefijo_y_lectura(cfg):
    policy.check_sql("SQL INSERT INTO default.emu_x VALUES (1);")
    policy.check_sql("SQL SELECT * FROM default.ventas LIMIT 5;")


def test_check_sql_ignora_comentarios(cfg):
    policy.check_sql("// SQL INSERT INTO default.ventas VALUES (1);\nSQL SELECT 1;")
    policy.check_sql("/* SQL DROP TABLE default.ventas; */ SQL SELECT 1;")


def test_check_sql_tabla_por_variable_con_guarda(cfg):
    policy.check_sql(GUARDA + "SQL INSERT INTO default.$(vTable) VALUES (1);")


def test_check_sql_tabla_por_variable_sin_guarda(cfg):
    with pytest.raises(policy.SafetyError, match="sin la guarda"):
        policy.check_sql("SET vTable = 'emu_t';\nSQL INSERT INTO default.$(vTable) VALUES (1);")


def test_check_sql_vtable_asignada_sin_prefijo(cfg):
    with pytest.raises(policy.SafetyError, match="solo puede asignarse"):
        policy.check_sql(GUARDA.replace("emu_t", "ventas") + "SQL INSERT INTO default.$(vTable) VALUES (1);")


def test_check_sql_rechaza_otra_variable_como_tabla(cfg):
    with pytest.raises(policy.SafetyError, match="variable que dfemu no puede comprobar"):
        policy.check_sql("SQL INSERT INTO default.$(tabla) VALUES (1);")


PREFIJADA = GUARDA.replace(
    "SET vTable = 'emu_t';", "LET vTable = 'emu_' & If(Left(vNOut, 4) = 'emu_', Mid(vNOut, 5), vNOut);")


def test_check_sql_vtable_derivada_con_prefijo_literal(cfg):
    policy.check_sql(PREFIJADA + "SQL INSERT INTO default.$(vTable) VALUES (1);")


@pytest.mark.parametrize("asigna", ["LET vTable = 'ventas_' & x;", "LET vTable = 'emu_' & '$(x)';"])
def test_check_sql_vtable_derivada_sin_prefijo_o_con_expansion(cfg, asigna):
    script = GUARDA.replace("SET vTable = 'emu_t';", asigna) + "SQL INSERT INTO default.$(vTable) VALUES (1);"
    with pytest.raises(policy.SafetyError, match="solo puede asignarse"):
        policy.check_sql(script)
