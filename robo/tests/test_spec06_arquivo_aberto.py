"""Spec 06, R38 (o que cabe em laboratório): alguém está com um arquivo da pasta aberto no Windows quando o robô vai trocá-lo.
O Windows recusa a troca do arquivo e o renome da pasta que o contém; aqui, a recusa é injetada. A trava real só o Windows mostra."""
from pathlib import Path

import pytest

import arquivos
from armazenamento import PASTA_CONTEXTOS
from test_atf_contexto import CLIENTE, DONO, ORG_A, CaixaSimulada, cfg, linha, robo_com_caixa  # noqa: F401
from util import IE_EMPRESA, nfe


def _pedir(cfg, monkeypatch, *notas):
    caixa, atualizacoes = CaixaSimulada(cfg), {}
    robo = robo_com_caixa(cfg, monkeypatch, caixa, atualizacoes)
    caixa.ao_consultar = lambda: caixa.publicar("m1", [(f"{i}.xml", x) for i, x in enumerate(notas)])
    robo.processar([{**linha("A", ORG_A, tipos=["nfe_saida"]), "cnpj": DONO}])
    try:
        robo._repescar()
    except SystemExit:
        pass
    return atualizacoes["A"]


def _nota(n, valor):
    return nfe(DONO, CLIENTE, n, ie_emit=IE_EMPRESA, valor=valor)


def _mes(cfg):
    [mes] = (Path(cfg["pastas"]["destino"]) / PASTA_CONTEXTOS / "portal").rglob("092026")
    return {p.relative_to(mes).as_posix(): p.read_bytes() for p in mes.rglob("*") if p.is_file()}


def _numeros(pasta):
    return sorted(int(arquivos.ler_xml(x).chave[25:34]) for nome, d in pasta.items() if nome.endswith((".xml", ".zip"))
                  for _, x in arquivos.extrair(d, nome))


@pytest.mark.parametrize("operacao", ["rename", "replace"])
def test_arquivo_aberto_nao_perde_nem_conclui_e_depois_da_conferencia_acerta(cfg, monkeypatch, operacao):
    assert _pedir(cfg, monkeypatch, _nota(1, 100))["status"] == "concluido"
    antes = _mes(cfg)
    recusas = []
    original = getattr(Path, operacao)

    def aberto(self, destino):
        if "092026" in Path(destino).parts and (self.is_dir() or Path(destino).exists()):
            recusas.append(self.name)
            raise PermissionError(13, "O arquivo já está sendo usado por outro processo", str(self))
        return original(self, destino)
    with monkeypatch.context() as m:
        m.setattr(Path, operacao, aberto)
        tarefa = _pedir(cfg, m, _nota(1, 100), _nota(2, 50))
    depois = _mes(cfg)
    assert all(depois.get(nome) == dados for nome, dados in antes.items()), "o que já estava na pasta não pode mudar nem sumir"
    if recusas:
        assert tarefa["status"] == "erro", tarefa
    if recusas:  # o login espera a conferência, para o que veio na caixa não ser dado por entregue. Depois dela, alguém tira o marcador
        assert "status" not in _pedir(cfg, monkeypatch, _nota(1, 100), _nota(2, 50))
        [marcador] = (Path(cfg["pastas"]["destino"]) / PASTA_CONTEXTOS / "_caixas_atf").glob("*.lock")
        marcador.unlink()
    tarefa = _pedir(cfg, monkeypatch, _nota(1, 100), _nota(2, 50))
    assert (tarefa["status"], tarefa["detalhes"]["nfe_saida"]["valor"]) == ("concluido", 150.0), tarefa
    assert set(_numeros(_mes(cfg))) == {1, 2}
    assert recusas or operacao == "replace"
