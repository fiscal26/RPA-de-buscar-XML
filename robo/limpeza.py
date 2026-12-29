"""Spec 04, item 8 (E10, PO-78-24 e 25): a lista do que a limpeza de 60 dias poderia tirar do servidor. SÓ LEITURA: este programa não apaga nada.

A unidade é a empresa e o mês inteiro, só na pasta do ATF e só na entrega confirmada. A lista mostra os meses liberados e os retidos, por
motivo, e é com esses números que a LotiVisse decide. NFS-e, monitores, caches e o Dossiê MEI não entram.

Uso no servidor, na pasta robo/: python limpeza.py [--conferir-drive] [--csv lista.csv]"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import re
import sys
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path

import arquivos
from armazenamento import PASTA_CONTEXTOS, subpasta_existente_validada
from entrega_drive import TIPOS_NFE, _parte_do_agrupado_fora

PRAZO = timedelta(days=60)
MOTIVOS = {
    "suspenso": "Escritório suspenso",
    "rota_antiga": "Escritório ainda na entrega antiga",
    "pasta_repetida": "Mais de uma pasta para a empresa ou o mês",
    "nao_publicado": "Mês ainda não entregue pela entrega confirmada",
    "pedido_aberto": "Pedido em andamento",
    "pela_metade": "Mudança na pasta do Drive ainda não terminada",
    "conferencia": "Teve nota com duas versões",
    "nota_solta": "Nota solta na pasta do Drive",
    "so_no_servidor": "Arquivo que não foi inteiro para o Drive",
    "nao_entregue": "Arquivo sem entrega confirmada",
    "so_de_cancelado": "Arquivo que só veio em pedido cancelado",
    "sem_pedido": "Arquivo no Drive sem entrega registrada no pedido",
    "sem_registro": "Arquivo sem registro nenhum",
    "recente": "Entregue há menos de 60 dias",
    "ilegivel": "Arquivo que não pôde ser lido agora",
    "drive_diferente": "Arquivo alterado no Drive",
    "drive_sem_resposta": "O Drive não respondeu",
}


@dataclass
class Mes:
    org: str
    ie: str
    competencia: str
    arquivos: int = 0
    tamanho: int = 0
    derivados: int = 0  # o robô os refaz ou não os registra: não prendem o mês
    motivos: Counter = field(default_factory=Counter)

    @property
    def liberado(self) -> bool:
        return not self.motivos


def _competencia(nome: str) -> str | None:
    if re.fullmatch(r"[0-9]{4}-(0[1-9]|1[0-2])", nome):
        return nome
    return f"{nome[2:]}-{nome[:2]}" if re.fullmatch(r"(0[1-9]|1[0-2])[0-9]{4}", nome) else None


def _derivado(caminho: Path, relativo: str) -> bool:
    return (caminho.name.lower() == arquivos.AVISO_DO_SISTEMA or caminho.name.startswith(".v2-")
            or any(_parte_do_agrupado_fora(relativo, tipo) for tipo in TIPOS_NFE.values()))


def _hora(texto: str | None) -> datetime | None:
    return datetime.fromisoformat(texto) if texto else None


def _motivo_do_arquivo(relativo: str, dados: bytes, situacao: dict, publicados: dict, agora: datetime) -> str | None:
    estado, confirmada, motivo = situacao["entregas"].get(f"{relativo}|{hashlib.md5(dados, usedforsecurity=False).hexdigest()}") or (None, None, "")
    if estado == "confirmada":
        return "recente" if agora - _hora(confirmada) < PRAZO else None
    if estado == "so_na_vps":
        return "so_no_servidor"
    if estado == "cancelada" and motivo != "substituida":
        return "so_de_cancelado"
    if estado:
        return "nao_entregue"
    return "sem_pedido" if (relativo, hashlib.sha256(dados).hexdigest()) in publicados else "sem_registro"


def _pedidos_no_disco(raiz: Path) -> set[tuple[str, str, str]]:
    """(escritório, inscrição, mês) dos pedidos que ainda estão nas filas do robô."""
    achados = set()
    for fila in ("entregas-atf", "entregas-sem-destino", "entregas-v2"):
        pasta = raiz / "_diagnostico" / fila
        for caminho in pasta.rglob("*.json") if pasta.is_dir() else ():
            try:
                escopo = json.loads(caminho.read_text(encoding="utf-8"))["escopo"]
                achados.add((str(escopo["org_id"]).lower(), escopo["ie"], escopo["data_inicio"][:7]))
            except FileNotFoundError:
                continue
    return achados


def listar(raiz: Path, org: str, situacao: dict, agora: datetime, drive=None) -> list[Mes]:
    raiz, saida = Path(raiz).resolve(), []
    portal = raiz / PASTA_CONTEXTOS / "portal"
    pastas = [p for p in portal.iterdir() if p.name.split("--")[0] == f"org_{org}"] if portal.is_dir() else []
    no_disco = _pedidos_no_disco(raiz)
    empresas = [e for p in pastas if (p / "sefaz_pb").is_dir() for e in subpasta_existente_validada(portal, p.name, "sefaz_pb").iterdir()
                if e.is_dir() and not e.is_symlink() and e.name.startswith("ie_")]
    meses = [(e.name.split("--")[0].removeprefix("ie_"), c, m) for e in sorted(empresas) for m in sorted(e.iterdir())
             if m.is_dir() and not m.is_symlink() and (c := _competencia(m.name))]
    quantas = Counter((ie, c) for ie, c, _ in meses)
    for ie, competencia, pasta in meses:
        mes = Mes(org, ie, competencia)
        no_banco = situacao["meses"].get(f"{ie}|{competencia}") or {}
        no_drive = [a for a in no_banco.get("arquivos", ()) if not a["aviso"]]
        gerais = {
            "suspenso": not situacao["ativo"], "rota_antiga": situacao["rota"] != "nova", "pasta_repetida": quantas[ie, competencia] > 1,
            "nao_publicado": not no_banco.get("publicado"), "pela_metade": no_banco.get("pela_metade"), "conferencia": no_banco.get("conferencia") or (pasta.parent / arquivos.PASTA_CONFERIR_XML / pasta.name).is_dir(),
            "pedido_aberto": f"{ie}|{competencia}" in situacao["abertos"] or (org, ie, competencia) in no_disco,
            "nota_solta": any(a["solto"] for a in no_drive),
        }
        mes.motivos.update({m: 1 for m, vale in gerais.items() if vale})
        publicados = {(a["caminho"], a["origem"]) for a in no_drive if not a["solto"]}
        for arquivo in sorted(pasta.rglob("*")):
            relativo = arquivo.relative_to(raiz).as_posix()
            if arquivo.is_dir() and not arquivo.is_symlink():
                continue
            if _derivado(arquivo, relativo):
                mes.derivados += 1
                continue
            mes.arquivos += 1
            try:
                if arquivo.is_symlink():
                    raise OSError("atalho")
                dados = arquivo.read_bytes()
            except OSError:
                mes.motivos["ilegivel"] += 1
                continue
            mes.tamanho += len(dados)
            if motivo := _motivo_do_arquivo(relativo, dados, situacao, publicados, agora):
                mes.motivos[motivo] += 1
        if drive and mes.liberado:  # só pergunta pelo que sairia
            _conferir_drive(mes, no_drive, drive)
        saida.append(mes)
    return saida


def _conferir_drive(mes: Mes, no_drive: list[dict], drive) -> None:
    for a in no_drive:
        try:
            visto = drive.ver(a["drive_id"])
        except OSError:
            mes.motivos["drive_sem_resposta"] += 1
            return
        if visto and not visto["lixeira"] and visto["md5"] != a["md5"]:  # apagado pelo escritório não prende
            mes.motivos["drive_diferente"] += 1


def _gb(tamanho: int) -> str:
    return f"{tamanho / 1e9:.2f} GB".replace(".", ",")


def resumo(meses: list[Mes], conferiu_drive: bool) -> str:
    livres = [m for m in meses if m.liberado]
    linhas = [f"Meses no servidor: {len(meses)} ({_gb(sum(m.tamanho for m in meses))})",
              f"Poderiam sair: {len(livres)} ({_gb(sum(m.tamanho for m in livres))}, {sum(m.arquivos for m in livres)} arquivos)",
              f"Ficam: {len(meses) - len(livres)}. Um mês pode ter mais de um motivo:"]
    por_motivo = Counter(m for mes in meses for m in mes.motivos)
    so_ele = Counter(next(iter(mes.motivos)) for mes in meses if len(mes.motivos) == 1)
    linhas += [f"  {MOTIVOS[m]}: {n} (em {so_ele[m]}, é o único)" for m, n in por_motivo.most_common()]
    if not conferiu_drive:
        linhas.append("O Drive não foi consultado: use --conferir-drive para saber o que o escritório alterou lá.")
    return "\n".join([*linhas, "Nada foi apagado."])


def main(argv: list[str]) -> int:
    from config import carregar
    from robo_xml import Portal
    args = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    args.add_argument("--conferir-drive", action="store_true", help="pergunta ao Drive se os arquivos dos meses liberados foram alterados")
    args.add_argument("--csv", type=Path, help="grava uma linha por empresa e mês")
    args = args.parse_args(argv)
    cfg = carregar(preparar_pastas=False)
    portal, drive = Portal(cfg["portal"]["supabase_url"], cfg["portal"]["chave_service_role"]), None
    if args.conferir_drive:
        import drive_api
        drive = drive_api.Drive()
    raiz = Path(cfg["pastas"]["destino"])
    contextos = raiz / PASTA_CONTEXTOS / "portal"
    orgs = sorted({p.name.split("--")[0].removeprefix("org_") for p in contextos.iterdir() if p.name.startswith("org_")}) if contextos.is_dir() else []
    meses, sem_banco = [], []
    for org in orgs:
        situacao = portal.rpc("xml_limpeza_situacao", p_org=org)
        if situacao is None:  # o escritório saiu do banco: ninguém sabe dizer o que foi entregue
            sem_banco.append(org)
            continue
        meses += listar(raiz, org, situacao, datetime.now(timezone.utc), drive)
    if args.csv:
        with args.csv.open("w", encoding="utf-8-sig", newline="") as f:
            saida = csv.writer(f, delimiter=";")
            saida.writerow(["Escritório", "Inscrição", "Competência", "Arquivos", "Bytes", "Situação", "Motivos"])
            saida.writerows([m.org, m.ie, m.competencia, m.arquivos, m.tamanho, "poderia sair" if m.liberado else "fica",
                             ", ".join(MOTIVOS[x] for x in m.motivos)] for m in meses)
    print(resumo(meses, args.conferir_drive))
    if sem_banco:
        print(f"Pastas de {len(sem_banco)} escritório(s) que não está(ão) mais no banco ficaram fora da lista: {', '.join(sem_banco)}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
