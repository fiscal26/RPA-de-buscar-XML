"""Spec 03, 02-F: quem entrega no Drive a pasta de uma origem do escritório (organizacoes.drive_rotas).

Sem rota, a cópia periódica e a entrega por tarefa escrevem na pasta, como sempre foi, e a cópia leva até o que foi
cancelado. Com rota, a cópia periódica e as rotinas em volta dela deixam a pasta de lado: só a entrega por tarefa
escreve, com autorização do banco para cada arquivo. As outras origens do mesmo escritório não mudam.

Uma rota é o identificador do escritório, para a pasta do ATF, ou "escritório/origem", para as outras.

A lista vem do banco na consulta obrigatória da rotina de envio (suspensos_banco.atualizar). É separada da lista de
suspensos: entrar ou sair dela nunca conta como reativação."""
from __future__ import annotations

import json
import logging
from pathlib import Path

from armazenamento import PASTA_CONTEXTOS, arquivo_validado, criar_subpasta_validada, gravar_json_atomico, normalizar_id_contexto

log = logging.getLogger("rotas_drive")
LISTA = "drive-rotas.json"
ORIGEM = "sefaz_pb"
# Origem que este robô não conhece para o envio de todos: ele não sabe que pasta deixar de lado. Por isso o robô que a
# conhece é implantado antes da migração que permite gravá-la.
MONITORES = ("nfe_recebidas", "nfe_emitidas", "nfce_monitor")
OUTRAS = ("nfse_nacional", *MONITORES)
ESTADOS = {"preparando", "nova", "pausada"}


class RotasInvalidas(ValueError):
    pass


def _rota(org: str, origem: str) -> str:
    return org if origem == ORIGEM else f"{org}/{origem}"


def _valida(rotas) -> bool:
    return isinstance(rotas, dict) and bool(rotas) and set(rotas) <= {ORIGEM, *OUTRAS} and all(
        isinstance(estado, str) and estado in ESTADOS for estado in rotas.values())


def ler_banco(pedir) -> tuple[set[str], set[str]] | None:
    """(rotas, todos os escritórios), ou None no banco que ainda não tem a coluna. `pedir(params)` é o de
    suspensos.ler_situacao, e a lista também é conferida pelo total."""
    linhas, total = {}, None
    lidas = 0
    while total is None or lidas < total:
        resposta = pedir({"select": "id,drive_rotas", "order": "id", "limit": "1000", "offset": str(lidas)})
        if resposta is None:
            return None
        pagina, faixa = resposta
        faixa = faixa.rpartition("/")[2]
        if not isinstance(pagina, list) or not faixa.isdigit():
            raise RotasInvalidas("Resposta inesperada ao listar as rotas do Drive.")
        total = int(faixa)
        if not pagina:
            break
        lidas += len(pagina)
        linhas.update({normalizar_id_contexto(x["id"]): x["drive_rotas"] for x in pagina})
    if lidas != total or len(linhas) != total:
        raise RotasInvalidas(f"Lista de rotas incompleta ({len(linhas)} de {total}).")
    for rotas in linhas.values():
        if rotas is not None and not _valida(rotas):
            raise RotasInvalidas("Rota do Drive desconhecida.")
    return {_rota(org, origem) for org, rotas in linhas.items() for origem in rotas or ()}, set(linhas)


def ler(raiz: Path) -> set[str]:
    """As rotas. Sem arquivo, nenhum: a rotina de envio o grava antes de qualquer cópia."""
    caminho = arquivo_validado(criar_subpasta_validada(Path(raiz).resolve(), "_diagnostico"), LISTA)
    try:
        lista = json.loads(caminho.read_text(encoding="utf-8"))
        return {_rota(normalizar_id_contexto(x), origem) for origem, orgs in
                [(ORIGEM, lista["escritorios"]), *((o, lista.get(o, [])) for o in OUTRAS)] for x in orgs}
    except FileNotFoundError:
        return set()
    except (OSError, ValueError, KeyError, TypeError) as erro:
        raise RotasInvalidas(f"{LISTA} ilegível") from erro


def gravar(raiz: Path, resposta: tuple[set[str], set[str]] | None) -> None:
    """Escritório que sumiu do banco continua com a rota: a cópia periódica não volta a escrever na pasta dele."""
    if resposta is None:
        if ler(raiz):
            raise RotasInvalidas("O banco não tem mais as rotas do Drive, e há escritório com rota.")
        return
    com_rota, todos = resposta
    try:
        antes = ler(raiz)
    except RotasInvalidas as erro:  # o banco respondeu por inteiro: a lista é refeita
        log.warning("%s; refeito com a resposta do banco.", erro)
        antes = None
    novos = com_rota | {rota for rota in antes or () if rota.split("/")[0] not in todos}
    if novos != antes:
        diag = criar_subpasta_validada(Path(raiz).resolve(), "_diagnostico")
        gravar_json_atomico(arquivo_validado(diag, LISTA), {
            "escritorios": sorted(rota for rota in novos if "/" not in rota),
            **{o: sorted(rota.split("/")[0] for rota in novos if rota.endswith(f"/{o}")) for o in OUTRAS}})


def exclusoes(raiz: Path) -> list[str]:
    """Filtros do rclone (ancorados na raiz) para a pasta da origem em cada escritório com rota."""
    return [f"/{PASTA_CONTEXTOS}/portal/org_{org}*/{origem or ORIGEM}/**\n"
            for org, _, origem in (rota.partition("/") for rota in sorted(ler(raiz)))]


def contem(rotas: set[str], relativo: str) -> bool:
    """O caminho (relativo à raiz) é da pasta de uma origem com rota."""
    partes = relativo.split("/")
    return (len(partes) > 4 and partes[:2] == [PASTA_CONTEXTOS, "portal"]
            and _rota(partes[2].removeprefix("org_").split("--", 1)[0], partes[3]) in rotas)
