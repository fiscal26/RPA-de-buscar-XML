"""Retira do destino versões superadas de DANFEs agrupados do ATF."""
from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import subprocess
import sys
from pathlib import Path

from armazenamento import (ArmazenamentoOcupado, ContextoArmazenamento, IdentidadeArmazenamentoInvalida,
                           PASTA_CONTEXTOS, abrir_empresa, arquivo_validado, criar_subpasta_validada,
                           gravar_json_atomico, subpasta_existente_validada)


log = logging.getLogger(__name__)
PASTA_ESTADO = "_diagnostico"
ARQUIVOS = {"NF-e Saida": "drive-saida.json", "NF-e Entrada": "drive-entrada.json"}


def _caminho_pdf(relativo: str, tipo: str) -> tuple[str, str, str]:
    partes = relativo.split("/")
    if (len(partes) != 3 or partes[1] != "PDF"
            or not re.fullmatch(re.escape(tipo) + r"( - R\$ [0-9.,]+)?", partes[0])
            or not re.fullmatch(re.escape(tipo) + r" - parte [1-9]\d* de [1-9]\d*\.pdf", partes[2])):
        raise ValueError("Caminho de DANFE inválido.")
    return tuple(partes)


def _ler(plano: Path, tipo: str) -> dict:
    try:
        dados = json.loads(plano.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {"antigos": {}, "ativos": {}, "em_reserva": []}
    for caminho, assinaturas in dados["antigos"].items():
        _caminho_pdf(caminho, tipo)
        if not isinstance(assinaturas, list) or not all(re.fullmatch(r"[0-9a-f]{32}", s) for s in assinaturas):
            raise ValueError("Assinaturas de DANFE superado inválidas.")
    for caminho, assinatura in dados["ativos"].items():
        _caminho_pdf(caminho, tipo)
        if not re.fullmatch(r"[0-9a-f]{32}", assinatura):
            raise ValueError("Assinatura de DANFE ativo inválida.")
    if any(caminho not in dados["antigos"] for caminho in dados.setdefault("em_reserva", [])):
        raise ValueError("Reserva sem referência ao PDF original.")
    return dados


def _assinaturas(pasta_pdf: Path, hashes: dict[str, str]) -> dict[str, str]:
    assinaturas = {}
    for nome, sha256 in hashes.items():
        try:
            dados = arquivo_validado(pasta_pdf, nome).read_bytes()
        except FileNotFoundError:
            continue
        if hashlib.sha256(dados).hexdigest() != sha256:
            continue
        rel = f"{pasta_pdf.parent.name}/PDF/{nome}"
        assinaturas[rel] = hashlib.md5(dados, usedforsecurity=False).hexdigest()
    return assinaturas


def preparar(pasta_pdf: Path, tipo: str, hashes: dict[str, str]) -> Path | None:
    """Antes de trocar o conjunto, guarda as partes comprovadas e invalida a autorização de retirada."""
    mes = pasta_pdf.parent.parent
    caminho = mes / PASTA_ESTADO / ARQUIVOS[tipo]
    if not hashes and not caminho.exists():
        return None
    estado = criar_subpasta_validada(mes, PASTA_ESTADO)
    caminho = arquivo_validado(estado, caminho.name)
    pendencia = _ler(caminho, tipo)
    for rel, assinatura in _assinaturas(pasta_pdf, hashes).items():
        _caminho_pdf(rel, tipo)
        assinaturas = pendencia["antigos"].setdefault(rel, [])
        if assinatura not in assinaturas:
            assinaturas.append(assinatura)
    pendencia["ativos"] = {}
    gravar_json_atomico(caminho, pendencia)
    return caminho


def confirmar(plano: Path, pasta_pdf: Path, tipo: str, hashes: dict[str, str]) -> None:
    """Autoriza a retirada somente após publicar o conjunto local completo."""
    dados = _ler(plano, tipo)
    ativos = _assinaturas(pasta_pdf, hashes)
    if not ativos or len(ativos) != len(hashes):
        return
    for caminho in ativos:
        _caminho_pdf(caminho, tipo)
        if caminho not in dados["em_reserva"]:
            dados["antigos"].pop(caminho, None)
    if dados["antigos"]:
        dados["ativos"] = ativos
        gravar_json_atomico(plano, dados)
    else:
        plano.unlink()


def _rclone(*args: str) -> str:
    return subprocess.run(["/usr/bin/rclone", *args], check=True, capture_output=True,
                          text=True, timeout=30).stdout


def _listar_pdfs(pasta: str) -> dict[str, list[str]]:
    try:
        arquivos = json.loads(_rclone("lsjson", "--files-only", "--max-depth", "1", "--hash", "--hash-type", "MD5",
                                     "--drive-skip-shortcuts", pasta))
    except subprocess.CalledProcessError as erro:
        if erro.returncode == 3:  # rclone: diretório inexistente
            return {}
        raise
    por_nome = {}
    for arquivo in arquivos:
        hashes = {nome.lower(): valor for nome, valor in arquivo.get("Hashes", {}).items()}
        por_nome.setdefault(arquivo["Name"], []).append(hashes.get("md5", ""))
    return por_nome


def _mover(origem: str, destino: str) -> None:
    _rclone("moveto", "--immutable", "--drive-skip-shortcuts", origem, destino)


def _retirar(plano: Path, tipo: str, destino_mes: str, reserva: str) -> None:
    dados = _ler(plano, tipo)
    if not dados["ativos"]:
        return
    listas = {}

    def assinaturas(caminho: str) -> list[str]:
        pasta, nome = caminho.rsplit("/", 1)
        if pasta not in listas:
            listas[pasta] = _listar_pdfs(f"{destino_mes}/{pasta}")
        return listas[pasta].get(nome, [])

    for caminho, esperado in dados["ativos"].items():
        pasta_tipo, pasta_pdf, nome = _caminho_pdf(caminho, tipo)
        pasta = subpasta_existente_validada(plano.parent.parent, pasta_tipo, pasta_pdf)
        arquivo = arquivo_validado(pasta, nome)
        if hashlib.md5(arquivo.read_bytes(), usedforsecurity=False).hexdigest() != esperado:
            return
        if assinaturas(caminho) != [esperado]:
            return

    for caminho, conhecidos in list(dados["antigos"].items()):
        # O caminho pode voltar a ser ativo. Uma possível reserva fica rastreada
        # no plano até que seus bytes possam ser conferidos ou restaurados.
        voltou = caminho in dados["ativos"] or (plano.parent.parent / caminho).exists()
        if voltou and caminho not in dados["em_reserva"]:
            continue
        origem = f"{destino_mes}/{caminho}"
        nome_reserva = hashlib.sha256(origem.encode()).hexdigest() + ".pdf"
        reservado = f"{reserva}/{nome_reserva}"
        hashes_reserva = _listar_pdfs(reserva).get(nome_reserva, [])
        if not hashes_reserva and not voltou:
            hashes = assinaturas(caminho)
            if hashes and (len(hashes) != 1 or hashes[0] not in conhecidos):
                log.warning("PDF superado com identidade não confirmada: %s", origem)
                continue
            if hashes:
                if caminho not in dados["em_reserva"]:
                    dados["em_reserva"].append(caminho)
                    gravar_json_atomico(plano, dados)
                _mover(origem, reservado)
                hashes_reserva = _listar_pdfs(reserva).get(nome_reserva, [])
                if not hashes_reserva:
                    raise OSError("Não foi possível confirmar o PDF movido para a reserva.")
        if hashes_reserva:
            if len(hashes_reserva) != 1:
                log.error("Mais de um objeto na reserva de retirada: %s", reservado)
                continue
            if hashes_reserva[0] not in conhecidos:
                # O arquivo pode ter sido trocado na pasta compartilhada entre a
                # listagem e o movimento. Nunca enviar esses bytes à lixeira.
                pasta, nome = origem.rsplit("/", 1)
                nomes = _listar_pdfs(pasta)
                destino_restauro = origem
                if nomes.get(nome):
                    # O escritório ocupou de novo o nome original. Devolver a
                    # cópia sob um nome próprio mantém ambas as versões visíveis.
                    preservado = f"PDF preservado - {nome_reserva[:16]}.pdf"
                    if nomes.get(preservado):
                        log.warning("Não foi possível restaurar sem colisão: %s", reservado)
                        continue
                    destino_restauro = f"{pasta}/{preservado}"
                _mover(reservado, destino_restauro)
                log.warning("Arquivo diferente durante a retirada; preservado em %s", destino_restauro)
                continue
            _rclone("deletefile", "--drive-skip-shortcuts", "--drive-use-trash=true", reservado)
            log.info("DANFE superado retirado do destino: %s", origem)
        del dados["antigos"][caminho]
        if caminho in dados["em_reserva"]:
            dados["em_reserva"].remove(caminho)
        gravar_json_atomico(plano, dados)
    if not dados["antigos"]:
        plano.unlink()


def reconciliar(raiz: Path, destino: str) -> int:
    erros = 0
    tipos_por_arquivo = {nome: tipo for tipo, nome in ARQUIVOS.items()}
    for candidato in (raiz / PASTA_CONTEXTOS).glob(f"*/*/sefaz_pb/*/*/{PASTA_ESTADO}/drive-*.json"):
        tipo = tipos_por_arquivo.get(candidato.name)
        if not tipo:
            continue
        empresa = candidato.parents[2]
        try:
            metadados = json.loads(arquivo_validado(empresa, "empresa.json").read_text(encoding="utf-8"))
            contexto = ContextoArmazenamento(**metadados["identidade"], nome="")
            with abrir_empresa(raiz, contexto, somente_leitura=True) as pasta:
                if pasta != empresa:
                    raise IdentidadeArmazenamentoInvalida("Plano fora da empresa identificada.")
                mes = subpasta_existente_validada(pasta, candidato.parents[1].name)
                if not re.fullmatch(r"[0-9]{6}|[0-9]{4}-[0-9]{2}", mes.name):
                    raise ValueError("Competência do plano inválida.")
                estado = subpasta_existente_validada(mes, PASTA_ESTADO)
                plano = arquivo_validado(estado, candidato.name)
                caminho_remoto = mes.relative_to(raiz).as_posix()
                raiz_remota = destino.rstrip("/")
                _retirar(plano, tipo, f"{raiz_remota}/{caminho_remoto}", f"{raiz_remota}/_diagnostico/retirada-danfe")
        except ArmazenamentoOcupado:
            continue
        except (OSError, ValueError, TypeError, AttributeError, KeyError, subprocess.SubprocessError) as erro:
            log.error("Pendência ao retirar DANFE superado em %s: %s", candidato, erro)
            erros += 1
    return int(bool(erros))


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    if ":" in sys.argv[2] and os.environ.get("DRIVE_RESERVA_PRIVADA") != "s":
        log.info("Retirada em espera. A reserva técnica precisa ser gravável somente pela conta do robô.")
        sys.exit(0)
    sys.exit(reconciliar(Path(sys.argv[1]).resolve(), sys.argv[2]))
