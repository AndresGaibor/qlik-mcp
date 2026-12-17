"""`emulator.paths`: donde vive el estado segun se ejecute desde el repo o instalado."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from emulator import paths  # noqa: E402


def test_dfemu_home_manda_sobre_todo(tmp_path):
    assert paths.home({"DFEMU_HOME": str(tmp_path)}) == tmp_path


def test_en_una_copia_de_trabajo_la_raiz_es_el_repo():
    assert paths.repo_root() == ROOT
    assert paths.home({}) == paths.repo_root()


def test_instalado_el_estado_va_a_la_carpeta_del_usuario(tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "repo_root", lambda: None)
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    assert paths.home({}) == tmp_path / ".dfemu"


def test_un_documento_empaquetado_cae_a_la_copia_del_paquete(tmp_path):
    ruta = paths.resource(tmp_path, ".agents/skills/qlik-cloud-mcp/SKILL.md")
    assert paths.ASSETS in ruta.parents and ruta.is_file()


def test_lo_que_no_se_empaqueta_se_queda_donde_esta(tmp_path):
    assert paths.resource(tmp_path, "otro.md") == tmp_path / "otro.md"
