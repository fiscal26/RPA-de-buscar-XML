"""PO-78-30: a consulta da rotina de envio ao banco (suspensos_banco.py), com banco HTTPS local fictício."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone

import pytest

import suspensos
import suspensos_banco
from test_spec01_robo_parado_c import REPO, _linha
from test_spec01_s6_c import CHAVE, _Banco, _casa, _chegou, _novo, _robo_parado, _rodar, precisa
from test_spec01_suspensos import A, B, _arquivo_do_escritorio


@pytest.fixture
def raiz(tmp_path):
    pasta = tmp_path / "raiz"
    pasta.mkdir()
    return pasta


@pytest.fixture(autouse=True)
def config_vazia(tmp_path, monkeypatch):
    (tmp_path / "rclone.conf").touch()
    monkeypatch.setenv("RCLONE_CONFIG", str(tmp_path / "rclone.conf"))


def _consultar(raiz, config, cert, **ambiente):
    env = {k: v for k, v in os.environ.items() if "proxy" not in k.lower()}
    env.update(SSL_CERT_FILE=str(cert), PYTHONDONTWRITEBYTECODE="1", **ambiente)
    return subprocess.run([sys.executable, str(REPO / "robo" / "suspensos_banco.py"), str(raiz), str(config)],
                          capture_output=True, text=True, env=env, timeout=60)


@pytest.fixture
def banco(tmp_path):
    servidor = _Banco(tmp_path, [_linha(A, False), _linha(B, True)])
    yield servidor
    servidor.parar()


@precisa
def test_consulta_boa_grava_a_lista_e_registra_o_sucesso(raiz, tmp_path, banco):
    r = _consultar(raiz, _casa(tmp_path, banco.porta) / "config.json", banco.cert)
    assert r.returncode == 0, r.stderr
    assert suspensos.suspensos_para_copia(raiz) == [A]
    assert suspensos.situacao_do_envio(raiz)[1:] == (True, None)
    caminho, cabecalhos = banco.pedidos[0]
    assert CHAVE not in caminho and CHAVE in cabecalhos.values(), "a chave vai só no cabeçalho"


@precisa
def test_o18_endereco_sem_https_ou_banco_nao_confirmado_nao_recebe_a_chave(raiz, tmp_path, banco):
    config = _casa(tmp_path, banco.porta) / "config.json"
    r = _consultar(raiz, config, banco.cert, LOTIVISSE_XML_BANCO_CONFIRMADO="https://outro.supabase.co")
    assert "confirmado" in r.stderr and CHAVE not in r.stderr
    config.write_text(config.read_text(encoding="utf-8").replace("https://", "http://"), encoding="utf-8")
    r = _consultar(raiz, config, banco.cert)
    assert "HTTPS" in r.stderr and CHAVE not in r.stderr
    assert banco.pedidos == []
    assert not (raiz / "_diagnostico" / suspensos.LISTA).exists()


@precisa
def test_o16_falha_da_consulta_fica_registrada_para_o_aviso_do_portal(raiz, tmp_path, banco):
    banco.modo = "erro"
    config = _casa(tmp_path, banco.porta) / "config.json"
    r = _consultar(raiz, config, banco.cert)
    assert r.returncode != 0 and "HTTP 500" in r.stderr
    desde = suspensos.situacao_do_envio(raiz)[2]
    _consultar(raiz, config, banco.cert)
    assert desde and suspensos.situacao_do_envio(raiz)[2] == desde, "o início da falha não pode andar a cada ciclo"


def test_banco_que_responde_aos_poucos_nao_prende_o_envio(raiz, tmp_path, monkeypatch):
    (tmp_path / "config.json").write_text(json.dumps({"portal": {"supabase_url": "https://x.supabase.co",
                                                                 "chave_service_role": CHAVE}}), encoding="utf-8")
    monkeypatch.setattr(suspensos_banco, "PRAZO_TOTAL", 1)
    monkeypatch.setattr(suspensos_banco, "consultar", lambda *a: time.sleep(20))
    monkeypatch.delenv("LOTIVISSE_XML_BANCO_CONFIRMADO", raising=False)
    inicio = time.monotonic()
    assert not suspensos_banco.atualizar(raiz, tmp_path / "config.json")
    assert time.monotonic() - inicio < 5


@precisa
def test_o13_suspenso_durante_a_copia_de_outro_reativado_nao_recebe(raiz, tmp_path, banco, monkeypatch):
    """Robô parado; A e B reativados. Enquanto a cópia de A roda, a PO suspende B: a cópia de B não começa e a periódica,
    que consulta de novo, também não o leva."""
    destino = tmp_path / "drive"
    destino.mkdir()
    suspensos.gravar(raiz, [A, B], agora=datetime.now(timezone.utc) - timedelta(minutes=20))
    banco.linhas[0]["ativo"] = True
    a, b = _novo(raiz, A, "a.xml"), _novo(raiz, B, "b.xml")
    casa = _casa(tmp_path, banco.porta)
    _consultar(raiz, casa / "config.json", banco.cert)
    assert suspensos.reativados_pendentes(raiz) == [A, B]
    import drive_pdfs
    exclusoes = raiz / "_diagnostico" / suspensos.EXCLUSOES_COPIA
    drive_pdfs.escrever_exclusoes_copia(raiz, exclusoes)
    copiar = drive_pdfs._rclone

    def copia_longa(*args):
        saida = copiar(*args)
        banco.linhas[1]["ativo"] = False
        lista = raiz / "_diagnostico" / suspensos.LISTA  # a cópia durou mais que a validade
        dados = json.loads(lista.read_text(encoding="utf-8"))
        dados["gerado_em"] = (datetime.now(timezone.utc) - timedelta(minutes=10)).isoformat()
        lista.write_text(json.dumps(dados), encoding="utf-8")
        return saida

    monkeypatch.setattr(drive_pdfs, "_rclone", copia_longa)
    with pytest.raises(suspensos.ListaSuspensosInvalida):
        drive_pdfs.copiar_reativados(raiz, str(destino), exclusoes)
    _rodar(raiz, destino, casa, banco.cert)
    assert _chegou(destino, raiz, a) and not _chegou(destino, raiz, b)


@precisa
def test_o19_reativado_e_excluido_com_o_robo_parado_nao_recebe_o_retido(raiz, tmp_path, banco):
    destino = tmp_path / "drive"
    destino.mkdir()
    _robo_parado(raiz, [A])
    retido, vizinho = _arquivo_do_escritorio(raiz, A, "retido.xml", dias=2), _novo(raiz, B, "b.xml")
    casa = _casa(tmp_path, banco.porta)
    banco.linhas[0]["ativo"] = True
    _consultar(raiz, casa / "config.json", banco.cert)
    assert suspensos.reativados_pendentes(raiz) == [A]
    del banco.linhas[0]
    _rodar(raiz, destino, casa, banco.cert)
    assert not _chegou(destino, raiz, retido) and _chegou(destino, raiz, vizinho)
    assert suspensos.reativados_pendentes(raiz) == []


def test_robo_nao_segue_redirecionamento_e_a_chave_nao_vai_a_outro_servidor():
    """C14-P3-03/C16-P3-02: o mesmo cuidado da rotina de envio, no Portal do robô."""
    import threading
    from http.server import BaseHTTPRequestHandler, HTTPServer

    import robo_xml
    vistos = []

    class Alvo(BaseHTTPRequestHandler):
        def do_GET(self):
            vistos.append(self.headers.get("apikey"))
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"[]")

        def log_message(self, *_):
            pass

    class Desvio(Alvo):
        def do_GET(self):
            self.send_response(302)
            self.send_header("Location", f"http://127.0.0.2:{alvo.server_port}/x")
            self.end_headers()

    alvo, desvio = HTTPServer(("127.0.0.2", 0), Alvo), HTTPServer(("127.0.0.1", 0), Desvio)
    for servidor in (alvo, desvio):
        threading.Thread(target=servidor.serve_forever, daemon=True).start()
    try:
        portal = robo_xml.Portal(f"http://127.0.0.1:{desvio.server_port}", CHAVE)
        with pytest.raises(RuntimeError):
            portal.situacao_escritorios()
    finally:
        for servidor in (alvo, desvio):
            servidor.shutdown()
            servidor.server_close()
    assert vistos == []
