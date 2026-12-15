import json
import zipfile

from scripts import sas_perfil


def test_perfil_solo_emite_conteos_agregados(tmp_path, capsys):
    archive = tmp_path / "nombre_privado.zip"
    payload = {
        "label": "Etiqueta Secreta",
        "steps": [{
            "type": "job",
            "steps": [{
                "type": "runSASCode",
                "parameters": {
                    "code": "proc sql; connect to impala (dsn=SECRETO_DSN); "
                            "create table proceso_x.tabla_secreta stored as parquet as select 1; "
                            "libname lib_secreta g_secreta_pub;",
                },
            }],
        }],
    }
    with zipfile.ZipFile(archive, "w") as zipped:
        zipped.writestr("ruta_privada/flujo_secreto.cpf", json.dumps(payload))
        zipped.writestr("flujo_ilegible.cpf", "no es JSON")

    report = tmp_path / "perfil.json"
    assert sas_perfil.main([str(archive), "--json", str(report)]) == 0
    stdout = capsys.readouterr().out
    result = json.loads(report.read_text(encoding="utf-8"))
    assert result["flujos"] == 2
    assert result["ilegibles"] == 1
    assert result["patrones"]["connect to impala"]["flujos"] == 1
    assert result["motores"]["otro"] == 1
    for secret in ("SECRETO", "secreta", "Secreta", "flujo_secreto", "nombre_privado"):
        assert secret not in stdout
        assert secret not in json.dumps(result)


def test_perfil_cuenta_archivo_vacio(tmp_path):
    empty = tmp_path / "vacio.cpf"
    empty.write_bytes(b"")
    result = sas_perfil.perfilar([empty])
    assert result["flujos"] == 1
    assert result["vacios"] == 1
