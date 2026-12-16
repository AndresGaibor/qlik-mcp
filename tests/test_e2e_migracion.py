import csv

from scripts import e2e_migracion






def test_numero_lee_qtext_cuando_qnum_no_se_incluye():
    import json

    class EvalSpy:
        def app_eval(self, app, expression):
            assert app == "emu_numeric"
            assert expression.startswith("Num((")
            return json.dumps([{"qMatrix": [[{"qText": "123.5"}]]}])

    assert e2e_migracion.numero(EvalSpy(), "emu_numeric", "Sum(valor)") == 123.5  # type: ignore[arg-type]

def test_fecha_impala_localizada_se_compara_por_instante():
    assert e2e_migracion._fecha_equivalente("2026-01-01", "1/1/2026 12:00:00 AM")
    assert e2e_migracion._fecha_equivalente("2026-01-01", "2026-01-01 00:00:00")
    assert not e2e_migracion._fecha_equivalente("2026-01-01", "1/1/2026 12:00:01 AM")
    assert not e2e_migracion._fecha_equivalente("invalid", "1/1/2026 12:00:00 AM")



def test_recarga_reciente_resuelve_app_y_estado():
    from types import SimpleNamespace

    class BridgeSpy:
        def get(self, path, query):
            assert path == "v1/reloads"
            assert query == {"appId": "safe-id", "limit": 1}
            return {"data": [{"id": "reload-id", "status": "SUCCEEDED"}]}

    class ToolsSpy:
        def _app(self, app):
            assert app == "emu_mig_test"
            return SimpleNamespace(app_id="safe-id")

        def bridge(self, apply):
            assert apply is False
            return BridgeSpy()

    tools = ToolsSpy()
    assert e2e_migracion._recarga_reciente(tools, "emu_mig_test") == ("reload-id", "SUCCEEDED")  # type: ignore[arg-type]


def test_script_parametros_valida_identificador_y_filtro():
    from emulator import automate_templates as at

    script = e2e_migracion._script_parametros("Espacio:Conexion")
    steps = at.script_reload({"app": "b" * 24, "usuario": "ana", "periodo": "202608"}, script)
    rendered = next(step for step in steps if step.get("name") == "Script")["operations"][0]["value"]
    assert "emu_mig_conciliar" in rendered
    assert "{ $.p_periodo }" in rendered



def test_suma_xlsx_ignora_cabecera_y_suma_meses(tmp_path):
    e2e_migracion.datos_migracion(tmp_path)
    total = e2e_migracion._suma_xlsx(tmp_path / "emu_mig_mensual.xlsx")
    assert total > 0


def test_script_sftp_and_include_builders_keep_campaign_paths():
    sftp = e2e_migracion._script_sftp()
    include = e2e_migracion._script_include("emu_mig_lib.qvs")
    assert "codepage is 1252" in sftp
    assert "delimiter is ';'" in sftp
    assert "lib://Corp. Favorita:SFTP//upload/emu_mig_usuario_latin1.csv" in sftp
    assert "$(Must_Include=lib://Entrenamiento Dataflow:DataFiles/emu_mig_lib.qvs)" in include
    assert "CALL emu_mig_cuenta('Movs')" in include


def test_script_excel_importa_dos_hojas_y_exporta_tabla():
    from emulator import policy

    script = e2e_migracion._script_excel()
    policy.check_sql(script)
    assert script.count("ooxml") == 2
    assert "table is [Mensual_Wide]" in script
    assert "table is [Diccionario]" in script
    assert "STORE Wide INTO" in script

def test_sync_ddl_script_uses_real_newline_and_validates():
    from emulator import policy

    script = e2e_migracion._script_sync("Espacio:Conexion")
    assert "\nSQL SET SYNC_DDL=1" in script
    assert "\\nSQL SET SYNC_DDL=1" not in script
    policy.check_sql(script)


def test_script_semilla_usa_escritores_separados_y_tablas_permitidas():
    from emulator import policy

    script = e2e_migracion._script_semilla("Espacio:Conexion")
    policy.check_sql(script)
    assert all(table in script for table in ("emu_mig_movimientos", "emu_mig_clientes", "emu_mig_codigos"))
    assert all(f"{label}_src" in script for label in ("s1", "s2", "s3"))
    assert script.count("LIB CONNECT TO") == 3











def test_escritor_texto_especial_usa_tabla_protegida():
    from emulator import policy

    script = e2e_migracion._script_texto_especial("Espacio:Conexion")
    policy.check_sql(script)
    assert "SET vTable = 'emu_mig_texto';" in script
    assert "texto_src" in script

def test_escritor_esquema_alternativo_permite_tabla_de_campana():
    from emulator import policy

    script = e2e_migracion._script_otro_esquema("Espacio:Conexion", "poc_ingesta_parquet")
    policy.check_sql(script)
    assert "poc_ingesta_parquet" in script
    assert "emu_mig_otro" in script

def test_script_fechas_compara_limites_en_qlik_e_impala():
    from emulator import policy

    script = e2e_migracion._script_fechas("Espacio:Conexion")
    policy.check_sql(script)
    assert "2026-08-31" in script
    assert "DATE_SUB(CAST('$(vRef)' AS TIMESTAMP), 5)" in script
    assert "TRUNC(ADD_MONTHS" in script
    assert "q_desde" in script and "i_mes" in script

def test_script_ctas_escribe_solo_tablas_de_campana():
    from emulator import policy

    script = e2e_migracion._script_ctas("Espacio:Conexion")
    policy.check_sql(script)
    assert "CREATE TABLE default.emu_mig_resumen_part PARTITIONED BY (anio, mes)" in script
    assert "COMPUTE STATS default.emu_mig_resumen" in script
    assert "emu_mig_resumen_part" in script

def test_chain_scripts_only_target_campaign_tables():
    from emulator import policy

    connection = "Espacio:Conexion"
    for paso in (1, 2, 3):
        script = e2e_migracion._script_cadena(connection, paso)
        policy.check_sql(script)
        assert r"\n" not in script
    broken = e2e_migracion._script_cadena(connection, 2, broken=True)
    policy.check_sql(broken)
    assert "default.emu_mig_no_existe" in broken


def test_flow_specs_encode_expected_schema_operations(monkeypatch, tmp_path):
    monkeypatch.setattr(e2e_migracion, "DATOS", tmp_path)
    e2e_migracion.datos_migracion(tmp_path)

    union = e2e_migracion._spec_union("emu_mig_df_union")
    assert union["space"] == e2e_migracion.base.ESPACIO
    assert union["steps"][0]["feed"] == {"OPTIONAL": ["canal_b"]}
    aligned = e2e_migracion._spec_union("emu_mig_df_union2", fallback=True)
    assert aligned["steps"][-1]["config"]["unionAll"] is True
    in_filter = e2e_migracion._spec_in("emu_mig_df_in_filtro", use_join=False)
    assert len(in_filter["steps"][0]["config"]["filters"]) == 150
    in_join = e2e_migracion._spec_in("emu_mig_df_in_join", use_join=True)
    assert in_join["steps"][0]["config"]["joinFunction"] == "INNER_JOIN"
    assert e2e_migracion._spec_unpivot()["steps"][0]["config"]["valueColumn"] == "monto"


def test_script_ultima_ingesta_filtra_por_fecha_maxima_y_guarda_parquet():
    from emulator import policy

    script = e2e_migracion._script_ultima("Espacio:Conexion")
    policy.check_sql(script)
    assert "MAX(anio * 10000 + mes * 100 + dia_ing)" in script
    assert "WHERE anio * 10000 + mes * 100 + dia_ing = $(vK)" in script
    assert "emu_mig_ultima.parquet" in script



def test_campaign_requires_apply_before_tool_creation(capfd):
    assert e2e_migracion.main(["--tanda", "2"]) == 2
    assert "repite con --apply" in capfd.readouterr().err





def test_poner_script_crea_app_en_espacio_de_datafiles():
    class AppSpy:
        def __init__(self):
            self.creation = None

        def _app(self, app):
            raise LookupError(app)

        def app_create(self, app, space, script):
            self.creation = (app, space, script)
            return "created"

    tools = AppSpy()
    assert e2e_migracion._poner_script(tools, "emu_mig_probe", "TRACE test;") == "created"  # type: ignore[arg-type]
    assert tools.creation == ("emu_mig_probe", "Entrenamiento Dataflow", "TRACE test;")

def test_subir_usa_espacio_de_datafiles_de_las_fuentes():
    class UploadSpy:
        def file_upload(self, path, name, space, overwrite):
            return f"{name}|{space}|{overwrite}"

    result = e2e_migracion.subir(UploadSpy(), "emu_mig_movimientos.csv")  # type: ignore[arg-type]
    assert result == "emu_mig_movimientos.csv|Entrenamiento Dataflow|True"

def test_datos_migracion_genera_fixtures_deterministas(tmp_path):
    e2e_migracion.datos_migracion(tmp_path)
    first = {p.name: p.read_bytes() for p in tmp_path.iterdir() if p.is_file()}
    e2e_migracion.datos_migracion(tmp_path)
    second = {p.name: p.read_bytes() for p in tmp_path.iterdir() if p.is_file()}
    assert first.keys() == second.keys()
    assert first["emu_mig_texto_especial.csv"] == second["emu_mig_texto_especial.csv"]
    assert first["emu_mig_usuario_latin1.csv"] == second["emu_mig_usuario_latin1.csv"]
    assert first["emu_mig_lib.qvs"] == second["emu_mig_lib.qvs"]
    assert first["emu_mig_lib.txt"] == second["emu_mig_lib.txt"]
    assert first["emu_mig_mensual.xlsx"] == second["emu_mig_mensual.xlsx"]
    for name in ("emu_mig_movimientos.csv", "emu_mig_mov_5k.csv", "emu_mig_mov_canal_b.csv",
                 "emu_mig_clientes.csv", "emu_mig_clientes_dup.csv", "emu_mig_codigos.csv",
                 "emu_mig_clientes_vacio.csv", "emu_mig_clientes_pais.csv"):
        assert first[name] == second[name]
    expected = {
        "emu_mig_movimientos.csv": 20_000,
        "emu_mig_mov_5k.csv": 5_000,
        "emu_mig_mov_canal_b.csv": 5_000,
        "emu_mig_clientes.csv": 500,
        "emu_mig_clientes_dup.csv": 523,
        "emu_mig_codigos.csv": 150,
    }
    for name, count in expected.items():
        with (tmp_path / name).open(encoding="utf-8", newline="") as file:
            assert sum(1 for _ in csv.reader(file)) - 1 == count
    latin = (tmp_path / "emu_mig_usuario_latin1.csv").read_bytes()
    latin.decode("cp1252")
    try:
        latin.decode("utf-8")
    except UnicodeDecodeError:
        pass
    else:
        raise AssertionError("fixture should require cp1252")
    assert latin.count(b"\r\n") == 31
    assert latin.count(b";") >= 30
    with (tmp_path / "emu_mig_texto_especial.csv").open(encoding="utf-8", newline="") as file:
        rows = list(csv.reader(file))
    assert [row[2] for row in rows[1:]] == [
        "O'Brien", 'comillas "dobles"', "punto;y;coma", "barra \\\\ invertida", "salto\nde línea",
        "dólar $(vX) fin", "tab\t interno", "Ñandú áéíóú", "emoji 😀", "", "  espacios  ", "normal",
    ]
