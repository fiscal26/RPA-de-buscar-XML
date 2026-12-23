"""PO-78-28 (S1/S4), revisor B: com o robô ligado a lista de suspensos é refeita sozinha, e um banco pendurado não
prende a atualização além do período dela. Mutantes que sobreviviam à suíte em a636afa: a thread
escritorios-suspensos não iniciada (a lista vence 3 min depois da partida e o envio ao Drive para) e o prazo de
leitura de 10 s trocado por 600 s."""
from __future__ import annotations

import json
import socket
import threading
import time
from pathlib import Path

import pytest

import suspensos

A = "00000000-0000-4000-8000-0000000000a1"
B = "00000000-0000-4000-8000-0000000000b1"


@pytest.fixture
def raiz(tmp_path_factory):
    return tmp_path_factory.mktemp("r")


class _Portal:
    url = "http://portal.ficticio"

    def __init__(self):
        self.leituras = 0

    def situacao_escritorios(self):
        self.leituras += 1
        return [A], [B]

    def suspensoes_em_processamento(self):
        return {}

    def sinal(self, *a, **k):
        return None


def test_robo_ligado_refaz_a_lista_sozinho(raiz, monkeypatch):
    import robo_xml
    robo = robo_xml.Robo.__new__(robo_xml.Robo)
    portal = _Portal()
    robo.cfg = {"pastas": {"destino": str(raiz)},
                "portal": {"filas": [], "intervalo_segundos": 0.01, "monitor_nfe": False, "monitor_nfce": False}}
    robo.portal, robo.nome, robo.entrega_drive, robo.parar = portal, "vps", None, False
    robo.chrome_ok, robo.tarefas_atuais, robo.ultimo_sinal, robo.ultimo_saldo = True, [], 0.0, time.time()
    dormir = time.sleep
    monkeypatch.setattr(robo_xml.time, "sleep", lambda s: dormir(min(s, 0.002)))
    monkeypatch.setattr(robo, "_renovar_atf", lambda: None, raising=False)
    monkeypatch.setattr(robo_xml, "registrar_saldos", lambda *a: None, raising=False)
    t = threading.Thread(target=robo.rodar, daemon=True)
    t.start()
    lista = Path(raiz) / "_diagnostico" / suspensos.LISTA
    try:
        prazo = time.time() + 20
        while time.time() < prazo and portal.leituras < 4:
            dormir(0.05)
        gerados = set()
        for _ in range(40):
            if lista.exists():
                gerados.add(json.loads(lista.read_text(encoding="utf-8"))["gerado_em"])
            dormir(0.05)
    finally:
        robo.parar = True
        t.join(5)
    assert portal.leituras >= 4, f"lista lida {portal.leituras} vez(es): só na partida, vence em 3 min"
    assert len(gerados) >= 2, "a lista em disco não foi regravada com o robô ligado"


def test_banco_pendurado_nao_prende_a_atualizacao_da_lista(raiz, monkeypatch):
    """Servidor que aceita a conexão e nunca responde: a rodada volta em bem menos que o período de 30 s, e a
    lista anterior continua (não é trocada por uma vazia)."""
    import robo_xml
    for var in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("NO_PROXY", "127.0.0.1")
    srv = socket.socket()
    srv.bind(("127.0.0.1", 0))
    srv.listen(16)
    presos = []
    parar = threading.Event()

    def aceitar():
        srv.settimeout(0.2)
        while not parar.is_set():
            try:
                presos.append(srv.accept()[0])  # nunca responde
            except OSError:
                pass

    threading.Thread(target=aceitar, daemon=True).start()
    suspensos.gravar(raiz, [A], ativos=[B])
    antes = (Path(raiz) / "_diagnostico" / suspensos.LISTA).read_bytes()
    robo = robo_xml.Robo.__new__(robo_xml.Robo)
    robo.cfg = {"pastas": {"destino": str(raiz)}}
    robo.portal = robo_xml.Portal(f"http://127.0.0.1:{srv.getsockname()[1]}", "sb_ficticia", timeout=60)
    robo.lista_drive_em = "antes"
    resultado = {}
    t = threading.Thread(target=lambda: resultado.setdefault("t", (time.time(), robo._gravar_suspensos(), time.time())),
                         daemon=True)
    inicio = time.time()
    t.start()
    t.join(45)
    parar.set()
    for c in presos:
        c.close()
    srv.close()
    assert not t.is_alive() and time.time() - inicio < 25, "a atualização ficou presa no banco pendurado"
    assert (Path(raiz) / "_diagnostico" / suspensos.LISTA).read_bytes() == antes
    assert robo.lista_drive_em == "antes"
