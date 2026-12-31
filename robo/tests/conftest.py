import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest  # noqa: E402


@pytest.fixture
def destino(tmp_path_factory):
    return tmp_path_factory.mktemp("ctx")


@pytest.fixture
def agrupado_nfe_atf_ligado(monkeypatch):
    """Ramo condicional do DANFE agrupado de NF-e do ATF (PO-78-23: fora da V1, constante desligada).
    Os testes do agrupado continuam executados com a constante ligada, para o código não apodrecer."""
    import drive_pdfs
    monkeypatch.setattr(drive_pdfs, "AGRUPADO_NFE_ATF", True)
