"""Revisor B, rodada 4 (619c2d0): parada confirmada nos dois caminhos da NFS-e, perda da reserva no MEI e robô novo
com banco antigo. Dados fictícios; nada sai da máquina."""
from datetime import date
from types import SimpleNamespace

import pytest

import robo_xml
from armazenamento import reservar_caixa_atf
from test_atf_contexto import ORG_A, CaixaSimulada, cfg, linha, robo_com_caixa  # noqa: F401

NFSE = {"id": "t", "tentativa_id": "reserva", "org_id": ORG_A, "cnpj": "11222333000181", "nome": "Empresa NFS-e",
        "data_inicio": "2026-09-01", "tipos": ["nfse_emitidas"]}


def _robo_nfse(monkeypatch, aceita_andamento, aceita_final):
    confirmadas = []
    monkeypatch.setattr(robo_xml, "executar_nfse", lambda *a, **k: robo_xml.Resultado("concluido", "ok"))
    portal = SimpleNamespace(atualizar_tarefa_reservada=lambda t, d: aceita_andamento,
                             meses_nfse_consultados=lambda *a, **k: [], historico_nfse=lambda *a, **k: None,
                             confirmar_parada=lambda t: confirmadas.append(t["id"]))
    robo = SimpleNamespace(portal=portal, cfg={}, privada=None, parar=False, _finalizar=lambda t, r: aceita_final)
    robo_xml.Robo._uma_nfse(robo, dict(NFSE))
    return confirmadas


@pytest.mark.parametrize("aceita_andamento,aceita_final,confirma", [
    (False, True, ["t"]),   # reserva perdida antes da consulta (pedido cancelado)
    (True, False, ["t"]),   # resultado descartado depois da consulta
    (True, True, []),       # caminho normal: nada a confirmar
])
def test_nfse_confirma_a_parada_nos_dois_caminhos(monkeypatch, aceita_andamento, aceita_final, confirma):
    assert _robo_nfse(monkeypatch, aceita_andamento, aceita_final) == confirma


def test_mei_sem_reserva_le_o_motivo_e_guarda_a_parada():
    """M6: o registro do MEI recusado é perda de reserva como as outras; cancelado, a caixa pode ser liberada."""
    lidos = []
    trabalho = robo_xml.Trabalho("123456789", "MEI", "login", "", ["mei"], date(2026, 9, 1), date(2026, 9, 1),
                                 contexto=SimpleNamespace(contexto_id=ORG_A),
                                 motivo_da_perda=lambda: lidos.append(1) or "cancelada")
    portal = SimpleNamespace(registrar_mei_tarefa=lambda *a: None,
                             avisar_mei=lambda *a, **k: pytest.fail("sem reserva não avisa"))
    robo = SimpleNamespace(portal=portal, em_curso={id(trabalho): ({"id": "t"}, {})})
    robo_xml.Robo._mei(robo, trabalho, {"historico": {}})
    assert trabalho.reserva_perdida and trabalho.parada_decidida and lidos == [1]


class _Resposta404:
    status_code, text = 404, '{"code":"PGRST202"}'


def test_banco_antigo_sem_as_funcoes_novas(monkeypatch):
    """Robô novo, banco sem a 20261224100000: adiar responde False e a confirmação da parada não derruba o robô."""
    chamadas = []
    monkeypatch.setattr(robo_xml.requests, "request", lambda m, url, **k: chamadas.append(url) or _Resposta404())
    portal = robo_xml.Portal("https://banco.invalid", "sb_secret_ficticia")
    assert portal.adiar_tarefa({"id": "t", "tentativa_id": "r"}, "caixa em uso") is False
    portal.confirmar_parada({"id": "t", "tentativa_id": "r"})
    assert [u.rsplit("/", 1)[-1] for u in chamadas] == ["xml_tarefa_adiar", "xml_tarefa_confirmar_parada"]


def test_banco_antigo_caixa_ocupada_termina_em_erro_sem_consultar(cfg, monkeypatch):  # noqa: F811
    """Sem xml_tarefa_adiar a tarefa não fica girando: termina em erro com o motivo, nada consultado nem entregue."""
    caixa, atualizacoes = CaixaSimulada(cfg), {}
    robo = robo_com_caixa(cfg, monkeypatch, caixa, atualizacoes)
    monkeypatch.setattr(robo_xml.requests, "request", lambda m, url, **k: _Resposta404())
    monkeypatch.setattr(robo.portal, "adiar_tarefa", robo_xml.Portal.adiar_tarefa.__get__(robo.portal))
    reservar_caixa_atf(cfg["pastas"]["destino"], "mesmo-login", "outra-execucao")
    robo.processar([linha("1", ORG_A, tipos=["nfe_saida"])])
    assert caixa.consultas == []
    assert atualizacoes["1"]["status"] == "erro"
    assert atualizacoes["1"]["detalhes"]["nfe_saida"]["motivo"] == "caixa_ocupada"


def test_pausa_antes_do_primeiro_andamento_nao_consulta(cfg, monkeypatch):  # noqa: F811
    """A pausa devolveu à fila a reservada sem andamento: o robô novo vê o andamento recusado e não consulta.
    (O robô da main consultava assim mesmo: por isso a ordem de implantação banco, robô, portal.)"""
    caixa, atualizacoes = CaixaSimulada(cfg), {}
    robo = robo_com_caixa(cfg, monkeypatch, caixa, atualizacoes)
    monkeypatch.setattr(robo.portal, "atualizar_tarefa_reservada", lambda t, d: "detalhes" not in d)
    monkeypatch.setattr(robo.portal, "motivo_recusa", lambda t: "tentativa")
    caixa.atf["conferir_em_html"] = True  # a consulta em HTML também vai ao ATF
    caixa.conferir_html = lambda tipo, ie, *a: caixa.consultas.append(("html", ie)) or None
    robo.processar([linha("1", ORG_A, tipos=["nfe_saida"])])
    assert caixa.consultas == []


def test_renovar_leva_o_andamento_da_propria_tarefa_e_nao_o_de_outra_do_lote():
    """Rodada 5: no lote com duas empresas, a renovação de B não pode gravar em B o andamento de A."""
    enviados = []
    a, b = {"id": "a", "tentativa_id": "ta"}, {"id": "b", "tentativa_id": "tb"}
    portal = SimpleNamespace(atualizar_tarefa_reservada=lambda t, d: enviados.append((t["id"], d)) or True)
    robo = SimpleNamespace(portal=portal, em_curso={
        1: (a, {"nfe_saida": {"situacao": "andamento", "mensagem": "consultando no ATF"}}), 2: (b, {}), })
    assert robo_xml.Robo._renovar_reserva(robo, b) and robo_xml.Robo._renovar_reserva(robo, a)
    assert enviados == [("b", {}), ("a", {"detalhes": {"nfe_saida": {"situacao": "andamento", "mensagem": "consultando no ATF"}}})]
