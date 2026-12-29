"""Spec 04, item 7 (E9): "Tentar agora" zera a espera do pedido, sem coletar de novo. Dados fictícios."""
from types import SimpleNamespace

import pytest

import entrega_drive
import robo_xml
from test_spec02_entrega_registrada import T, amb  # noqa: F401
from test_spec04_sem_destino import _robo


@pytest.fixture
def parado(amb, monkeypatch):  # noqa: F811
    """Robô de verdade com um pedido que falhou e espera a próxima tentativa."""
    monkeypatch.setenv("PASTA_DRIVE", "p")
    robo = _robo(amb.raiz, monkeypatch)
    robo.entrega_drive = amb.entrega
    certo = entrega_drive.rclone
    with monkeypatch.context() as m:
        m.setattr(entrega_drive, "rclone", lambda *_: (_ for _ in ()).throw(OSError("rede")))
        amb.passar()
    assert entrega_drive.rclone is certo and amb.envios == []
    robo.pedidos, robo.consultas = [], []

    def ler(desde):
        robo.consultas.append(desde)
        if isinstance(robo.pedidos, Exception):
            raise robo.pedidos
        return [p for p in robo.pedidos if p["entrega_tentar_em"] > desde]
    robo.portal = SimpleNamespace(entregas_a_tentar=ler)

    def rodada():
        robo._atender_tentar_agora()
        amb.entrega.processar(None, banco=amb.banco)
    robo.rodada = rodada
    return robo


def _pedir(hora, tentativa=T["tentativa_id"]):
    return {"tentativa_id": tentativa, "entrega_tentar_em": f"2026-12-29T10:0{hora}:00+00:00"}


def test_pedido_do_portal_tenta_na_rodada_seguinte(parado, amb):  # noqa: F811
    parado.rodada()
    assert amb.envios == [], "ainda na espera"
    parado.pedidos = [_pedir(1, "00000000-0000-4000-8000-0000000000ff")]
    parado.rodada()
    assert amb.envios == [], "o pedido de outro não encurta este"
    parado.pedidos.append(_pedir(2))
    parado.rodada()
    assert len(amb.envios) == 3


def test_cada_pedido_vale_uma_vez(parado, amb, monkeypatch):  # noqa: F811
    tentativas = []
    monkeypatch.setattr(entrega_drive, "rclone", lambda *a: tentativas.append(a) or (_ for _ in ()).throw(OSError("rede")))
    parado.pedidos = [_pedir(1)]
    parado.rodada()
    parado.rodada()
    assert len(tentativas) == 1 and parado.consultas == ["", "2026-12-29T10:01:00+00:00"]
    parado.pedidos = [_pedir(3)]
    parado.rodada()
    assert len(tentativas) == 2


def test_banco_fora_ou_sem_a_migracao_nao_para_a_entrega(parado, amb):  # noqa: F811
    parado.pedidos = RuntimeError("GET -> 400")
    parado.rodada()
    amb.passar()
    assert len(amb.envios) == 3


def test_a_leitura_so_traz_pedidos_novos_de_quem_ainda_entrega(monkeypatch):
    lidos = []
    portal = robo_xml.Portal("http://ficticio.test", "x")
    monkeypatch.setattr(portal, "_r", lambda metodo, caminho, params: lidos.append((metodo, caminho, params)) or SimpleNamespace(json=lambda: []))
    assert portal.entregas_a_tentar("") == [] and portal.entregas_a_tentar("H") == []
    assert [p["entrega_tentar_em"] for _, _, p in lidos] == ["not.is.null", "gt.H"]
    assert all((m, c, p["status"], p["order"]) == ("GET", "/rest/v1/xml_tarefas", "eq.entregando", "entrega_tentar_em") for m, c, p in lidos)


def test_a_rotina_de_envio_atende_o_botao_antes_de_cada_rodada(parado, monkeypatch):
    ordem = []
    monkeypatch.setattr(parado, "_atender_tentar_agora", lambda: ordem.append("botão"))
    monkeypatch.setattr(robo_xml.time, "sleep", lambda _: setattr(parado, "parar", len(ordem) >= 4))
    parado.portal = SimpleNamespace(atualizar_tarefa_reservada=None, motivo_recusa=None)
    parado.entrega_drive = SimpleNamespace(processar=lambda *a, **k: ordem.append("envio"))
    parado._enviar_drive()
    assert ordem == ["botão", "envio"] * 2
