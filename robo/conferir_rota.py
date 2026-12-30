"""Ativação da V1: este escritório já pode passar para a entrega nova nesta origem? SÓ LEITURA: não liga a rota nem mexe em arquivo.
As condições são as do passo 4 da Spec 03: depois de `nova`, o que só existe no servidor não chega ao Drive e ninguém é avisado.

Uso no servidor, com o usuário do robô: python conferir_rota.py <escritório> <origem> [--drive gdrive:<pasta>]"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import urllib.error
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path

import rotas_drive
import suspensos_banco
from armazenamento import PASTA_CONTEXTOS, PASTA_REGRAVADOS, IdentidadeArmazenamentoInvalida, ler_regravados, normalizar_id_contexto
from entrega_drive import PublicacaoOcupada, trava_publicacao
from observar_entregas import _listar
from suspensos import EXCLUSOES_COPIA

JANELA = timedelta(days=35)  # a cópia periódica não leva arquivo mais velho (--max-age em servidor/drive.sh)
ORIGENS = (rotas_drive.ORIGEM, *rotas_drive.OUTRAS)
AMBIENTE_DRIVE = Path("/etc/lotivisse/xml-drive.env")
MOSTRAR = 20


@dataclass
class Conferencia:
    rota: str = ""
    faltas: list[str] = field(default_factory=list)
    avisos: list[str] = field(default_factory=list)

    @property
    def pode(self) -> bool:
        return not self.faltas


def _lista(titulo: str, itens: list[str]) -> str:
    resto = f"\n    e mais {len(itens) - MOSTRAR}" if len(itens) > MOSTRAR else ""
    return f"{titulo} ({len(itens)}):" + "".join(f"\n    {i}" for i in itens[:MOSTRAR]) + resto


def _fila_antiga(raiz: Path, org: str) -> list[str]:
    """Pedidos de antes do registro de entrega. Nem todos têm o escritório num campo: alguns só o têm no caminho dos arquivos."""
    fila = raiz / "_diagnostico" / "entregas-atf"
    return sorted(c.name for pasta in (fila, fila / "suspensas") if pasta.is_dir() for c in pasta.glob("*.json")
                  if org in c.read_text(encoding="utf-8").lower())


def _mes(caminho: str) -> str | None:
    """AAAA-MM da pasta do mês, que é MMAAAA ou, nas mais antigas, AAAA-MM."""
    for parte in caminho.split("/"):
        if re.fullmatch(r"(0[1-9]|1[0-2])[0-9]{4}", parte):
            return f"{parte[2:]}-{parte[:2]}"
        if re.fullmatch(r"[0-9]{4}-(0[1-9]|1[0-2])", parte):
            return parte
    return None


def _regravados(raiz: Path, org: str, origem: str) -> dict[str, list[str]]:
    """{caminho: versões anteriores do próprio robô}: se é uma delas que está no Drive, a cópia ainda a atualiza."""
    versoes: dict[str, list[str]] = {}
    for registro in (raiz / "_diagnostico" / PASTA_REGRAVADOS).glob(f"org_{org}.{origem}.*.json"):
        try:
            versoes |= ler_regravados(registro)
        except ValueError:  # ilegível: o arquivo aparece como diferente, na lista de atenção
            continue
    return versoes


def _comparar(raiz: Path, drive: str, org: str, origem: str, registros: list[dict], agora: datetime) -> dict[str, list[str]]:
    """O que está no servidor e não está igual no Drive nem registrado para entrega: `recente` (a cópia ainda leva ou atualiza), `antigo`,
    `diferente` (o Drive tem um conteúdo que o robô não reconhece) e `cancelado` (só de pedido cancelado). `com_pedido`: meses da NFS-e que
    dependem de um pedido em andamento."""
    portal = raiz / PASTA_CONTEXTOS / "portal"
    pastas = [p for p in portal.iterdir() if p.name.split("--")[0] == f"org_{org}"] if portal.is_dir() else []
    if len(pastas) > 1:
        raise ValueError("O escritório tem mais de uma pasta no servidor. Chame a engenharia.")
    achado: dict[str, list[str]] = {t: [] for t in ("recente", "antigo", "diferente", "cancelado", "com_pedido")}
    if not pastas or not (pastas[0] / origem).is_dir():
        return achado  # escritório novo, ou sem nada desta origem
    pasta = (pastas[0] / origem).relative_to(raiz).as_posix()
    la: dict[str, set[str]] = {}  # o Drive aceita dois arquivos com o mesmo nome
    for i in _listar(f"{drive.rstrip('/')}/{pasta}"):
        la.setdefault(i["Path"], set()).add(i["Hashes"]["md5"])
    versoes = _regravados(raiz, org, origem)
    registrados = {(r["caminho"], r["md5"]) for r in registros if r["estado"] != "cancelada"}
    cancelados = {(r["caminho"], r["md5"]) for r in registros} - registrados
    # NFS-e: o pedido registra um arquivo por mês, e com ele vai o mês inteiro
    meses = tuple(r["caminho"].removesuffix("_diagnostico/entrega.json") for r in registros
                  if r["estado"] == "pendente" and r["caminho"].endswith("/_diagnostico/entrega.json"))
    for i in _listar(str((raiz / pasta).resolve())):
        caminho, md5 = f"{pasta}/{i['Path']}", i["Hashes"]["md5"]
        no_drive = la.get(i["Path"], set())
        if md5 in no_drive or (caminho, md5) in registrados:
            continue
        if caminho.startswith(meses):
            if not caminho.endswith("/_diagnostico/entrega.json"):
                achado["com_pedido"].append("/".join(caminho.split("/")[4:6]))
            continue
        if (caminho, md5) in cancelados:
            tipo = "cancelado"
        elif no_drive:
            tipo = "recente" if no_drive & set(versoes.get(caminho, ())) else "diferente"
        else:
            tipo = "antigo" if agora - datetime.fromisoformat(i["ModTime"]) > JANELA else "recente"
        achado[tipo].append(caminho)
    return {tipo: sorted(set(itens)) for tipo, itens in achado.items()}


def conferir(raiz: Path, drive: str, org: str, origem: str, ler, agora: datetime | None = None) -> Conferencia:
    """`ler(tabela, params)` devolve as linhas do banco. A ordem importa: a rota, depois os pedidos em coleta, depois os arquivos."""
    raiz, org, agora = Path(raiz).resolve(), normalizar_id_contexto(org), agora or datetime.now(timezone.utc)
    linhas = ler("organizacoes", {"select": "id,nome,ativo,drive_rotas", "id": f"eq.{org}"})
    if not linhas:
        raise ValueError("Escritório não encontrado no banco.")
    rotas = linhas[0]["drive_rotas"] or {}
    r = Conferencia(rotas.get(origem) or "")
    if r.rota in ("nova", "pausada"):
        return r
    monitor = origem in rotas_drive.MONITORES
    if not linhas[0]["ativo"]:
        r.faltas.append("O escritório está suspenso. Libere antes: suspenso, nada dele chega ao Drive.")
    if origem != rotas_drive.ORIGEM and rotas.get(rotas_drive.ORIGEM) != "nova":
        r.faltas.append("A entrega do ATF (sefaz_pb) precisa estar em `nova` antes desta.")
    if not monitor:
        em_coleta = ler("xml_tarefas", {"select": "id", "org_id": f"eq.{org}", "status": "eq.processando", "order": "id",
                                        "nfse_empresa_id": "is.null" if origem == rotas_drive.ORIGEM else "not.is.null"})
        if em_coleta:
            r.faltas.append(f"Há {len(em_coleta)} pedido(s) em coleta. Espere terminar.")
    if r.rota == "preparando":
        # A lista de rotas e a linha da cópia, as duas: a linha pode ser de uma tentativa anterior. Só depois, a trava: quem copiava com a
        # lista antiga já terminou, e quem começar agora lê a nova, porque o rclone só a abre com a trava na mão.
        linha = f"/{PASTA_CONTEXTOS}/portal/org_{org}*/{origem}/**"
        exclusoes = raiz / "_diagnostico" / EXCLUSOES_COPIA
        if rotas_drive._rota(org, origem) not in rotas_drive.ler(raiz) or not exclusoes.is_file() \
                or linha not in exclusoes.read_text(encoding="utf-8").splitlines():
            r.faltas.append("O envio automático ainda não deixou esta pasta de lado. Espere 15 minutos e confira de novo.")
        else:
            try:
                with trava_publicacao(raiz, espera=5):
                    pass
            except PublicacaoOcupada:
                r.faltas.append("Há um envio ao Drive em andamento. Espere alguns minutos e confira de novo.")
    if origem == rotas_drive.ORIGEM and (fila := _fila_antiga(raiz, org)):
        r.faltas.append(_lista("Há pedido da versão anterior ainda na fila de entrega", fila))
    registros = [] if monitor else ler("xml_entregas", {"select": "caminho,md5,estado", "org_id": f"eq.{org}", "order": "id"})
    achado = _comparar(raiz, drive, org, origem, registros, agora)
    if monitor:
        # a entrega nova leva este mês e o anterior sozinha; mês mais velho, só se receber nota depois de ligada ou se alguém pedir
        anterior = f"{(agora.replace(day=1) - timedelta(days=1)):%Y-%m}"
        meses = sorted({f"{c.split('/')[4]}: {m}" for c in achado["recente"] + achado["antigo"] if (m := _mes(c)) and m < anterior})
        if meses:
            r.avisos.append(_lista("Estes meses têm nota só no servidor: não chegou, ou o escritório já tirou do Drive. Se fizer falta, use "
                                   "\"Entregar este mês\" no Monitor Fiscal depois de ligar", meses))
        return r
    if achado["recente"]:
        volta = " Desista (comando abaixo), espere 15 minutos, recomece e confira de novo." if r.rota else " Espere 15 minutos e confira de novo."
        r.faltas.append(_lista("Estes arquivos ainda não chegaram ao Drive." + volta, achado["recente"]))
    if achado["antigo"]:
        r.avisos.append(_lista("Com mais de 35 dias e fora do Drive: não chegaram, ou o escritório já tirou de lá. O envio não os leva mais. "
                               "Se fizerem falta, peça a competência depois de ligar", achado["antigo"]))
    if achado["diferente"]:
        r.avisos.append(_lista("No Drive com outro conteúdo, que não é uma versão que o robô reconheça. Ficam como estão. "
                               "Se fizerem falta, peça a competência depois de ligar", achado["diferente"]))
    if achado["cancelado"]:
        r.avisos.append(_lista("Fora do Drive e só em pedido cancelado. Se fizerem falta, peça a competência depois de ligar", achado["cancelado"]))
    if achado["com_pedido"]:
        r.avisos.append(_lista("Estes meses vão com um pedido em andamento. Não o cancele; se cancelar, peça a competência de novo", achado["com_pedido"]))
    return r


def comando(org: str, origem: str, de: str, para: str) -> str:
    """O SQL que uma pessoa roda no Supabase. Só mexe nesta origem, e só se ela ainda estiver como foi conferida."""
    valor = f"coalesce(drive_rotas, '{{}}') || '{{\"{origem}\": \"{para}\"}}'" if para else f"nullif(drive_rotas - '{origem}', '{{}}')"
    ativo = " and ativo" if para == "nova" else ""
    return (f"update public.organizacoes set drive_rotas = {valor}\n"
            f" where id = '{org}'{ativo} and coalesce(drive_rotas->>'{origem}', '') = '{de}' returning nome, drive_rotas;")


def texto(r: Conferencia, org: str, origem: str) -> str:
    partes = [f"Falta: {f}" for f in r.faltas] + [f"Atenção: {a}" for a in r.avisos]
    if r.rota == "nova":
        partes.append(f"A entrega nova de {origem} já está ligada neste escritório.")
    elif r.rota == "pausada":
        partes.append(f"A entrega nova de {origem} está pausada. Para retomar:\n\n{comando(org, origem, 'pausada', 'nova')}")
    elif not r.rota:
        partes.append(f"Pode começar. Rode no Supabase, espere 15 minutos e confira de novo:\n\n{comando(org, origem, '', 'preparando')}" if r.pode
                      else "Ainda não comece.")
    else:
        partes.append(f"PODE LIGAR. Rode no Supabase:\n\n{comando(org, origem, 'preparando', 'nova')}\n\nDepois de ligada, não há volta: só pausar."
                      if r.pode else "AINDA NÃO LIGUE.")
        partes.append(f"Para desistir:\n\n{comando(org, origem, 'preparando', '')}")
    return "\n\n".join(partes)


def leitor(url: str, chave: str):
    def ler(tabela: str, params: dict[str, str]) -> list[dict]:
        pedir, linhas, total = suspensos_banco._pedidor(url, chave, tabela), [], None
        while total is None or len(linhas) < total:
            pagina, faixa = pedir({**params, "limit": "1000", "offset": str(len(linhas))})
            faixa = faixa.rpartition("/")[2]
            if not isinstance(pagina, list) or not faixa.isdigit():
                raise ValueError("Resposta inesperada do banco.")
            total = int(faixa)
            if not pagina and len(linhas) < total:
                raise ValueError("Lista incompleta do banco. Confira de novo.")
            linhas += pagina
        return linhas
    return ler


def _pasta_do_drive() -> str:
    for linha in AMBIENTE_DRIVE.read_text(encoding="utf-8").splitlines():
        if linha.startswith("PASTA_DRIVE="):
            return f"gdrive:{linha.partition('=')[2]}"
    raise ValueError(f"Pasta do Drive não encontrada em {AMBIENTE_DRIVE}. Informe --drive.")


def main(argumentos: list[str] | None = None) -> int:
    """0: pode seguir. 1: falta alguma coisa. 2: não deu para conferir."""
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("escritorio")
    parser.add_argument("origem", choices=ORIGENS)
    parser.add_argument("--drive", help="pasta de destino, como gdrive:<pasta do drive.sh>")
    parser.add_argument("--config", type=Path, default=Path(__file__).with_name("config.json"))
    a = parser.parse_args(argumentos)
    try:
        org, drive = normalizar_id_contexto(a.escritorio), a.drive or _pasta_do_drive()
        url, chave = suspensos_banco._configuracao(a.config)
        raiz = Path(json.loads(a.config.read_text(encoding="utf-8-sig"))["pastas"]["destino"]).resolve()
        if hasattr(os, "geteuid") and raiz.stat().st_uid != os.geteuid():  # a trava criada por outro usuário pararia o robô
            raise ValueError("Rode com o usuário do robô: sudo -u lotivisse ...")
        r = conferir(raiz, drive, org, a.origem, leitor(url, chave))
    except (ValueError, OSError, KeyError, subprocess.CalledProcessError) as erro:
        # de terceiros, só o tipo e o código: a mensagem pode trazer endereço ou cabeçalho
        nossa = type(erro) in (ValueError, IdentidadeArmazenamentoInvalida, suspensos_banco.ConsultaInvalida, rotas_drive.RotasInvalidas)
        detalhe = f"HTTP {erro.code}" if isinstance(erro, urllib.error.HTTPError) else str(erro) if nossa else type(erro).__name__
        print(f"Não foi possível conferir ({detalhe}). NÃO LIGUE.", file=sys.stderr)
        return 2
    print(texto(r, org, a.origem))
    return 0 if r.pode else 1


if __name__ == "__main__":
    sys.exit(main())
