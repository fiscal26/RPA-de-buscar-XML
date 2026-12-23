"""Spec 03 (B3-01): leva ao Drive a versão atual dos arquivos que o robô regrava no mesmo caminho.

A cópia periódica usa --immutable e recusa todo arquivo que já existe no Drive com outro conteúdo. Está certo para os
originais, mas o lote e a planilha da NFS-e, a planilha do MEI, a nota que ganha protocolo e os PDFs dos monitores são
refeitos no mesmo nome: a versão antiga ficava no Drive para sempre. Aqui, um arquivo só é atualizado quando o conteúdo
que está no Drive é uma versão que o próprio robô gravou (registro de armazenamento.registrar_versao_anterior). O que
o escritório alterou fica como está, e o que ele apagou não é recriado por esta rotina.

Uso, sob a trava da publicação: drive_regravados.py <raiz dos arquivos> <pasta do Drive> <exclusões da cópia>"""
from __future__ import annotations

import json
import logging
import subprocess
import sys
import time
from pathlib import Path

import suspensos
from armazenamento import (PASTA_CONTEXTOS, PASTA_REGRAVADOS, IdentidadeArmazenamentoInvalida, arquivo_validado,
                           criar_subpasta_validada, gravar_json_atomico, ler_regravados, md5_do_arquivo, publicar_arquivo,
                           subpasta_existente_validada)
from drive_pdfs import _rclone

log = logging.getLogger("drive_regravados")
CONFIRMADOS = "regravados-no-drive.json"
IDADE_MINIMA = 120  # como o --min-age da cópia periódica: arquivo ainda sendo gravado espera o próximo ciclo
POR_VEZ = 200  # consulta ao Drive em partes, para caber no limite de tempo do comando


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
    achados = {}
    for i in range(0, len(caminhos), POR_VEZ):
        _escrever(lista, caminhos[i:i + POR_VEZ])
        saida = _rclone("lsjson", "-R", "--files-only", "--hash", "--hash-type", "MD5", "--drive-skip-shortcuts",
                        "--files-from-raw", str(lista), remoto)
        for item in json.loads(saida):
            achados[item["Path"]] = {k.lower(): v for k, v in item.get("Hashes", {}).items()}.get("md5", "")
    return achados


def _escrever(lista: Path, caminhos: list[str]) -> None:
    publicar_arquivo(lista, lambda temporario: temporario.write_text("".join(f"{c}\n" for c in caminhos), encoding="utf-8"))


def _ler_confirmados(arquivo: Path) -> dict[str, str]:
    try:
        dados = json.loads(arquivo.read_text(encoding="utf-8"))
        return {c: v for c, v in dados.items() if isinstance(v, str)}
    except (OSError, ValueError, AttributeError):  # só evita consultas repetidas: sem ele, confere tudo de novo
        return {}


def atualizar(raiz: Path, remoto: str, exclusoes: Path) -> int:
    """Devolve 1 se algum escritório ficou para o próximo ciclo. Um escritório não interrompe os outros."""
    diag = criar_subpasta_validada(raiz, "_diagnostico")
    fora = {linha.strip() for linha in exclusoes.read_text(encoding="utf-8").splitlines()}
    por_escritorio: dict[str, dict[str, list[str]]] = {}
    for registro in sorted((diag / PASTA_REGRAVADOS).glob("*.json")):
        try:
            for relativo, versoes in ler_regravados(registro).items():
                if relativo.startswith(f"{PASTA_CONTEXTOS}/portal/org_") and f"/{relativo}" not in fora:
                    por_escritorio.setdefault(_escritorio(relativo), {})[relativo] = versoes
        except ValueError as erro:
            log.warning("Arquivos regravados não conferidos: %s", erro)
    registro_drive = arquivo_validado(diag, CONFIRMADOS)
    confirmados = _ler_confirmados(registro_drive)
    todos = {relativo for arquivos in por_escritorio.values() for relativo in arquivos}
    confirmados = {c: v for c, v in confirmados.items() if c in todos}
    falhou = 0
    for org, arquivos in sorted(por_escritorio.items()):
        # A lista é relida antes de cada escritório: a cópia do anterior pode ter demorado (PO-78-28)
        if org in set(suspensos.suspensos_para_copia(raiz) or []):
            continue
        atuais = {c: md5 for c in arquivos if (md5 := _versao_local(raiz, c)) and confirmados.get(c) != md5}
        if not atuais:
            continue
        lista = arquivo_validado(diag, f"drive-regravados-{org}.lista")
        try:
            remotos = _no_drive(lista, remoto, sorted(atuais))
            trocar = [c for c in sorted(atuais) if remotos.get(c) in arquivos[c] and remotos[c] != atuais[c]]
            alheios = [c for c in sorted(atuais) if c in remotos and remotos[c] != atuais[c] and c not in trocar]
            if alheios:
                log.warning("%d arquivo(s) do escritório %s têm no Drive um conteúdo que o robô não gravou (alterado pelo "
                            "escritório?) e não foram atualizados: %s", len(alheios), org, "; ".join(alheios[:20]))
            if trocar:
                _escrever(lista, trocar)
                _rclone("copy", str(raiz), remoto, "--files-from-raw", str(lista), "--checksum", "--no-traverse",
                        "--drive-skip-shortcuts")
                remotos.update(_no_drive(lista, remoto, trocar))
                log.info("Escritório %s: %d arquivo(s) atualizados no Drive.", org, len(trocar))
            confirmados.update({c: md5 for c, md5 in atuais.items() if remotos.get(c) == md5})
        except (OSError, ValueError, subprocess.SubprocessError) as erro:
            log.warning("Arquivos regravados do escritório %s ficaram para o próximo ciclo: %s", org, type(erro).__name__)
            falhou = 1
        finally:
            lista.unlink(missing_ok=True)
            gravar_json_atomico(registro_drive, confirmados)
    return falhou


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    sys.exit(atualizar(Path(sys.argv[1]).resolve(), sys.argv[2], Path(sys.argv[3])))
