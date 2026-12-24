"""Spec 02, D4 e D5 no robô: caixa do ATF ocupada volta à fila, parada confirmada e motivo do login sem acesso."""
import json

import pytest

import entrega_drive
import robo_xml
from armazenamento import reservar_caixa_atf
from test_atf_contexto import (CLIENTE, DONO, IE_EMPRESA, ORG_A, CaixaSimulada, cfg, linha, nfe,  # noqa: F401
                               registrar_atualizacao, robo_com_caixa)


@pytest.mark.parametrize("adiada", [True, False])
def test_caixa_ocupada_volta_a_fila_e_so_vira_erro_quando_o_banco_diz_que_ja_esperou_demais(cfg, monkeypatch, adiada):  # noqa: F811
    caixa, atualizacoes, adiadas = CaixaSimulada(cfg), {}, []
    robo = robo_com_caixa(cfg, monkeypatch, caixa, atualizacoes)
    monkeypatch.setattr(robo.portal, "adiar_tarefa", lambda t, m: adiadas.append((t["id"], m)) or adiada)
    reservar_caixa_atf(cfg["pastas"]["destino"], "mesmo-login", "outra-execucao")
    robo.processar([linha("1", ORG_A, tipos=["nfe_saida"])])
    assert caixa.consultas == [] and [i for i, _ in adiadas] == ["1"]
    assert atualizacoes.get("1", {}).get("status") == (None if adiada else "erro")
    if not adiada:
        assert atualizacoes["1"]["detalhes"]["nfe_saida"]["motivo"] == "caixa_ocupada"


@pytest.mark.parametrize("motivo,na_ultima_leitura,confirma", [
    ("cancelada", False, True), ("cancelada", True, True), ("tentativa", False, False)])
def test_parada_decidida_e_confirmada_uma_vez(cfg, monkeypatch, motivo, na_ultima_leitura, confirma):  # noqa: F811
    caixa, atualizacoes, parado, confirmadas = CaixaSimulada(cfg), {}, {"v": False}, []
    robo = robo_com_caixa(cfg, monkeypatch, caixa, atualizacoes)

    def parar():
        parado["v"] = True
        caixa.publicar("resposta", [("a.xml", nfe(DONO, CLIENTE, ie_emit=IE_EMPRESA))])
    monkeypatch.setattr(robo.portal, "atualizar_tarefa_reservada",
                        lambda t, d: not parado["v"] and registrar_atualizacao(atualizacoes, t, d))
    monkeypatch.setattr(robo.portal, "motivo_recusa", lambda t: motivo)
    monkeypatch.setattr(robo.portal, "confirmar_parada", lambda t: confirmadas.append(t["id"]))
    if not na_ultima_leitura:
        caixa.ao_consultar = parar
    robo.processar([linha("1", ORG_A, tipos=["nfe_saida"])])
    if na_ultima_leitura:
        assert confirmadas == []
        parar()
        robo._repescar()
    assert confirmadas == (["1"] if confirma else [])


def test_login_sem_acesso_a_empresa_leva_o_motivo_que_evita_a_repeticao_automatica(cfg, monkeypatch):  # noqa: F811
    caixa, atualizacoes = CaixaSimulada(cfg), {}
    caixa.bloqueada = lambda ie: "usuário sem permissão."
    robo = robo_com_caixa(cfg, monkeypatch, caixa, atualizacoes)
    robo.processar([linha("1", ORG_A, tipos=["nfe_saida", "nfe_entrada"])])
    assert atualizacoes["1"]["status"] == "erro"
    assert {d["motivo"] for d in atualizacoes["1"]["detalhes"].values()} == {"sem_acesso"}


def test_pedido_guardado_depois_da_partida_volta_a_fila_sem_reiniciar_o_robo(tmp_path, monkeypatch):
    relogio = {"v": 1000.0}
    monkeypatch.setattr(entrega_drive.time, "monotonic", lambda: relogio["v"])
    entrega = entrega_drive.EntregaDrive(tmp_path, "drive:pasta")
    vistos = []
    monkeypatch.setattr(entrega, "levar_ao_banco", lambda nome, banco: vistos.append(nome) or True)
    entrega.processar(None, motivo=lambda t: None, banco=object())
    (entrega.suspensas / "t1.json").write_text(json.dumps({"tarefa": {"id": "1", "tentativa_id": "t1"}}), encoding="utf-8")
    relogio["v"] += 599
    entrega.processar(None, motivo=lambda t: None, banco=object())
    assert vistos == []
    relogio["v"] += 2
    entrega.processar(None, motivo=lambda t: None, banco=object())
    assert vistos == ["t1.json"]


def test_pausa_depois_de_falha_de_rede_no_andamento_nao_prende_a_caixa(cfg, monkeypatch):  # noqa: F811
    """O registro "consultando" falha; antes de enviar a consulta, ele vai de novo. A pausa então deixa a empresa terminar."""
    caixa, atualizacoes, banco = CaixaSimulada(cfg), {}, {"detalhes": {}, "devolvida": False, "falhas": 1}
    robo = robo_com_caixa(cfg, monkeypatch, caixa, atualizacoes)

    def atualizar(t, d):
        if d.get("detalhes") and banco["falhas"]:
            banco["falhas"] -= 1
            raise RuntimeError("rede")
        banco["detalhes"] = d.get("detalhes") or banco["detalhes"]
        return not banco["devolvida"] and registrar_atualizacao(atualizacoes, t, d)

    def pausar():
        banco["devolvida"] = banco["detalhes"] == {}  # a regra de xml_pedido_pausar
        caixa.publicar("resposta", [("a.xml", nfe(DONO, CLIENTE, ie_emit=IE_EMPRESA))])
    monkeypatch.setattr(robo.portal, "atualizar_tarefa_reservada", atualizar)
    monkeypatch.setattr(robo.portal, "motivo_recusa", lambda t: "tentativa")
    caixa.ao_consultar = pausar
    robo.processar([linha("1", ORG_A, tipos=["nfe_saida"])])
    assert len(caixa.consultas) == 1 and not banco["devolvida"]
    assert atualizacoes["1"]["status"] == "concluido"


@pytest.mark.parametrize("antes", [True, False])
def test_cancelada_antes_de_comecar_ou_com_o_site_fora_do_ar_confirma_a_parada(cfg, monkeypatch, antes):  # noqa: F811
    caixa, atualizacoes, confirmadas, cancelada = CaixaSimulada(cfg), {}, [], {"v": antes}
    robo = robo_com_caixa(cfg, monkeypatch, caixa, atualizacoes)
    monkeypatch.setattr(robo.portal, "atualizar_tarefa_reservada",
                        lambda t, d: not cancelada["v"] and registrar_atualizacao(atualizacoes, t, d))
    monkeypatch.setattr(robo.portal, "motivo_recusa", lambda t: "cancelada")
    monkeypatch.setattr(robo.portal, "confirmar_parada", lambda t: confirmadas.append(t["id"]))

    def entrar(*a, **k):
        cancelada["v"] = True
        raise robo_xml.SiteForaDoAr("fora")
    if not antes:
        monkeypatch.setattr(robo.executor, "_entrar", entrar)
    robo.processar([linha("1", ORG_A, tipos=["nfe_saida"])])
    assert caixa.consultas == [] and confirmadas == ["1"]


@pytest.mark.parametrize("respostas,chamadas,sai", [
    (["40P01", "ok"], 2, True), (["40P01"] * 5, 3, False), (["23505", "ok"], 1, False)])
def test_gravacao_que_se_cruzou_com_outra_e_desfeita_pelo_banco_e_repetida(monkeypatch, respostas, chamadas, sai):
    feitas = []

    def requisicao(*a, **k):
        feitas.append(1)
        codigo = respostas[len(feitas) - 1]
        r = robo_xml.requests.Response()
        r.status_code = 200 if codigo == "ok" else 500
        r._content = b"true" if codigo == "ok" else json.dumps({"code": codigo, "message": "x"}, separators=(",", ":")).encode()
        return r
    monkeypatch.setattr(robo_xml.requests, "request", requisicao)
    portal = robo_xml.Portal.__new__(robo_xml.Portal)
    portal.url, portal.cabecalhos, portal.timeout = "https://exemplo.invalid", {}, 1
    if sai:
        assert portal._r("POST", "/rest/v1/rpc/x", json={}).json() is True
    else:
        with pytest.raises(RuntimeError):
            portal._r("POST", "/rest/v1/rpc/x", json={})
    assert len(feitas) == chamadas
