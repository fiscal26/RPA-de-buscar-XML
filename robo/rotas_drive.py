"""Spec 03, 02-F: quem entrega no Drive a pasta de uma origem do escritório (organizacoes.drive_rotas).

Sem rota, a cópia periódica e a entrega por tarefa escrevem na pasta, como sempre foi, e a cópia leva até o que foi
cancelado. Com rota, a cópia periódica e as rotinas em volta dela deixam a pasta de lado: só a entrega por tarefa
escreve, com autorização do banco para cada arquivo. As outras origens do mesmo escritório não mudam.

A lista vem do banco na consulta obrigatória da rotina de envio (suspensos_banco.atualizar). É separada da lista de
suspensos: entrar ou sair dela nunca conta como reativação."""
from __future__ import annotations

import json
import logging
from pathlib import Path

from armazenamento import PASTA_CONTEXTOS, arquivo_validado, criar_subpasta_validada, gravar_json_atomico, normalizar_id_contexto

log = logging.getLogger("rotas_drive")
LISTA = "drive-rotas.json"
ORIGEM = "sefaz_pb"  # a única com entrega por tarefa
ESTADOS = {"preparando", "nova", "pausada"}


class RotasInvalidas(ValueError):
    pass


def ler_banco(pedir) -> tuple[set[str], set[str]] | None:
    """(escritórios com rota, todos os escritórios), ou None no banco que ainda não tem a coluna. `pedir(params)` é o de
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
        if rotas is not None and not (isinstance(rotas, dict) and set(rotas) == {ORIGEM} and rotas[ORIGEM] in ESTADOS):
            raise RotasInvalidas("Rota do Drive desconhecida.")
    return {org for org, rotas in linhas.items() if rotas}, set(linhas)


def ler(raiz: Path) -> set[str]:
    """Escritórios com rota. Sem arquivo, nenhum: a rotina de envio o grava antes de qualquer cópia."""
    caminho = arquivo_validado(criar_subpasta_validada(Path(raiz).resolve(), "_diagnostico"), LISTA)
    try:
        return {normalizar_id_contexto(x) for x in json.loads(caminho.read_text(encoding="utf-8"))["escritorios"]}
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
    novos = com_rota | ((antes or set()) - todos)
    if novos != antes:
        diag = criar_subpasta_validada(Path(raiz).resolve(), "_diagnostico")
        gravar_json_atomico(arquivo_validado(diag, LISTA), {"escritorios": sorted(novos)})


def exclusoes(raiz: Path) -> list[str]:
    """Filtros do rclone (ancorados na raiz) para a pasta da origem em cada escritório com rota."""
    return [f"/{PASTA_CONTEXTOS}/portal/org_{org}*/{ORIGEM}/**\n" for org in sorted(ler(raiz))]


def contem(orgs: set[str], relativo: str) -> bool:
    """O caminho (relativo à raiz) é da pasta de uma origem com rota."""
    partes = relativo.split("/")
    return (len(partes) > 4 and partes[:2] == [PASTA_CONTEXTOS, "portal"] and partes[3] == ORIGEM
            and partes[2].removeprefix("org_").split("--", 1)[0] in orgs)
