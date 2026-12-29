"""Spec 04, item 5: o robô pede ao portal, a cada 10 minutos, o e-mail das entregas paradas. Dados fictícios, sem rede."""
import logging
from types import SimpleNamespace

import pytest

import robo_xml
from test_spec04_sem_destino import _robo


@pytest.fixture
def robo(tmp_path, monkeypatch):
    monkeypatch.setenv("PASTA_DRIVE", "p")
    r = _robo(tmp_path, monkeypatch)
    r.relogio, r.chamadas, r.resposta = 0.0, [], {"enviados": 0, "erros": []}

    def avisar():
        r.chamadas.append(r.relogio)
        if isinstance(r.resposta, Exception):
            raise r.resposta
        return r.resposta
    r.portal = SimpleNamespace(entregas_a_tentar=lambda: [], atualizar_tarefa_reservada=None, motivo_recusa=None, avisar_entrega_parada=avisar)
    r.entrega_drive = SimpleNamespace(processar=lambda *a, **k: None)

    def dormir(s):
        r.relogio += s
        r.parar = r.relogio >= 1800
    monkeypatch.setattr(robo_xml.time, "sleep", dormir)
    monkeypatch.setattr(robo_xml.time, "monotonic", lambda: r.relogio)
    return r


def test_chama_na_partida_e_a_cada_dez_minutos(robo):
    robo._enviar_drive()
    assert robo.chamadas == [0, 600, 1200]


def test_falha_do_portal_nao_para_o_envio_e_aparece_uma_vez_no_registro(robo, caplog):
    robo.resposta = RuntimeError("aviso de entrega parada -> 500")
    with caplog.at_level(logging.WARNING, "robo"):
        robo._enviar_drive()
    assert len(robo.chamadas) == 3 and len([r for r in caplog.records if "E-mail de entrega parada" in r.message]) == 1


def test_a_chamada_leva_so_a_chave_do_robo(monkeypatch):
    pedidos = []
    monkeypatch.setattr(robo_xml.requests, "post", lambda url, **k: pedidos.append((url, k)) or SimpleNamespace(status_code=200, json=lambda: {"erros": []}))
    portal = robo_xml.Portal("http://banco.test", "x", site="https://portal.test/")
    assert portal.avisar_entrega_parada() == {"erros": []}
    [(url, k)] = pedidos
    assert url == "https://portal.test/api/robo/entrega-parada" and k["headers"] == {"x-robo-chave": "x"} and "json" not in k and k["timeout"]
    assert robo_xml.Portal("http://banco.test", "x").avisar_entrega_parada() == {} and len(pedidos) == 1
