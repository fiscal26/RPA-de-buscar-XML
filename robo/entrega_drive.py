"""Publicação dos arquivos do ATF vinculada à tentativa da tarefa do portal."""

from __future__ import annotations

import hashlib
import json
import logging
import os
import subprocess
from copy import deepcopy
from pathlib import Path, PurePosixPath
from shutil import copyfile
from tempfile import TemporaryDirectory
from uuid import UUID

from armazenamento import (ArmazenamentoOcupado, arquivo_validado, criar_subpasta_validada,
                           gravar_json_atomico, subpasta_existente_validada, trava_exclusiva)
from drive_pdfs import reconciliacao_pendente, substituicao_pendente
from drive_pdfs import _listar_pdfs as listar_arquivos_remotos, _rclone as rclone

log = logging.getLogger('robo')
AGUARDANDO = 'Os arquivos do ATF foram salvos. Aguardando confirmação da entrega no Drive.'
FALHA = 'Entrega no Drive pendente. O robô tentará novamente com os arquivos já coletados.'
CONFLITO = 'Entrega pendente: há um arquivo diferente no destino. Confira o conflito no Drive.'
AGUARDANDO_DANFE = 'Entrega pendente: o Drive ainda precisa reconciliar o conjunto de DANFEs.'
TIPOS_NFE = {'nfe_saida': 'NF-e Saida', 'nfe_entrada': 'NF-e Entrada'}


class ConflitoDrive(Exception):
    """Um caminho remoto existente pertence a outro conteúdo ou é ambíguo."""


class ReconciliacaoPendente(Exception):
    """O sincronizador ainda precisa confirmar a atualização do conjunto de DANFEs."""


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


class EntregaDrive:
    def __init__(self, raiz: str | Path, destino: str):
        self.raiz = Path(raiz).resolve()
        self.destino = destino.rstrip('/')
        self.raiz.mkdir(parents=True, exist_ok=True)
        self.diagnostico = criar_subpasta_validada(self.raiz, '_diagnostico')
        self.fila = criar_subpasta_validada(self.diagnostico, 'entregas-atf')

    def registrar(self, tarefa: dict, campos: dict, arquivos: dict[str, dict[str, str]]) -> None:
        tentativa = str(UUID(tarefa['tentativa_id']))
        pedido = {'tarefa': {'id': str(UUID(tarefa['id'])), 'tentativa_id': tentativa},
                  'destino': self.destino, 'campos': campos, 'arquivos': arquivos}
        gravar_json_atomico(arquivo_validado(self.fila, f'{tentativa}.json'), pedido)

    def processar(self, atualizar) -> None:
        for caminho in sorted(self.fila.glob('*.json')):
            try:
                self._processar_pedido(arquivo_validado(self.fila, caminho.name), atualizar)
            except Exception:
                log.exception('Falha ao processar a entrega ATF %s.', caminho.name)

    def _processar_pedido(self, caminho: Path, atualizar) -> None:
        # A cópia periódica e o envio por tarefa não podem criar o mesmo nome simultaneamente.
        try:
            with trava_exclusiva(self.diagnostico / 'publicacao-drive.lock'):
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
            atualizar(tarefa, falha)
            caminho.unlink()
            return
        pendente = {k: deepcopy(v) for k, v in campos.items() if k != 'status'}
        pendente['mensagem'] = AGUARDANDO
        for tipo in arquivos:
            pendente['detalhes'][tipo].update(situacao='aguardando_drive', mensagem=AGUARDANDO)
        if not atualizar(tarefa, pendente):
            caminho.unlink()
            return
        try:
            for tipo, lote in arquivos.items():
                for relativo, hash_esperado in lote.items():
                    if not atualizar(tarefa, {}):
                        caminho.unlink()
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
        except (ConflitoDrive, ReconciliacaoPendente, OSError, ValueError, subprocess.SubprocessError) as erro:
            log.warning('Entrega ATF pendente em %s: %s', tarefa['id'], erro)
            mensagem = CONFLITO if isinstance(erro, ConflitoDrive) else FALHA
            if isinstance(erro, ReconciliacaoPendente):
                mensagem = AGUARDANDO_DANFE
            pendente['mensagem'] = mensagem
            for tipo in arquivos:
                pendente['detalhes'][tipo]['mensagem'] = mensagem
            if not atualizar(tarefa, pendente):
                caminho.unlink()
            return
        # Se a resposta do portal se perder, o próximo ciclo encontra os mesmos bytes e só confirma a entrega.
        atualizar(tarefa, campos)
        caminho.unlink()

    def _publicar(self, relativo: str, esperado: str, tipo_nfe: str | None) -> None:
        partes = PurePosixPath(relativo).parts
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
