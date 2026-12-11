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
                           gravar_json_atomico, publicar_arquivo, subpasta_existente_validada)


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
        dados = {"antigos": {}, "ativos": {}, "em_reserva": []}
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
    chaves = dados.setdefault("chaves_anteriores", [])
    if not isinstance(chaves, list) or not all(re.fullmatch(r"[0-9]{44}", chave) for chave in chaves):
        raise ValueError("Chaves do conjunto anterior inválidas.")
    cancelamentos = dados.setdefault("cancelamentos", {})
    if not isinstance(dados.setdefault("cancelamentos_confirmados", False), bool):
        raise ValueError("Confirmação fiscal de cancelamento inválida.")
    for nome, assinatura in cancelamentos.items():
        if not re.fullmatch(re.escape(tipo) + r" [0-9]{4}-[0-9]{2}( \([0-9]+\))?\.(xml|zip|gz)", nome):
            raise ValueError("Nome do anexo de cancelamento inválido.")
        if not re.fullmatch(r"[0-9a-f]{32}", assinatura):
            raise ValueError("Assinatura do anexo de cancelamento inválida.")
    pasta_mes = re.escape(plano.parent.parent.name)
    for caminho, assinatura in dados.setdefault("divergencias", {}).items():
        if not re.fullmatch(rf"Conferir XML/{pasta_mes}/[0-9]{{44}}/Versão [1-9][0-9]*\.xml", caminho):
            raise ValueError("Caminho da versão de XML em conferência inválido.")
        if not re.fullmatch(r"[0-9a-f]{32}", assinatura):
            raise ValueError("Assinatura da versão de XML em conferência inválida.")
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


def preparar(pasta_pdf: Path, tipo: str, hashes: dict[str, str], chaves: list[str]) -> Path | None:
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
    pendencia["chaves_anteriores"] = sorted(set(pendencia["chaves_anteriores"]) | set(chaves))
    pendencia["cancelamentos"] = {}
    pendencia["cancelamentos_confirmados"] = False
    pendencia["divergencias"] = {}
    gravar_json_atomico(caminho, pendencia)
    return caminho


def confirmar(plano: Path, pasta_pdf: Path, tipo: str, hashes: dict[str, str], *,
              chaves_canceladas: set[str], provas_cancelamento: dict[str, tuple[str, str]]) -> None:
    """Autoriza a retirada somente após publicar o conjunto local completo."""
    dados = _ler(plano, tipo)
    ativos = _assinaturas(pasta_pdf, hashes)
    if not ativos or len(ativos) != len(hashes):
        return
    canceladas = set(dados["chaves_anteriores"]) & chaves_canceladas
    if not canceladas <= provas_cancelamento.keys():
        return
    for caminho, assinatura in ativos.items():
        _caminho_pdf(caminho, tipo)
        if caminho in dados["em_reserva"] or caminho not in dados["antigos"]:
            continue
        anteriores = [antigo for antigo in dados["antigos"][caminho] if antigo != assinatura]
        if anteriores:
            dados["antigos"][caminho] = anteriores
        else:
            dados["antigos"].pop(caminho, None)
    if dados["antigos"]:
        dados["ativos"] = ativos
        dados["chaves_anteriores"] = sorted(canceladas)
        dados["cancelamentos"] = dict(provas_cancelamento[chave] for chave in sorted(canceladas))
        dados["cancelamentos_confirmados"] = bool(canceladas)
        gravar_json_atomico(plano, dados)
    else:
        plano.unlink()


def confirmar_cancelamento(plano: Path, tipo: str, origens: dict[str, tuple[str, str]]) -> None:
    dados = _ler(plano, tipo)
    chaves = set(dados["chaves_anteriores"])
    if chaves and chaves <= origens.keys():
        dados["cancelamentos"] = dict(origens[chave] for chave in sorted(chaves))
        dados["cancelamentos_confirmados"] = True
        gravar_json_atomico(plano, dados)


def confirmar_divergencia(plano: Path, tipo: str, versoes: dict[str, dict[str, str]]) -> None:
    """Registra as versões em disputa quando todas as chaves do DANFE anterior estão bloqueadas."""
    dados = _ler(plano, tipo)
    chaves = set(dados["chaves_anteriores"])
    if chaves and chaves <= versoes.keys():
        dados["divergencias"] = {caminho: hash_ for chave in sorted(chaves) for caminho, hash_ in versoes[chave].items()}
        gravar_json_atomico(plano, dados)


def _plano_do_mes(pasta_mes: Path, tipo: str) -> dict | None:
    try:
        estado = subpasta_existente_validada(pasta_mes, PASTA_ESTADO)
        plano = arquivo_validado(estado, ARQUIVOS[tipo])
    except FileNotFoundError:
        return None
    return _ler(plano, tipo)


def reconciliacao_pendente(pasta_mes: Path, tipo: str) -> bool:
    dados = _plano_do_mes(pasta_mes, tipo)
    return bool(dados and dados["antigos"])


def substituicao_pendente(pasta_mes: Path, tipo: str, relativo: str) -> bool:
    dados = _plano_do_mes(pasta_mes, tipo)
    return bool(dados and (relativo in dados["em_reserva"] or relativo in dados["antigos"] and relativo in dados["ativos"]))


def _rclone(*args: str) -> str:
    return subprocess.run(["/usr/bin/rclone", *args], check=True, capture_output=True,
                          encoding="utf-8", timeout=30).stdout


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


def _endereco_reserva(origem: str, reserva: str) -> tuple[str, str]:
    nome = hashlib.sha256(origem.encode()).hexdigest() + ".pdf"
    return nome, f"{reserva}/{nome}"


def _restaurar(origem: str, reservado: str, nome_reserva: str) -> None:
    pasta, nome = origem.rsplit("/", 1)
    nomes = _listar_pdfs(pasta)
    destino = origem
    if nomes.get(nome):
        # O escritório ocupou de novo o nome. Preserve as duas versões visíveis.
        preservado = f"PDF preservado - {nome_reserva[:16]}.pdf"
        if nomes.get(preservado):
            log.warning("Não foi possível restaurar sem colisão: %s", reservado)
            return
        destino = f"{pasta}/{preservado}"
    _mover(reservado, destino)


def _reservar(plano: Path, dados: dict, caminho: str, origem: str, reservado: str) -> None:
    if caminho not in dados["em_reserva"]:
        dados["em_reserva"].append(caminho)
        gravar_json_atomico(plano, dados)
    _mover(origem, reservado)


def _reservar_para_troca(plano: Path, dados: dict, caminho: str, esperado: str,
                         destino_mes: str, reserva: str) -> bool:
    origem = f"{destino_mes}/{caminho}"
    pasta, nome = origem.rsplit("/", 1)
    nome_reserva, reservado = _endereco_reserva(origem, reserva)
    conhecidos = dados["antigos"][caminho]
    atuais = _listar_pdfs(pasta).get(nome, [])
    guardados = _listar_pdfs(reserva).get(nome_reserva, [])
    if atuais == [esperado]:
        return True
    if not atuais and not guardados:
        return True  # o conjunto anterior ainda não chegou ao destino
    if not guardados and len(atuais) == 1 and atuais[0] in conhecidos:
        _reservar(plano, dados, caminho, origem, reservado)
        guardados = _listar_pdfs(reserva).get(nome_reserva, [])
        if not guardados:
            raise OSError("Não foi possível confirmar o DANFE anterior na reserva.")
        atuais = _listar_pdfs(pasta).get(nome, [])
    if len(guardados) != 1:
        return False
    if guardados[0] not in conhecidos:
        _restaurar(origem, reservado, nome_reserva)
        return False
    return not atuais or atuais == [esperado]


def _restaurar_sem_substituto(dados: dict, substituicoes: list, destino_mes: str, reserva: str) -> None:
    pendentes = []
    for caminho, _, esperado in substituicoes:
        origem = f"{destino_mes}/{caminho}"
        pasta, nome = origem.rsplit("/", 1)
        atuais = _listar_pdfs(pasta).get(nome, [])
        if esperado in atuais:
            return  # O conjunto novo já começou a aparecer. A versão anterior fica na reserva.
        if not atuais and caminho in dados["em_reserva"]:
            pendentes.append(origem)
    for origem in pendentes:
        nome, reservado = _endereco_reserva(origem, reserva)
        if len(_listar_pdfs(reserva).get(nome, [])) == 1:
            _restaurar(origem, reservado, nome)


def _publicar_substituicoes(plano: Path, dados: dict, substituicoes: list,
                            destino_mes: str, reserva: str) -> bool:
    try:
        for caminho, _, esperado in substituicoes:
            if not _reservar_para_troca(plano, dados, caminho, esperado, destino_mes, reserva):
                _restaurar_sem_substituto(dados, substituicoes, destino_mes, reserva)
                return False
        for caminho, arquivo, esperado in substituicoes:
            destino = f"{destino_mes}/{caminho}"
            pasta, nome = destino.rsplit("/", 1)
            if _listar_pdfs(pasta).get(nome, []) != [esperado]:
                _rclone("copyto", "--immutable", "--checksum", "--drive-skip-shortcuts", str(arquivo), destino)
                if _listar_pdfs(pasta).get(nome, []) != [esperado]:
                    raise OSError("Não foi possível confirmar o DANFE substituto.")
    except (OSError, subprocess.SubprocessError):
        _restaurar_sem_substituto(dados, substituicoes, destino_mes, reserva)
        raise
    return True


def _confirmados_no_drive(raiz: str, arquivos: dict[str, str]) -> bool:
    listas = {}
    for caminho, esperado in arquivos.items():
        pasta, _, nome = caminho.rpartition("/")
        if pasta not in listas:
            listas[pasta] = _listar_pdfs(f"{raiz}/{pasta}" if pasta else raiz)
        if listas[pasta].get(nome, []) != [esperado]:
            return False
    return True


def _retirar(plano: Path, tipo: str, destino_mes: str, reserva: str) -> None:
    dados = _ler(plano, tipo)
    if not (dados["ativos"] or dados["cancelamentos"] or dados["divergencias"]):
        return
    if dados["cancelamentos"] and not dados["cancelamentos_confirmados"]:
        log.warning("A retirada por cancelamento precisa de nova apuração fiscal: %s", plano)
        return
    destino_empresa = destino_mes.rsplit("/", 1)[0]

    def provas_confirmadas() -> bool:
        return (_confirmados_no_drive(destino_mes, dados["cancelamentos"])
                and _confirmados_no_drive(destino_empresa, dados["divergencias"]))

    if not provas_confirmadas():
        return
    listas = {}

    def assinaturas(caminho: str) -> list[str]:
        pasta, nome = caminho.rsplit("/", 1)
        if pasta not in listas:
            listas[pasta] = _listar_pdfs(f"{destino_mes}/{pasta}")
        return listas[pasta].get(nome, [])

    substituicoes = []
    for caminho, esperado in dados["ativos"].items():
        pasta_tipo, pasta_pdf, nome = _caminho_pdf(caminho, tipo)
        pasta = subpasta_existente_validada(plano.parent.parent, pasta_tipo, pasta_pdf)
        arquivo = arquivo_validado(pasta, nome)
        if hashlib.md5(arquivo.read_bytes(), usedforsecurity=False).hexdigest() != esperado:
            return
        if caminho in dados["antigos"]:
            substituicoes.append((caminho, arquivo, esperado))
        elif assinaturas(caminho) != [esperado]:
            return

    if substituicoes and not _publicar_substituicoes(plano, dados, substituicoes, destino_mes, reserva):
        return
    listas.clear()

    for caminho, conhecidos in list(dados["antigos"].items()):
        # O caminho pode voltar a ser ativo. Uma possível reserva fica rastreada
        # no plano até que seus bytes possam ser conferidos ou restaurados.
        voltou = caminho in dados["ativos"] or (plano.parent.parent / caminho).exists()
        if voltou and caminho not in dados["em_reserva"]:
            if caminho in dados["ativos"]:
                del dados["antigos"][caminho]
                gravar_json_atomico(plano, dados)
            continue
        origem = f"{destino_mes}/{caminho}"
        nome_reserva, reservado = _endereco_reserva(origem, reserva)
        hashes_reserva = _listar_pdfs(reserva).get(nome_reserva, [])
        if not hashes_reserva and not voltou:
            hashes = assinaturas(caminho)
            if hashes and (len(hashes) != 1 or hashes[0] not in conhecidos):
                log.warning("PDF superado com identidade não confirmada: %s", origem)
                if ((dados["cancelamentos"] or dados["divergencias"]) and len(hashes) == 1
                        and re.fullmatch(r"[0-9a-f]{32}", hashes[0])):
                    del dados["antigos"][caminho]
                    if caminho in dados["em_reserva"]:
                        dados["em_reserva"].remove(caminho)
                    gravar_json_atomico(plano, dados)
                continue
            if hashes:
                _reservar(plano, dados, caminho, origem, reservado)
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
                _restaurar(origem, reservado, nome_reserva)
                log.warning("Arquivo do escritório encontrado durante a retirada: %s", origem)
                continue
            if not (_confirmados_no_drive(destino_mes, dados["ativos"]) and provas_confirmadas()):
                if caminho not in dados["ativos"]:
                    _restaurar(origem, reservado, nome_reserva)
                raise OSError("A confirmação no Drive mudou durante a retirada do DANFE. A pendência foi preservada.")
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


def escrever_exclusoes_copia(raiz: Path, destino: Path) -> None:
    """Mantém a cópia periódica fora das substituições coordenadas pelo reconciliador."""
    exclusoes = []
    for plano in (raiz / PASTA_CONTEXTOS).glob(f"*/*/sefaz_pb/*/*/{PASTA_ESTADO}/drive-*.json"):
        tipo = next((tipo for tipo, nome in ARQUIVOS.items() if nome == plano.name), None)
        if tipo is None:
            continue
        dados = _ler(arquivo_validado(plano.parent, plano.name), tipo)
        mes = plano.parent.parent.relative_to(raiz).as_posix()
        reservados = set(dados["em_reserva"])
        mesmo_caminho = dados["ativos"].keys() & dados["antigos"].keys()
        for caminho in sorted(reservados | mesmo_caminho):
            exclusoes.append(f"/{mes}/{caminho}\n")
    caminho = arquivo_validado(destino.parent, destino.name)
    publicar_arquivo(caminho, lambda temporario: temporario.write_text("".join(exclusoes), encoding="utf-8"))


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    if sys.argv[1] == "--exclusoes-copia":
        escrever_exclusoes_copia(Path(sys.argv[2]).resolve(), Path(sys.argv[3]))
        sys.exit(0)
    if ":" in sys.argv[2] and os.environ.get("DRIVE_RESERVA_PRIVADA") != "s":
        log.info("Retirada em espera. A reserva técnica precisa ser gravável somente pela conta do robô.")
        sys.exit(0)
    sys.exit(reconciliar(Path(sys.argv[1]).resolve(), sys.argv[2]))
