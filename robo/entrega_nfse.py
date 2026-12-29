"""Spec 03, etapa 7b: o que a NFS-e de um mês entrega na pasta nova do escritório.

A referência é o mês como está no servidor, e não o pedido: pedido antigo e pedido novo entregam a mesma coisa. A coleta grava
em entrega.json o lugar de cada arquivo, e um arquivo só sai da pasta do escritório com o motivo escrito ali. Faltar no
servidor não retira nada.

O índice do acervo guarda a situação de cada mês. "mexendo": pode estar pela metade no servidor, e a próxima coleta da empresa
termina. "pronta": falta chegar à pasta. "entregue". Pedido cancelado não publica nada; o próximo da empresa leva o que ficou."""
from __future__ import annotations

import json
from pathlib import Path

from armazenamento import arquivo_validado, criar_subpasta_validada, gravar_json_atomico, md5_do_arquivo

ESTADO, LISTA = "_diagnostico", "entrega.json"
CANCELADAS = "Canceladas"
MES, CONSULTA, SAI = "mes", "consulta", "sai"  # a pasta que a Domínio lê, a pasta só de consulta e o que o robô retira
MOTIVOS = {"cancelada", "sem_notas"}


def lista_do_mes(pasta_mes: Path) -> Path:
    return arquivo_validado(criar_subpasta_validada(pasta_mes, ESTADO), LISTA)


def gravar_lista(pasta_mes: Path, lugares: dict[str, tuple[str, str]]) -> Path:
    """`lugares`: arquivo, a partir da pasta do mês -> (lugar, subpasta de lá) ou ("sai", motivo)."""
    arquivos = {}
    for nome, (lugar, detalhe) in sorted(lugares.items()):
        if lugar == SAI:
            if detalhe not in MOTIVOS:
                raise ValueError(f"Retirada sem motivo conhecido: {nome}")
            arquivos[nome] = {"lugar": SAI, "motivo": detalhe}
        else:
            arquivos[nome] = {"lugar": lugar, "subpasta": detalhe, "md5": md5_do_arquivo(pasta_mes / nome)}
    caminho = lista_do_mes(pasta_mes)
    gravar_json_atomico(caminho, {"versao": 1, "arquivos": arquivos})
    return caminho


def ler_lista(pasta_mes: Path) -> tuple[dict[str, dict], str]:
    """Os arquivos do mês e o MD5 da lista."""
    caminho = lista_do_mes(pasta_mes)
    dados = json.loads(caminho.read_text(encoding="utf-8"))
    if dados["versao"] != 1:
        raise ValueError(f"{LISTA} de versão desconhecida.")
    return dados["arquivos"], md5_do_arquivo(caminho)


# ------------------------------------------------------------------------ situação dos meses, no índice do acervo
def mexer(cache, competencia: str) -> None:
    """Antes de o mês mudar no servidor."""
    mes = cache.indice.setdefault("entregas", {}).setdefault(competencia, {"na_pasta": False})
    mes["situacao"] = "mexendo"
    cache.salvar()


def aprontar(cache, competencia: str, pasta_mes: Path, lugares: dict[str, tuple[str, str]]) -> None:
    """O mês terminou de mudar no servidor."""
    meses = cache.indice.setdefault("entregas", {})
    if lugares:
        gravar_lista(pasta_mes, lugares)
        meses.setdefault(competencia, {"na_pasta": False})["situacao"] = "pronta"
    else:  # não há nada dele para entregar
        meses.pop(competencia, None)
    cache.salvar()


def na_situacao(cache, situacao: str) -> set[str]:
    return {m for m, v in cache.indice.get("entregas", {}).items() if v["situacao"] == situacao}


def a_entregar(cache, pedidos: set[str]) -> set[str]:
    """Os meses pedidos e, da mesma empresa, os que mudaram e ainda não chegaram à pasta. Mês de um pedido cancelado que nunca
    esteve na pasta só vai se for pedido de novo."""
    meses = cache.indice.get("entregas", {})
    return {m for m in na_situacao(cache, "pronta")
            if m in pedidos or meses[m]["na_pasta"] or m in cache.indice.get("refeitos", {})}


def entregue(cache, competencia: str, pasta_mes: Path, md5_da_lista: str) -> None:
    """A pasta terminou com esta lista. Se o mês já mudou de novo, ele continua devendo, mas já esteve na pasta."""
    if mes := cache.indice.get("entregas", {}).get(competencia):
        mes["na_pasta"] = True
        if mes["situacao"] == "pronta" and md5_do_arquivo(lista_do_mes(pasta_mes)) == md5_da_lista:
            mes["situacao"] = "entregue"
            cache.indice.get("refeitos", {}).pop(competencia, None)
        cache.salvar()
