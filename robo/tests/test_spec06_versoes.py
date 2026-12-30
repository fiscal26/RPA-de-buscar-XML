"""Spec 06, V-1: a VPS recebe exatamente as versões testadas. Biblioteca nova sem versão fixa é erro."""
import re
from importlib import metadata
from pathlib import Path

from packaging.requirements import Requirement

RAIZ = Path(__file__).resolve().parents[2]


def _nome(texto):
    return re.sub(r"[-_.]+", "-", re.split(r"[=<>~!\[; ]", texto, maxsplit=1)[0]).lower()


def test_toda_biblioteca_do_robo_tem_versao_exata_na_vps():
    linhas = lambda p: [li.strip() for li in (RAIZ / p).read_text(encoding="utf-8").splitlines() if li.strip() and not li.startswith("#")]  # noqa: E731
    assert linhas("servidor/requirements.txt") == ["-c versoes.txt", "-r ../robo/requirements.txt"]
    versoes = linhas("servidor/versoes.txt")
    assert all(re.fullmatch(r"[A-Za-z0-9_.-]+==[0-9][0-9A-Za-z.]*", v) for v in versoes)
    assert {_nome(li) for li in linhas("robo/requirements.txt")} <= {_nome(v) for v in versoes}
    assert not {"pytest", "pluggy", "iniconfig"} & {_nome(v) for v in versoes}
    guia = (RAIZ / "docs/ATIVACAO-V1.md").read_text(encoding="utf-8")
    assert set(re.findall(r"pypdf==[0-9.]+", guia)) == {v for v in versoes if v.startswith("pypdf==")}, "o guia instala outra versão"


def test_biblioteca_indireta_tambem_tem_versao():
    """As que as nossas bibliotecas pedem, com os marcadores deste computador."""
    fixas = {_nome(li) for li in (RAIZ / "servidor/versoes.txt").read_text(encoding="utf-8").splitlines() if li and not li.startswith("#")}
    soltas = {}
    for nome in fixas:
        for pedido in map(Requirement, metadata.requires(nome) or []):
            if (pedido.marker is None or pedido.marker.evaluate({"extra": ""})) and _nome(pedido.name) not in fixas:
                soltas.setdefault(nome, []).append(str(pedido))
    assert not soltas
