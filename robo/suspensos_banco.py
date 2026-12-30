"""PO-78-30: a rotina de envio ao Drive (servidor/drive.sh) pergunta ao banco quem está suspenso, sem depender do robô.

Com o robô desligado, os outros escritórios continuam recebendo no Drive o que já foi baixado e o suspenso não recebe
nada novo. Uma falha preserva a lista em disco e interrompe esta execução antes de copiar.
A próxima execução fará outra consulta. Só biblioteca padrão: a unidade roda com o Python do sistema.

Uso: suspensos_banco.py <raiz dos arquivos> <config.json do robô>"""
from __future__ import annotations

import json
import logging
import os
import signal
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

import rotas_drive
import suspensos

log = logging.getLogger("suspensos_banco")
PRAZO_CONEXAO = 10
PRAZO_TOTAL = 25  # a unidade é um oneshot sem limite: um banco que responde aos poucos não pode prender o envio


class ConsultaInvalida(ValueError):
    """Mensagem própria, sem chave nem conteúdo da resposta: pode ir para o log."""


class _SemRedirecionamento(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):  # seguir levaria a chave a outro endereço
        return None


def _configuracao(caminho: Path) -> tuple[str, str]:
    portal = json.loads(caminho.read_text(encoding="utf-8-sig"))["portal"]
    url, chave = str(portal["supabase_url"]).strip().rstrip("/"), str(portal["chave_service_role"]).strip()
    if urllib.parse.urlsplit(url).scheme != "https" or not chave:
        raise ConsultaInvalida("endereço do banco sem HTTPS ou chave ausente no config.json")
    confirmado = os.environ.get("LOTIVISSE_XML_BANCO_CONFIRMADO", "").strip().rstrip("/")
    if confirmado and confirmado != url:  # a mesma conferência que o robô faz ao iniciar
        raise ConsultaInvalida("o banco do config.json não é o confirmado na instalação")
    return url, chave


def _pedidor(url: str, chave: str, tabela: str = "organizacoes"):
    abrir = urllib.request.build_opener(_SemRedirecionamento()).open
    cabecalhos = {"apikey": chave, "Prefer": "count=exact"}
    if not chave.startswith("sb_"):  # chave antiga (JWT), como em Portal
        cabecalhos["Authorization"] = f"Bearer {chave}"

    def pedir(params: dict[str, str]):
        pedido = urllib.request.Request(f"{url}/rest/v1/{tabela}?{urllib.parse.urlencode(params)}", headers=cabecalhos)
        with abrir(pedido, timeout=PRAZO_CONEXAO) as resposta:
            return json.loads(resposta.read()), resposta.headers.get("Content-Range", "")

    return pedir


def consultar(url: str, chave: str) -> tuple[list[str], list[str]]:
    return suspensos.ler_situacao(_pedidor(url, chave))


def consultar_rotas(url: str, chave: str):
    """Quem tem rota própria no Drive (Spec 03, 02-F). None: o banco ainda não tem a coluna."""
    pedir = _pedidor(url, chave)

    def pedir_rotas(params: dict[str, str]):
        try:
            return pedir(params)
        except urllib.error.HTTPError as erro:
            if erro.code == 400 and json.loads(erro.read()).get("code") == "42703":  # coluna inexistente
                return None
            raise

    return rotas_drive.ler_banco(pedir_rotas)


def _esgotado(*_):
    raise TimeoutError


def ativo_agora(org: str, config: Path) -> bool:
    """Uso manual, na pasta do ATF. A organização precisa existir na leitura completa, estar ativa e não ter rota própria no
    Drive (Spec 03, 02-F: ali só a entrega por tarefa escreve). A lista em disco pode ser de um ciclo antigo."""
    try:
        url, chave = _configuracao(config)
        signal.signal(signal.SIGALRM, _esgotado)
        signal.alarm(PRAZO_TOTAL)
        try:
            _, ativos = consultar(url, chave)
            rotas = consultar_rotas(url, chave)
        finally:
            signal.alarm(0)
        if rotas is not None and org in rotas[0]:
            log.warning("A pasta do ATF do escritório %s tem entrega própria no Drive", org)
            return False
        return org in ativos
    except Exception as erro:
        log.warning("Consulta de autorização indisponível (%s)", type(erro).__name__)
        return False


def atualizar(raiz: Path, config: Path) -> bool:
    inicio = datetime.now(timezone.utc)
    try:
        url, chave = _configuracao(config)
        signal.signal(signal.SIGALRM, _esgotado)
        signal.alarm(PRAZO_TOTAL)
        try:
            fora, ativos = consultar(url, chave)
            rotas = consultar_rotas(url, chave)
        finally:
            signal.alarm(0)
        suspensos.gravar(raiz, fora, agora=inicio, ativos=ativos)
        rotas_drive.gravar(raiz, rotas)
    except Exception as erro:  # só o tipo e o código: a mensagem de terceiros pode trazer endereço ou cabeçalho
        detalhe = str(erro) if isinstance(erro, (ConsultaInvalida, suspensos.ListaIncompleta, rotas_drive.RotasInvalidas)) else type(erro).__name__
        if isinstance(erro, urllib.error.HTTPError):
            detalhe = f"HTTP {erro.code}"
        log.warning("Escritórios suspensos não conferidos no banco (envio adiado): %s", detalhe)
        suspensos.registrar_consulta(raiz, falhou=True, agora=inicio)
        return False
    suspensos.registrar_consulta(raiz, falhou=False, agora=inicio)
    return True


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    sys.exit(0 if atualizar(Path(sys.argv[1]).resolve(), Path(sys.argv[2])) else 1)
