import hashlib
import json
import os
import subprocess
import time
from pathlib import Path
from uuid import uuid4

import pytest

import arquivos
import drive_pdfs
import entrega_drive
import pdf_fiscal
from armazenamento import abrir_empresa
from test_conferencia_xml import _lote, _rodada
from test_rv78_integridade import CTX, Renderizador, _comando_drive, _pdf, _pdfs, _rodar
from xml_completo import nfe


@pytest.fixture
def drive_local(tmp_path, monkeypatch):
    executavel = Path(os.environ.get("PR78_RCLONE_BIN", "/usr/bin/rclone"))
    if not executavel.is_file():
        pytest.skip("rclone local indisponível")
    config = tmp_path / "rclone.conf"
    config.touch()

    def rclone(*args):
        return subprocess.run([str(executavel), "--config", str(config), *args],
                              check=True, capture_output=True, encoding="utf-8", timeout=30).stdout

    def copiar(raiz, destino, *opcoes):
        rclone("copy", "--immutable", "--checksum", "--exclude", "_diagnostico/**", *opcoes, str(raiz), str(destino))

    monkeypatch.setattr(drive_pdfs, "_rclone", rclone)
    monkeypatch.setattr(entrega_drive, "rclone", rclone)
    monkeypatch.setattr(pdf_fiscal, "gerar", Renderizador())
    return copiar


@pytest.mark.usefixtures("agrupado_nfe_atf_ligado")  # PO-78-23: ramo condicional
def test_divergencia_integral_so_retira_apos_confirmar_as_versoes_no_drive(tmp_path_factory, drive_local):
    raiz = tmp_path_factory.mktemp("div78")
    destino = tmp_path_factory.mktemp("dr78")
    nota = nfe(numero=1, valor=100, itens=1)
    versao = nfe(numero=1, valor=150, itens=1)
    lote_original = _lote(nota)
    _, empresa = _rodada(raiz, lote_original)
    mes = empresa / "112026"
    (pdf,) = mes.rglob("*.pdf")
    anterior = destino / pdf.relative_to(raiz)
    drive_local(raiz, destino)
    bytes_anteriores = anterior.read_bytes()
    escritorio = anterior.parent / "Arquivo do escritório.pdf"
    escritorio.write_bytes(_pdf(900))

    resultado, _ = _rodada(raiz, _lote(versao))
    assert resultado.status == "erro" and resultado.qtd_xml == 0
    assert (mes / "NF-e Saida 2026-11.zip").read_bytes() == lote_original[0][1]
    copias = list((empresa / "Conferir XML").rglob("*.xml"))
    assert {copia.read_bytes() for copia in copias} == {nota, versao}
    assert drive_pdfs.reconciliar(raiz, str(destino)) == 0
    assert anterior.read_bytes() == bytes_anteriores

    uma_copia = destino / copias[0].relative_to(raiz)
    uma_copia.parent.mkdir(parents=True)
    uma_copia.write_bytes(copias[0].read_bytes())
    assert drive_pdfs.reconciliar(raiz, str(destino)) == 0
    assert anterior.read_bytes() == bytes_anteriores

    drive_local(raiz, destino)
    for _ in range(2):
        assert drive_pdfs.reconciliar(raiz, str(destino)) == 0
    assert not anterior.exists()
    assert escritorio.read_bytes() == _pdf(900)
    assert {p.read_bytes() for p in (destino / empresa.relative_to(raiz) / "Conferir XML").rglob("*.xml")} == {nota, versao}


@pytest.mark.usefixtures("agrupado_nfe_atf_ligado")  # PO-78-23: ramo condicional
def test_substituto_some_durante_retirada_e_anterior_fica_recuperavel(tmp_path_factory, drive_local, monkeypatch):
    raiz = tmp_path_factory.mktemp("tro78")
    destino = tmp_path_factory.mktemp("dr78")
    with abrir_empresa(raiz, CTX) as empresa:
        _rodar(empresa, [1])
        anterior = destino / next(_pdfs(empresa).glob("*.pdf")).relative_to(raiz)
    drive_local(raiz, destino)
    bytes_anteriores = anterior.read_bytes()
    with abrir_empresa(raiz, CTX) as empresa:
        _rodar(empresa, [1, 2])
        novo = next(_pdfs(empresa).glob("*.pdf"))
        substituto = destino / novo.relative_to(raiz)
    drive_local(raiz, destino)
    bytes_substituto = substituto.read_bytes()

    mes = novo.parents[2]
    caminhos = {p.relative_to(raiz).as_posix(): entrega_drive.assinatura(p) for p in [novo, *mes.glob("*.xml")]}
    publicador = entrega_drive.EntregaDrive(raiz, str(destino))
    tarefa = {"id": str(uuid4()), "tentativa_id": str(uuid4())}
    campos = {"status": "concluido", "detalhes": {"nfe_saida": {"situacao": "concluido"}}}
    publicador.registrar(tarefa, campos, {"nfe_saida": caminhos})
    estados = []

    def atualizar(_, dados):
        estados.append(dados)
        return True

    publicador.processar(atualizar)
    assert estados[-1]["mensagem"] == entrega_drive.AGUARDANDO_DANFE and "status" not in estados[-1]

    mover = drive_pdfs._mover

    def mover_com_interrupcao(origem, reserva):
        mover(origem, reserva)
        if Path(origem) == anterior:
            substituto.unlink()

    with monkeypatch.context() as m:
        m.setattr(drive_pdfs, "_mover", mover_com_interrupcao)
        assert drive_pdfs.reconciliar(raiz, str(destino)) == 1

    assert list(raiz.rglob("drive-saida.json"))
    assert not substituto.exists()
    preservados = [anterior, *(destino / "_diagnostico").rglob("*.pdf")]
    assert any(p.is_file() and p.read_bytes() == bytes_anteriores for p in preservados)

    drive_local(raiz, destino)
    for _ in range(2):
        assert drive_pdfs.reconciliar(raiz, str(destino)) == 0
    assert substituto.read_bytes() == bytes_substituto
    assert not anterior.exists()
    assert not list(raiz.rglob("drive-saida.json"))
    assert not list((destino / "_diagnostico").rglob("*.pdf"))
    publicador.processar(atualizar)
    assert estados[-1]["status"] == "concluido"


@pytest.mark.usefixtures("agrupado_nfe_atf_ligado")  # PO-78-23: ramo condicional
@pytest.mark.parametrize("parcial", [False, True])
@pytest.mark.parametrize("cstat,notas,retirar", [
    (None, 0, False), ("215", 1, False), ("136", 1, False), ("135", 0, True), ("155", 0, True),
])
def test_retirada_por_cancelamento_exige_retorno_fiscal_vinculado(
    tmp_path_factory, drive_local, cstat, notas, retirar, parcial,
):
    raiz = tmp_path_factory.mktemp("can78")
    destino = tmp_path_factory.mktemp("dr78")
    numeros = [1, 2] if parcial else [1]
    with abrir_empresa(raiz, CTX) as empresa:
        _rodar(empresa, numeros)
        anterior = destino / next(_pdfs(empresa).glob("*.pdf")).relative_to(raiz)
    drive_local(raiz, destino)
    bytes_anteriores = anterior.read_bytes()

    with abrir_empresa(raiz, CTX) as empresa:
        rodada = _rodar(empresa, numeros, cancelar=[1], cstat_cancelamento=cstat)
    assert rodada["notas"] == notas + int(parcial)
    mes = Path(rodada["pasta_zip"])
    evento = next(p for p in mes.glob("*.xml") if arquivos.ler_xml(p.read_bytes()).evento)
    drive_local(raiz, destino, "--exclude", f"/{evento.relative_to(raiz).as_posix()}")
    assert drive_pdfs.reconciliar(raiz, str(destino)) == 0
    assert anterior.read_bytes() == bytes_anteriores
    drive_local(raiz, destino)
    assert drive_pdfs.reconciliar(raiz, str(destino)) == 0
    if retirar:
        assert not anterior.exists()
    else:
        assert anterior.read_bytes() == bytes_anteriores


@pytest.mark.parametrize("idade_destino", [0, 36 * 24 * 3600])
def test_copia_periodica_preserva_colisao_fora_da_janela_de_idade(tmp_path, drive_local, idade_destino):
    origem, destino = tmp_path / "origem", tmp_path / "destino"
    origem.mkdir()
    destino.mkdir()
    anexo, conflito = origem / "nota.xml", destino / "nota.xml"
    anexo.write_bytes(b"xml a")
    conflito.write_bytes(b"xml b")
    agora = time.time()
    os.utime(anexo, (agora - 180, agora - 180))
    os.utime(conflito, (agora - idade_destino, agora - idade_destino))

    _, opcoes = _comando_drive()
    flags = [nome for nome in ("--no-traverse",) if nome in opcoes]
    for nome in ("--min-age", "--max-age"):
        flags.extend((nome, *opcoes[nome]))
    with pytest.raises(subprocess.CalledProcessError) as erro:
        drive_local(origem, destino, *flags)
    assert erro.value.returncode == 6
    assert conflito.read_bytes() == b"xml b"


@pytest.mark.usefixtures("agrupado_nfe_atf_ligado")  # PO-78-23: ramo condicional
def test_plano_antigo_de_cancelamento_precisa_ser_revalidado(tmp_path_factory, drive_local):
    raiz = tmp_path_factory.mktemp("old78")
    destino = tmp_path_factory.mktemp("dr78")
    with abrir_empresa(raiz, CTX) as empresa:
        _rodar(empresa, [1])
        anterior = destino / next(_pdfs(empresa).glob("*.pdf")).relative_to(raiz)
    drive_local(raiz, destino)
    bytes_anteriores = anterior.read_bytes()

    with abrir_empresa(raiz, CTX) as empresa:
        _rodar(empresa, [1], cancelar=[1], cstat_cancelamento="135")
    (plano,) = raiz.rglob("drive-saida.json")
    dados = json.loads(plano.read_text(encoding="utf-8"))
    dados.pop("cancelamentos_confirmados")
    (nome_evento,) = dados["cancelamentos"]
    evento = plano.parents[1] / nome_evento
    evento.write_bytes(evento.read_bytes().replace(b"<cStat>135</cStat>", b"<cStat>215</cStat>"))
    dados["cancelamentos"][nome_evento] = entrega_drive.assinatura(evento)
    plano.write_text(json.dumps(dados), encoding="utf-8")
    drive_local(raiz, destino)

    assert drive_pdfs.reconciliar(raiz, str(destino)) == 0
    assert anterior.read_bytes() == bytes_anteriores
    assert plano.exists()


@pytest.mark.usefixtures("agrupado_nfe_atf_ligado")  # PO-78-23: ramo condicional
def test_tentativa_antiga_exibe_danfe_substituido_sem_republicar(tmp_path_factory, drive_local):
    raiz = tmp_path_factory.mktemp('atf')
    destino = tmp_path_factory.mktemp('drive')
    publicador = entrega_drive.EntregaDrive(raiz, str(destino))
    with abrir_empresa(raiz, CTX) as empresa:
        _rodar(empresa, [1])
        anterior = next(_pdfs(empresa).glob('*.pdf'))
        original = next(anterior.parents[2].glob('*.xml'))
        caminhos = {p.relative_to(raiz).as_posix(): entrega_drive.assinatura(p) for p in (original, anterior)}
        tarefa = {'id': str(uuid4()), 'tentativa_id': str(uuid4())}
        campos = {'status': 'concluido', 'detalhes': {'nfe_saida': {'situacao': 'concluido'}}}
        publicador.registrar(tarefa, campos, {'nfe_saida': caminhos})
        _rodar(empresa, [1, 2])
        seguinte = next(_pdfs(empresa).glob('*.pdf'))
    drive_local(raiz, destino)
    assert drive_pdfs.reconciliar(raiz, str(destino)) == 0

    estados = []

    def atualizar(_, dados):
        estados.append(dados)
        return True

    publicador.processar(atualizar)
    assert estados[-1]['status'] == 'erro'
    assert estados[-1]['detalhes']['nfe_saida']['situacao'] == 'superado'
    assert (destino / seguinte.relative_to(raiz)).read_bytes() == seguinte.read_bytes()
    assert not (destino / anterior.relative_to(raiz)).exists()
    assert (destino / original.relative_to(raiz)).read_bytes() == original.read_bytes()
    assert not list(publicador.fila.glob('*.json'))


@pytest.mark.usefixtures("agrupado_nfe_atf_ligado")  # PO-78-23: ramo condicional
@pytest.mark.parametrize("endereco_legado", [False, True])
def test_tres_geracoes_com_parte_interrompida_convergem_no_drive(
    tmp_path_factory, drive_local, monkeypatch, endereco_legado,
):
    raiz = tmp_path_factory.mktemp("geracoes")
    destino = tmp_path_factory.mktemp("dr78")
    tipo = "NF-e Saida"
    chave = "1" * 44
    nomes = [f"{tipo} - parte {i} de 2.pdf" for i in (1, 2)]

    def gerar(pasta, geracao):
        partes = {}
        for i, nome in enumerate(nomes, 1):
            caminho = pasta / nome
            dados = _pdf(1000 + geracao * 10 + i)
            caminho.write_bytes(dados)
            partes[nome] = hashlib.sha256(dados).hexdigest()
        return partes

    def confirmar(plano, pasta, partes):
        drive_pdfs.confirmar(plano, tipo, drive_pdfs._assinaturas(pasta, partes),
                             chaves_ativas={chave}, cancelamentos={}, divergencias={})

    with abrir_empresa(raiz, CTX) as empresa:
        pasta = empresa / "112026" / tipo / "PDF"
        pasta.mkdir(parents=True)
        g0 = gerar(pasta, 0)
    drive_local(raiz, destino)
    pasta_destino = destino / pasta.relative_to(raiz)
    reserva = destino / "_diagnostico" / "retirada-danfe"
    if endereco_legado:
        anteriores = {nome: (pasta_destino / nome).read_bytes() for nome in nomes}

    with abrir_empresa(raiz, CTX):
        plano = drive_pdfs.preparar(pasta, tipo, g0, [chave])
        g1 = gerar(pasta, 1)
        confirmar(plano, pasta, g1)

    rclone = drive_pdfs._rclone

    def falhar_segunda_parte(*args):
        if args[0] == "copyto" and args[-1].endswith(nomes[1]):
            raise OSError("interrupção da segunda parte")
        return rclone(*args)

    with monkeypatch.context() as patch:
        patch.setattr(drive_pdfs, "_rclone", falhar_segunda_parte)
        assert drive_pdfs.reconciliar(raiz, str(destino)) == 1
    assert [p.name for p in pasta_destino.glob("*.pdf")] == nomes[:1]
    assert (pasta_destino / nomes[0]).read_bytes() == (pasta / nomes[0]).read_bytes()
    assert len(list(reserva.glob("*.pdf"))) == 2

    if endereco_legado:
        for nome, dados in anteriores.items():
            origem = str(pasta_destino / nome)
            checksum = hashlib.md5(dados, usedforsecurity=False).hexdigest()
            novo, _ = drive_pdfs._endereco_reserva(origem, str(reserva), checksum)
            antigo, _ = drive_pdfs._endereco_reserva(origem, str(reserva))
            (reserva / novo).rename(reserva / antigo)

    with abrir_empresa(raiz, CTX):
        plano = drive_pdfs.preparar(pasta, tipo, g1, [chave])
        g2 = gerar(pasta, 2)
        confirmar(plano, pasta, g2)
    esperados = {nome: (pasta / nome).read_bytes() for nome in nomes}
    for _ in range(2):
        assert drive_pdfs.reconciliar(raiz, str(destino)) == 0
        assert {p.name: p.read_bytes() for p in pasta_destino.glob("*.pdf")} == esperados
        assert not plano.exists()
        assert not list(reserva.glob("*.pdf"))


def test_colisao_na_segunda_parte_preserva_a_primeira_visivel(tmp_path_factory, drive_local):
    raiz = tmp_path_factory.mktemp("colisao")
    destino = tmp_path_factory.mktemp("dr78")
    tipo = "NF-e Saida"
    chave = "1" * 44
    nomes = [f"{tipo} - parte {i} de 2.pdf" for i in (1, 2)]

    def gerar(pasta, base):
        partes = {}
        for i, nome in enumerate(nomes, 1):
            dados = _pdf(base + i)
            (pasta / nome).write_bytes(dados)
            partes[nome] = hashlib.sha256(dados).hexdigest()
        return partes

    with abrir_empresa(raiz, CTX) as empresa:
        pasta = empresa / "112026" / tipo / "PDF"
        pasta.mkdir(parents=True)
        antigos = gerar(pasta, 1000)
    drive_local(raiz, destino)
    pasta_destino = destino / pasta.relative_to(raiz)
    (pasta_destino / nomes[1]).write_bytes(_pdf(900))
    esperados = {p.name: p.read_bytes() for p in pasta_destino.glob("*.pdf")}
    with abrir_empresa(raiz, CTX):
        plano = drive_pdfs.preparar(pasta, tipo, antigos, [chave])
        partes = gerar(pasta, 2000)
        drive_pdfs.confirmar(plano, tipo, drive_pdfs._assinaturas(pasta, partes),
                             chaves_ativas={chave}, cancelamentos={}, divergencias={})

    assert drive_pdfs.reconciliar(raiz, str(destino)) == 0
    assert {p.name: p.read_bytes() for p in pasta_destino.glob("*.pdf")} == esperados
    assert plano.exists()
    assert not list((destino / "_diagnostico" / "retirada-danfe").glob("*.pdf"))
