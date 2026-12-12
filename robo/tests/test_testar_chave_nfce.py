"""Teste local da NFC-e (servidor/testar_chave_nfce.py): procurar UMA nota pelo número (--numero), a partir da
chave de outra nota da mesma série, com uma SVRS de mentira (CNPJ fictício)."""
import re
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "servidor"))

import testar_chave_nfce as t  # noqa: E402

CNPJ = "11222333000181"


def chave(numero: int, aamm: str = "2612") -> str:
    corpo = f"24{aamm}{CNPJ}65001{numero:09d}1{(numero * 7919) % 99_999_999:08d}"
    return corpo + t.dv(corpo)


class Resposta:
    def __init__(self, conteudo: bytes):
        self.content = conteudo
        self.status_code = 200


class SvrsFalsa:
    """cNF errado de nota existente volta 613 com a chave verdadeira; número sem nota volta 217."""

    def __init__(self, notas: dict[int, str]):
        self.notas = notas
        self.enviadas: list[str] = []

    def post(self, url, data, headers, timeout):
        enviada = re.search(r"<chNFe>(\d{44})</chNFe>", data.decode()).group(1)
        self.enviadas.append(enviada)
        verdadeira = self.notas.get(int(enviada[25:34]))
        if verdadeira is None:
            cstat, motivo, prot = "217", "Rejeicao: NF-e nao consta na base de dados da SEFAZ", ""
        elif verdadeira == enviada:
            cstat, motivo = "100", "Autorizado o uso da NF-e"
            prot = (f"<protNFe><infProt><chNFe>{enviada}</chNFe><dhRecbto>2026-12-03T09:15:00-03:00</dhRecbto>"
                    f"<nProt>324260000012345</nProt><cStat>100</cStat></infProt></protNFe>")
        else:
            cstat, motivo, prot = "613", f"Rejeicao: Chave de Acesso difere da existente em BD [chNFe:{verdadeira}]", ""
        corpo = (f"<retConsSitNFe><cStat>{cstat}</cStat><xMotivo>{motivo}</xMotivo>"
                 f"<dhRecbto>2026-12-12T10:00:00-03:00</dhRecbto><chNFe>{enviada}</chNFe>{prot}</retConsSitNFe>")
        return Resposta(corpo.encode())


@pytest.fixture(autouse=True)
def sem_espera(monkeypatch):
    monkeypatch.setattr(t.time, "sleep", lambda _s: None)


def test_numero_existente_devolve_chave_verdadeira_e_situacao(tmp_path, capsys):
    referencia, alvo = chave(14792, aamm="2611"), chave(14871)
    svrs = SvrsFalsa({14792: referencia, 14871: alvo})

    codigo = t.procurar_numero(svrs, t.partes(referencia), "1", 14871, tmp_path)

    tela = capsys.readouterr().out
    assert codigo == 0
    assert alvo in tela
    assert "autorizada" in tela and "324260000012345" in tela
    assert (tmp_path / "chaves.txt").read_text(encoding="utf-8").split() == [alvo]
    assert len(svrs.enviadas) == 2  # uma para achar a chave, outra para a situação


def test_numero_sem_nota_avisa_e_nao_grava_chave(tmp_path, capsys):
    referencia = chave(14792, aamm="2611")
    svrs = SvrsFalsa({14792: referencia})

    codigo = t.procurar_numero(svrs, t.partes(referencia), "1", 14871, tmp_path)

    tela = capsys.readouterr().out
    assert codigo == 4
    assert "14871" in tela and "217" in tela
    assert not (tmp_path / "chaves.txt").exists()
    assert len(svrs.enviadas) == 1


@pytest.mark.parametrize("numero", [0, -5, 1_000_000_000])
def test_numero_fora_da_faixa_nao_consulta(tmp_path, capsys, numero):
    referencia = chave(14792, aamm="2611")
    svrs = SvrsFalsa({14792: referencia})

    codigo = t.procurar_numero(svrs, t.partes(referencia), "1", numero, tmp_path)

    assert codigo == 1
    assert svrs.enviadas == []
    assert "entre 1 e 999999999" in capsys.readouterr().out


def test_chamar_duas_vezes_da_o_mesmo_resultado(tmp_path, capsys):
    referencia, alvo = chave(14792, aamm="2611"), chave(14871)
    svrs = SvrsFalsa({14792: referencia, 14871: alvo})

    t.procurar_numero(svrs, t.partes(referencia), "1", 14871, tmp_path)
    t.procurar_numero(svrs, t.partes(referencia), "1", 14871, tmp_path)

    assert (tmp_path / "chaves.txt").read_text(encoding="utf-8").split() == [alvo]
