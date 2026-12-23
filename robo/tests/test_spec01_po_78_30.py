"""PO-78-30 (22/12/2026): com o robô desligado, os OUTROS escritórios continuam recebendo no Drive; o suspenso não
recebe nada novo, por nenhum caminho e em nenhuma área. Oráculos 10 a 15 da seção S6 de
docs/engineering/V1.0.0-SPEC01-DESENHO.md e o oráculo das áreas (PO-78-28/30).

Testes de caixa-preta, independentes da implementação:
- a unidade é a seção [Service] de servidor/drive.sh, executada linha a linha com bash, /usr/bin/flock e rclone
  local → local de verdade. Só os caminhos são trocados (VPS → pastas temporárias) e /usr/bin/python3 roda com -S,
  sem os pacotes instalados (na VPS ele não tem requests);
- o banco é um PostgREST fictício em HTTPS local (certificado autoassinado, SSL_CERT_FILE), com paginação de no
  máximo 1000 linhas, Content-Range e count=exact, chave conferida no cabeçalho apikey;
- a configuração é um config.json fictício no lugar do da VPS (app/robo/config.json), com a chave do banco falso.
Nenhum serviço real; nenhuma credencial real. Robô parado = lista em disco gravada há um dia."""
from __future__ import annotations

import json
import os
import shutil
import ssl
import subprocess
import sys
import threading
import time
import uuid
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qsl, urlparse

import pytest

import suspensos
from armazenamento import (ContextoArmazenamento, abrir_empresa, area_do_contexto, criar_subpasta_validada,
                           pasta_da_competencia)

ROBO = Path(__file__).resolve().parent.parent
REPO = ROBO.parent
RCLONE, FLOCK, PY_SISTEMA, OPENSSL = (Path(p) for p in ("/usr/bin/rclone", "/usr/bin/flock", "/usr/bin/python3",
                                                         "/usr/bin/openssl"))
pytestmark = pytest.mark.skipif(not all(p.is_file() for p in (RCLONE, FLOCK, PY_SISTEMA, OPENSSL)),
                                reason="rclone, flock, python3 do sistema ou openssl indisponível")

A = "00000000-0000-4000-8000-0000000000a1"  # suspenso
B = "00000000-0000-4000-8000-0000000000b1"  # vizinho ativo
Z = "00000000-0000-4000-8000-0000000000c1"  # suspenso há muito tempo
R = "00000000-0000-4000-8000-0000000000d1"  # reativado
X = "00000000-0000-4000-8000-0000000000e1"
Y = "00000000-0000-4000-8000-0000000000f1"
CNPJ = "11222333000181"
AREAS = ("_cache", "_nao_identificados", "_sem_empresa", "_relatorios")
SEM_PROXY = {"HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy"}


def _agora() -> datetime:
    return datetime.now(timezone.utc)


# ------------------------------------------------------------------ banco fictício (PostgREST mínimo em HTTPS)
@pytest.fixture(scope="session")
def certificado(tmp_path_factory):
    pasta = tmp_path_factory.mktemp("tls")
    cert, chave = pasta / "cert.pem", pasta / "chave.pem"
    subprocess.run([str(OPENSSL), "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "2", "-subj", "/CN=localhost",
                    "-addext", "subjectAltName=DNS:localhost,IP:127.0.0.1", "-keyout", str(chave), "-out", str(cert)],
                   check=True, capture_output=True, timeout=60)
    return cert, chave


class Banco:
    """organizacoes(id, ativo, suspensa_em, suspensao_efetiva_em) e o RPC xml_confirmar_suspensoes. modo: ok, erro,
    html, cortada (total maior que as linhas entregues), redireciona (302 para outro servidor)."""

    def __init__(self, chave: str, certificado, alvo_redirecionamento: str = ""):
        self.chave, self.cert = chave, certificado
        self.orgs: dict[str, dict] = {}
        self.modo = "ok"
        self.alvo = alvo_redirecionamento
        self.pedidos: list[tuple[str, str, bool]] = []
        self.trava = threading.Lock()
        self._segurar = False
        self.segurado, self.liberar = threading.Event(), threading.Event()
        self.porta = 0
        self.srv = None

    @property
    def url(self) -> str:
        return f"https://localhost:{self.porta}"

    def org(self, org: str, ativo: bool):
        with self.trava:
            linha = self.orgs.setdefault(org, {"ativo": True, "suspensa_em": None, "suspensao_efetiva_em": None})
            if linha["ativo"] != ativo:
                linha.update(ativo=ativo, suspensao_efetiva_em=None,
                             suspensa_em=None if ativo else _agora().isoformat())

    def segurar_proxima_leitura(self):
        """A próxima leitura de organizacoes responde com o estado da chegada, só depois de liberar."""
        self._segurar = True
        self.segurado.clear()
        self.liberar.clear()

    def iniciar(self):
        banco = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _enviar(self, codigo, corpo: bytes, tipo="application/json", extra=None):
                self.send_response(codigo)
                self.send_header("Content-Type", tipo)
                for k, v in (extra or {}).items():
                    self.send_header(k, v)
                self.send_header("Content-Length", str(len(corpo)))
                self.end_headers()
                self.wfile.write(corpo)

            def _conferir(self) -> bool:
                ok = self.headers.get("apikey") == banco.chave
                banco.pedidos.append((self.command, self.path, ok))
                if not ok:
                    self._enviar(401, b'{"message":"chave"}')
                return ok

            def do_GET(self):
                if not self._conferir():
                    return
                u = urlparse(self.path)
                if u.path != "/rest/v1/organizacoes":
                    return self._enviar(404, b'{"message":"nada"}')
                if banco.modo == "erro":
                    return self._enviar(500, b'{"message":"erro interno"}')
                if banco.modo == "html":
                    return self._enviar(200, b"<html><body>Manutencao</body></html>", "text/html")
                if banco.modo == "redireciona":
                    return self._enviar(302, b"", extra={"Location": banco.alvo + self.path})
                with banco.trava:
                    linhas = [{"id": o, **v} for o, v in sorted(banco.orgs.items())]
                if banco._segurar:
                    banco._segurar = False
                    banco.segurado.set()
                    banco.liberar.wait(60)
                params = parse_qsl(u.query, keep_blank_values=True)
                for k, v in params:
                    if k in ("select", "order", "limit", "offset"):
                        continue
                    op, _, val = v.partition(".")
                    alvo = {"is": {"false": False, "true": True, "null": None}.get(val, val), "eq": val}.get(op)
                    linhas = [l for l in linhas if l.get(k) == alvo or (op == "eq" and str(l.get(k)) == val)]
                total = len(linhas)
                q = dict(params)
                inicio, fim = int(q.get("offset", 0)), None
                if "limit" in q:
                    fim = inicio + int(q["limit"])
                faixa = self.headers.get("Range")
                if faixa and "-" in faixa:
                    a, _, b = faixa.partition("-")
                    inicio, fim = int(a), (int(b) + 1 if b else None)
                fim = min(x for x in (fim, inicio + 1000) if x is not None)  # max-rows do PostgREST
                if banco.modo == "cortada":
                    total += 7
                pagina = linhas[inicio:fim]
                cols = q.get("select", "*")
                if cols != "*":
                    pagina = [{c: l.get(c) for c in cols.split(",")} for l in pagina]
                conta = str(total) if "count=exact" in (self.headers.get("Prefer") or "") else "*"
                cr = f"{inicio}-{inicio + len(pagina) - 1}/{conta}" if pagina else f"*/{conta}"
                parcial = conta != "*" and len(pagina) < total
                self._enviar(206 if parcial else 200, json.dumps(pagina).encode(), extra={"Content-Range": cr})

            def do_POST(self):
                corpo = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                if not self._conferir():
                    return
                if urlparse(self.path).path != "/rest/v1/rpc/xml_confirmar_suspensoes" or banco.modo != "ok":
                    return self._enviar(404 if banco.modo == "ok" else 500, b'{"message":"nada"}')
                p = json.loads(corpo or b"{}")
                n = 0
                with banco.trava:
                    for org, marca in zip(p.get("p_orgs") or [], p.get("p_suspensas_em") or [None] * 10**4):
                        l = banco.orgs.get(org)
                        if l and not l["ativo"] and l["suspensao_efetiva_em"] is None and l["suspensa_em"] == marca:
                            l["suspensao_efetiva_em"] = _agora().isoformat()
                            n += 1
                self._enviar(200, json.dumps(n).encode())

        ThreadingHTTPServer.allow_reuse_address = True
        self.srv = ThreadingHTTPServer(("127.0.0.1", self.porta), H)
        self.srv.daemon_threads = True
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.load_cert_chain(*self.cert)
        self.srv.socket = ctx.wrap_socket(self.srv.socket, server_side=True)
        self.porta = self.srv.server_address[1]
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        return self

    def parar(self):
        if self.srv is not None:
            self.liberar.set()
            self.srv.shutdown()
            self.srv.server_close()
            self.srv = None


# ------------------------------------------------------------------ a unidade de servidor/drive.sh, linha a linha
def _linhas_da_unidade() -> list[tuple[str, bool, str]]:
    texto = (REPO / "servidor" / "drive.sh").read_text(encoding="utf-8")
    i = texto.index("[Service]")
    unidade = texto[i:texto.index("\nEOF", i)].replace("\\\n", " ")
    linhas = []
    for linha in unidade.splitlines():
        diretiva, _, cmd = linha.partition("=")
        if diretiva in ("ExecStartPre", "ExecStart", "ExecStopPost"):
            linhas.append((diretiva, cmd.startswith("-"), cmd.lstrip("-")))
    return linhas


class Ambiente:
    def __init__(self, base: Path, banco: Banco, alvo: Banco, cert: Path):
        self.base, self.banco, self.alvo, self.cert = base, banco, alvo, cert
        self.raiz, self.destino, self.log = base / "arquivos", base / "drive", base / "drive.log"
        self.raiz.mkdir()
        self.destino.mkdir()
        (base / "rclone.conf").touch()
        self.app = base / "app"
        robo = self.app / "robo"
        robo.mkdir(parents=True)
        for item in ROBO.iterdir():  # o código do repositório; o config.json é o fictício
            if item.name not in ("config.json", "__pycache__", "tests"):
                (robo / item.name).symlink_to(item)
        self.config = robo / "config.json"
        self.escrever_config(banco.url)
        self.saidas: list[str] = []
        self.extra_env: dict[str, str] = {}

    def escrever_config(self, url: str):
        self.config.write_text(json.dumps({"portal": {"supabase_url": url, "chave_service_role": self.banco.chave},
                                           "pastas": {"destino": str(self.raiz)}}), encoding="utf-8")
        self.config.chmod(0o600)

    def env(self) -> dict[str, str]:
        env = {k: v for k, v in os.environ.items() if k not in SEM_PROXY}
        env.update(RCLONE_CONFIG=str(self.base / "rclone.conf"), SSL_CERT_FILE=str(self.cert),
                   REQUESTS_CA_BUNDLE=str(self.cert), NO_PROXY="localhost,127.0.0.1", no_proxy="localhost,127.0.0.1",
                   PASTA_DRIVE="fict", **self.extra_env)
        return env

    def unidade(self) -> list[tuple[str, bool, int]]:
        """Semântica oneshot: ExecStartPre e ExecStart em ordem, o primeiro que falha sem '-' encerra; ExecStopPost
        sempre."""
        res, falhou = [], False
        for diretiva, ignora, cmd in _linhas_da_unidade():
            if falhou and diretiva != "ExecStopPost":
                continue
            c = (cmd.replace('"gdrive:${PASTA_DRIVE}"', str(self.destino))
                 .replace("gdrive:${PASTA_DRIVE}", str(self.destino))
                 .replace("/home/lotivisse/xml/arquivos", str(self.raiz))
                 .replace("/home/lotivisse/xml/app", str(self.app))
                 .replace("/home/lotivisse/xml/drive.log", str(self.log))
                 .replace("/usr/bin/python3 ", f"{PY_SISTEMA} -S "))
            assert not any(p in c for p in ("/home/lotivisse", "/etc/lotivisse", "gdrive:")), \
                f"caminho da VPS não mapeado no teste: {c}"
            assert self.banco.chave not in c, "a chave não pode ir na linha de comando"
            r = subprocess.run(["bash", "-c", c], env=self.env(), capture_output=True, text=True, timeout=300)
            self.saidas += [r.stdout, r.stderr]
            res.append((diretiva, ignora, r.returncode))
            if r.returncode and not ignora and diretiva != "ExecStopPost":
                falhou = True
        return res


@pytest.fixture
def amb(tmp_path_factory, certificado):
    chave = "sb_secret_FICTICIA_" + uuid.uuid4().hex
    alvo = Banco(chave, certificado).iniciar()  # destino do redirecionamento: não pode receber nada
    banco = Banco(chave, certificado, alvo.url).iniciar()
    ambiente = Ambiente(tmp_path_factory.mktemp("v"), banco, alvo, certificado[0])
    yield ambiente
    banco.parar()
    alvo.parar()


# ------------------------------------------------------------------ dados fictícios
def _envelhecer(caminho: Path, dias: float = 0.0, minutos: float = 5):
    t = time.time() - dias * 86400 - minutos * 60  # --min-age 2m: o recém-gravado espera o próximo ciclo
    os.utime(caminho, (t, t))


def _nota(raiz: Path, org: str, nome: str, dias: float = 0.0, tamanho: int = 0) -> Path:
    ctx = ContextoArmazenamento("portal", org, "nfe_emitidas", "cnpj", CNPJ, "Padaria", "15", "Contábil")
    with abrir_empresa(raiz, ctx) as empresa:
        pasta = criar_subpasta_validada(pasta_da_competencia(empresa, "2026-12"), "NF-e Emitidas")
    arq = pasta / nome
    arq.write_bytes(os.urandom(tamanho) if tamanho else f"<nfe>{org}{nome}</nfe>".encode())
    _envelhecer(arq, dias)
    return arq.relative_to(raiz)


def _na_area(raiz: Path, org: str, area: str, nome: str, dias: float = 0.0) -> Path:
    chave = CNPJ if area == "_cache" else "00000000-0000-4000-8000-00000000e5e5"
    arq = area_do_contexto(raiz, area, "portal", org, chave) / nome
    arq.write_bytes(f"<x>{org}{area}{nome}</x>".encode())
    _envelhecer(arq, dias)
    return arq.relative_to(raiz)


def _lista(raiz: Path, fora: list[str], ha: timedelta, ativos: list[str] | None = None):
    """A lista que o robô gravou há `ha` (robô parado desde então)."""
    if "ativos" in suspensos.gravar.__code__.co_varnames:
        suspensos.gravar(raiz, fora, agora=_agora() - ha, ativos=ativos)
    else:
        suspensos.gravar(raiz, fora, agora=_agora() - ha)


def _do_escritorio(destino: Path, org: str) -> list[str]:
    """Tudo no destino com o uuid do escritório em qualquer parte do caminho (inclusive .partial do rclone)."""
    return sorted(p.relative_to(destino).as_posix() for p in destino.rglob("*") if p.is_file() and org in str(p))


def _registro(raiz: Path) -> dict[str, bytes]:
    """O que decide a cópia. Fora o registro das falhas da consulta, criado depois deste oráculo: só alimenta o aviso."""
    diag = raiz / "_diagnostico"
    return {p.name: p.read_bytes() for p in sorted(diag.glob("*.json")) if p.name != suspensos.CONSULTA_ENVIO}


ROBO_PARADO = timedelta(days=1)


# ------------------------------------------------------------------ oráculos
def test_o10_robo_parado_banco_no_ar_suspenso_nao_recebe_e_vizinho_recebe_em_tres_ciclos(amb):
    amb.banco.org(B, True)
    amb.banco.org(Z, False)
    _lista(amb.raiz, [Z], ROBO_PARADO, ativos=[A, B])
    amb.banco.org(A, True)
    amb.banco.org(A, False)  # suspenso no portal depois que o robô parou: não está na lista em disco
    for ciclo in range(3):
        a = _nota(amb.raiz, A, f"a{ciclo}.xml")
        b = _nota(amb.raiz, B, f"b{ciclo}.xml")
        res = amb.unidade()
        assert (amb.destino / b).is_file(), (ciclo, res)
        assert not _do_escritorio(amb.destino, A), (ciclo, res)
        assert not (amb.destino / a).exists()


def test_o11_robo_e_banco_parados_nada_sai_e_com_o_banco_de_volta_o_vizinho_recebe(amb):
    amb.banco.org(A, False)
    amb.banco.org(B, True)
    _lista(amb.raiz, [Z], ROBO_PARADO, ativos=[A, B])  # A suspenso depois da parada do robô
    amb.banco.parar()  # banco fora do ar: conexão recusada
    a = _nota(amb.raiz, A, "a.xml")
    b = _nota(amb.raiz, B, "b.xml")
    registro = _registro(amb.raiz)
    res = amb.unidade()
    assert not any(amb.destino.rglob("*")), res  # nada para ninguém
    assert _registro(amb.raiz) == registro  # a lista anterior fica intacta
    assert res[-1][0] == "ExecStopPost" and res[-1][2] == 0, res
    amb.banco.iniciar()  # mesma porta; o robô continua parado
    res = amb.unidade()
    assert (amb.destino / b).is_file(), res
    assert not _do_escritorio(amb.destino, A), res
    assert not (amb.destino / a).exists()


def test_o12_reativacao_com_o_robo_parado_o_retido_segue_pelo_timer_uma_vez(amb):
    _lista(amb.raiz, [R, Z], timedelta(days=50))  # R suspenso há 50 dias
    _lista(amb.raiz, [R, Z], ROBO_PARADO)  # robô parado há um dia; R reativado no portal depois disso
    amb.banco.org(R, True)
    amb.banco.org(Z, False)
    guardado = _nota(amb.raiz, R, "guardado-40d.xml", dias=40)
    durante = _nota(amb.raiz, R, "durante.xml", dias=1)
    res = amb.unidade()
    assert (amb.destino / guardado).is_file() and (amb.destino / durante).is_file(), res
    assert R not in suspensos.reativados_pendentes(amb.raiz)
    (amb.destino / guardado).unlink()  # o escritório apagou do Drive depois da reativação
    res = amb.unidade()
    assert not (amb.destino / guardado).exists(), res  # a cópia única não se repete


@pytest.mark.parametrize("banco_falha", [False, True], ids=["suspenso", "consulta_falhou"])
def test_o13_suspensao_durante_a_copia_de_outro_reativado_com_o_robo_parado_a_copia_dele_nao_comeca(amb, banco_falha):
    _lista(amb.raiz, [X, Y, Z], timedelta(days=50))
    _lista(amb.raiz, [X, Y, Z], ROBO_PARADO)
    for org in (X, Y):
        amb.banco.org(org, True)  # os dois reativados no portal com o robô parado
        for i in range(40):
            _nota(amb.raiz, org, f"n{i:02d}.xml", tamanho=100_000)
    amb.banco.org(Z, False)
    amb.extra_env["RCLONE_BWLIMIT"] = "1M"  # tempo para alterar o segundo enquanto o primeiro ainda copia
    primeiro: list[str] = []
    fim = threading.Event()

    def vigiar():  # assim que a cópia de um reativado começa, o outro é suspenso de novo no portal
        while not fim.is_set():
            for org, outro in ((X, Y), (Y, X)):
                if _do_escritorio(amb.destino, org):
                    primeiro.append(org)
                    amb.banco.org(outro, False)
                    if banco_falha:
                        amb.banco.modo = "erro"
                    return
            time.sleep(0.05)

    t = threading.Thread(target=vigiar, daemon=True)
    t.start()
    try:
        res = amb.unidade()
    finally:
        fim.set()
        t.join(5)
    assert primeiro, f"nenhuma cópia de reativado começou: {res}"
    outro = Y if primeiro[0] == X else X
    primeiro_total = len(_do_escritorio(amb.destino, primeiro[0]))
    segundo_total = len(_do_escritorio(amb.destino, outro))
    print(f"primeiro={primeiro_total}, suspenso={segundo_total}, banco_falha={banco_falha}")
    assert segundo_total == 0, res
    assert primeiro_total == 40, res
    if banco_falha:
        assert outro in suspensos.reativados_pendentes(amb.raiz)
        amb.banco.modo = "ok"
    res = amb.unidade()
    assert not _do_escritorio(amb.destino, outro), res


_ROBO_ANTIGO = """
import sys
sys.path.insert(0, sys.argv[1])
import robo_xml
r = object.__new__(robo_xml.Robo)
r.cfg = {"pastas": {"destino": sys.argv[2]}}
r.portal = robo_xml.Portal(sys.argv[3], sys.argv[4], timeout=60)
r.parar, r.lista_drive_em = False, None
r._gravar_suspensos()
"""


def test_o14_consulta_antiga_que_termina_depois_da_nova_nao_ressuscita_o_suspenso(amb, tmp_path):
    for org in (Y, B):
        amb.banco.org(org, True)
    amb.banco.org(Z, False)
    _lista(amb.raiz, [Z], timedelta(seconds=20), ativos=[Y, B])  # robô ligado
    y = _nota(amb.raiz, Y, "y.xml")
    script = tmp_path / "robo_antigo.py"
    script.write_text(_ROBO_ANTIGO, encoding="utf-8")
    amb.banco.segurar_proxima_leitura()
    robo = subprocess.Popen([sys.executable, str(script), str(ROBO), str(amb.raiz), amb.banco.url, amb.banco.chave],
                            env=amb.env(), stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    try:
        assert amb.banco.segurado.wait(30), "o robô não consultou o banco"
        amb.banco.org(Y, False)  # suspenso depois do início da consulta do robô
        res = amb.unidade()  # o timer consulta agora (consulta nova)
    finally:
        amb.banco.liberar.set()
        saida, _ = robo.communicate(timeout=120)
    amb.saidas.append(saida)
    lista = json.loads((amb.raiz / "_diagnostico" / suspensos.LISTA).read_text(encoding="utf-8"))
    assert Y in lista["suspensos"], (lista, res, saida)
    assert Y not in suspensos.reativados_pendentes(amb.raiz)
    amb.banco.parar()
    res = amb.unidade()
    assert not _do_escritorio(amb.destino, Y), res
    assert not (amb.destino / y).exists()


def test_o15_resposta_ruim_do_banco_nao_muda_a_lista_e_a_chave_nao_aparece(amb):
    amb.banco.org(B, True)
    amb.banco.org(Z, False)
    _lista(amb.raiz, [Z], timedelta(minutes=1), ativos=[A, B])
    amb.banco.org(A, True)
    amb.banco.org(A, False)
    res = amb.unidade()  # controle: com a resposta certa o timer grava a lista com A
    lista = json.loads((amb.raiz / "_diagnostico" / suspensos.LISTA).read_text(encoding="utf-8"))
    assert A in lista["suspensos"], (lista, res)
    amb.banco.org(A, True)  # a resposta ruim, se aceita, liberaria A
    for modo in ("erro", "html", "cortada", "redireciona"):
        amb.banco.modo = modo
        registro = _registro(amb.raiz)
        res = amb.unidade()
        assert _registro(amb.raiz) == registro, (modo, res)
    assert amb.alvo.pedidos == [], "redirecionamento seguido: a chave foi para outro servidor"
    vistos = "\n".join(amb.saidas)
    vistos += amb.log.read_text(encoding="utf-8", errors="replace") if amb.log.exists() else ""
    for pasta in (amb.raiz, amb.destino):
        vistos += "\n".join(p.read_bytes().decode("utf-8", "replace") for p in pasta.rglob("*") if p.is_file())
    assert amb.banco.chave not in vistos


@pytest.mark.parametrize("area", AREAS)
def test_suspenso_nao_recebe_nada_e_a_area_interna_nao_sai_nem_do_vizinho(amb, area):
    """PO-78-28/30: nenhum arquivo com o uuid do suspenso, em qualquer parte do caminho, chega ao destino.
    O B supôs que as áreas internas vão ao Drive; o plano de isolamento (Drive: "publicar somente documentos finais") e
    o C (S7) decidem o contrário, para todos os escritórios."""
    amb.banco.org(A, False)
    amb.banco.org(B, True)
    _lista(amb.raiz, [A], timedelta(seconds=20), ativos=[B])  # robô ligado, lista em dia
    _nota(amb.raiz, A, "a.xml")
    _na_area(amb.raiz, A, area, "a-area.xml")
    interno = _na_area(amb.raiz, B, area, "b-area.xml")
    b = _nota(amb.raiz, B, "b.xml")
    res = amb.unidade()
    assert not _do_escritorio(amb.destino, A), res
    assert (amb.destino / b).is_file(), res
    assert not (amb.destino / interno).exists(), res


@pytest.mark.parametrize("area", AREAS)
def test_reativado_recebe_os_documentos_retidos_e_a_area_interna_fica_na_vps(amb, area):
    _lista(amb.raiz, [R], timedelta(days=50))
    _lista(amb.raiz, [R], timedelta(seconds=40))
    retidos = [_nota(amb.raiz, R, "retido-40d.xml", dias=40), _nota(amb.raiz, R, "retido-1d.xml", dias=1)]
    interno = _na_area(amb.raiz, R, area, "interno-1d.xml", dias=1)
    _lista(amb.raiz, [], timedelta(seconds=20), ativos=[R])  # robô ligado: reativado agora
    amb.banco.org(R, True)
    res = amb.unidade()
    faltam = [p.as_posix() for p in retidos if not (amb.destino / p).is_file()]
    assert not faltam, (faltam, res)
    assert (amb.raiz / interno).is_file() and not (amb.destino / interno).exists(), res
    assert R not in suspensos.reativados_pendentes(amb.raiz)


def test_indice_do_cache_regravado_a_cada_consulta_nao_deixa_a_copia_em_erro_em_todo_ciclo(amb):
    """Medido em a636afa: depois do primeiro envio, todo ciclo termina com o rclone em 6 ("immutable file modified"
    no indice.json do cache de NFS-e), a unidade fica como falha a cada 10 min e um conflito real não se distingue."""
    from nfse import Cache
    amb.banco.org(B, True)
    cache = Cache(area_do_contexto(amb.raiz, "_cache", "portal", B, CNPJ))
    codigos = []
    for ciclo in range(3):
        cache.indice["documentos"][str(ciclo + 1)] = {"tipo": "NFSE", "chave": "1" * 50, "xml": False}
        cache.indice["ultimo_nsu"] = ciclo + 1
        cache.salvar()  # a consulta seguinte regrava o índice
        _envelhecer(cache.pasta / "indice.json")
        _lista(amb.raiz, [], timedelta(seconds=20), ativos=[B])  # robô ligado
        codigos.append([c for d, _, c in amb.unidade() if d == "ExecStart"])
    assert codigos == [[0], [0], [0]], codigos
