"""Spec 03, etapa 7b: o que a NFS-e de um mês entrega na pasta nova do escritório.

A referência é o mês como está no servidor, e não o pedido: pedido antigo e pedido novo entregam a mesma coisa. A coleta grava
em entrega.json o lugar de cada arquivo, e um arquivo só sai da pasta do escritório com o motivo escrito ali. Faltar no
servidor não retira nada.

O índice do acervo guarda a situação de cada mês. "mexendo": pode estar pela metade no servidor, e a próxima coleta da empresa
termina. "pronta": falta chegar à pasta. "entregue".

Pedido cancelado não publica nada, e o que só ele trouxe também não vai no pedido de outro mês: cada arquivo que nasce num pedido
leva o número dele ("pedidos") até o mês chegar à pasta. O que muda num arquivo que o escritório já recebeu vai com qualquer um."""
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


def gravar_lista(pasta_mes: Path, lugares: dict[str, tuple[str, str]], pedidos: dict[str, list[str]] | None = None,
                 notas: dict[str, list[str]] | None = None) -> Path:
    """`lugares`: arquivo, a partir da pasta do mês -> (lugar, subpasta de lá) ou ("sai", motivo). `pedidos`: arquivo -> os únicos
    pedidos que o levam. `notas`: as do lote e da planilha, para saber o que mudou se o arquivo sumir do servidor."""
    arquivos = {}
    for nome, (lugar, detalhe) in sorted(lugares.items()):
        if lugar == SAI:
            if detalhe not in MOTIVOS:
                raise ValueError(f"Retirada sem motivo conhecido: {nome}")
            arquivos[nome] = {"lugar": SAI, "motivo": detalhe}
        else:
            arquivos[nome] = {"lugar": lugar, "subpasta": detalhe, "md5": md5_do_arquivo(pasta_mes / nome),
                              **({"pedidos": pedidos[nome]} if nome in (pedidos or {}) else {}),
                              **({"notas": sorted(notas[nome])} if nome in (notas or {}) else {})}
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


def anterior(pasta_mes: Path) -> dict[str, dict]:
    """A última lista do mês; vazia se ele nunca teve uma."""
    # sem criar nada: quem não tem a pasta nova também passa por aqui
    return ler_lista(pasta_mes)[0] if (pasta_mes / ESTADO / LISTA).exists() else {}


def confere(pasta_mes: Path) -> bool:
    """Os arquivos do servidor ainda são os da lista."""
    return all(a["lugar"] == SAI or (pasta_mes / nome).is_file() and md5_do_arquivo(pasta_mes / nome) == a["md5"]
               for nome, a in anterior(pasta_mes).items())


# ------------------------------------------------------------------------ situação dos meses, no índice do acervo
def mexer(cache, competencia: str, *, antiga: bool = False) -> dict:
    """Antes de o mês mudar no servidor. `antiga`: o escritório o recebeu pela pasta antiga."""
    meses = cache.indice.setdefault("entregas", {})
    mes = meses.setdefault(competencia, {"na_pasta": False, "antiga": antiga})
    mes["situacao"] = "mexendo"
    cache.salvar()
    return mes


def colher(cache, competencia: str, pedido: str, existem: set[str]) -> None:
    """O pedido vai buscar este mês, que já tinha `existem`. Fica no índice antes do primeiro arquivo: depois de uma queda ainda se
    sabe o que só ele trouxe."""
    mes = cache.indice["entregas"][competencia]
    colheita = mes.setdefault("colheita", {"existem": sorted(existem), "pedidos": []})
    colheita["pedidos"] = sorted({*colheita["pedidos"], pedido})
    cache.salvar()


def refazer(cache, competencia: str, nascem: set[str]) -> None:
    """Arquivos que nascem porque o mês mudou, e não porque alguém o pediu."""
    if colheita := cache.indice["entregas"][competencia].get("colheita"):
        colheita["existem"] = sorted({*colheita["existem"], *nascem})
        cache.salvar()


def aprontar(cache, competencia: str, pasta_mes: Path, lugares: dict[str, tuple[str, str]],
             notas: dict[str, list[str]] | None = None) -> None:
    """O mês terminou de mudar no servidor."""
    meses = cache.indice.setdefault("entregas", {})
    if lugares:
        mes = meses.setdefault(competencia, {"na_pasta": False, "antiga": True})  # mudou antes de a pasta nova ser ligada
        colheita = mes.get("colheita") or {"existem": lugares, "pedidos": []}
        pedidos = {nome: sorted({*mes.get("pedidos", {}).get(nome, ()), *colheita["pedidos"]})
                   for nome in lugares if nome in mes.get("pedidos", {}) or nome not in colheita["existem"]}
        gravar_lista(pasta_mes, lugares, pedidos, notas)
        mes.pop("colheita", None)
        mes |= {"situacao": "pronta", "pedidos": pedidos}
    else:  # não há nada dele para entregar
        meses.pop(competencia, None)
    cache.salvar()


def na_situacao(cache, situacao: str) -> set[str]:
    return {m for m, v in cache.indice.get("entregas", {}).items() if v["situacao"] == situacao}


def a_entregar(cache, pedidos: set[str], sem_notas: set[str] = frozenset()) -> set[str]:
    """Os meses pedidos e, da mesma empresa, os que o escritório já recebeu, mudaram e ainda não chegaram à pasta nova. Recebeu:
    por ela, pela antiga ou como `sem_notas`. Mês que só esteve em pedido cancelado só vai se for pedido de novo."""
    meses, refeitos = cache.indice.get("entregas", {}), cache.indice.get("refeitos", {})
    return {m for m in na_situacao(cache, "pronta")
            if m in pedidos or meses[m]["na_pasta"] or m in refeitos and (meses[m]["antiga"] or m in sem_notas)}


def pela_antiga(cache) -> None:
    """A ativação da pasta nova foi desfeita antes da primeira entrega: a cópia periódica leva tudo o que há no servidor."""
    if meses := cache.indice.get("entregas"):
        for mes in meses.values():
            mes |= {"antiga": True, "pedidos": {}}
            mes.pop("colheita", None)
        cache.salvar()


def chegando(cache, competencia: str) -> None:
    """Antes do primeiro efeito na pasta: daqui em diante o que mudar no mês precisa chegar a ela, mesmo que o pedido seja cancelado."""
    if (mes := cache.indice.get("entregas", {}).get(competencia)) and not mes["na_pasta"]:
        mes["na_pasta"] = True
        cache.salvar()


def entregue(cache, competencia: str, pasta_mes: Path, md5_da_lista: str, pedido: str = "") -> None:
    """A pasta terminou com esta lista. Se o mês já mudou de novo, ele continua devendo, mas já esteve na pasta."""
    if mes := cache.indice.get("entregas", {}).get(competencia):
        mes["na_pasta"] = True
        # o pedido terminou: o que ele trouxe passa a ser de qualquer um, mesmo que outro já tenha fechado o mês
        mes["pedidos"] = {nome: de for nome, de in mes.get("pedidos", {}).items() if pedido not in de}
        if mes["situacao"] == "pronta" and md5_do_arquivo(lista_do_mes(pasta_mes)) == md5_da_lista:
            mes["situacao"] = "entregue"
            cache.indice.get("refeitos", {}).pop(competencia, None)
        cache.salvar()
