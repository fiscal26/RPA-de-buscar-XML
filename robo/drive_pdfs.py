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
# PO-78-23: o DANFE agrupado da NF-e do ATF fica fora da V1 em todos os caminhos (tarefa, timer, planos persistidos,
# reinício). Constante de código, não de config.json: o timer do systemd não lê a configuração do robô. O código fica
# preservado para reativação futura; CT-e (DACTE), NFS-e e PDFs do Monitor não dependem desta chave.
AGRUPADO_NFE_ATF = False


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
        dados = {"antigos": {}, "ativos": {}, "em_reserva": [], "escopo_comprovado": True}
    if not isinstance(dados.setdefault("escopo_comprovado", False), bool):
        raise ValueError("Escopo de retirada inválido.")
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
    partes = _assinaturas(pasta_pdf, hashes)
    for rel, assinatura in partes.items():
        _caminho_pdf(rel, tipo)
        assinaturas = pendencia["antigos"].setdefault(rel, [])
        if assinatura not in assinaturas:
            assinaturas.append(assinatura)
    if hashes and (not chaves or len(partes) != len(hashes)):
        pendencia["escopo_comprovado"] = False
    pendencia["ativos"] = {}
    pendencia["chaves_anteriores"] = sorted(set(pendencia["chaves_anteriores"]) | set(chaves))
    pendencia["cancelamentos"] = {}
    pendencia["cancelamentos_confirmados"] = False
    pendencia["divergencias"] = {}
    gravar_json_atomico(caminho, pendencia)
    return caminho


def confirmar(plano: Path, tipo: str, ativos: dict[str, str], *, chaves_ativas: set[str],
              cancelamentos: dict[str, tuple[str, str]], divergencias: dict[str, dict[str, str]]) -> None:
    """Só autoriza a retirada quando cada chave do conjunto anterior tem uma disposição comprovada."""
    dados = _ler(plano, tipo)
    faltantes = set(dados["chaves_anteriores"]) - chaves_ativas
    em_conferencia = faltantes - cancelamentos.keys()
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
        dados["chaves_anteriores"] = sorted(set(dados["chaves_anteriores"]) | chaves_ativas)
        if not em_conferencia <= divergencias.keys():
            gravar_json_atomico(plano, dados)
            return
        dados["ativos"] = ativos
        dados["cancelamentos"] = dict(cancelamentos[chave] for chave in sorted(faltantes - em_conferencia))
        dados["cancelamentos_confirmados"] = bool(dados["cancelamentos"])
        dados["divergencias"] = {caminho: hash_ for chave in sorted(em_conferencia)
                                for caminho, hash_ in divergencias[chave].items()}
        gravar_json_atomico(plano, dados)
    elif dados["escopo_comprovado"]:
        plano.unlink()


def _plano_do_mes(pasta_mes: Path, tipo: str) -> dict | None:
    try:
        estado = subpasta_existente_validada(pasta_mes, PASTA_ESTADO)
        plano = arquivo_validado(estado, ARQUIVOS[tipo])
    except FileNotFoundError:
        return None
    return _ler(plano, tipo)


def reconciliacao_pendente(pasta_mes: Path, tipo: str) -> bool:
    if not AGRUPADO_NFE_ATF:
        return False  # plano antigo do agrupado não segura a entrega do XML (01-D)
    dados = _plano_do_mes(pasta_mes, tipo)
    return bool(dados and (dados["antigos"] or not dados["escopo_comprovado"]))


def substituicao_pendente(pasta_mes: Path, tipo: str, relativo: str) -> bool:
    dados = _plano_do_mes(pasta_mes, tipo)
    return bool(dados and (relativo in dados["em_reserva"] or relativo in dados["antigos"] and relativo in dados["ativos"]))


# Spec 03 (B3-07): controles que o robô regrava a cada coleta; não são documentos do escritório (os mesmos em drive.sh)
CONTROLES_INTERNOS = (f"/{PASTA_CONTEXTOS}/portal/*/*/*/empresa.json",
                      f"/{PASTA_CONTEXTOS}/portal/*/*/*/Dossiê MEI/Faturamento MEI *.json")
_SEM_LIMITE_DE_TEMPO = {"copy"}  # cópia de pasta inteira (reativados, C10-P1-01): o oneshot do timer não tem limite


def _rclone(*args: str, limite: int | None = 30) -> str:
    """Operações pontuais (lsjson, copyto, moveto, deletefile) com limite de 30 s; a cópia de pasta inteira sem limite."""
    limite = None if args and args[0] in _SEM_LIMITE_DE_TEMPO else limite
    return subprocess.run(["/usr/bin/rclone", *args], check=True, capture_output=True,
                          encoding="utf-8", timeout=limite).stdout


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


def _endereco_reserva(origem: str, reserva: str, assinatura: str = "") -> tuple[str, str]:
    identidade = f"{origem}\n{assinatura}" if assinatura else origem
    nome = hashlib.sha256(identidade.encode()).hexdigest() + ".pdf"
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


def _reservas_do_caminho(origem: str, reserva: str, conhecidos: list[str]):
    guardados = _listar_pdfs(reserva)
    # O endereço sem assinatura recupera movimentos iniciados com o formato anterior.
    for assinatura in [*reversed(conhecidos), ""]:
        nome, caminho = _endereco_reserva(origem, reserva, assinatura)
        if hashes := guardados.get(nome):
            yield nome, caminho, hashes, assinatura


def _reservar_para_troca(plano: Path, dados: dict, caminho: str, esperado: str,
                         destino_mes: str, reserva: str) -> bool:
    origem = f"{destino_mes}/{caminho}"
    pasta, nome = origem.rsplit("/", 1)
    conhecidos = dados["antigos"][caminho]
    for nome_reserva, reservado, guardados, assinatura in _reservas_do_caminho(origem, reserva, conhecidos):
        if len(guardados) != 1:
            return False
        if guardados[0] not in conhecidos or assinatura and guardados != [assinatura]:
            _restaurar(origem, reservado, nome_reserva)
            return False
    atuais = _listar_pdfs(pasta).get(nome, [])
    if not atuais or atuais == [esperado]:
        return True
    if len(atuais) != 1 or atuais[0] not in conhecidos:
        return False
    nome_reserva, reservado = _endereco_reserva(origem, reserva, atuais[0])
    if _listar_pdfs(reserva).get(nome_reserva):
        return False  # já existe outra cópia reservada; preserve os dois objetos
    _reservar(plano, dados, caminho, origem, reservado)
    guardados = _listar_pdfs(reserva).get(nome_reserva, [])
    if not guardados:
        raise OSError("Não foi possível confirmar o DANFE anterior na reserva.")
    if guardados != atuais:
        if len(guardados) == 1:
            _restaurar(origem, reservado, nome_reserva)
        return False
    return not _listar_pdfs(pasta).get(nome)


def _restaurar_sem_substituto(dados: dict, substituicoes: list, destino_mes: str, reserva: str) -> None:
    pendentes = []
    for caminho, _, _ in substituicoes:
        origem = f"{destino_mes}/{caminho}"
        pasta, nome = origem.rsplit("/", 1)
        if _listar_pdfs(pasta).get(nome):
            return  # Preserva as reservas quando já existe parte visível de uma geração.
        conhecidos = dados["antigos"][caminho]
        guardados = list(_reservas_do_caminho(origem, reserva, conhecidos))
        if len(conhecidos) != 1 or len(guardados) != 1:
            return  # Não há evidência de um único conjunto anterior restaurável por inteiro.
        nome_reserva, reservado, hashes, _ = guardados[0]
        if hashes != conhecidos:
            return
        pendentes.append((origem, reservado, nome_reserva))
    for origem, reservado, nome_reserva in pendentes:
        _restaurar(origem, reservado, nome_reserva)


def _publicar_substituicoes(plano: Path, dados: dict, substituicoes: list,
                            destino_mes: str, reserva: str) -> bool:
    # Resolva conflitos já visíveis antes de abrir a primeira lacuna no conjunto entregue.
    for caminho, _, esperado in substituicoes:
        origem = f"{destino_mes}/{caminho}"
        pasta, nome = origem.rsplit("/", 1)
        atuais = _listar_pdfs(pasta).get(nome, [])
        if atuais and atuais != [esperado] and (len(atuais) != 1 or atuais[0] not in dados["antigos"][caminho]):
            return False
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


def _guardar_anterior(plano: Path, dados: dict, caminho: str, origem: str, reserva: str,
                      atuais: list[str]) -> bool:
    if not atuais:
        return True
    if len(atuais) != 1 or atuais[0] not in dados["antigos"][caminho]:
        log.warning("PDF superado com identidade não confirmada: %s", origem)
        return False
    nome_reserva, reservado = _endereco_reserva(origem, reserva, atuais[0])
    if _listar_pdfs(reserva).get(nome_reserva):
        return False
    _reservar(plano, dados, caminho, origem, reservado)
    if not _listar_pdfs(reserva).get(nome_reserva):
        raise OSError("Não foi possível confirmar o PDF movido para a reserva.")
    return True


def _retirar(plano: Path, tipo: str, destino_mes: str, reserva: str) -> None:
    dados = _ler(plano, tipo)
    if not (dados["ativos"] or dados["cancelamentos"] or dados["divergencias"]):
        return
    if not dados["escopo_comprovado"] or not dados["chaves_anteriores"]:
        log.warning("A retirada de DANFE precisa de comprovação do conjunto anterior: %s", plano)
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
        origem = f"{destino_mes}/{caminho}"
        if caminho not in dados["ativos"]:
            if (plano.parent.parent / caminho).exists():
                continue
            if not _guardar_anterior(plano, dados, caminho, origem, reserva, assinaturas(caminho)):
                continue
        retirar = True
        for nome_reserva, reservado, hashes_reserva, assinatura in _reservas_do_caminho(origem, reserva, conhecidos):
            if len(hashes_reserva) != 1:
                log.error("Mais de um objeto na reserva de retirada: %s", reservado)
                retirar = False
                break
            if hashes_reserva[0] not in conhecidos or assinatura and hashes_reserva != [assinatura]:
                # O arquivo pode ter sido trocado na pasta compartilhada entre a
                # listagem e o movimento. Nunca enviar esses bytes à lixeira.
                _restaurar(origem, reservado, nome_reserva)
                log.warning("Arquivo do escritório encontrado durante a retirada: %s", origem)
                retirar = False
                break
            if not (_confirmados_no_drive(destino_mes, dados["ativos"]) and provas_confirmadas()):
                if caminho not in dados["ativos"] and len(conhecidos) == 1:
                    _restaurar(origem, reservado, nome_reserva)
                raise OSError("A confirmação no Drive mudou durante a retirada do DANFE. A pendência foi preservada.")
            _rclone("deletefile", "--drive-skip-shortcuts", "--drive-use-trash=true", reservado)
            log.info("DANFE superado retirado do destino: %s", origem)
        if not retirar:
            continue
        del dados["antigos"][caminho]
        if caminho in dados["em_reserva"]:
            dados["em_reserva"].remove(caminho)
        gravar_json_atomico(plano, dados)
    if not dados["antigos"]:
        plano.unlink()


def reconciliar(raiz: Path, destino: str) -> int:
    if not AGRUPADO_NFE_ATF:
        # Nada é retirado, movido ou apagado no Drive; os planos persistidos ficam como evidência (01-D, C1/C2).
        return 0
    import rotas_drive
    com_rota = rotas_drive.ler(raiz)
    erros = 0
    tipos_por_arquivo = {nome: tipo for tipo, nome in ARQUIVOS.items()}
    for candidato in (raiz / PASTA_CONTEXTOS).glob(f"*/*/sefaz_pb/*/*/{PASTA_ESTADO}/drive-*.json"):
        tipo = tipos_por_arquivo.get(candidato.name)
        if not tipo or rotas_drive.contem(com_rota, candidato.relative_to(raiz).as_posix()):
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
    # PO-78-27: nada novo de escritório suspenso vai ao Drive pela cópia periódica (os arquivos ficam na VPS)
    import suspensos
    exclusoes.extend(suspensos.exclusoes(suspensos.suspensos_para_copia(raiz)))
    # Spec 03 (02-F): a pasta com rota própria só recebe a entrega por tarefa
    import rotas_drive
    exclusoes.extend(rotas_drive.exclusoes(raiz))
    caminho = arquivo_validado(destino.parent, destino.name)
    publicar_arquivo(caminho, lambda temporario: temporario.write_text("".join(exclusoes), encoding="utf-8"))


_CONFLITO_IMUTAVEL = "Source and destination exist but do not match: immutable file modified"


def _so_conflitos_imutaveis(erro: subprocess.CalledProcessError) -> list[str] | None:
    """Arquivos recusados pelo --immutable, se esse foi o único tipo de erro (rclone sai com 6); senão, None."""
    if erro.returncode != 6:
        return None
    conflitos = []
    for linha in str(erro.stderr or "").splitlines():
        if " ERROR : " not in linha:
            continue
        caminho, _, mensagem = linha.split(" ERROR : ", 1)[1].partition(": ")
        if mensagem.strip() == _CONFLITO_IMUTAVEL:
            conflitos.append(caminho)
        elif "Can't retry any of the errors" not in linha:
            return None
    return conflitos or None


def copiar_reativados(raiz: Path, remoto: str, arquivo_exclusoes: Path, config: Path | None = None) -> int:
    """PO-78-27 (C-01b 27-1): na reativação, uma cópia única da pasta v2 do escritório com a janela contada da
    suspensão (35 dias antes dela até agora, C10-P2-02), para que o guardado durante a suspensão chegue ao Drive sem
    devolver o que o escritório retirou antes. Mantém --immutable/--checksum e as demais exclusões; o
    escritório só sai da lista depois de a cópia terminar. Devolve 1 se alguma cópia falhou (tenta de novo depois)."""
    import rotas_drive
    import suspensos
    pendentes = suspensos.reativados_pendentes(raiz)
    if not pendentes:
        return 0
    # K-02 (kit da PO, 21/12): as exclusões de suspensão do arquivo foram calculadas no passo anterior da unidade e
    # podem estar velhas (o escritório reativado entre os passos continuava excluído, nada era copiado e a reativação
    # era dada como concluída). Aqui valem só as exclusões dos planos; a suspensão é a da lista lida antes
    # de cada escritório, e o filtro de cada cópia só inclui a pasta do próprio escritório.
    regras = [f"- {linha.strip()}\n" for linha in arquivo_exclusoes.read_text(encoding="utf-8").splitlines()
              if linha.strip() and not suspensos.e_exclusao_de_suspensao(linha.strip())]
    regras += ["- _diagnostico/**\n", "- .v2-*\n"]
    regras += [f"- {padrao}\n" for padrao in CONTROLES_INTERNOS]
    diag = criar_subpasta_validada(raiz, "_diagnostico")
    falhou = 0
    for org in pendentes:
        # C12-P2-01: a lista é relida antes de cada escritório; a cópia de outro reativado pode ter levado horas e o
        # robô pode ter gravado uma suspensão nova nesse meio tempo (PO-78-28: nenhum envio novo desde o pedido).
        # Com o robô desligado ninguém regrava a lista: a própria rotina pergunta ao banco de novo (PO-78-30, B o13)
        if config is not None:
            import suspensos_banco
            if not suspensos_banco.atualizar(raiz, config):
                # Uma lista recente ainda pode ser anterior à suspensão. Manter as pendências.
                return 1
        fora = suspensos.suspensos_para_copia(raiz)
        if fora is None:
            log.warning("Sem confirmação dos escritórios suspensos. Reativação adiada.")
            return 1
        if org in fora:  # suspenso de novo: espera a próxima reativação
            continue
        filtro = arquivo_validado(diag, f"drive-reativado-{org}.filtro")
        # as rotas são lidas de novo a cada escritório, como a suspensão (02-F)
        conteudo = "".join([f"- {linha}" for linha in rotas_drive.exclusoes(raiz)] + regras + [f"+ /{PASTA_CONTEXTOS}/portal/org_{org}*/**\n", "- **\n"])
        publicar_arquivo(filtro, lambda temporario: temporario.write_text(conteudo, encoding="utf-8"))
        janela = suspensos.janela_do_reativado(raiz, org)
        if janela is None:
            log.warning("Escritório reativado %s sem data de suspensão registrada: cópia sem janela de idade.", org)
        idade = ["--max-age", f"{janela}s"] if janela is not None else []
        try:
            _rclone("copy", str(raiz), remoto, "--filter-from", str(filtro), "--immutable", "--checksum",
                    "--no-traverse", "--min-age", "2m", *idade)
        except subprocess.CalledProcessError as erro:
            conflitos = _so_conflitos_imutaveis(erro)
            if conflitos is None:
                log.warning("Cópia do escritório reativado %s ficou para a próxima rodada: %s", org, erro)
                falhou = 1
                continue
            # B9-02: arquivo que já está no Drive com outro conteúdo não é sobrescrito (--immutable) e não impede o
            # resto; o conflito é o mesmo que a cópia periódica registra no drive.log.
            log.warning("Escritório reativado %s: %d arquivo(s) já existem no Drive com outro conteúdo e não foram "
                        "substituídos: %s", org, len(conflitos), "; ".join(conflitos[:20]))
        except (OSError, subprocess.SubprocessError) as erro:
            log.warning("Cópia do escritório reativado %s ficou para a próxima rodada: %s", org, erro)
            falhou = 1
            continue
        finally:
            filtro.unlink(missing_ok=True)
        suspensos.concluir_reativado(raiz, org)
        log.info("Escritório reativado %s: arquivos guardados na VPS enviados ao Drive.", org)
    return falhou


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    if sys.argv[1] == "--exclusoes-copia":
        escrever_exclusoes_copia(Path(sys.argv[2]).resolve(), Path(sys.argv[3]))
        sys.exit(0)
    if sys.argv[1] == "--reativados":
        if len(sys.argv) != 6:
            sys.exit("Falta o config.json para confirmar a reativação. Reaplique servidor/drive.sh.")
        sys.exit(copiar_reativados(Path(sys.argv[2]).resolve(), sys.argv[3], Path(sys.argv[4]), Path(sys.argv[5])))
    if ":" in sys.argv[2] and os.environ.get("DRIVE_RESERVA_PRIVADA") != "s":
        log.info("Retirada em espera. A reserva técnica precisa ser gravável somente pela conta do robô.")
        sys.exit(0)
    sys.exit(reconciliar(Path(sys.argv[1]).resolve(), sys.argv[2]))
