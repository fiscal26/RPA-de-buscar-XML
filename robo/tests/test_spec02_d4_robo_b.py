"""Spec 02 / D4, oráculos do revisor B no robô (antes da implementação). Contrato: V1.0.0-SPEC02-DESENHO.md,
"Refutação do C (22/12) e ajustes": P8 e "Caixa ocupada: a tarefa volta à fila com tentar_novamente_em. Não vira
erro". Dados fictícios, ATF simulado."""
from pathlib import Path

import pytest

from armazenamento import PASTA_CONTEXTOS, reservar_caixa_atf
from test_atf_contexto import (CLIENTE, DONO, IE_EMPRESA, ORG_A, CaixaSimulada, cfg, linha, nfe,  # noqa: F401
                               registrar_atualizacao, robo_com_caixa)


def test_p8_cancelar_com_consulta_enviada_e_pedir_de_novo_com_o_mesmo_login(cfg, monkeypatch):  # noqa: F811
    """Já vale desde 0047a0a: a caixa é liberada e o pedido novo não termina em erro."""
    caixa, atualizacoes, cancelado = CaixaSimulada(cfg), {}, {"v": False}
    robo = robo_com_caixa(cfg, monkeypatch, caixa, atualizacoes)

    def cancelar():
        cancelado["v"] = True
        caixa.publicar("resposta-1", [("a.xml", nfe(DONO, CLIENTE, ie_emit=IE_EMPRESA, valor=100))])
    caixa.ao_consultar = cancelar
    monkeypatch.setattr(robo.portal, "atualizar_tarefa_reservada",
                        lambda t, d: not (cancelado["v"] and t["id"] == "1") and registrar_atualizacao(atualizacoes, t, d))
    monkeypatch.setattr(robo.portal, "motivo_recusa", lambda t: "cancelada" if cancelado["v"] and t["id"] == "1" else None)
    robo.processar([linha("1", ORG_A, tipos=["nfe_saida"])])
    caixa.ao_consultar = lambda: caixa.publicar("resposta-2", [("a.xml", nfe(DONO, CLIENTE, ie_emit=IE_EMPRESA, valor=150))])
    robo.processar([linha("2", ORG_A, tipos=["nfe_saida"])])  # mesmo escritório, empresa e login
    assert atualizacoes["2"]["status"] == "concluido", atualizacoes["2"]
    assert "status" not in atualizacoes["1"]


@pytest.mark.xfail(reason="D4: caixa ocupada ainda termina a tarefa em erro", strict=True)
def test_caixa_ocupada_nao_vira_erro(cfg, monkeypatch):  # noqa: F811
    """Ambíguo no desenho: não diz por qual função o robô devolve a tarefa à fila. O oráculo só exige que ela não
    seja publicada como erro nem como terminada."""
    caixa, atualizacoes = CaixaSimulada(cfg), {}
    robo = robo_com_caixa(cfg, monkeypatch, caixa, atualizacoes)
    reservar_caixa_atf(cfg["pastas"]["destino"], "mesmo-login", "outra-execucao")  # caixa presa por outra rodada
    robo.processar([linha("1", ORG_A, tipos=["nfe_saida"])])
    assert caixa.consultas == [], "nenhuma consulta enviada com a caixa ocupada"
    assert atualizacoes.get("1", {}).get("status") not in ("erro", "concluido", "sem_notas"), atualizacoes.get("1")
    assert len(list((Path(cfg["pastas"]["destino"]) / PASTA_CONTEXTOS / "_caixas_atf").glob("*.lock"))) == 1
