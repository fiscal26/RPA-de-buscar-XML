"""Spec 01, S6 (PO-78-30, 22/12/2026): oráculos do revisor C escritos antes da implementação.

Com o robô desligado, o envio ao Drive continua para os outros escritórios; o suspenso não recebe nada novo; com o
banco também fora, nada sai. A unidade é executada a partir das linhas de servidor/drive.sh (como o systemd faz com um
oneshot) e o banco é um emulador do PostgREST servido em HTTPS local, com certificado autoassinado de teste. Nenhum
serviço real; chave fictícia."""
from __future__ import annotations

import json
import os
import shlex
import socket
import ssl
import subprocess
import threading
import time
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

import suspensos
from armazenamento import ContextoArmazenamento, abrir_empresa, pasta_da_competencia
from test_spec01_robo_parado_c import REPO, _PostgREST, _linha, _linhas_da_unidade, _robo
from test_spec01_suspensos import A, B, _arquivo_do_escritorio

CHAVE = "sb_secret_FICTICIA_DE_TESTE_0123456789"
precisa = pytest.mark.skipif(not (Path("/usr/bin/rclone").is_file() and Path("/usr/bin/openssl").is_file()),
                             reason="rclone ou openssl indisponível")


@pytest.fixture(autouse=True)
def config_vazia(tmp_path, monkeypatch):
    config = tmp_path / "rclone.conf"
    config.touch()
    monkeypatch.setenv("RCLONE_CONFIG", str(config))


class _Banco:
    """PostgREST em HTTPS local. `linhas` é a tabela organizacoes; `modo` força falhas; `pedidos` guarda os
    cabeçalhos recebidos (para conferir a chave)."""

    def __init__(self, tmp_path: Path, linhas: list[dict], porta: int = 0):
        self.emulador, self.modo, self.pedidos = _PostgREST(linhas), "ok", []
        self.cert = tmp_path / "cert.pem"
        chave = tmp_path / "key.pem"
        if not self.cert.exists():
            subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", str(chave),
                            "-out", str(self.cert), "-days", "1", "-subj", "/CN=localhost",
                            "-addext", "subjectAltName=DNS:localhost"], check=True, capture_output=True)
        banco = self

        class Tratador(BaseHTTPRequestHandler):
            def do_GET(self):
                banco.pedidos.append((self.path, dict(self.headers)))
                if banco.modo == "erro":
                    return self._enviar(500, b'{"message":"erro"}', {})
                if banco.modo == "html":
                    return self._enviar(200, b"<html>manutencao</html>", {"Content-Type": "text/html"})
                if banco.modo == "redireciona":
                    return self._enviar(302, b"", {"Location": f"https://localhost:{banco.porta}/outro{self.path}"})
                cab = dict(self.headers)
                resposta = banco.emulador("GET", f"https://banco{self.path}", headers=cab)
                corpo = resposta.corpo
                faixa = resposta.headers["Content-Range"]
                if banco.modo == "cortada":
                    corpo, faixa = corpo[:-1], faixa.rsplit("/", 1)[0] + f"/{len(banco.emulador.linhas) + 1}"
                self._enviar(200, json.dumps(corpo).encode(), {"Content-Range": faixa, "Content-Type": "application/json"})

            def _enviar(self, codigo, corpo, cabecalhos):
                self.send_response(codigo)
                for k, v in cabecalhos.items():
                    self.send_header(k, v)
                self.send_header("Content-Length", str(len(corpo)))
                self.end_headers()
                self.wfile.write(corpo)

            def log_message(self, *a):
                pass

        self.servidor = ThreadingHTTPServer(("127.0.0.1", porta), Tratador)
        contexto = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        contexto.load_cert_chain(str(self.cert), str(chave))
        self.servidor.socket = contexto.wrap_socket(self.servidor.socket, server_side=True)
        self.porta = self.servidor.server_port
        threading.Thread(target=self.servidor.serve_forever, daemon=True).start()

    @property
    def linhas(self):
        return self.emulador.linhas

    def parar(self):
        self.servidor.shutdown()
        self.servidor.server_close()


def _porta_livre() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _casa(tmp_path: Path, porta: int) -> Path:
    casa = tmp_path / "casa"
    casa.mkdir(exist_ok=True)
    (casa / "config.json").write_text(json.dumps({"portal": {"supabase_url": f"https://localhost:{porta}",
                                                             "chave_service_role": CHAVE}}), encoding="utf-8")
    return casa


def _rodar(raiz: Path, destino: Path, casa: Path, cert: Path) -> list[tuple[str, int, str]]:
    """ExecStartPre/ExecStart em ordem (o primeiro que falha sem '-' encerra) e ExecStopPost sempre. O config.json do
    robô (/home/lotivisse/xml/app/robo/config.json) vira o do teste; sem proxy, como numa unidade do systemd."""
    trocas = [('"gdrive:${PASTA_DRIVE}"', shlex.quote(str(destino))), ("gdrive:${PASTA_DRIVE}", shlex.quote(str(destino))),
              ("/home/lotivisse/xml/app/robo/config.json", str(casa / "config.json")),
              ("/home/lotivisse/xml/arquivos", str(raiz)), ("/home/lotivisse/xml/app", str(REPO)),
              ("/home/lotivisse/xml/", f"{casa}/")]
    ambiente = {k: v for k, v in os.environ.items() if "proxy" not in k.lower()}
    ambiente.update(SSL_CERT_FILE=str(cert), PYTHONDONTWRITEBYTECODE="1")
    resultado, falhou = [], False
    for diretiva, comando in _linhas_da_unidade():
        if diretiva != "ExecStopPost" and falhou:
            continue
        ignora = comando.startswith("-")
        for de, para in trocas:
            comando = comando.replace(de, para)
        argv = shlex.split(comando.lstrip("-"))
        r = subprocess.run(argv, capture_output=True, text=True, timeout=120, env=ambiente)
        resultado.append((diretiva, r.returncode, r.stdout + r.stderr))
        if diretiva != "ExecStopPost" and r.returncode and not ignora:
            falhou = True
    return resultado


def _novo(raiz: Path, org: str, nome: str) -> Path:
    arquivo = _arquivo_do_escritorio(raiz, org, nome)
    cinco_min = time.time() - 300  # passou do --min-age 2m
    os.utime(arquivo, (cinco_min, cinco_min))
    return arquivo


def _robo_parado(raiz: Path, suspensos_no_disco: list[str]):
    """Última lista que o robô gravou antes de parar, há 15 min (vencida pela S1)."""
    suspensos.gravar(raiz, suspensos_no_disco, agora=datetime.now(timezone.utc) - timedelta(minutes=15))


def _chegou(destino: Path, raiz: Path, arquivo: Path) -> bool:
    return (destino / arquivo.relative_to(raiz)).is_file()


@precisa
def test_o10_robo_parado_banco_no_ar_suspenso_nao_recebe_e_o_vizinho_recebe(tmp_path):
    raiz, destino = tmp_path / "raiz", tmp_path / "drive"
    raiz.mkdir()
    destino.mkdir()
    _robo_parado(raiz, [])
    banco = _Banco(tmp_path, [_linha(A, False), _linha(B, True)])  # A suspenso depois de o robô parar
    try:
        casa = _casa(tmp_path, banco.porta)
        for ciclo in (1, 2, 3):
            a, b = _novo(raiz, A, f"a{ciclo}.xml"), _novo(raiz, B, f"b{ciclo}.xml")
            passos = _rodar(raiz, destino, casa, banco.cert)
            assert not _chegou(destino, raiz, a), f"ciclo {ciclo}: arquivo novo do suspenso enviado"
            assert _chegou(destino, raiz, b), f"ciclo {ciclo}: o vizinho não recebeu: {[(d, c) for d, c, _ in passos]}"
    finally:
        banco.parar()


@precisa
def test_o11_robo_e_banco_parados_nada_sai_e_com_o_banco_de_volta_o_vizinho_recebe(tmp_path):
    raiz, destino = tmp_path / "raiz", tmp_path / "drive"
    raiz.mkdir()
    destino.mkdir()
    _robo_parado(raiz, [A])
    porta = _porta_livre()
    casa = _casa(tmp_path, porta)
    _Banco(tmp_path, []).parar()  # só para gerar o certificado
    a, b = _novo(raiz, A, "a.xml"), _novo(raiz, B, "b.xml")
    lista = (raiz / "_diagnostico" / suspensos.LISTA).read_bytes()
    passos = _rodar(raiz, destino, casa, tmp_path / "cert.pem")
    assert not _chegou(destino, raiz, a) and not _chegou(destino, raiz, b), "banco fora: nada pode sair"
    assert ("ExecStopPost", 0) in [(d, c) for d, c, _ in passos]
    assert (raiz / "_diagnostico" / suspensos.LISTA).read_bytes() == lista
    banco = _Banco(tmp_path, [_linha(A, False), _linha(B, True)], porta=porta)
    try:
        _rodar(raiz, destino, casa, banco.cert)
        assert not _chegou(destino, raiz, a)
        assert _chegou(destino, raiz, b), "banco de volta, robô parado: o vizinho continua sem receber"
    finally:
        banco.parar()


@precisa
def test_o12_reativacao_com_o_robo_parado_segue_pelo_timer_uma_vez(tmp_path):
    raiz, destino = tmp_path / "raiz", tmp_path / "drive"
    raiz.mkdir()
    destino.mkdir()
    suspensos.gravar(raiz, [], agora=datetime.now(timezone.utc) - timedelta(days=3))
    _robo_parado(raiz, [A])  # A suspenso há 3 dias; o robô parou há 15 min
    retido = _arquivo_do_escritorio(raiz, A, "retido.xml", dias=2)
    banco = _Banco(tmp_path, [_linha(A, True), _linha(B, True)])  # A liberado com o robô parado
    try:
        casa = _casa(tmp_path, banco.porta)
        _rodar(raiz, destino, casa, banco.cert)
        assert _chegou(destino, raiz, retido), "o retido do reativado não seguiu"
        assert suspensos.reativados_pendentes(raiz) == [], "a cópia única do reativado não foi concluída"
    finally:
        banco.parar()


@precisa
@pytest.mark.parametrize("mudanca", [{"ativo": False}, {"drive_rotas": {"sefaz_pb": "preparando"}}], ids=["suspenso", "rota nova"])
def test_mudanca_no_meio_do_ciclo_vale_para_a_copia_do_mesmo_ciclo(tmp_path_factory, monkeypatch, mudanca):
    """A cópia do reativado pode demorar. Quem é suspenso, ou sai da entrega antiga, enquanto ela roda não recebe mais nada."""
    tmp_path = tmp_path_factory.mktemp("c")  # caminho curto, como na VPS
    raiz, destino = tmp_path / "raiz", tmp_path / "drive"
    raiz.mkdir()
    destino.mkdir()
    banco = _Banco(tmp_path, [_linha(A, True), _linha(B, True)])
    executar, mudou = subprocess.run, []

    def durante_o_reativado(argv, **k):
        resultado = executar(argv, **k)
        if "--reativados" in argv:
            next(linha for linha in banco.linhas if linha["id"] == A).update(mudanca)
            mudou.append(argv)
        return resultado
    try:
        casa = _casa(tmp_path, banco.porta)
        outra_origem, b = _novo(raiz, A, "a.xml"), _novo(raiz, B, "b.xml")
        with abrir_empresa(raiz, ContextoArmazenamento("portal", A, "sefaz_pb", "ie", "160100003", "Padaria", "15", "Contábil")) as empresa:
            a = pasta_da_competencia(empresa, "2026-11") / "a.zip"
        a.write_bytes(b"PK")
        os.utime(a, (time.time() - 300,) * 2)
        monkeypatch.setattr(subprocess, "run", durante_o_reativado)
        passos = _rodar(raiz, destino, casa, banco.cert)
        assert len(mudou) == 1 and all(codigo == 0 for _, codigo, _ in passos), passos
        assert not _chegou(destino, raiz, a), "a cópia usou a lista feita antes da mudança"
        assert _chegou(destino, raiz, outra_origem) == ("drive_rotas" in mudanca), "a rota só tira a pasta do ATF; a suspensão tira tudo"
        assert _chegou(destino, raiz, b), "o vizinho não recebeu"
    finally:
        banco.parar()


@precisa
def test_o14_consulta_antiga_que_termina_depois_nao_vence_a_nova(tmp_path, monkeypatch):
    raiz, destino = tmp_path / "raiz", tmp_path / "drive"
    raiz.mkdir()
    destino.mkdir()
    suspensos.gravar(raiz, [])
    vista_antiga = _PostgREST([_linha(A, True), _linha(B, True)])  # o robô leu antes da suspensão de A
    leu, solta = threading.Event(), threading.Event()

    def banco_lento(*args, **kw):
        resposta = vista_antiga(*args, **kw)
        leu.set()
        solta.wait(30)
        return resposta

    robo = _robo(raiz, vista_antiga, monkeypatch)
    import robo_xml
    monkeypatch.setattr(robo_xml.requests, "request", banco_lento)
    t = threading.Thread(target=robo._gravar_suspensos)
    t.start()
    banco = _Banco(tmp_path, [_linha(A, False), _linha(B, True)])  # a PO suspendeu A; o timer consulta agora
    try:
        assert leu.wait(10)
        _rodar(raiz, destino, _casa(tmp_path, banco.porta), banco.cert)
    finally:
        solta.set()
        t.join(30)
        banco.parar()
    assert A in suspensos.suspensos_para_copia(raiz), "a resposta antiga do robô ressuscitou A como ativo"
    assert suspensos.reativados_pendentes(raiz) == [], "reativado inventado"


# --------------------------------------------------- guardas: passam hoje e precisam continuar passando com a S6
@precisa
@pytest.mark.parametrize("modo", ["erro", "html", "cortada", "redireciona"])
def test_o15_resposta_ruim_do_banco_nao_muda_a_lista_e_a_chave_nao_aparece(tmp_path, modo):
    raiz, destino = tmp_path / "raiz", tmp_path / "drive"
    raiz.mkdir()
    destino.mkdir()
    suspensos.gravar(raiz, [A])  # lista do robô ainda válida
    lista = (raiz / "_diagnostico" / suspensos.LISTA).read_bytes()
    banco = _Banco(tmp_path, [_linha(A, True), _linha(B, True)])
    banco.modo = modo
    try:
        casa = _casa(tmp_path, banco.porta)
        passos = _rodar(raiz, destino, casa, banco.cert)
    finally:
        banco.parar()
    assert (raiz / "_diagnostico" / suspensos.LISTA).read_bytes() == lista
    saidas = "".join(s for _, _, s in passos) + "".join(p.read_text(errors="replace") for p in casa.glob("*.log"))
    assert CHAVE not in saidas, "a chave apareceu na saída da unidade"
    redirecionados = [cab for caminho, cab in banco.pedidos if caminho.startswith("/outro")]
    assert not any(CHAVE in str(v) for cab in redirecionados for v in cab.values()), "a chave seguiu o redirecionamento"


def test_g1_lista_no_futuro_nao_trava_a_atualizacao(tmp_path):
    """Relógio que voltou (ou lista editada): a lista gravada com data à frente não pode impedir as próximas
    gravações. Com a regra 'só grava se for mais nova' da S6, este teste falharia."""
    raiz = tmp_path / "raiz"
    raiz.mkdir()
    suspensos.gravar(raiz, [A], agora=datetime.now(timezone.utc) + timedelta(minutes=30))
    suspensos.gravar(raiz, [A, B])
    assert suspensos.suspensos_para_copia(raiz) == sorted([A, B])
