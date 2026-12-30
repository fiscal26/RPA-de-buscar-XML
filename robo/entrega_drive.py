"""Publicação dos arquivos do ATF, e da NFS-e com a pasta nova, vinculada à tentativa da tarefa do portal."""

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
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from shutil import copyfile
from tempfile import TemporaryDirectory
from uuid import UUID

import arquivos
from armazenamento import (ArmazenamentoOcupado, ContextoArmazenamento, abrir_empresa, arquivo_validado, criar_subpasta_validada,
                           gravar_json_atomico, subpasta_existente_validada, trava_exclusiva)
import drive_api
import publicador_monitor
import publicador_nfse
import rotas_drive
import drive_pdfs
from publicador_pasta import AindaNao, Pendente, PublicadorPasta
from drive_pdfs import reconciliacao_pendente, substituicao_pendente
from drive_pdfs import _listar_pdfs as listar_arquivos_remotos, _rclone as rclone

log = logging.getLogger('robo')
AGUARDANDO = 'Os arquivos do ATF foram salvos. Aguardando confirmação da entrega no Drive.'
FALHA = 'Entrega no Drive pendente. O robô tentará novamente com os arquivos já coletados.'
CONFLITO = ('Entrega pendente: o Drive já tem um arquivo com o mesmo nome e conteúdo diferente. Mova ou renomeie o que '
            'está lá para o robô enviar o novo.')
PAUSADA = 'A entrega no Drive está em pausa. Os arquivos já foram coletados e serão enviados quando ela for retomada.'
SEM_PASTA = 'Entrega pendente: falta confirmar o código e o apelido desta empresa em Empresas, Pastas no Drive.'
SEM_CODIGO_NFSE = ('Entrega pendente: o código desta empresa na planilha da NFS-e não aponta uma inscrição estadual só. '
                   'Corrija a coluna ID da planilha e peça a NFS-e de novo.')
OCUPADA = 'A pasta desta empresa está sendo atualizada no Drive. O robô continua em seguida.'
AGUARDANDO_DANFE = 'Entrega pendente: o Drive ainda precisa reconciliar o conjunto de DANFEs.'
LOCAL_MUDOU = 'Entrega pendente: um arquivo salvo foi alterado ou apagado antes do envio. Peça a coleta desta competência de novo.'
ORIGINAL_AUSENTE = ('Entrega pendente: um arquivo já coletado não foi encontrado no servidor. A LotiVisse vai conferir. Não precisa pedir '
                    'de novo.')
LOCAL_MUDOU_NFSE = 'Entrega pendente: um arquivo da NFS-e de {0} foi alterado ou apagado no servidor antes do envio. Peça a NFS-e de {0} de novo.'
DESTINO_MUDOU = 'O destino do Drive mudou durante a entrega.'
SEM_DESTINO = ('Entrega pendente: a pasta do Google Drive ainda não foi configurada pela LotiVisse. Os arquivos já foram coletados e '
               'seguem assim que ela for configurada.')
DESTINO_AUSENTE = ('Entrega pendente: a LotiVisse precisa conferir a pasta do Google Drive. Os arquivos já foram coletados e seguem assim '
                   'que ela for encontrada.')
SEM_ESPACO = ('Entrega pendente: o Google Drive está sem espaço. A LotiVisse precisa liberar espaço. Os arquivos já foram coletados e seguem '
              'assim que houver.')
SEM_AUTORIZACAO = ('Entrega pendente: a LotiVisse precisa renovar o acesso ao Google Drive. Os arquivos já foram coletados e seguem assim que '
                   'ele voltar.')
INESPERADA = ('Entrega pendente por uma falha do robô. Ele tenta de novo com os arquivos já coletados e, se continuar, a LotiVisse é '
              'avisada.')
# O motivo guardado na tarefa (migração 20261230100000). Vazio: não é falha. Aviso fora daqui não muda o que está guardado.
CODIGOS = {SEM_DESTINO: 'sem_destino', SEM_ESPACO: 'sem_espaco', SEM_AUTORIZACAO: 'sem_autorizacao', FALHA: 'drive_fora',
           DESTINO_MUDOU: 'destino_mudou', CONFLITO: 'conflito', LOCAL_MUDOU: 'arquivo_perdido', ORIGINAL_AUSENTE: 'original_ausente', SEM_PASTA: 'sem_pasta',
           SEM_CODIGO_NFSE: 'codigo_nfse', INESPERADA: 'inesperada', DESTINO_AUSENTE: 'destino_ausente',
           AGUARDANDO_DANFE: 'danfe_pendente', PAUSADA: ''}
POR_ARQUIVO = (LOCAL_MUDOU, CONFLITO, AGUARDANDO_DANFE)  # com mais de um no mesmo pedido, vale o primeiro daqui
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

    def __init__(self, relativo: str, observado: str = ''):
        super().__init__(relativo)
        self.observado = observado  # MD5 que está no Drive (vazio quando ele não informa um diferente)


class ArquivoLocalMudou(ValueError):
    """O arquivo coletado sumiu do disco ou não tem mais os bytes registrados."""


class ReconciliacaoPendente(Exception):
    """O sincronizador ainda precisa confirmar a atualização do conjunto de DANFEs."""


class DanfeSuperado(Exception):
    """Outra geração do conjunto já está confirmada no destino."""


def codigo_da_falha(aviso: str) -> str | None:
    return 'arquivo_perdido' if aviso.startswith(LOCAL_MUDOU_NFSE.partition('{0}')[0]) else CODIGOS.get(aviso)


def aviso_da_falha(erro: Exception) -> str:
    """O que dizer de um envio que falhou. O texto do erro fica no registro do servidor."""
    if isinstance(erro, ArquivoLocalMudou):
        return LOCAL_MUDOU
    if isinstance(erro, subprocess.CalledProcessError):
        codigo = drive_api.motivo_da_recusa(str(erro.stderr or ''))
    elif isinstance(erro, (drive_api.DriveIndisponivel, subprocess.TimeoutExpired)):
        codigo = getattr(erro, 'codigo', 'drive_fora')
    else:  # com número, o erro é do próprio servidor (disco cheio, sem o rclone)
        codigo = 'drive_fora' if isinstance(erro, OSError) and erro.errno is None else 'inesperada'
    return next(aviso for aviso, c in CODIGOS.items() if c == codigo)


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
        # Pedidos feitos sem destino configurado. O robô antigo não olha esta pasta: ele os encerraria com erro.
        self.sem_destino = criar_subpasta_validada(self.diagnostico, 'entregas-sem-destino')
        self.suspensas_sem_destino = criar_subpasta_validada(self.sem_destino, 'suspensas')
        # Pedidos já no registro de entrega do banco (PO-78-31). O robô antigo não olha esta pasta.
        self.registradas = criar_subpasta_validada(self.diagnostico, 'entregas-v2')
        self.pasta: PublicadorPasta | None = None  # entrega pela pasta do escritório (Spec 03), criada com o banco
        self._continuam: set[str] = set()  # pedidos que já começaram a ir para a pasta e pararam pelo tempo
        self.monitor: publicador_monitor.EntregaMonitor | None = None  # as notas dos monitores, com a mesma pasta
        self._suspensas_em = 0.0  # quando conferir de novo os pedidos guardados
        self._espera: dict[str, tuple[int, float]] = {}  # pedido -> (falhas seguidas, quando tentar de novo)
        self.antecipadas: dict[str, dict] = {}  # tentativa em coleta -> serviços que já terminaram (P07). Só na memória
        self._achados: dict[str, dict[str, str]] = {}  # pedido -> o que impediu cada arquivo na última conferência

    def registrar(self, tarefa: dict, campos: dict, arquivos: dict[str, dict[str, str]],
                  gravados: dict[str, dict[str, str]] | None = None, nfse: ContextoArmazenamento | None = None) -> None:
        """`arquivos`: os dos serviços concluídos. `gravados`: tudo o que o pedido guardou, para a entrega pela pasta. `nfse`: de
        quem são os meses, em pedido de NFS-e, que só tem entrega própria com a pasta nova."""
        self.antecipadas.pop(tarefa['tentativa_id'], None)
        tentativa, destino = str(UUID(tarefa['tentativa_id'])), self.destino  # a outra rotina pode trocar o destino no meio
        pedido = {'tarefa': {'id': str(UUID(tarefa['id'])), 'tentativa_id': tentativa},
                  'escopo': _escopo_tarefa(tarefa), 'destino': destino, 'envio_comecou': False, 'campos': campos, 'arquivos': arquivos,
                  **({'gravados': gravados} if gravados else {}), **({'nfse': asdict(nfse)} if nfse else {})}
        gravar_json_atomico(arquivo_validado(self._entrada(destino), f'{tentativa}.json'), pedido)

    def _entrada(self, destino: str) -> Path:
        return self.fila if destino else self.sem_destino

    def _na_entrada(self, nome: str) -> Path:
        guardado = arquivo_validado(self.sem_destino, nome)
        return guardado if guardado.exists() else arquivo_validado(self.fila, nome)

    def _ler_pedido(self, caminho: Path) -> dict:
        return self._com_destino(json.loads(caminho.read_text(encoding='utf-8')))

    def _com_destino(self, pedido: dict) -> dict:
        """Até o primeiro envio o pedido segue a pasta configurada: criado sem ela, ou com o nome dela errado, basta corrigir. Pedido do
        robô antigo não diz se já enviou, e por isso não muda."""
        if self.destino and pedido.get('envio_comecou') is False:
            pedido['destino'] = self.destino
        return pedido

    @staticmethod
    def _comecar_envio(caminho: Path, pedido: dict) -> None:
        if pedido.get('envio_comecou') is False:
            pedido['envio_comecou'] = True
            gravar_json_atomico(caminho, pedido)

    def retomar(self, tarefa: dict, contexto) -> bool:
        """Vincula os arquivos já coletados à nova reserva da mesma tarefa."""
        tarefa_id = str(UUID(tarefa['id']))
        tentativa = str(UUID(tarefa['tentativa_id']))
        if self._na_entrada(f'{tentativa}.json').exists():
            return True
        nomes = {caminho.name for pasta in (self.fila, self.sem_destino, self.suspensas, self.suspensas_sem_destino) for caminho in pasta.glob('*.json')}
        for nome in sorted(nomes):
            ativa = self._na_entrada(nome)
            guardados = [arquivo_validado(pasta, nome) for pasta in (self.suspensas, self.suspensas_sem_destino)]
            for caminho in (ativa, *guardados):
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
            if pedido['campos'].get('status') == 'cancelado':
                # coleta interrompida pela suspensão, que o banco ainda sem a PO-78-38 devolveu à fila: recomeça inteira
                for caminho in (ativa, *guardados):
                    caminho.unlink(missing_ok=True)
                return False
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
            pedido = self._com_destino(pedido)
            if not mesmos_dados or self.destino and pedido['destino'] != self.destino:
                raise ValueError('O pedido anterior pertence a outro contexto de entrega.')
            pedido['tarefa']['tentativa_id'] = tentativa
            pedido['escopo'] = _escopo_tarefa(tarefa)
            gravar_json_atomico(arquivo_validado(self._entrada(pedido['destino']), f'{tentativa}.json'), pedido)
            for caminho in (ativa, *guardados):
                caminho.unlink(missing_ok=True)
            return True
        return False

    def _suspender(self, caminho: Path) -> None:
        # Pode haver uma reserva nova entre a recusa do portal e este movimento.
        # O robô antigo lê `suspensas`, e recusaria o pedido sem destino.
        try:
            pasta = self.suspensas_sem_destino if json.loads(caminho.read_text(encoding='utf-8')).get('destino') == '' else self.suspensas
            guardado = arquivo_validado(pasta, caminho.name)
            caminho.replace(guardado)
        except FileNotFoundError:
            return
        self._registrar_recusa(guardado)

    def _registrar_recusa(self, guardado: Path) -> None:
        """Spec 01 (C-3): guarda o motivo da recusa para as Specs 02/04 decidirem entre retomar e descartar. Nada é
        descartado aqui. O registro é separado do pedido para não recriar um pedido que a retomada acabou de mover."""
        motivo = getattr(self, '_motivo', None)
        if motivo is None:
            return
        try:
            tentativa = str(UUID(guardado.stem))
            pedido = json.loads(guardado.read_text(encoding='utf-8'))
            tarefa = {'id': pedido['tarefa']['id'], 'tentativa_id': tentativa}
            linha = {'tarefa': tarefa['id'], 'tentativa': tentativa, 'motivo': motivo(tarefa),
                     'em': datetime.now(timezone.utc).isoformat()}
            registro = arquivo_validado(self.fila, 'recusas.jsonl')
            with open(registro, 'a', encoding='utf-8') as saida:
                saida.write(json.dumps(linha, ensure_ascii=False) + '\n')
        except Exception as erro:  # o motivo é informativo: a suspensão do pedido já aconteceu
            log.warning('Motivo da recusa da entrega %s não registrado: %s', guardado.name, erro)

    def _reler_destino(self) -> None:
        """Quem configura ou corrige a pasta não precisa reiniciar o robô. Sem resposta, vale o destino de antes."""
        try:
            destino = destino_configurado()
        except (OSError, ValueError) as erro:
            log.warning('Configuração do Drive não lida: %s', erro)
            return
        if destino and destino != self.destino:
            self.destino, self.pasta, self.monitor = destino, None, None
            self._espera.clear()

    def processar(self, atualizar, motivo=None, banco=None) -> None:
        """Uma passada. Com `banco` (registro de entrega), cada pedido local vai primeiro ao banco, o que libera a coleta
        seguinte do escritório, e só depois ao Drive. Banco sem o registro: fluxo anterior."""
        self._motivo = motivo
        self._reler_destino()
        if banco is not None and time.monotonic() >= self._suspensas_em:
            self._recuperar_suspensas()
        for caminho in sorted([*self.fila.glob('*.json'), *self.sem_destino.glob('*.json')]):
            try:
                if banco is not None and self.levar_ao_banco(caminho.name, banco):
                    continue
                if 'nfse' in json.loads(caminho.read_text(encoding='utf-8')):
                    continue  # só existe com o registro no banco: espera por ele
                self._processar_pedido(self._na_entrada(caminho.name), atualizar)
            except Exception:
                log.exception('Falha ao processar a entrega ATF %s.', caminho.name)
        if banco is None:
            return
        consultas = []
        for caminho in sorted(self.registradas.glob('*.json')):
            if self._espera.get(caminho.name, (0, 0.0))[1] > time.monotonic():
                continue
            pedido = None
            try:
                caminho = arquivo_validado(self.registradas, caminho.name)
                pedido = self._ler_pedido(caminho)
                if not self.destino:
                    self._adiar(caminho, pedido['tarefa'], SEM_DESTINO, banco)
                    continue
                if 'nfse' in pedido:
                    if self._entregar_nfse(caminho, pedido, banco, consulta=False):
                        consultas.append((caminho, pedido))
                    continue
                if banco.entrega_rota(pedido['tarefa']) == 'nova':
                    self._entregar_na_pasta(caminho, pedido, banco)
                    continue
                with trava_exclusiva(self.diagnostico / TRAVA_PUBLICACAO):
                    self._entregar_registrada(caminho, banco)
            except (ArmazenamentoOcupado, FileNotFoundError):
                continue
            except Exception:
                self._falha_inesperada(caminho, pedido, banco)
        for caminho, pedido in consultas:  # as notas uma a uma são muitas e só para consulta: depois do que se importa, de todos
            try:
                self._entregar_nfse(caminho, pedido, banco, consulta=True)
            except Exception:
                self._falha_inesperada(caminho, pedido, banco)
        if not self.destino:
            return
        self._antecipar_uma(banco)
        try:
            self._pasta(banco).retomar()  # mudança pela metade e versões que a LotiVisse escolheu
        except Exception as erro:
            log.warning('Pastas pendentes do Drive não conferidas: %s', erro)
        try:
            self._monitores(banco)
        except Exception as erro:
            log.warning('Notas dos monitores não entregues agora: %s', erro, exc_info=not isinstance(erro, (Pendente, OSError)))

    def _monitores(self, banco) -> None:
        """As notas dos monitores, por último. Param assim que aparece um pedido que ainda não estava aqui, ou que é a vez de continuar um."""
        escritorios = {rota.split('/')[0] for rota in rotas_drive.ler(self.raiz) if rota.partition('/')[2] in rotas_drive.MONITORES}
        if not escritorios:
            return

        def pedidos() -> set[str]:
            return {caminho.name for pasta in (self.fila, self.registradas) for caminho in pasta.glob('*.json')}
        self._pasta(banco).conferir_destino()
        self.monitor = self.monitor or publicador_monitor.EntregaMonitor(self._pasta(banco))
        antes = pedidos()

        def ha_pedido() -> bool:
            return not pedidos() <= antes or any(self._espera.get(n, (0, 0.0))[1] <= time.monotonic() for n in self._continuam & antes)
        self.monitor.ha_pedido = ha_pedido
        self.monitor.passada(escritorios)

    def antecipar(self, tarefa: dict, prontos: dict[str, dict[str, str]]) -> None:
        """P07: os serviços que já terminaram vão à pasta enquanto o pedido espera os outros. Vive só na memória: se o robô cair, o fim
        da coleta entrega tudo. Falha aqui não vira aviso nem e-mail, pelo mesmo motivo."""
        self.antecipadas[tarefa['tentativa_id']] = {'tarefa': {**_escopo_tarefa(tarefa), 'id': tarefa['id'], 'tentativa_id': tarefa['tentativa_id']},
                                                    'arquivos': {tipo: dict(lote) for tipo, lote in prontos.items()}, 'aviso': ''}

    def _antecipar_uma(self, banco) -> None:
        """Uma por passada, depois de tudo o que já terminou: a entrega de quem terminou não espera a de quem ainda coleta."""
        for tentativa, a in list(self.antecipadas.items()):  # cópia: a coleta mexe na lista ao mesmo tempo
            falhas, volta_em = self._espera.get(tentativa, (0, 0.0))
            if volta_em > time.monotonic():
                continue
            tarefa = a['tarefa']
            try:
                if banco.entrega_rota(tarefa) == 'nova' and not (self._motivo and self._motivo(tarefa)):
                    self._pasta(banco).conferir_destino()
                    self._pasta(banco).entregar(tarefa, tarefa['data_inicio'][:7], [(tipo, c, md5) for c, md5, tipo in self._a_entregar(a, set())],
                                                antecipada=True)
                    banco.entrega_antecipada(tarefa, list(a['arquivos']))
            except AindaNao as erro:
                log.info('Entrega antecipada de %s fica para o fim da coleta: %s', tarefa['id'], erro)
            except Exception as erro:
                log.warning('Entrega antecipada de %s: %s', tarefa['id'], erro, exc_info=not isinstance(erro, (Pendente, OSError)))
                self._espera[tentativa] = (falhas + 1, time.monotonic() + min(300, 30 * 2 ** min(falhas, 7)))
                # só o que o escritório pode resolver já; vazio devolve o texto da coleta
                aviso = self._aviso_de(erro) if isinstance(erro, Pendente) and erro.motivo == 'sem_pasta' else ''
                if aviso != a['aviso']:
                    try:
                        banco.entrega_antecipada(tarefa, list(a['arquivos']), aviso)
                        a['aviso'] = aviso
                    except Exception as outro:
                        log.warning('Aviso da entrega antecipada de %s não gravado: %s', tarefa['id'], outro)
                return
            if self.antecipadas.get(tentativa) is a:
                self.antecipadas.pop(tentativa, None)  # o fim da coleta, na outra thread, pode ter tirado antes
            self._espera.pop(tentativa, None)
            return

    def _falha_inesperada(self, caminho: Path, pedido: dict | None, banco) -> None:
        log.exception('Falha ao processar a entrega registrada %s.', caminho.name)
        if pedido is None:  # ilegível: o portal avisa quando a entrega passa um dia sem notícia do robô
            return
        try:
            self._adiar(caminho, pedido['tarefa'], INESPERADA, banco)
        except Exception as erro:
            log.warning('Motivo da entrega %s não anotado: %s', caminho.name, erro)

    def _pasta(self, banco) -> PublicadorPasta:
        self.pasta = self.pasta or PublicadorPasta(self.raiz, self.destino, drive_api.Drive(), banco)
        return self.pasta

    def _entregar_na_pasta(self, caminho: Path, pedido: dict, banco) -> None:
        """Spec 03: o pedido inteiro na pasta do escritório. O banco encerra todos os arquivos dele de uma vez."""
        tarefa, escopo, aviso = pedido['tarefa'], pedido['escopo'], FALHA
        try:
            if pedido['destino'] != self.destino:
                aviso = DESTINO_MUDOU
            else:
                recebidos = [(tipo, relativo, md5) for relativo, md5, tipo in self._a_entregar(pedido, set())]
                self._pasta(banco).conferir_destino()
                self._comecar_envio(caminho, pedido)
                arquivos = self._pasta(banco).entregar({**escopo, **tarefa}, escopo['data_inicio'][:7], recebidos)
                if banco.entrega_encerrar(tarefa, arquivos):  # com arquivo que sumiu, o banco encerra o pedido com erro
                    caminho.unlink(missing_ok=True)
                    self._espera.pop(caminho.name, None)
                    return
                aviso = OCUPADA
        except Pendente as erro:
            log.warning('Entrega %s pela pasta: %s', tarefa['id'], erro)
            aviso = ORIGINAL_AUSENTE if erro.motivo == 'original_ausente' else self._aviso_de(erro)
        except OSError as erro:
            log.warning('Entrega %s pela pasta: %s', tarefa['id'], erro)
            aviso = aviso_da_falha(erro)
        except Exception:
            aviso = INESPERADA
            log.exception('Falha ao entregar %s pela pasta.', tarefa['id'])
        self._adiar(caminho, tarefa, aviso, banco)

    def _entregar_nfse(self, caminho: Path, pedido: dict, banco, *, consulta: bool) -> bool:
        """Os meses do pedido de NFS-e. Sem `consulta`, só o que se importa: True se a consulta pode vir em seguida."""
        tarefa, aviso = pedido['tarefa'], FALHA
        caminhos = list(pedido['arquivos'][publicador_nfse.SERVICO])
        rota = banco.entrega_rota(tarefa)
        if rota is None:
            self._recusada(caminho, tarefa)
            return False
        try:
            entrega = publicador_nfse.EntregaNfse(self._pasta(banco), ContextoArmazenamento(**pedido['nfse']), {**pedido['escopo'], **tarefa})
            if rota == '':  # a ativação foi desfeita antes da troca: a cópia periódica leva os arquivos
                entrega.pela_antiga()
                arquivos = {c: {'estado': 'so_na_vps', 'md5': md5s} for c, md5s in banco.rpc(
                    'xml_entrega_esperados', p_tarefa=tarefa['id'], p_tentativa=tarefa['tentativa_id']).items()}
                consulta = True
            elif rota != 'nova':
                self._adiar(caminho, tarefa, PAUSADA, banco)
                return False
            elif pedido['destino'] != self.destino:
                self._adiar(caminho, tarefa, DESTINO_MUDOU, banco)
                return False
            else:
                self._pasta(banco).conferir_destino()
                self._comecar_envio(caminho, pedido)
                arquivos = entrega.entregar(caminhos, consulta=consulta)
            if not consulta:
                return True
            if banco.entrega_encerrar(tarefa, arquivos):
                caminho.unlink(missing_ok=True)
                self._espera.pop(caminho.name, None)
                return False
            aviso = OCUPADA
        except Pendente as erro:
            log.warning('Entrega %s da NFS-e: %s', tarefa['id'], erro)
            aviso = self._aviso_de(erro)
        except OSError as erro:
            log.warning('Entrega %s da NFS-e: %s', tarefa['id'], erro)
            aviso = aviso_da_falha(erro)
        except Exception:
            aviso = INESPERADA
            log.exception('Falha ao entregar a NFS-e de %s.', tarefa['id'])
        self._adiar(caminho, tarefa, aviso, banco)
        return False

    @staticmethod
    def _aviso_de(erro: Pendente) -> str:
        if isinstance(erro, publicador_nfse.MesComDefeito):
            meses = [f'{m[5:]}/{m[:4]}' for m in erro.meses]
            return LOCAL_MUDOU_NFSE.format(' e '.join(filter(None, (', '.join(meses[:-1]), meses[-1]))))
        return {'ocupado': OCUPADA, 'sem_pasta': SEM_PASTA, 'nfse_codigo': SEM_CODIGO_NFSE, 'original_ausente': LOCAL_MUDOU,
                'destino_ausente': DESTINO_AUSENTE}.get(erro.motivo, FALHA)

    def _adiar(self, caminho: Path, tarefa: dict, aviso: str | None, banco) -> None:
        if aviso is not None and not banco.entrega_anotar(tarefa, aviso):
            self._recusada(caminho, tarefa)
            return
        # a pausa e a pasta ocupada não são falha: a volta aparece logo
        falhas = 0 if aviso in (PAUSADA, OCUPADA) else self._espera.get(caminho.name, (0, 0.0))[0] + 1
        teto = 300 if aviso in (SEM_PASTA, SEM_CODIGO_NFSE) else 3600  # quem acabou de confirmar a pasta está olhando a tela
        self._espera[caminho.name] = (falhas, time.monotonic() + min(teto, 30 * 2 ** min(falhas, 7)))
        (self._continuam.add if aviso == OCUPADA else self._continuam.discard)(caminho.name)

    def sem_espera(self, tentativa: str) -> None:
        self._espera.pop(f'{tentativa}.json', None)

    def _recuperar_suspensas(self) -> None:
        """Na partida e a cada 10 minutos: um robô antigo na mesma pasta pode ter guardado o pedido de uma tarefa que ainda vale.
        Tarefa em entrega, ou cancelada pela suspensão, não volta à coleta, e por isso só aqui ele seria encontrado de novo."""
        for caminho in sorted([*self.suspensas.glob('*.json'), *self.suspensas_sem_destino.glob('*.json')]):
            try:
                pedido = json.loads(caminho.read_text(encoding='utf-8'))
                if self._motivo is not None and self._motivo(pedido['tarefa']) in (None, 'suspensa'):
                    caminho.replace(arquivo_validado(self.sem_destino if pedido.get('destino') == '' else self.fila, caminho.name))
            except FileNotFoundError:
                continue
            except (KeyError, TypeError, ValueError):
                log.exception('Pedido de entrega guardado ilegível: %s.', caminho.name)
        self._suspensas_em = time.monotonic() + 600

    def levar_ao_banco(self, nome: str, banco) -> bool:
        """Registra o pedido no banco e o passa para a fila registrada. False: o pedido segue pelo fluxo anterior.
        Repetir é seguro: se o robô cair entre o banco e a mudança de pasta, o banco devolve o mesmo resultado."""
        caminho = self._na_entrada(nome)
        try:
            pedido = self._ler_pedido(caminho)
        except FileNotFoundError:
            return True  # outra passada já o levou
        if self.destino and pedido['destino'] != self.destino and 'nfse' not in pedido:
            return False
        if pedido.get('gravados') and banco.entrega_rota(pedido['tarefa']):
            pedido['arquivos'] = pedido.pop('gravados')
            for detalhe in pedido['campos']['detalhes'].values():
                if isinstance(detalhe, dict):  # aponta nomes do acervo, que não são os da pasta (até o portal ler a pasta)
                    detalhe.pop('importacao_xml', None)
            campos = json.dumps(pedido['campos'], ensure_ascii=False)
            for antiga, nova in arquivos.ORIENTACAO_NA_PASTA_NOVA.items():
                campos = campos.replace(antiga, nova)
            pedido['campos'] = json.loads(campos)
            gravar_json_atomico(caminho, pedido)
        lista = {}
        for tipo, lote in pedido['arquivos'].items():
            for relativo, md5 in lote.items():
                if not _parte_do_agrupado_fora(relativo, TIPOS_NFE.get(tipo)):
                    local = self.raiz / relativo
                    lista.setdefault(relativo, {'servico': tipo, 'caminho': relativo, 'md5': md5,
                                                'tamanho': local.stat().st_size if local.is_file() else None,
                                                **({'competencia': publicador_nfse.competencia_do_caminho(relativo)} if 'nfse' in pedido else {})})
        aceito = banco.entrega_registrar(pedido['tarefa'], pedido['campos'], list(lista.values()))
        if aceito is None:
            return False
        if aceito:
            try:
                caminho.replace(arquivo_validado(self.registradas, nome))
            except FileNotFoundError:
                pass
        else:
            self._recusada(caminho, pedido['tarefa'])
        return True

    def _entregar_registrada(self, caminho: Path, banco) -> None:
        pedido = self._ler_pedido(caminho)
        tarefa, confirmados, aviso = pedido['tarefa'], set(pedido.get('confirmados', [])), None
        achados = self._achados.setdefault(caminho.name, {})  # por arquivo: vale até ele ser conferido de novo
        inicio = len(confirmados)
        try:
            if pedido['destino'] != self.destino:
                aviso = DESTINO_MUDOU
            for relativo, esperado, tipo in self._a_entregar(pedido, confirmados) if aviso is None else ():
                if not banco.entrega_autorizar(tarefa):
                    if self._motivo and self._motivo(tarefa) is None:  # a tarefa vale: é a rota do Drive que está fechada
                        aviso = PAUSADA
                        break
                    self._recusada(caminho, tarefa)
                    return
                antes = achados.pop(relativo, None)
                try:
                    self._publicar(relativo, esperado, TIPOS_NFE.get(tipo), lambda: self._comecar_envio(caminho, pedido))
                except ConflitoDrive as erro:
                    achados[relativo] = CONFLITO
                    banco.entrega_confirmar(tarefa, relativo, erro.observado)
                except ArquivoLocalMudou as erro:
                    log.warning('Entrega %s: %s', tarefa['id'], erro)
                    achados[relativo] = LOCAL_MUDOU
                    banco.entrega_anotar(tarefa, LOCAL_MUDOU, relativo)
                except (ReconciliacaoPendente, DanfeSuperado):
                    achados[relativo] = AGUARDANDO_DANFE
                except (OSError, ValueError, subprocess.SubprocessError) as erro:
                    log.warning('Entrega ATF pendente em %s: %s', tarefa['id'], erro)
                    aviso = aviso_da_falha(erro)
                    if antes:  # não chegou a ser conferido
                        achados[relativo] = antes
                    break  # o Drive não respondeu: os outros arquivos falhariam do mesmo jeito
                else:
                    if banco.entrega_confirmar(tarefa, relativo, esperado):
                        confirmados.add(relativo)
        finally:
            if len(confirmados) > inicio and caminho.exists():
                pedido['confirmados'] = sorted(confirmados)
                gravar_json_atomico(caminho, pedido)
        do_arquivo = next((a for a in POR_ARQUIVO if a in achados.values()), None)
        # com o Drive instável, o motivo não alterna: o que o escritório precisa resolver continua valendo, com o mesmo início
        aviso = do_arquivo if aviso is None or (aviso == FALHA and do_arquivo in (LOCAL_MUDOU, CONFLITO)) else aviso
        if aviso is None and not any(self._a_entregar(pedido, confirmados)):
            caminho.unlink(missing_ok=True)
            self._espera.pop(caminho.name, None)
            self._achados.pop(caminho.name, None)
            return
        self._adiar(caminho, tarefa, aviso, banco)

    @staticmethod
    def _a_entregar(pedido: dict, confirmados: set[str]):
        for tipo, lote in pedido['arquivos'].items():
            for relativo, esperado in lote.items():
                if relativo not in confirmados and not _parte_do_agrupado_fora(relativo, TIPOS_NFE.get(tipo)):
                    yield relativo, esperado, tipo

    def _recusada(self, caminho: Path, tarefa: dict) -> None:
        """O banco não autorizou. Suspenso, ou motivo desconhecido: o pedido espera onde está. Encerrado: sai da fila; os
        arquivos continuam no disco e o banco guarda o resultado de cada um."""
        motivo = self._motivo(tarefa) if self._motivo else None
        if motivo in ('entregue', 'cancelada', 'inexistente'):
            caminho.unlink(missing_ok=True)
            self._espera.pop(caminho.name, None)
        elif motivo == 'tentativa':  # a tarefa voltou à coleta: a reserva nova retoma estes arquivos
            if self._e_nfse(caminho):  # a coleta nova da NFS-e leva sozinha o mês que não chegou
                caminho.unlink(missing_ok=True)
            else:
                self._suspender(caminho)

    @staticmethod
    def _e_nfse(caminho: Path) -> bool:
        try:
            return 'nfse' in json.loads(caminho.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            return False

    def _processar_pedido(self, caminho: Path, atualizar) -> None:
        # A cópia periódica e o envio por tarefa não podem criar o mesmo nome simultaneamente.
        try:
            with trava_exclusiva(self.diagnostico / TRAVA_PUBLICACAO):
                self._enviar(self._ler_pedido(caminho), caminho, atualizar)
        except (ArmazenamentoOcupado, FileNotFoundError):
            return

    def _enviar(self, pedido, caminho, atualizar):
        tarefa, campos, arquivos = pedido['tarefa'], pedido['campos'], pedido['arquivos']
        if self.destino and pedido['destino'] != self.destino:
            log.warning('Destino da entrega %s mudou. Confira o destino antes de reenviar.', tarefa['id'])
            falha = deepcopy(campos)
            falha.update(status='erro', mensagem=DESTINO_MUDOU)
            for tipo in arquivos:
                falha['detalhes'][tipo].update(situacao='erro', mensagem=falha['mensagem'])
            if atualizar(tarefa, falha):
                caminho.unlink(missing_ok=True)
            else:
                self._suspender(caminho)
            return
        pendente = {k: deepcopy(v) for k, v in campos.items() if k != 'status'}
        pendente['mensagem'] = AGUARDANDO if self.destino else SEM_DESTINO
        for tipo in arquivos:
            pendente['detalhes'][tipo].update(situacao='aguardando_drive', mensagem=pendente['mensagem'])
        if not atualizar(tarefa, pendente):
            self._suspender(caminho)
            return
        if not self.destino:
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
            mensagem = CONFLITO if isinstance(erro, ConflitoDrive) else aviso_da_falha(erro)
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

    def _publicar(self, relativo: str, esperado: str, tipo_nfe: str | None, antes=lambda: None) -> None:
        if not self.destino:  # o endereço viraria uma pasta do próprio servidor, e a entrega falsa seria confirmada
            raise ValueError('Envio sem destino configurado.')
        partes = PurePosixPath(relativo).parts
        if (tipo_nfe and drive_pdfs.AGRUPADO_NFE_ATF and len(partes) >= 4 and partes[-1].endswith('.pdf')
                and partes[-2] == 'PDF'):
            self._verificar_geracao(partes, esperado, tipo_nfe)
        try:
            pasta = subpasta_existente_validada(self.raiz, *partes[:-1])
        except FileNotFoundError as erro:
            raise ArquivoLocalMudou(f'A pasta do arquivo não existe mais: {relativo}') from erro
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
            raise ConflitoDrive(relativo, next((md5 for md5 in atuais if md5 != esperado), ''))
        # Uma nova coleta pode substituir o arquivo ativo enquanto o rclone abre a origem.
        with TemporaryDirectory(dir=self.diagnostico, prefix='.v2-envio-') as temporaria:
            copia = Path(temporaria) / origem.name
            try:
                copyfile(origem, copia)
            except FileNotFoundError as erro:
                raise ArquivoLocalMudou(f'O arquivo não existe mais: {relativo}') from erro
            if assinatura(copia) != esperado:
                raise ArquivoLocalMudou(f'Os bytes locais mudaram desde a coleta: {relativo}')
            antes()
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
