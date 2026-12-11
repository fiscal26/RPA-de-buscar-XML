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
