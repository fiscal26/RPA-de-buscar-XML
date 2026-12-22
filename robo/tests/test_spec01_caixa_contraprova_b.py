"""Revisor B, contraprova da 0047a0a: a caixa do ATF liberada depois de uma parada decidida não pode deixar
resposta ainda por chegar, ou mal identificada, para o próximo pedido do mesmo login. Dados fictícios."""
from pathlib import Path

import pytest

import robo_xml
from armazenamento import PASTA_CONTEXTOS
from test_atf_contexto import (CLIENTE, CNPJ_B, DONO, IE_B, IE_EMPRESA, ORG_A, ORG_B, CaixaSimulada, cfg, linha,  # noqa: F401
                               nfe, registrar_atualizacao, robo_com_caixa)

SEM_NOTAS = "Nenhum registro satisfaz a pesquisa."


def _marcadores(cfg):
    return list((Path(cfg["pastas"]["destino"]) / PASTA_CONTEXTOS / "_caixas_atf").glob("*.lock"))


def _xmls(cfg):
    return {p.read_bytes() for p in (Path(cfg["pastas"]["destino"]) / PASTA_CONTEXTOS / "portal").rglob("*.xml")}


def _lote(cfg, monkeypatch, motivos: dict, parar_em: int, publicar):
    """Lote A+B do mesmo escritório e login. Na consulta número `parar_em`, as tarefas em `motivos` perdem a reserva
    com aquele motivo; `publicar(caixa, n)` põe mensagens na caixa a cada consulta."""
    caixa, atualizacoes, parado = CaixaSimulada(cfg), {}, {"v": False}
    robo = robo_com_caixa(cfg, monkeypatch, caixa, atualizacoes)

    def ao_consultar():
        n = len(caixa.consultas)
        if n == parar_em:
            parado["v"] = True
        publicar(caixa, n)

    caixa.ao_consultar = ao_consultar
    monkeypatch.setattr(robo.portal, "atualizar_tarefa_reservada",
                        lambda t, d: not (parado["v"] and t["id"] in motivos) and registrar_atualizacao(atualizacoes, t, d))
    monkeypatch.setattr(robo.portal, "motivo_recusa", lambda t: motivos.get(t["id"]) if parado["v"] else None)
    robo.processar([linha("A", ORG_A, tipos=["nfe_saida"]), linha("B", ORG_A, ie=IE_B, tipos=["nfe_saida"])])
    return robo, caixa, atualizacoes


NOTA_A = nfe(DONO, CLIENTE, ie_emit=IE_EMPRESA, valor=100)
NOTA_B = nfe(CNPJ_B, CLIENTE, ie_emit=IE_B, valor=200)


def test_a_cancelada_e_b_ainda_sem_resposta_mantem_a_caixa_ate_b_chegar(cfg, monkeypatch):  # noqa: F811
    def publicar(caixa, n):
        if n == 1:
            caixa.publicar("XML-A", [("a.xml", NOTA_A)])
    robo, caixa, atualizacoes = _lote(cfg, monkeypatch, {"A": "cancelada"}, 1, publicar)
    assert len(_marcadores(cfg)) == 1, "B ainda espera resposta: a caixa não pode ser liberada"
    assert "status" not in atualizacoes["B"]
    caixa.publicar("XML-B", [("b.xml", NOTA_B)])
    robo._repescar()
    assert _marcadores(cfg) == []
    assert atualizacoes["B"]["status"] == "concluido"
    assert "status" not in atualizacoes["A"]
    assert _xmls(cfg) == {NOTA_B}, "o documento da tarefa parada não vai para pasta nenhuma"


def test_a_cancelada_sem_resposta_e_b_concluida_mantem_a_caixa(cfg, monkeypatch):  # noqa: F811
    def publicar(caixa, n):
        if n == 2:
            caixa.publicar("XML-B", [("b.xml", NOTA_B)])
    robo, caixa, atualizacoes = _lote(cfg, monkeypatch, {"A": "cancelada"}, 1, publicar)
    assert len(_marcadores(cfg)) == 1
    with pytest.raises(SystemExit):
        robo._repescar()
    assert len(_marcadores(cfg)) == 1, "a resposta de A ainda pode chegar e cair no próximo pedido do login"
    assert atualizacoes["B"]["status"] == "concluido"


def test_ausencia_sem_ie_com_a_parada_nao_conta_como_resposta_de_a(cfg, monkeypatch):  # noqa: F811
    def publicar(caixa, n):
        if n == 2:
            caixa.publicar("zero-sem-ie", [], texto=SEM_NOTAS)
            caixa.publicar("XML-B", [("b.xml", NOTA_B)])
    robo, caixa, atualizacoes = _lote(cfg, monkeypatch, {"A": "escritorio_inativo"}, 1, publicar)
    with pytest.raises(SystemExit):
        robo._repescar()
    assert len(_marcadores(cfg)) == 1, "um zero sem IE pode ser de qualquer consulta: a de A segue em aberto"


def test_envio_incerto_com_parada_decidida_mantem_a_caixa(cfg, monkeypatch):  # noqa: F811
    """O ATF pode ter recebido um segundo clique (envio registrado e não aguardado): pode vir mensagem extra."""
    original = CaixaSimulada.solicitar

    def solicitar(self, tipo, ie, *args, registrar_envio=None):
        if registrar_envio is not None and ie == IE_EMPRESA:
            registrar_envio(robo_xml.Envio(ie, tipo, envio_iniciado=True))  # clique anterior, sem resposta lida
        return original(self, tipo, ie, *args, registrar_envio=registrar_envio)
    monkeypatch.setattr(CaixaSimulada, "solicitar", solicitar)

    def publicar(caixa, n):
        if n == 1:
            caixa.publicar("XML-A", [("a.xml", NOTA_A)])
    _lote(cfg, monkeypatch, {"A": "cancelada"}, 1, publicar)
    assert len(_marcadores(cfg)) == 1


def test_motivo_lido_uma_vez_tentativa_depois_suspensao_nao_libera(cfg, monkeypatch):  # noqa: F811
    """A reserva caiu por tentativa (outra execução pode ter a tarefa); a suspensão depois não muda isso."""
    caixa, atualizacoes, estado = CaixaSimulada(cfg), {}, {"motivo": None}
    robo = robo_com_caixa(cfg, monkeypatch, caixa, atualizacoes)
    original = CaixaSimulada.solicitar

    def solicitar(self, tipo, ie, *args, registrar_envio=None):
        envio = original(self, tipo, ie, *args, registrar_envio=registrar_envio)
        if tipo == "nfe_saida":  # zero imediato: ainda gera um aviso de progresso no passo 2
            envio.sem_notas, envio.resposta = True, SEM_NOTAS
        return envio
    monkeypatch.setattr(CaixaSimulada, "solicitar", solicitar)

    def ao_consultar():
        if len(caixa.consultas) == 2:
            estado["motivo"] = "tentativa"
            caixa.publicar("XML-A", [("a.xml", nfe(DONO, CLIENTE, ie_dest=IE_EMPRESA, valor=100))])
    caixa.ao_consultar = ao_consultar

    def atualizar(t, d):
        if estado["motivo"] is None:
            return registrar_atualizacao(atualizacoes, t, d)
        estado["recusas"] = estado.get("recusas", 0) + 1
        if estado["recusas"] > 1:
            estado["motivo"] = "escritorio_inativo"  # suspenso depois que a reserva já tinha caído por tentativa
        return False
    monkeypatch.setattr(robo.portal, "atualizar_tarefa_reservada", atualizar)
    monkeypatch.setattr(robo.portal, "motivo_recusa", lambda t: estado["motivo"])
    robo.processar([linha("A", ORG_A, tipos=["nfe_saida", "nfe_entrada"])])
    assert estado["motivo"] == "escritorio_inativo", "o cenário precisa de uma segunda recusa depois da suspensão"
    assert len(_marcadores(cfg)) == 1


def test_reinicio_com_parada_decidida_e_resposta_pendente_mantem_a_caixa(cfg, monkeypatch):  # noqa: F811
    """Registro do comportamento: a pendência some com o robô; a caixa fica para conferência manual (ATF.md)."""
    def publicar(caixa, n):
        pass
    _lote(cfg, monkeypatch, {"A": "cancelada", "B": "cancelada"}, 1, publicar)
    assert len(_marcadores(cfg)) == 1
    caixa2, atualizacoes2 = CaixaSimulada(cfg), {}
    robo2 = robo_com_caixa(cfg, monkeypatch, caixa2, atualizacoes2)  # robô reiniciado
    caixa2.ao_consultar = lambda: caixa2.publicar("XML-C", [("c.xml", NOTA_A)])
    monkeypatch.setattr(robo2.portal, "adiar_tarefa", lambda *_: False)  # espera pela caixa esgotada
    robo2.processar([linha("C", ORG_B, tipos=["nfe_saida"])])
    assert atualizacoes2["C"]["detalhes"]["nfe_saida"]["motivo"] == "caixa_ocupada"
