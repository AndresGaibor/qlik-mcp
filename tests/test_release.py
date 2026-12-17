"""Lo que hace que esto sea un paquete publicable y no solo un repo que funciona.

Versión en un único sitio, `py.typed` y el catálogo dentro del wheel, notas del
release en `CHANGELOG.md`, y los flujos de release y de dependencias en su sitio.
Sin PyYAML: se comprueba el texto de los flujos con regex, como en `test_ci`.
"""
import importlib.util
import json
import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from emulator import __version__, mcp  # noqa: E402


def load_script(name: str):
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_pyproject_toma_la_version_de_un_solo_sitio():
    texto = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    assert 'dynamic = ["version"]' in texto
    assert 'version = {attr = "emulator._version.__version__"}' in texto
    # una version escrita a mano en pyproject se desincroniza el dia que se sube
    assert not re.search(r'^version = "\d', texto, re.MULTILINE)


def test_la_version_publicada_es_la_del_modulo_y_la_del_servidor_mcp():
    de_version = (ROOT / "emulator" / "_version.py").read_text(encoding="utf-8")
    assert re.search(rf'__version__ = "{re.escape(__version__)}"', de_version)
    assert mcp.SERVER["version"] == __version__
    assert re.fullmatch(r"\d+\.\d+\.\d+([.-][0-9A-Za-z.]+)?", __version__)


def test_el_wheel_lleva_el_catalogo_y_el_marcador_de_tipos():
    texto = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    assert 'emulator = ["processors.json", "py.typed", "automate_blocks.json", "assets/**/*.md"]' in texto
    assert (ROOT / "emulator" / "py.typed").is_file()
    assert (ROOT / "emulator" / "processors.json").is_file()
    assert (ROOT / "emulator" / "automate_blocks.json").is_file()


def test_el_sdist_se_entiende_solo():
    texto = (ROOT / "MANIFEST.in").read_text(encoding="utf-8")
    for nombre in ("CHANGELOG.md", "SECURITY.md", "README.md", "LICENSE"):
        assert f"include {nombre}" in texto, f"el sdist se queda sin {nombre}"


def test_los_metadatos_del_paquete_no_apuntan_a_un_repositorio_externo():
    texto = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    assert "[project.urls]" not in texto and "github.com" not in texto
    assert '"Typing :: Typed"' in texto  # el paquete publica py.typed
    assert "Programming Language :: Python :: 3.11" in texto


def test_el_changelog_tiene_notas_de_la_version_actual():
    changelog = load_script("changelog")
    texto = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
    notas = changelog.seccion(texto, __version__)
    assert notas is not None, f"CHANGELOG.md no tiene seccion para {__version__}"
    assert len(notas.split()) > 20  # un titular vacio no es una nota de release


def test_el_changelog_se_lee_con_y_sin_la_uve_de_la_etiqueta(tmp_path, monkeypatch, capsys):
    changelog = load_script("changelog")
    monkeypatch.setattr(changelog, "ROOT", tmp_path)
    (tmp_path / "CHANGELOG.md").write_text(
        "# cambios\n\n## [2.0.0] - 2026-01-01\n\n### Añadido\n\n- algo\n\n## [1.0.0] - 2025-01-01\n\n- viejo\n",
        encoding="utf-8")
    monkeypatch.setattr(changelog, "__version__", "2.0.0")

    assert changelog.main(["v2.0.0"]) == 0
    assert "- algo" in capsys.readouterr().out
    assert changelog.main(["--actual"]) == 0
    assert "- viejo" not in capsys.readouterr().out
    assert changelog.main(["9.9.9"]) == 1
    assert changelog.main([]) == 2
    assert changelog.seccion("## [1.0.0] x\n- a\n", "2.0.0") is None


def test_el_flujo_de_release_comprueba_la_version_y_publica_con_notas():
    flujo = (ROOT / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8")
    assert re.search(r'tags:\s*\["v\*"\]', flujo)
    assert "contents: write" in flujo  # crear el release necesita permiso de escritura
    assert "emulator._version import __version__" in flujo  # la etiqueta se compara con el paquete
    assert "python -m build" in flujo and "python -m twine check dist/*" in flujo
    assert "scripts/changelog.py" in flujo and "--notes-file" in flujo
    assert "gh release create" in flujo


def test_pypi_solo_se_publica_si_el_repositorio_lo_pide():
    flujo = (ROOT / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8")
    assert "vars.PUBLISH_TO_PYPI == 'true'" in flujo
    assert "id-token: write" in flujo  # trusted publishing, sin token guardado
    assert "pypa/gh-action-pypi-publish@" in flujo


def test_dependabot_vigila_dependencias_y_acciones():
    texto = (ROOT / ".github" / "dependabot.yml").read_text(encoding="utf-8")
    assert "package-ecosystem: pip" in texto
    assert "package-ecosystem: github-actions" in texto
    assert re.search(r"interval: weekly", texto)


@pytest.mark.parametrize("documento", ["SECURITY.md", "CHANGELOG.md", "docs/OPERACION.md"])
def test_los_documentos_de_produccion_existen(documento):
    assert (ROOT / documento).is_file(), f"falta {documento}"


def test_la_operacion_documenta_variables_y_diagnostico():
    texto = (ROOT / "docs" / "OPERACION.md").read_text(encoding="utf-8")
    for variable in ("DFEMU_RETRIES", "DFEMU_RETRY_BACKOFF"):
        assert variable in texto, f"{variable} no esta documentada"
    assert "dfemu doctor" in texto
    assert "--min" in texto or "piso" in texto  # la puerta de cobertura no es un misterio


def test_el_leeme_ensena_a_instalar_el_wheel_y_a_diagnosticar():
    texto = (ROOT / "README.md").read_text(encoding="utf-8")
    assert ".whl" in texto, "falta la instalacion desde el wheel"
    assert "dfemu doctor" in texto
    assert "docs/OPERACION.md" in texto


def test_el_repositorio_fija_los_saltos_de_linea_y_el_estilo():
    """Sin `.gitattributes`, Windows y Linux reescriben los archivos enteros en cada diff."""
    atributos = (ROOT / ".gitattributes").read_text(encoding="utf-8")
    assert "* text=auto eol=lf" in atributos
    assert "*.bat text eol=crlf" in atributos
    assert "indent_size = 4" in (ROOT / ".editorconfig").read_text(encoding="utf-8")


def test_las_instrucciones_de_contribucion_citan_la_puerta_real():
    texto = (ROOT / "CONTRIBUTING.md").read_text(encoding="utf-8")
    for comando in ("python scripts/quality.py", "python -m pytest", "dfemu doctor"):
        assert comando in texto
    assert "--check --min 90" in texto  # el mismo piso que el CI
    assert "emu_" in texto  # la regla de seguridad no se olvida
    assert "pre-commit" in texto


def test_los_ganchos_de_pre_commit_son_locales_y_corren_la_puerta():
    texto = (ROOT / ".pre-commit-config.yaml").read_text(encoding="utf-8")
    assert "repo: local" in texto  # no depende de internet para instalarse
    assert "python scripts/quality.py --fast" in texto


def test_python_m_emulator_es_el_mismo_cli():
    """`python -m emulator` no existia: en Windows sin PATH no habia forma de llamar al CLI."""
    import subprocess

    r = subprocess.run([sys.executable, "-m", "emulator", "--version"], cwd=str(ROOT),
                       capture_output=True, text=True, encoding="utf-8", check=False)
    assert r.returncode == 0, r.stderr
    assert r.stdout.strip() == f"dfemu {__version__}"


def test_el_readme_documenta_el_mismo_python_que_el_paquete():
    pyproject = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    minimo = re.search(r'requires-python = ">=(\d+\.\d+)"', pyproject).group(1)
    assert minimo in (ROOT / "README.md").read_text(encoding="utf-8")


def test_el_plugin_de_claude_code_publica_la_version_del_paquete():
    plugin = json.loads((ROOT / "plugins" / "qlik-mcp" / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8"))
    mercado = json.loads((ROOT / ".claude-plugin" / "marketplace.json").read_text(encoding="utf-8"))
    assert plugin["version"] == __version__
    assert [p["version"] for p in mercado["plugins"]] == [__version__]
