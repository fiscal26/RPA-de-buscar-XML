"""Spec 03 (B3-01): leva ao Drive a versão atual dos arquivos que o robô regrava no mesmo caminho.

A cópia periódica usa --immutable e recusa todo arquivo que já existe no Drive com outro conteúdo. Está certo para os
originais, mas o lote e a planilha da NFS-e, a planilha do MEI, a nota que ganha protocolo e os PDFs dos monitores são
refeitos no mesmo nome: a versão antiga ficava no Drive para sempre. Aqui, um arquivo só é atualizado quando o conteúdo
que está no Drive é uma versão que o próprio robô gravou (registro de armazenamento.registrar_versao_anterior). O que
o escritório alterou fica como está, e o que ele apagou não é recriado por esta rotina.

Uso, sob a trava da publicação: drive_regravados.py <raiz dos arquivos> <pasta do Drive> <exclusões da cópia> <config.json>"""
from __future__ import annotations

import json
import logging
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import rotas_drive
import suspensos
import suspensos_banco
from armazenamento import (PASTA_CONTEXTOS, PASTA_REGRAVADOS, IdentidadeArmazenamentoInvalida, arquivo_validado,
                           criar_subpasta_validada, gravar_json_atomico, ler_regravados, md5_do_arquivo, publicar_arquivo,
                           subpasta_existente_validada)
from drive_pdfs import _rclone

log = logging.getLogger("drive_regravados")
CONFIRMADOS = "regravados-no-drive.json"
IDADE_MINIMA = 120  # como o --min-age da cópia periódica: arquivo ainda sendo gravado espera o próximo ciclo
POR_VEZ = 25  # o Drive responde um arquivo por vez: parte pequena cabe no prazo e o que já andou não se perde
PRAZO_DA_CONSULTA = 120
FALHAS_SEGUIDAS = 3  # desiste do escritório neste ciclo; dois seguidos assim é Drive fora do ar


def _escritorio(relativo: str) -> str:
    return relativo.split("/")[2].removeprefix("org_").split("--", 1)[0]


def _versao_local(raiz: Path, relativo: str) -> str | None:
    """Assinatura do arquivo atual, ou None se ele não existe mais ou acabou de ser gravado."""
    partes = relativo.split("/")
    try:
        arquivo = arquivo_validado(subpasta_existente_validada(raiz, *partes[:-1]), partes[-1])
        if time.time() - arquivo.stat().st_mtime < IDADE_MINIMA:
            return None
        return md5_do_arquivo(arquivo)
    except (OSError, IdentidadeArmazenamentoInvalida):
        return None


def _no_drive(lista: Path, remoto: str, caminhos: list[str]) -> dict[str, str]:
    """{caminho: assinatura} dos que existem no Drive."""
    _escrever(lista, caminhos)
    saida = _rclone("lsjson", "-R", "--files-only", "--hash", "--hash-type", "MD5", "--drive-skip-shortcuts",
                    "--files-from-raw", str(lista), remoto, limite=PRAZO_DA_CONSULTA)
    return {item["Path"]: {k.lower(): v for k, v in item.get("Hashes", {}).items()}.get("md5", "")
            for item in json.loads(saida)}


def _escrever(lista: Path, caminhos: list[str]) -> None:
    publicar_arquivo(lista, lambda temporario: temporario.write_text("".join(f"{c}\n" for c in caminhos), encoding="utf-8"))


def _ler_confirmados(arquivo: Path, remoto: str) -> dict[str, str]:
    """O que já foi conferido neste destino. Só evita consultas repetidas: sem ele, confere tudo de novo."""
    try:
        dados = json.loads(arquivo.read_text(encoding="utf-8"))
        return {c: v for c, v in dados["arquivos"].items() if isinstance(v, str)} if dados["destino"] == remoto else {}
    except (OSError, ValueError, AttributeError, KeyError, TypeError):
        return {}


def _ler_recusados(arquivo: Path, remoto: str | None = None) -> dict[str, str]:
    """{caminho: desde quando} do que tem no Drive um conteúdo que o robô não gravou: a versão nova não foi enviada."""
    try:
        dados = json.loads(arquivo.read_text(encoding="utf-8"))
        return {c: v for c, v in dados["recusados"].items() if isinstance(v, str)} if remoto in (None, dados["destino"]) else {}
    except (OSError, ValueError, AttributeError, KeyError, TypeError):
        return {}


def recusados_no_drive(raiz: str | Path) -> dict | None:
    """Para o sinal de vida: quantos arquivos o robô não pôde atualizar, desde quando e onde estão os primeiros."""
    recusados = _ler_recusados(arquivo_validado(Path(raiz) / "_diagnostico", CONFIRMADOS))
    if not recusados:
        return None
    ordem = sorted(recusados, key=lambda c: (recusados[c], c))
    return {"quantidade": len(ordem), "desde": recusados[ordem[0]], "exemplos": [c.split("/", 2)[-1] for c in ordem[:3]]}


def _registros(diag: Path, fora: set[str]) -> dict[str, dict[str, list[str]]]:
    """{escritório: {caminho: versões que o robô substituiu}}, sem o que está fora da cópia periódica."""
    por_escritorio: dict[str, dict[str, list[str]]] = {}
    for registro in sorted((diag / PASTA_REGRAVADOS).glob("*.json")):
        try:
            for relativo, versoes in ler_regravados(registro).items():
                if relativo.startswith(f"{PASTA_CONTEXTOS}/portal/org_") and f"/{relativo}" not in fora:
                    por_escritorio.setdefault(_escritorio(relativo), {})[relativo] = versoes
        except ValueError as erro:
            log.warning("Arquivos regravados não conferidos: %s", erro)
    return por_escritorio


def _atualizar_parte(raiz: Path, remoto: str, lista: Path, org: str, versoes: dict[str, list[str]],
                     atuais: dict[str, str]) -> dict[str, str | None]:
    """Confere, copia e confere de novo. Devolve os que ficaram com a versão atual no Drive, e com None os que alguém alterou lá."""
    remotos = _no_drive(lista, remoto, sorted(atuais))
    trocar = [c for c in sorted(atuais) if remotos.get(c) in versoes[c] and remotos[c] != atuais[c]]
    alheios = [c for c in sorted(atuais) if c in remotos and remotos[c] != atuais[c] and c not in trocar]
    if alheios:
        log.warning("%d arquivo(s) do escritório %s têm no Drive um conteúdo que o robô não gravou (alterado pelo "
                    "escritório?) e não foram atualizados: %s", len(alheios), org, "; ".join(alheios))
    if trocar:
        _escrever(lista, trocar)
        # --update: o que o escritório editar entre a conferência e a cópia é mais novo e fica
        _rclone("copy", str(raiz), remoto, "--files-from-raw", str(lista), "--update", "--checksum", "--no-traverse",
                "--drive-skip-shortcuts")
        remotos.update(_no_drive(lista, remoto, trocar))
        feitos = sum(remotos.get(c) == atuais[c] for c in trocar)
        log.log(logging.INFO if feitos == len(trocar) else logging.WARNING,
                "Escritório %s: %d de %d arquivo(s) regravados atualizados no Drive.", org, feitos, len(trocar))
    return {c: md5 for c, md5 in atuais.items() if remotos.get(c) == md5} | dict.fromkeys(alheios)


def _ciclo() -> int:
    return int(time.time() // 600)


def atualizar(raiz: Path, remoto: str, exclusoes: Path, config: Path) -> int:
    """Devolve 1 se algo ficou para o próximo ciclo. Um escritório com problema não interrompe os outros."""
    diag = criar_subpasta_validada(raiz, "_diagnostico")
    fora = {linha.strip() for linha in exclusoes.read_text(encoding="utf-8").splitlines()}
    registro_drive = arquivo_validado(diag, CONFIRMADOS)
    iniciais = _registros(diag, fora)
    todos = {relativo for arquivos in iniciais.values() for relativo in arquivos}
    confirmados = {c: v for c, v in _ler_confirmados(registro_drive, remoto).items() if c in todos}
    recusados = {c: v for c, v in _ler_recusados(registro_drive, remoto).items() if c in todos and (raiz / c).exists()}
    falhou = parados = 0
    orgs = sorted(iniciais)
    inicio = _ciclo() % len(orgs) if orgs else 0  # rodízio: escritório com problema fixo não fica sempre na frente
    for org in orgs[inicio:] + orgs[:inicio]:
        atuais = {c: md5 for c in iniciais[org] if (md5 := _versao_local(raiz, c)) and confirmados.get(c) != md5}
        if not atuais:
            continue
        # A cópia do escritório anterior pode ter demorado, e uma lista recente ainda pode ser anterior à suspensão:
        # o banco é consultado antes de cada escritório, como na cópia dos reativados (PO-78-28 e 30).
        try:
            if not suspensos_banco.atualizar(raiz, config):
                raise suspensos.ListaSuspensosInvalida("sem resposta do banco")
            suspenso = org in set(suspensos.suspensos_para_copia(raiz) or [])
        except suspensos.ListaSuspensosInvalida as erro:
            log.warning("Atualização interrompida; o restante fica para o próximo ciclo: %s", erro)
            return 1
        com_rota = rotas_drive.ler(raiz)  # Spec 03 (02-F): nessa pasta só a entrega por tarefa escreve
        atuais = {c: md5 for c, md5 in atuais.items() if not rotas_drive.contem(com_rota, c)}
        for c in [c for c in recusados if rotas_drive.contem(com_rota, c)]:
            del recusados[c]  # na pasta nova a conferência é outra: o registro antigo não se resolveria nunca
        if suspenso or not atuais:
            continue
        # O robô continua gravando: as versões são lidas depois do arquivo, senão a que acabou de sair seria estranha
        versoes = {**iniciais[org], **_registros(diag, fora).get(org, {})}
        caminhos = sorted(atuais)
        lista = arquivo_validado(diag, f"drive-regravados-{org}.lista")
        seguidas = 0
        for i in range(0, len(caminhos), POR_VEZ):
            parte = {c: atuais[c] for c in caminhos[i:i + POR_VEZ]}
            try:
                feitos = _atualizar_parte(raiz, remoto, lista, org, versoes, parte)
                confirmados.update({c: md5 for c, md5 in feitos.items() if md5})
                for c in parte:
                    if feitos.get(c, "") is None:
                        recusados.setdefault(c, datetime.now(timezone.utc).isoformat(timespec="seconds"))
                    else:
                        recusados.pop(c, None)
                gravar_json_atomico(registro_drive, {"destino": remoto, "arquivos": confirmados, "recusados": recusados})
                seguidas = 0
            except (OSError, ValueError, subprocess.SubprocessError) as erro:
                log.warning("%d arquivo(s) regravados do escritório %s ficaram para o próximo ciclo: %s", len(parte), org,
                            type(erro).__name__)
                falhou, seguidas = 1, seguidas + 1
            finally:
                lista.unlink(missing_ok=True)
            if seguidas >= FALHAS_SEGUIDAS:
                break  # o problema pode ser só deste escritório: o próximo ainda é tentado
        parados = parados + 1 if seguidas >= FALHAS_SEGUIDAS else 0
        if parados >= 2:
            log.warning("O Drive não respondeu para dois escritórios seguidos; o restante fica para o próximo ciclo.")
            return 1
    if recusados != _ler_recusados(registro_drive, remoto):
        gravar_json_atomico(registro_drive, {"destino": remoto, "arquivos": confirmados, "recusados": recusados})
    return falhou


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    sys.exit(atualizar(Path(sys.argv[1]).resolve(), sys.argv[2], Path(sys.argv[3]), Path(sys.argv[4])))
