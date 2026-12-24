"""Suspender o escritório com a consulta já enviada ao ATF não pode deixar a caixa do login presa: depois da
liberação, toda coleta desse login terminaria em "Caixa ATF ocupada" até alguém apagar o marcador na VPS.
A caixa continua presa quando não se sabe por que a tentativa caiu ou quando ainda falta resposta do ATF."""
from pathlib import Path

import pytest

from armazenamento import PASTA_CONTEXTOS
from test_atf_contexto import (CLIENTE, DONO, IE_EMPRESA, ORG_A, ORG_B, CaixaSimulada, cfg, linha, nfe,  # noqa: F401
                               registrar_atualizacao, robo_com_caixa)


def _marcadores(cfg):
    return list((Path(cfg["pastas"]["destino"]) / PASTA_CONTEXTOS / "_caixas_atf").glob("*.lock"))


def _parar_no_meio(cfg, monkeypatch, motivo, na_ultima_leitura=False):
    """Coleta interrompida depois da consulta enviada, com a resposta do ATF já na caixa."""
    caixa, atualizacoes, parado = CaixaSimulada(cfg), {}, {"v": False}
    robo = robo_com_caixa(cfg, monkeypatch, caixa, atualizacoes)

    def parar():
        parado["v"] = True
        caixa.publicar("resposta-A", [("nota.xml", nfe(DONO, CLIENTE, ie_emit=IE_EMPRESA))])

    def motivo_recusa(tarefa):
        if isinstance(motivo, Exception):
            raise motivo
        return motivo if parado["v"] else None
    monkeypatch.setattr(robo.portal, "atualizar_tarefa_reservada",
                        lambda t, d: not parado["v"] and registrar_atualizacao(atualizacoes, t, d))
    monkeypatch.setattr(robo.portal, "motivo_recusa", motivo_recusa)
    if not na_ultima_leitura:
        caixa.ao_consultar = parar
    robo.processar([linha("A", ORG_A, tipos=["nfe_saida"])])
    if na_ultima_leitura:
        assert robo.aguardando
        parar()
        robo._repescar()
    assert "status" not in atualizacoes["A"], "o resultado da tentativa parada não é publicado"
    assert not list((Path(cfg["pastas"]["destino"]) / PASTA_CONTEXTOS / "portal").rglob("*.xml"))
    caixa.ao_consultar = lambda: None
    parado["v"] = False
    return robo, caixa, atualizacoes


@pytest.mark.parametrize("na_ultima_leitura", [False, True])
@pytest.mark.parametrize("motivo", ["escritorio_inativo", "suspensa", "cancelada"])
def test_parada_decidida_por_alguem_libera_a_caixa_e_o_login_volta_a_coletar(cfg, monkeypatch, motivo, na_ultima_leitura):  # noqa: F811
    robo, caixa, atualizacoes = _parar_no_meio(cfg, monkeypatch, motivo, na_ultima_leitura)
    assert _marcadores(cfg) == []
    caixa.ao_consultar = lambda: caixa.publicar("resposta-B", [("nota.xml", nfe(DONO, CLIENTE, ie_emit=IE_EMPRESA))])
    robo.processar([linha("B", ORG_B, tipos=["nfe_saida"])])  # outro escritório, mesmo login
    assert atualizacoes["B"]["status"] == "concluido", atualizacoes["B"]


@pytest.mark.parametrize("motivo", ["tentativa", None, RuntimeError("banco fora")])
def test_motivo_desconhecido_mantem_a_caixa_para_conferencia(cfg, monkeypatch, motivo):  # noqa: F811
    _parar_no_meio(cfg, monkeypatch, motivo)
    assert len(_marcadores(cfg)) == 1


def test_parada_com_resposta_ainda_por_chegar_mantem_a_caixa(cfg, monkeypatch):  # noqa: F811
    caixa, atualizacoes, parado = CaixaSimulada(cfg), {}, {"v": False}
    robo = robo_com_caixa(cfg, monkeypatch, caixa, atualizacoes)
    caixa.ao_consultar = lambda: parado.update(v=True)  # nada chega
    monkeypatch.setattr(robo.portal, "atualizar_tarefa_reservada", lambda t, d: not parado["v"] and registrar_atualizacao(atualizacoes, t, d))
    monkeypatch.setattr(robo.portal, "motivo_recusa", lambda t: "escritorio_inativo" if parado["v"] else None)
    robo.processar([linha("A", ORG_A, tipos=["nfe_saida"])])
    assert len(_marcadores(cfg)) == 1


def test_reativar_durante_a_espera_nao_apaga_o_motivo_da_parada(cfg, monkeypatch):  # noqa: F811
    """O motivo é lido quando a reserva cai: na leitura final, minutos depois, o escritório pode já ter voltado."""
    caixa, atualizacoes, motivo = CaixaSimulada(cfg), {}, {"v": None}
    robo = robo_com_caixa(cfg, monkeypatch, caixa, atualizacoes)
    caixa.ao_consultar = lambda: motivo.update(v="escritorio_inativo")
    monkeypatch.setattr(robo.portal, "atualizar_tarefa_reservada", lambda t, d: not motivo["v"] and registrar_atualizacao(atualizacoes, t, d))
    monkeypatch.setattr(robo.portal, "motivo_recusa", lambda t: motivo["v"])
    robo.processar([linha("A", ORG_A, tipos=["nfe_saida"])])
    assert len(_marcadores(cfg)) == 1, "a resposta ainda não chegou"
    motivo["v"] = "tentativa"  # reativado e reservado de novo
    caixa.publicar("resposta-A", [("nota.xml", nfe(DONO, CLIENTE, ie_emit=IE_EMPRESA))])
    robo._repescar()
    assert _marcadores(cfg) == []
