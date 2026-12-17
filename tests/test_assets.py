"""Las copias de skills y docs que viajan en el wheel no se quedan atrasadas respecto al repo."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import bundle_assets  # noqa: E402


def test_las_copias_empaquetadas_estan_al_dia(capsys):
    assert bundle_assets.main(["--check"]) == 0, capsys.readouterr().out
