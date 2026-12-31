import os
from io import BytesIO
from pathlib import Path

from pypdf import PdfReader, PdfWriter

from arquivos import salvar_documentos
from armazenamento import ContextoArmazenamento, abrir_empresa
from navegador import CapturadorArquivos


class ContextoSemEventos:
    pages = ()

    def on(self, *_):
        pass

    route = on


def pdf(largura):
    writer = PdfWriter()
    writer.add_blank_page(width=largura, height=200)
    buf = BytesIO()
    writer.write(buf)
    return buf.getvalue()


def avancar_relogio_da_captura(monkeypatch, caminho):
    # Controla o relógio da captura sem esperar a janela de 1 segundo do fallback.
    monkeypatch.setattr("navegador.time.time", lambda: caminho.stat().st_mtime + 2)


def test_download_homonimo_deixa_os_dois_pdfs_na_competencia(tmp_path_factory, monkeypatch):
    tmp_path = tmp_path_factory.mktemp("cap")
    downloads = tmp_path / "downloads"
    downloads.mkdir()
    caminho = downloads / "extrato.pdf"
    anterior, primeiro, segundo = (pdf(largura) for largura in (100, 200, 300))
    assert len(primeiro) == len(segundo)
    caminho.write_bytes(anterior)
    avancar_relogio_da_captura(monkeypatch, caminho)
    capt = CapturadorArquivos(ContextoSemEventos(), str(downloads), documentos=True)
    assert capt.verificar() == 0

    for documento in (primeiro, segundo):
        caminho.write_bytes(documento)
        assert capt.verificar() == 1
        assert capt.verificar() == 0

    ctx = ContextoArmazenamento("portal", "7b245ed0-a8a0-4242-bcf0-24c8eb2895c6", "sefaz_pb", "ie",
                                "160123453", "Empresa de teste", "7")
    destino = tmp_path / "destino"
    with abrir_empresa(destino, ctx) as pasta:
        resultado = salvar_documentos(capt.recebidos, pasta, "extrato", "2026-11")
        repeticao = salvar_documentos(capt.recebidos, pasta, "extrato", "2026-11")
    arquivos = list(Path(resultado["pasta"]).glob("*.pdf"))
    assert (resultado["novos"], repeticao["repetidos"]) == (2, 2)
    assert {a.read_bytes() for a in arquivos} == {primeiro, segundo}
    assert {int(PdfReader(a).pages[0].mediabox.width) for a in arquivos} == {200, 300}
    capt.recebidos.clear()  # o consumidor já retirou os anexos da captura
    assert capt.verificar() == 0


def test_falha_de_leitura_nao_impede_captura_posterior(tmp_path, monkeypatch):
    caminho = tmp_path / "extrato.pdf"
    capt = CapturadorArquivos(ContextoSemEventos(), str(tmp_path), documentos=True)
    dados = pdf(200)
    caminho.write_bytes(dados)
    avancar_relogio_da_captura(monkeypatch, caminho)
    ler = Path.read_bytes

    def negada(arquivo):
        if arquivo == caminho:
            raise PermissionError("arquivo temporariamente bloqueado")
        return ler(arquivo)

    with monkeypatch.context() as falha:
        falha.setattr(Path, "read_bytes", negada)
        assert capt.verificar() == 0
    assert capt.verificar() == 1
    assert capt.recebidos == [(caminho.name, dados)]


def test_arquivo_substituido_durante_a_leitura_so_entra_quando_estavel(tmp_path, monkeypatch):
    caminho = tmp_path / "extrato.pdf"
    capt = CapturadorArquivos(ContextoSemEventos(), str(tmp_path), documentos=True)
    caminho.write_bytes(pdf(200))
    novo = pdf(300)
    avancar_relogio_da_captura(monkeypatch, caminho)
    ler = Path.read_bytes

    def leitura_com_substituicao(arquivo):
        dados = ler(arquivo)
        if arquivo == caminho:
            temporario = caminho.with_suffix(".tmp")
            temporario.write_bytes(novo)
            temporario.replace(caminho)
        return dados

    with monkeypatch.context() as substituicao:
        substituicao.setattr(Path, "read_bytes", leitura_com_substituicao)
        assert capt.verificar() == 0
    assert capt.verificar() == 1
    assert capt.recebidos == [(caminho.name, novo)]


def test_mudar_metadados_do_pdf_anterior_nao_o_atribui_a_consulta(tmp_path, monkeypatch):
    caminho = tmp_path / "extrato.pdf"
    caminho.write_bytes(pdf(200))
    tempos = caminho.stat()
    instante = tempos.st_mtime + 300
    monkeypatch.setattr("navegador.time.time", lambda: instante)
    capt = CapturadorArquivos(ContextoSemEventos(), str(tmp_path), documentos=True)

    # Atualiza ctime em Linux sem alterar os bytes, o tamanho ou o mtime.
    os.utime(caminho, ns=(tempos.st_atime_ns, tempos.st_mtime_ns))
    assert capt.verificar() == 0
    assert capt.recebidos == []


def test_pdf_presente_com_stat_indisponivel_fica_fora_da_consulta(tmp_path, monkeypatch):
    caminho = tmp_path / "extrato.pdf"
    caminho.write_bytes(pdf(200))
    instante = caminho.stat().st_mtime + 2
    monkeypatch.setattr("navegador.time.time", lambda: instante)
    stat = Path.stat

    def stat_indisponivel(arquivo, **opcoes):
        if arquivo == caminho:
            raise PermissionError("arquivo temporariamente inacessível")
        return stat(arquivo, **opcoes)

    with monkeypatch.context() as falha:
        falha.setattr(Path, "stat", stat_indisponivel)
        capt = CapturadorArquivos(ContextoSemEventos(), str(tmp_path), documentos=True)
    assert capt.verificar() == 0

    novo = pdf(300)
    caminho.write_bytes(novo)
    assert capt.verificar() == 1
    assert capt.recebidos == [(caminho.name, novo)]
