"""Publicação dos arquivos do ATF vinculada à tentativa da tarefa do portal."""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import subprocess
import time
from contextlib import contextmanager
from copy import deepcopy
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from shutil import copyfile
from tempfile import TemporaryDirectory
from uuid import UUID

import arquivos
from armazenamento import (ArmazenamentoOcupado, abrir_empresa, arquivo_validado, criar_subpasta_validada,
                           gravar_json_atomico, subpasta_existente_validada, trava_exclusiva)
import drive_pdfs
from drive_pdfs import reconciliacao_pendente, substituicao_pendente
from drive_pdfs import _listar_pdfs as listar_arquivos_remotos, _rclone as rclone

log = logging.getLogger('robo')
AGUARDANDO = 'Os arquivos do ATF foram salvos. Aguardando confirmação da entrega no Drive.'
FALHA = 'Entrega no Drive pendente. O robô tentará novamente com os arquivos já coletados.'
CONFLITO = 'Entrega pendente: há um arquivo diferente no destino. Confira o conflito no Drive.'
AGUARDANDO_DANFE = 'Entrega pendente: o Drive ainda precisa reconciliar o conjunto de DANFEs.'
SUPERADO = 'O conjunto de DANFEs desta execução foi substituído. Consulte a entrega mais recente da competência.'
TIPOS_NFE = {'nfe_saida': 'NF-e Saida', 'nfe_entrada': 'NF-e Entrada'}


TRAVA_PUBLICACAO = 'publicacao-drive.lock'
ESPERA_TRAVA_SEGUNDOS = 60  # a mesma do timer (flock -w 60 em servidor/drive.sh)
OCUPADO_PUBLICACAO = ('O envio ao Google Drive estava em andamento e a pasta desta competência não pôde ser '
                      'reorganizada agora. Os XMLs já estão salvos; agende de novo para concluir.')


class PublicacaoOcupada(ArmazenamentoOcupado):
    """A trava da publicação no Drive seguiu ocupada além da espera. Só ela fica restrita à empresa e ao tipo
    (B9-11): quando é levantada, os XMLs do tipo já estão gravados (C10-P3-R2)."""


@contextmanager
def trava_publicacao(raiz, espera: float = ESPERA_TRAVA_SEGUNDOS, dormir=time.sleep, relogio=time.monotonic):
    """A trava da publicação no Drive, esperando até `espera` segundos; depois disso, PublicacaoOcupada (transitório)."""
    diagnostico = criar_subpasta_validada(Path(raiz).resolve(), '_diagnostico')
    limite = relogio() + espera
    while True:
        try:
            trava = trava_exclusiva(diagnostico / TRAVA_PUBLICACAO)
            trava.__enter__()
        except ArmazenamentoOcupado as erro:
            if relogio() >= limite:
                raise PublicacaoOcupada(OCUPADO_PUBLICACAO) from erro
            dormir(1)
            continue
        try:
            yield
        finally:
            trava.__exit__(None, None, None)
        return


def _parte_do_agrupado_fora(relativo: str, tipo_nfe: str | None) -> bool:
    """Parte do DANFE agrupado da NF-e do ATF ("PDF/<tipo> - parte N de M.pdf") com o agrupado desligado (PO-78-23)."""
    if drive_pdfs.AGRUPADO_NFE_ATF or not tipo_nfe:
        return False
    partes = PurePosixPath(relativo).parts
    return (len(partes) >= 2 and partes[-2] == arquivos.PASTA_PDF
            and re.fullmatch(rf"{re.escape(tipo_nfe)} - parte \d+ de \d+\.pdf", partes[-1]) is not None)


class ConflitoDrive(Exception):
    """Um caminho remoto existente pertence a outro conteúdo ou é ambíguo."""


class ReconciliacaoPendente(Exception):
    """O sincronizador ainda precisa confirmar a atualização do conjunto de DANFEs."""


class DanfeSuperado(Exception):
    """Outra geração do conjunto já está confirmada no destino."""


def destino_configurado() -> str:
    pasta = os.environ.get('PASTA_DRIVE')
    if pasta is None:
        try:
            linhas = Path('/etc/lotivisse/xml-drive.env').read_text(encoding='utf-8').splitlines()
        except FileNotFoundError:
            return ''
        pasta = next((linha.removeprefix('PASTA_DRIVE=') for linha in linhas if linha.startswith('PASTA_DRIVE=')), '')
    return f'gdrive:{pasta.strip().rstrip("/")}' if pasta.strip().strip('/') else ''


def assinatura(arquivo: Path) -> str:
    # MD5 é usado pelo Drive para confirmar os bytes recebidos, sem função de autenticação.
    with arquivo.open('rb') as dados:
        return hashlib.file_digest(dados, lambda: hashlib.md5(usedforsecurity=False)).hexdigest()


def _escopo_tarefa(tarefa: dict) -> dict:
    campos = ('org_id', 'ie', 'cnpj', 'data_inicio', 'data_fim')
    return {**{campo: tarefa.get(campo) for campo in campos}, 'tipos': sorted(tarefa.get('tipos') or [])}


class EntregaDrive:
    def __init__(self, raiz: str | Path, destino: str):
        self.raiz = Path(raiz).resolve()
        self.destino = destino.rstrip('/')
        self.raiz.mkdir(parents=True, exist_ok=True)
        self.diagnostico = criar_subpasta_validada(self.raiz, '_diagnostico')
        self.fila = criar_subpasta_validada(self.diagnostico, 'entregas-atf')
        self.suspensas = criar_subpasta_validada(self.fila, 'suspensas')

    def registrar(self, tarefa: dict, campos: dict, arquivos: dict[str, dict[str, str]]) -> None:
        tentativa = str(UUID(tarefa['tentativa_id']))
        pedido = {'tarefa': {'id': str(UUID(tarefa['id'])), 'tentativa_id': tentativa},
                  'escopo': _escopo_tarefa(tarefa), 'destino': self.destino, 'campos': campos, 'arquivos': arquivos}
        gravar_json_atomico(arquivo_validado(self.fila, f'{tentativa}.json'), pedido)

    def retomar(self, tarefa: dict, contexto) -> bool:
        """Vincula os arquivos já coletados à nova reserva da mesma tarefa."""
        tarefa_id = str(UUID(tarefa['id']))
        tentativa = str(UUID(tarefa['tentativa_id']))
        nova = arquivo_validado(self.fila, f'{tentativa}.json')
        if nova.exists():
            return True
        nomes = {caminho.name for pasta in (self.fila, self.suspensas) for caminho in pasta.glob('*.json')}
        for nome in sorted(nomes):
            ativa = arquivo_validado(self.fila, nome)
            suspensa = arquivo_validado(self.suspensas, nome)
            for caminho in (ativa, suspensa):
                try:
                    pedido = json.loads(caminho.read_text(encoding='utf-8'))
                except FileNotFoundError:
                    continue
                except (OSError, ValueError):
                    log.exception('Não foi possível ler o pedido de entrega %s.', caminho.name)
                    continue
                break
            else:
                continue
            identidade = pedido.get('tarefa') if isinstance(pedido, dict) else None
            if not isinstance(identidade, dict) or identidade.get('id') != tarefa_id:
                continue
            escopo = pedido.get('escopo')
            if escopo is None:
                # Pedidos anteriores guardavam somente a pasta e os caminhos do lote.
                with abrir_empresa(self.raiz, contexto, somente_leitura=True) as empresa:
                    pasta_empresa = empresa.relative_to(self.raiz).as_posix()
                mesmos_dados = (pedido['campos'].get('pasta') == pasta_empresa
                                and all(rel.startswith(f'{pasta_empresa}/') for lote in pedido['arquivos'].values()
                                        for rel in lote))
            else:
                mesmos_dados = escopo == _escopo_tarefa(tarefa)
            if not mesmos_dados or pedido['destino'] != self.destino:
                raise ValueError('O pedido anterior pertence a outro contexto de entrega.')
            pedido['tarefa']['tentativa_id'] = tentativa
            pedido['escopo'] = _escopo_tarefa(tarefa)
            gravar_json_atomico(nova, pedido)
            ativa.unlink(missing_ok=True)
            suspensa.unlink(missing_ok=True)
            return True
        return False

    def _suspender(self, caminho: Path) -> None:
        # Pode haver uma reserva nova entre a recusa do portal e este movimento.
        try:
            caminho.replace(arquivo_validado(self.suspensas, caminho.name))
        except FileNotFoundError:
            return
        self._registrar_recusa(caminho.name)

    def _registrar_recusa(self, nome: str) -> None:
        """Spec 01 (C-3): guarda o motivo da recusa para as Specs 02/04 decidirem entre retomar e descartar. Nada é
        descartado aqui. O registro é separado do pedido para não recriar um pedido que a retomada acabou de mover."""
        motivo = getattr(self, '_motivo', None)
        if motivo is None:
            return
        try:
            tentativa = str(UUID(Path(nome).stem))
            pedido = json.loads(arquivo_validado(self.suspensas, nome).read_text(encoding='utf-8'))
            tarefa = {'id': pedido['tarefa']['id'], 'tentativa_id': tentativa}
            linha = {'tarefa': tarefa['id'], 'tentativa': tentativa, 'motivo': motivo(tarefa),
                     'em': datetime.now(timezone.utc).isoformat()}
            registro = arquivo_validado(self.fila, 'recusas.jsonl')
            with open(registro, 'a', encoding='utf-8') as saida:
                saida.write(json.dumps(linha, ensure_ascii=False) + '\n')
        except Exception as erro:  # o motivo é informativo: a suspensão do pedido já aconteceu
            log.warning('Motivo da recusa da entrega %s não registrado: %s', nome, erro)

    def processar(self, atualizar, motivo=None) -> None:
        self._motivo = motivo
        for caminho in sorted(self.fila.glob('*.json')):
            try:
                self._processar_pedido(arquivo_validado(self.fila, caminho.name), atualizar)
            except Exception:
                log.exception('Falha ao processar a entrega ATF %s.', caminho.name)

    def _processar_pedido(self, caminho: Path, atualizar) -> None:
        # A cópia periódica e o envio por tarefa não podem criar o mesmo nome simultaneamente.
        try:
            with trava_exclusiva(self.diagnostico / TRAVA_PUBLICACAO):
                pedido = json.loads(caminho.read_text(encoding='utf-8'))
                self._enviar(pedido, caminho, atualizar)
        except (ArmazenamentoOcupado, FileNotFoundError):
            return

    def _enviar(self, pedido, caminho, atualizar):
        tarefa, campos, arquivos = pedido['tarefa'], pedido['campos'], pedido['arquivos']
        if pedido['destino'] != self.destino:
            log.warning('Destino da entrega %s mudou. Confira o destino antes de reenviar.', tarefa['id'])
            falha = deepcopy(campos)
            falha.update(status='erro', mensagem='O destino do Drive mudou durante a entrega.')
            for tipo in arquivos:
                falha['detalhes'][tipo].update(situacao='erro', mensagem=falha['mensagem'])
            if atualizar(tarefa, falha):
                caminho.unlink(missing_ok=True)
            else:
                self._suspender(caminho)
            return
        pendente = {k: deepcopy(v) for k, v in campos.items() if k != 'status'}
        pendente['mensagem'] = AGUARDANDO
        for tipo in arquivos:
            pendente['detalhes'][tipo].update(situacao='aguardando_drive', mensagem=AGUARDANDO)
        if not atualizar(tarefa, pendente):
            self._suspender(caminho)
            return
        try:
            superados = []
            for tipo, lote in arquivos.items():
                try:
                    for relativo, hash_esperado in lote.items():
                        if _parte_do_agrupado_fora(relativo, TIPOS_NFE.get(tipo)):
                            continue  # pedido antigo com o DANFE agrupado: o XML não espera por ele (01-D)
                        if not atualizar(tarefa, {}):
                            self._suspender(caminho)
                            return
                        self._publicar(relativo, hash_esperado, TIPOS_NFE.get(tipo))
                    if tipo in TIPOS_NFE:
                        for relativo in lote:
                            anexo = PurePosixPath(relativo)
                            if anexo.suffix in ('.zip', '.xml', '.gz'):
                                mes = subpasta_existente_validada(self.raiz, *anexo.parts[:-1])
                                if reconciliacao_pendente(mes, TIPOS_NFE[tipo]):
                                    raise ReconciliacaoPendente(relativo)
                                break  # um lote por tipo contém uma única competência
                except DanfeSuperado:
                    superados.append(tipo)
        except (ConflitoDrive, ReconciliacaoPendente, OSError, ValueError, subprocess.SubprocessError) as erro:
            log.warning('Entrega ATF pendente em %s: %s', tarefa['id'], erro)
            mensagem = CONFLITO if isinstance(erro, ConflitoDrive) else FALHA
            if isinstance(erro, ReconciliacaoPendente):
                mensagem = AGUARDANDO_DANFE
            pendente['mensagem'] = mensagem
            for tipo in arquivos:
                pendente['detalhes'][tipo]['mensagem'] = mensagem
            if not atualizar(tarefa, pendente):
                self._suspender(caminho)
            return
        # Se a resposta do portal se perder, o próximo ciclo encontra os mesmos bytes e só confirma a entrega.
        if superados:
            campos.update(status='erro', mensagem=SUPERADO)
            for tipo in superados:
                campos['detalhes'][tipo].update(situacao='superado', mensagem=SUPERADO)
        if atualizar(tarefa, campos):
            caminho.unlink(missing_ok=True)
        else:
            self._suspender(caminho)

    def _publicar(self, relativo: str, esperado: str, tipo_nfe: str | None) -> None:
        partes = PurePosixPath(relativo).parts
        if (tipo_nfe and drive_pdfs.AGRUPADO_NFE_ATF and len(partes) >= 4 and partes[-1].endswith('.pdf')
                and partes[-2] == 'PDF'):
            self._verificar_geracao(partes, esperado, tipo_nfe)
        pasta = subpasta_existente_validada(self.raiz, *partes[:-1])
        origem = arquivo_validado(pasta, partes[-1])
        remota = f'{self.destino}/{PurePosixPath(*partes[:-1]).as_posix()}'
        atuais = listar_arquivos_remotos(remota).get(origem.name, [])
        if atuais == [esperado]:
            return
        if tipo_nfe and origem.suffix == '.pdf' and pasta.name == 'PDF':
            trecho = PurePosixPath(*partes[-3:]).as_posix()
            if substituicao_pendente(pasta.parent.parent, tipo_nfe, trecho):
                raise ReconciliacaoPendente(relativo)
        if atuais:
            raise ConflitoDrive(relativo)
        # Uma nova coleta pode substituir o arquivo ativo enquanto o rclone abre a origem.
        with TemporaryDirectory(dir=self.diagnostico, prefix='.v2-envio-') as temporaria:
            copia = Path(temporaria) / origem.name
            copyfile(origem, copia)
            if assinatura(copia) != esperado:
                raise ValueError(f'Os bytes locais mudaram desde a coleta: {relativo}')
            rclone('copyto', '--immutable', '--checksum', '--drive-skip-shortcuts', str(copia), f'{remota}/{origem.name}')
        if listar_arquivos_remotos(remota).get(origem.name, []) != [esperado]:
            raise ValueError(f'O arquivo não foi confirmado no Drive: {relativo}')

    def _verificar_geracao(self, partes: tuple[str, ...], esperado: str, tipo: str) -> None:
        mes = subpasta_existente_validada(self.raiz, *partes[:-3])
        if reconciliacao_pendente(mes, tipo):
            return
        pasta_pdf = arquivos._pasta_do_tipo(mes, tipo) / arquivos.PASTA_PDF
        if not pasta_pdf.is_dir():
            return
        registro = arquivos._ler_registro(pasta_pdf)
        conjunto = arquivos._partes_de_nfe(pasta_pdf, tipo)
        if not registro or registro['sem_pdf'] or not conjunto or not arquivos._partes_conferidas(conjunto, registro):
            return
        solicitada = mes / Path(*partes[-3:])
        if solicitada in conjunto and assinatura(solicitada) == esperado:
            return
        remota = f'{self.destino}/{pasta_pdf.relative_to(self.raiz).as_posix()}'
        atuais = listar_arquivos_remotos(remota)
        if all(atuais.get(pdf.name) == [assinatura(pdf)] for pdf in conjunto):
            raise DanfeSuperado(solicitada.name)
