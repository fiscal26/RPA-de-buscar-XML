from collections import Counter
from copy import deepcopy
from hashlib import sha256
from pathlib import Path
from uuid import uuid4
from xml.etree import ElementTree
from zipfile import ZipFile

import pytest

from entrega_drive import EntregaDrive
from robo_xml import Executor, Robo
from test_conferencia_xml import _lote, _rodada
from xml_completo import chave, nfe


def _xmls(caminho):
    if caminho.suffix == '.zip':
        with ZipFile(caminho) as pacote:
            return [pacote.read(nome) for nome in pacote.namelist()]
    return [caminho.read_bytes()]


def _chave(xml):
    nota = ElementTree.fromstring(xml).find('.//{*}infNFe')
    return nota.attrib['Id'].removeprefix('NFe')


@pytest.mark.skipif(not Path('/usr/bin/rclone').is_file(), reason='rclone indisponível')
@pytest.mark.parametrize('nota_somente_local', [True, False])
def test_entrega_atf_confirma_originais_e_indica_um_xml_importavel_por_chave(
        tmp_path_factory, monkeypatch, nota_somente_local):
    inicializar = Executor.__init__

    def habilitar_entrega(executor, *args, **kwargs):
        inicializar(executor, *args, **kwargs)
        executor.confirmar_entrega_drive = True

    monkeypatch.setattr(Executor, '__init__', habilitar_entrega)
    raiz = tmp_path_factory.mktemp('atf')
    destino = tmp_path_factory.mktemp('drive')
    nota1, nota2 = [nfe('65', numero, itens=1) for numero in (1, 2)]
    esperadas = {chave('65', 1): nota1, chave('65', 2): nota2}
    solto = [('nota.xml', nota1)]
    lote = _lote(nota2) if nota_somente_local else solto + _lote(nota1, nota2)
    if nota_somente_local:
        _rodada(raiz, solto, tipo='nfce')
        assert not list(destino.iterdir())
    publicador = EntregaDrive(raiz, str(destino))
    registros = []

    def salvar_no_portal(tarefa, campos):
        registros.append(deepcopy(campos))
        return True

    for _ in range(2):
        resultado, empresa = _rodada(raiz, lote, tipo='nfce')
        tarefa = {'id': str(uuid4()), 'tentativa_id': str(uuid4()), 'tipos': ['nfce']}
        robo = Robo.__new__(Robo)
        robo.entrega_drive = publicador
        robo.em_curso = {}
        robo.tarefas_atuais = [tarefa]
        assert robo._finalizar(tarefa, resultado)
        publicador.processar(salvar_no_portal)
        assert registros[-1]['status'] == 'concluido'
        mes = destino / empresa.relative_to(raiz) / '112026'
        locais = {arquivo.name: arquivo.read_bytes() for arquivo in (empresa / mes.name).iterdir()
                  if arquivo.suffix in ('.zip', '.xml')}
        remotos = {arquivo.name: arquivo.read_bytes() for arquivo in mes.iterdir()
                   if arquivo.suffix in ('.zip', '.xml')}
        assert remotos == locais
        assert Counter(_chave(xml) for nome in remotos for xml in _xmls(mes / nome)) == {
            chave('65', 1): 1 if nota_somente_local else 2, chave('65', 2): 1,
        }

        importacao = registros[-1]['detalhes']['nfce']['importacao_xml']
        assert importacao['competencia'] == '2026-11'
        selecionados = importacao['selecionados']
        assert selecionados.keys() == esperadas.keys()
        for chave_documento, selecao in selecionados.items():
            assert selecao['arquivo'] in remotos
            arquivos_conferidos = {xml for xml in _xmls(mes / selecao['arquivo'])
                                   if sha256(xml).hexdigest() == selecao['sha256']}
            assert arquivos_conferidos == {esperadas[chave_documento]}
