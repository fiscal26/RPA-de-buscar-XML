from copy import deepcopy
from pathlib import Path
from uuid import uuid4

import pytest

import arquivos
import entrega_drive
from robo_xml import Executor, Resultado, Robo
from test_conferencia_xml import _lote as lote_atf, _rodada
from xml_completo import chave, nfe


def _tarefa():
    return {'id': str(uuid4()), 'tentativa_id': str(uuid4()), 'tipos': ['nfe_entrada']}


def _lote(publicador):
    pasta = publicador.raiz / 'escritorio' / 'empresa' / '112026'
    pasta.mkdir(parents=True)
    arquivos = [pasta / 'primeiro.zip', pasta / 'segundo.xml']
    for i, arquivo in enumerate(arquivos):
        arquivo.write_bytes(f'arquivo {i}'.encode())
    return {'nfe_entrada': {a.relative_to(publicador.raiz).as_posix(): entrega_drive.assinatura(a)
                            for a in arquivos}}


def _finalizar(publicador, tarefa, lote):
    robo = Robo.__new__(Robo)
    robo.entrega_drive = publicador
    robo.em_curso = {}
    robo.tarefas_atuais = [tarefa]
    r = Resultado('concluido', 'Duas notas coletadas', qtd_xml=2,
                  detalhes={'nfe_entrada': {'situacao': 'concluido'}}, entrega=lote)
    assert robo._finalizar(tarefa, r)
    assert not robo.tarefas_atuais


@pytest.mark.parametrize('gravou_segundo', [False, True])
def test_falha_parcial_retoma_sem_reenviar_e_so_entao_conclui(tmp_path, monkeypatch, gravou_segundo):
    entrega = entrega_drive.EntregaDrive(tmp_path, 'gdrive:teste')
    lote = _lote(entrega)
    tarefa = _tarefa()
    _finalizar(entrega, tarefa, lote)

    remotos, copias, estados = {}, [], []
    falhar = True

    def listar(pasta):
        prefixo = pasta + '/'
        return {nome.removeprefix(prefixo): [hash_] for nome, hash_ in remotos.items() if nome.startswith(prefixo)}

    def copiar(comando, *args):
        assert comando == 'copyto' and '--immutable' in args and '--checksum' in args
        origem, destino = args[-2:]
        segundo_falhou = falhar and destino.endswith('segundo.xml')
        if segundo_falhou and not gravou_segundo:
            raise OSError('Drive indisponível')
        remotos[destino] = entrega_drive.assinatura(Path(origem))
        copias.append(destino)
        if segundo_falhou:
            raise OSError('Confirmação de envio perdida')

    def atualizar(tarefa_atual, campos):
        assert tarefa_atual['tentativa_id'] == tarefa['tentativa_id']
        estados.append(deepcopy(campos))
        return True

    monkeypatch.setattr(entrega_drive, 'listar_arquivos_remotos', listar)
    monkeypatch.setattr(entrega_drive, 'rclone', copiar)
    entrega.processar(atualizar)
    assert len(copias) == (2 if gravou_segundo else 1)
    assert estados[-1]['mensagem'] == entrega_drive.FALHA and 'status' not in estados[-1]
    assert estados[-1]['detalhes']['nfe_entrada']['situacao'] == 'aguardando_drive'

    falhar = False
    entrega_drive.EntregaDrive(tmp_path, 'gdrive:teste').processar(atualizar)
    assert len(copias) == 2
    assert estados[-1]['status'] == 'concluido'
    assert estados[-1]['detalhes']['nfe_entrada']['situacao'] == 'concluido'
    assert not list(entrega.fila.glob('*.json'))


def test_colisao_ou_nomes_duplicados_bloqueiam_a_publicacao(tmp_path, monkeypatch):
    entrega = entrega_drive.EntregaDrive(tmp_path, 'gdrive:teste')
    lote = _lote(entrega)
    tarefa = _tarefa()
    _finalizar(entrega, tarefa, lote)
    _, esperado = next(iter(lote['nfe_entrada'].items()))
    estados = []

    def atualizar(tarefa_atual, campos):
        estados.append(deepcopy(campos))
        return True

    def copiar(*args):
        raise AssertionError('arquivo do escritório seria sobrescrito')

    for hashes in (['arquivo do escritório'], [esperado, 'outro arquivo no mesmo caminho']):
        monkeypatch.setattr(entrega_drive, 'listar_arquivos_remotos', lambda _: {'primeiro.zip': hashes})
        monkeypatch.setattr(entrega_drive, 'rclone', copiar)
        entrega.processar(atualizar)
        assert estados[-1]['mensagem'] == entrega_drive.CONFLITO
        assert 'status' not in estados[-1]

    # Recusa da reserva impede a publicação, mas conserva os arquivos para uma nova tentativa da tarefa.
    entrega.processar(lambda tarefa_atual, campos: False)
    assert not list(entrega.fila.glob('*.json'))
    assert list(entrega.suspensas.glob('*.json')) == [entrega.suspensas / f"{tarefa['tentativa_id']}.json"]


def test_reserva_expirada_retoma_entrega_com_a_nova_tentativa(tmp_path, monkeypatch):
    entrega = entrega_drive.EntregaDrive(tmp_path, 'gdrive:teste')
    lote = _lote(entrega)
    tarefa = _tarefa()
    _finalizar(entrega, tarefa, lote)
    remotos, copias, estados = {}, [], []

    def listar(pasta):
        prefixo = pasta + '/'
        return {rel.removeprefix(prefixo): [hash_] for rel, hash_ in remotos.items() if rel.startswith(prefixo)}

    def copiar(_, *args):
        origem, destino = args[-2:]
        remotos[destino] = entrega_drive.assinatura(Path(origem))
        copias.append(destino)

    monkeypatch.setattr(entrega_drive, 'listar_arquivos_remotos', listar)
    monkeypatch.setattr(entrega_drive, 'rclone', copiar)
    entrega.processar(lambda _, campos: bool(campos) or not copias)
    assert len(copias) == 1
    assert list(entrega.suspensas.glob('*.json'))

    entrega = entrega_drive.EntregaDrive(tmp_path, 'gdrive:teste')
    nova = {**tarefa, 'tentativa_id': str(uuid4())}
    assert not entrega.retomar({**nova, 'id': str(uuid4())}, contexto=None)
    assert entrega.retomar(nova, contexto=None)

    def atualizar(tentativa, campos):
        assert tentativa['tentativa_id'] == nova['tentativa_id']
        estados.append(deepcopy(campos))
        return True

    entrega.processar(atualizar)
    assert len(copias) == 2
    assert estados[-1]['status'] == 'concluido'
    assert not list(entrega.fila.rglob('*.json'))


def test_envia_os_bytes_conferidos_mesmo_se_a_origem_mudar(tmp_path, monkeypatch):
    entrega = entrega_drive.EntregaDrive(tmp_path, 'gdrive:teste')
    lote = _lote(entrega)
    relativo, esperado = next(iter(lote['nfe_entrada'].items()))
    origem = entrega.raiz / relativo
    conteudo_conferido = origem.read_bytes()
    recebido = {}

    def copiar(_, *args):
        origem.write_bytes(b'nova geracao')
        copia = Path(args[-2])
        assert copia.read_bytes() == conteudo_conferido
        recebido[origem.name] = [entrega_drive.assinatura(copia)]

    monkeypatch.setattr(entrega_drive, 'listar_arquivos_remotos', lambda _: recebido)
    monkeypatch.setattr(entrega_drive, 'rclone', copiar)
    entrega._publicar(relativo, esperado, None)
    assert recebido == {origem.name: [esperado]}
    assert not list(entrega.diagnostico.glob('.v2-envio-*'))


def test_coleta_atf_publica_originais_e_retomada_confirma_as_chaves(tmp_path_factory, monkeypatch):
    iniciar_executor = Executor.__init__

    def iniciar_com_drive(self, *args, **kwargs):
        iniciar_executor(self, *args, **kwargs)
        self.confirmar_entrega_drive = True

    monkeypatch.setattr(Executor, '__init__', iniciar_com_drive)
    monkeypatch.setattr(arquivos, 'GERAR_PDF', False)
    anexos = lote_atf(nfe(numero=1, itens=1)) + [('nota.xml', nfe(numero=2, itens=1))]
    raiz = tmp_path_factory.mktemp('entrega')
    coleta, empresa = _rodada(raiz, anexos)
    originais = list((empresa / '112026').glob('*.zip')) + list((empresa / '112026').glob('*.xml'))
    assert [original.read_bytes() for original in originais] == [dados for _, dados in anexos]
    esperados = {original.relative_to(raiz).as_posix(): entrega_drive.assinatura(original) for original in originais}
    assert coleta.entrega == {'nfe_saida': esperados}

    publicador = entrega_drive.EntregaDrive(raiz, 'gdrive:teste')
    remotos, estados = {}, []
    falhar = True

    def listar(pasta):
        return {Path(caminho).name: [entrega_drive.assinatura(arquivo)]
                for caminho, arquivo in remotos.items() if caminho.startswith(pasta + '/')}

    def copiar(comando, *args):
        assert comando == 'copyto' and '--immutable' in args
        origem, destino = args[-2:]
        assert destino not in remotos
        if falhar and remotos:
            raise OSError('falha na segunda gravação')
        copia = raiz.parent / f'recebido-{len(remotos)}'
        copia.write_bytes(Path(origem).read_bytes())
        remotos[destino] = copia

    def atualizar(tarefa, campos):
        estados.append(deepcopy(campos))
        return True

    monkeypatch.setattr(entrega_drive, 'listar_arquivos_remotos', listar)
    monkeypatch.setattr(entrega_drive, 'rclone', copiar)
    campos = {'status': coleta.status, 'mensagem': coleta.mensagem, 'detalhes': coleta.detalhes}
    publicador.registrar(_tarefa(), campos, coleta.entrega)
    publicador.processar(atualizar)
    assert len(remotos) == 1 and estados[-1]['detalhes']['nfe_saida']['situacao'] == 'aguardando_drive'

    falhar = False
    publicador.processar(atualizar)
    repeticao, _ = _rodada(raiz, anexos)
    publicador.registrar(_tarefa(), campos, repeticao.entrega)
    publicador.processar(atualizar)
    assert estados[-1]['status'] == 'concluido'
    assert set(remotos) == {f'gdrive:teste/{relativo}' for relativo in esperados}
    chaves_entregues = []
    for caminho, copia in remotos.items():
        xmls, incompleto = arquivos.inspecionar_anexo(copia.read_bytes(), Path(caminho).name)
        assert not incompleto
        chaves_entregues.extend(arquivos.ler_xml(dados).chave for _, dados in xmls)
    assert sorted(chaves_entregues) == [chave(numero=1), chave(numero=2)]
