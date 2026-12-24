from datetime import date
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from shutil import copytree
from xml.etree import ElementTree as ET
from zipfile import ZipFile, ZipInfo

import pytest
from pypdf import PdfReader, PdfWriter

import arquivos
import pdf_fiscal
from armazenamento import ContextoArmazenamento
from atf_pb import Envio, Recolha
from robo_xml import Executor, Trabalho, detalhes_finais
from util import IE_EMPRESA, nfe as nfe_de_teste
from xml_completo import chave, nfe


ORG = "7b245ed0-a8a0-4242-bcf0-24c8eb2895c6"
CNPJ = "11222333000181"


def _lote(*xmls):
    buf = BytesIO()
    with ZipFile(buf, "w") as pacote:
        for n, xml in enumerate(xmls, 1):
            pacote.writestr(ZipInfo(f"{n}.xml"), xml)
    return [("Notas do ATF.zip", buf.getvalue())]


def _rodada(raiz: Path, anexos: list[tuple[str, bytes]], tipo="nfe_saida", org=ORG, *, versoes=()):
    contexto = ContextoArmazenamento("portal", org, "sefaz_pb", "ie", IE_EMPRESA, "Empresa fictícia", "7")
    t = Trabalho(IE_EMPRESA, "Empresa fictícia", "teste", "fictícia", [tipo], date(2026, 11, 1),
                 date(2026, 11, 30), CNPJ, contexto=contexto)
    executor = Executor({"pastas": {"destino": str(raiz)}, "atf": {"leituras_mensagens": 1}})
    k = (t.ie, tipo)
    recolha = Recolha(respostas={k: anexos})
    if versoes:
        recolha = Recolha(incertas={k}, conferencia=list(versoes), versoes_a_conferir={k: list(versoes)})
    destinos = executor._salvar_recolha([t], [arquivos.Alvo(t.ie, CNPJ, t.tipos)], recolha, salvar_empresas=False)
    r = executor._resultado(t, {k: Envio(*k)}, destinos, recolha, set())
    return r, raiz / r.pasta


@pytest.mark.usefixtures("agrupado_nfe_atf_ligado")  # PO-78-23: ramo condicional
@pytest.mark.parametrize("inverter", [False, True])
def test_xmls_divergentes_destacados_com_subtotal_e_pdf_consistentes(tmp_path_factory, inverter):
    raiz = tmp_path_factory.mktemp("xml")
    a, b = nfe(numero=1, valor=100, itens=1), nfe(numero=1, valor=150, itens=1)
    outra = nfe(numero=2, valor=89.21, itens=1)
    lote = _lote(*(b, a, outra) if inverter else (a, b, outra))
    r, empresa = _rodada(raiz, lote)
    assert r.status == "erro" and r.qtd_xml == 1
    detalhes = detalhes_finais(["nfe_saida"], r, {})
    assert detalhes["nfe_saida"]["valor"] == 89.21
    assert detalhes["nfe_saida"]["sem_notas"] is False
    assert "Subtotal parcial de R$ 89,21" in detalhes["nfe_saida"]["mensagem"]
    assert "Aviso do Sistema.txt" in detalhes["nfe_saida"]["mensagem"]
    dados = detalhes["conferencia_xml"]["servicos"]["nfe_saida"]
    assert dados["quantidade"] == 1 and dados["aviso_gravado"] and dados["copias_destacadas"]
    assert dados["a_conferir"] == [chave("55", 1)]
    assert dados["importaveis"] == {chave("55", 2): sha256(outra).hexdigest()}
    mes = empresa / "112026"
    assert (mes / "NF-e Saida 2026-11.zip").read_bytes() == lote[0][1]
    xmls = empresa / "Conferir XML" / "112026" / chave("55", 1)
    assert {p.read_bytes() for p in xmls.glob("*.xml")} == {a, b}
    (pdf,) = (mes / "NF-e Saida" / "PDF").glob("*.pdf")
    assert pdf.name == "NF-e Saida - parte 1 de 1.pdf"
    paginas = PdfReader(pdf).pages
    assert len(paginas) == 1 and "89,21" in paginas[0].extract_text()
    aviso = empresa / "Aviso do Sistema.txt"
    conteudo = aviso.read_bytes()
    txt = conteudo.decode("utf-8")
    assert f"Competência 2026-11 · NF-e Saida · chave {chave('55', 1)}" in txt
    assert "Antes de importar" in txt and "fonte fiscal" in txt
    assert "Conferir XML/112026/" in txt
    r2, _ = _rodada(raiz, lote)
    assert r2.status == "erro" and r2.detalhes["conferencia_xml"] == detalhes["conferencia_xml"]
    assert aviso.read_bytes() == conteudo and len(list(xmls.glob("*.xml"))) == 2


@pytest.mark.usefixtures("agrupado_nfe_atf_ligado")  # PO-78-23: ramo condicional
def test_conflito_tardio_preserva_pdf_e_aviso_de_outra_chave(tmp_path_factory):
    raiz = tmp_path_factory.mktemp("xml")
    a = nfe(numero=1, valor=100, itens=1)
    antes, empresa = _rodada(raiz, _lote(a))
    assert antes.status == "concluido"
    (pdf,) = (empresa / "112026").rglob("*.pdf")
    pdf_antigo = pdf.read_bytes()
    outra_pasta_legada = empresa / "112026" / "NF-e Saida" / "PDF"
    outra_pasta_legada.mkdir(parents=True)
    (outra_pasta_legada / pdf.name).write_bytes(pdf_antigo)
    arquivo_anterior = empresa / "112026" / "NF-e Saida 2026-11.zip"
    legado = arquivo_anterior.rename(pdf.parent.parent / "anexo-legado.zip")
    # Mesma chave e mesmo valor, mas outro conteúdo fiscal.
    divergente = a.replace(b"EMITENTE TESTE LTDA", b"EMITENTE ALTERADO LTDA")
    depois, _ = _rodada(raiz, _lote(divergente))
    assert depois.status == "erro" and depois.qtd_xml == 0
    assert legado.exists()
    assert not list((empresa / "112026").rglob("*.pdf"))
    (copia,) = (empresa / "Conferir XML").rglob("*.pdf")
    assert copia.read_bytes() == pdf_antigo

    a65, b65 = nfe("65", 3, 10, 1), nfe("65", 3, 20, 1)
    _rodada(raiz, _lote(a65, b65), tipo="nfce")
    aviso = (empresa / "Aviso do Sistema.txt").read_text(encoding="utf-8")
    assert aviso.count(chave("55", 1)) == 2  # identificação e caminho
    assert chave("65", 3) in aviso
    ok, outro_escritorio = _rodada(raiz, _lote(a), org="8b245ed0-a8a0-4242-bcf0-24c8eb2895c6")
    assert ok.status == "concluido" and not (outro_escritorio / "Aviso do Sistema.txt").exists()


@pytest.mark.usefixtures("agrupado_nfe_atf_ligado")  # PO-78-23: ramo condicional
def test_mesma_nota_com_outro_envelope_nao_vira_divergencia(tmp_path_factory):
    a = nfe(numero=1, valor=100, itens=1)
    nota = ET.fromstring(a).find("{*}NFe")
    assert nota is not None
    ET.indent(nota)
    sem_protocolo = ET.tostring(nota, encoding="utf-8")
    r, empresa = _rodada(tmp_path_factory.mktemp("xml"), _lote(sem_protocolo, a))
    assert r.status == "concluido" and r.qtd_xml == 1
    assert r.detalhes["nfe_saida"]["valor"] == 100
    assert len(list(empresa.rglob("*.pdf"))) == 1  # a entrada com protocolo serve para renderizar
    assert not (empresa / "Aviso do Sistema.txt").exists()


@pytest.mark.usefixtures("agrupado_nfe_atf_ligado")  # PO-78-23: ramo condicional
def test_xml_legado_sem_chave_corrente_nao_entra_na_apuracao(tmp_path_factory):
    raiz = tmp_path_factory.mktemp("xml")
    nota_atual = nfe(numero=1, valor=100, itens=1)
    _, empresa = _rodada(raiz, _lote(nota_atual))
    (pdf,) = (empresa / "112026").rglob("*.pdf")
    outra_pasta = empresa / "112026" / "NF-e Saida"
    outra_pasta.mkdir()
    legado = pdf.parent.parent / "antigo.xml"
    legado.write_bytes(nfe(numero=2, valor=30, itens=1))
    r, _ = _rodada(raiz, _lote(nota_atual))
    assert r.status == "concluido" and r.qtd_xml == 1
    assert r.detalhes["nfe_saida"]["valor"] == 100
    assert legado.exists() and not (empresa / "Aviso do Sistema.txt").exists()


@pytest.mark.usefixtures("agrupado_nfe_atf_ligado")  # PO-78-23: ramo condicional
@pytest.mark.parametrize("local", ["tipo", "raiz", "numerado"])
def test_legado_da_chave_corrente_continua_localizavel(tmp_path_factory, local):
    raiz = tmp_path_factory.mktemp("xml")
    a, b = nfe(numero=1, valor=100, itens=1), nfe(numero=1, valor=150, itens=1)
    limpa = nfe(numero=2, valor=89, itens=1)
    _, empresa = _rodada(raiz, _lote(limpa))
    mes = empresa / "112026"
    (pdf,) = mes.rglob("*.pdf")
    tipo = pdf.parent.parent
    controle = tipo / "informação do escritório.txt"
    controle.write_bytes(b"arquivo do cliente")
    nome = "NF-e Saida 2026-11 (2).xml" if local == "numerado" else "antigo.xml"
    legado = (mes if local == "raiz" else tipo) / nome
    legado.write_bytes(a)
    sem_par = tipo / "sem-par.xml"
    xml_sem_par = nfe(numero=3, valor=666, itens=1)
    sem_par.write_bytes(xml_sem_par)
    if local == "numerado":
        (mes / nome).write_bytes(b)
    resultado, _ = _rodada(raiz, _lote(b))
    assert resultado.status == "erro" and resultado.detalhes["nfe_saida"]["valor"] == 89
    conferencia = empresa / "Conferir XML" / "112026" / chave("55", 1)
    assert {p.read_bytes() for p in conferencia.glob("*.xml")} == {a, b}
    destino = mes / "NF-e Saida"
    assert (destino / controle.name).read_bytes() == b"arquivo do cliente"
    assert (destino / sem_par.name).read_bytes() == xml_sem_par
    original = (mes / "NF-e Saida 2026-11 (3).xml" if local == "numerado"
                else (mes if local == "raiz" else destino) / nome)
    assert original.read_bytes() == a
    (pdf_ativo,) = (destino / "PDF").glob("*.pdf")
    (pagina,) = PdfReader(pdf_ativo).pages
    digitos = "".join(c for c in pagina.extract_text() if c.isdigit())
    assert chave("55", 2) in digitos and chave("55", 1) not in digitos


@pytest.mark.usefixtures("agrupado_nfe_atf_ligado")  # PO-78-23: ramo condicional
@pytest.mark.parametrize("na_raiz", [False, True])
def test_nome_legado_canonico_nao_promove_nota_de_outra_competencia(tmp_path_factory, na_raiz):
    raiz = tmp_path_factory.mktemp("xml")
    limpa = nfe(numero=2, valor=89, itens=1)
    _, empresa = _rodada(raiz, _lote(limpa))
    mes = empresa / "112026"
    (pdf,) = mes.rglob("*.pdf")
    legado = (mes if na_raiz else pdf.parent.parent) / "NF-e Saida 2026-11 (2).zip"
    outubro = nfe_de_teste(CNPJ, "12345678000195", data="2026-10-05", ie_emit=IE_EMPRESA, valor=666)
    dados = _lote(outubro)[0][1]
    legado.write_bytes(dados)

    resultado, _ = _rodada(raiz, _lote(limpa))
    assert resultado.status == "concluido" and resultado.qtd_xml == 1
    assert resultado.detalhes["nfe_saida"]["valor"] == 89
    assert legado.read_bytes() == dados
    assert (mes / legado.name).exists() is na_raiz
    (pagina,) = PdfReader(pdf).pages
    assert chave("55", 2) in "".join(c for c in pagina.extract_text() if c.isdigit())


def test_falha_ao_gravar_txt_mantem_pendencia_e_os_xmls(tmp_path_factory, monkeypatch):
    publicar = arquivos.publicar_arquivo

    def publicar_sem_aviso(caminho, escrever):
        if caminho.name == "Aviso do Sistema.txt":
            raise PermissionError("Pasta fictícia indisponível")
        return publicar(caminho, escrever)

    monkeypatch.setattr(arquivos, "publicar_arquivo", publicar_sem_aviso)
    a, b = nfe(numero=1, valor=100, itens=1), nfe(numero=1, valor=150, itens=1)
    lote = _lote(a, b)
    r, empresa = _rodada(tmp_path_factory.mktemp("xml"), lote)
    assert r.status == "erro" and r.qtd_xml == 0
    assert r.detalhes["conferencia_xml"]["servicos"]["nfe_saida"]["aviso_gravado"] is False
    assert "Fale com a LotiVisse" in r.detalhes["nfe_saida"]["mensagem"]
    assert (empresa / "112026" / "NF-e Saida 2026-11.zip").read_bytes() == lote[0][1]
    assert {p.read_bytes() for p in (empresa / "Conferir XML").rglob("*.xml")} == {a, b}


@pytest.mark.usefixtures("agrupado_nfe_atf_ligado")  # PO-78-23: ramo condicional
def test_xml_vigente_alterado_regenera_danfe_da_mesma_chave(tmp_path_factory):
    raiz = tmp_path_factory.mktemp("xml")
    a, b = nfe(numero=1, valor=100, itens=1), nfe(numero=1, valor=150, itens=1)
    _, empresa = _rodada(raiz, _lote(a))
    mes = empresa / "112026"
    (anterior,) = mes.rglob("*.pdf")
    assert "100,00" in PdfReader(anterior).pages[0].extract_text()
    # Estado legado: só o PDF anterior permaneceu e a consulta atual trouxe um único XML.
    (mes / "NF-e Saida 2026-11.zip").unlink()
    resultado, _ = _rodada(raiz, _lote(b))
    (novo,) = mes.rglob("*.pdf")
    assert resultado.status == "concluido" and resultado.detalhes["nfe_saida"]["valor"] == 150
    assert "150,00" in PdfReader(novo).pages[0].extract_text() and not anterior.exists()
    assert (mes / "NF-e Saida 2026-11.zip").read_bytes() == _lote(b)[0][1]


@pytest.mark.usefixtures("agrupado_nfe_atf_ligado")  # PO-78-23: ramo condicional
def test_conflito_permanece_sem_novos_anexos_mesmo_com_copia_indisponivel(tmp_path_factory):
    raiz = tmp_path_factory.mktemp("xml")
    a, b = nfe(numero=1, valor=100, itens=1), nfe(numero=1, valor=150, itens=1)
    outra = nfe(numero=2, valor=89, itens=1)
    _, empresa = _rodada(raiz, _lote(a, b, outra))
    mes = empresa / "112026"
    (mes / "NF-e Saida 2026-11.zip").write_bytes(_lote(a, outra)[0][1])
    (empresa / "Conferir XML" / "112026" / chave("55", 1) / "Versão 2.xml").unlink()
    aviso = empresa / "Aviso do Sistema.txt"
    antes = aviso.read_bytes()
    for anexos in ([], _lote(a), _lote(b)):
        r, _ = _rodada(raiz, anexos)
        assert r.status == "erro" and r.qtd_xml == 1
        assert r.detalhes["nfe_saida"]["sem_notas"] is False and r.detalhes["nfe_saida"]["valor"] == 89
        assert aviso.read_bytes() == antes
    (pdf,) = mes.rglob("*.pdf")
    assert len(PdfReader(pdf).pages) == 1
    assert {p.read_bytes() for p in (empresa / "Conferir XML").rglob("*.xml")} == {a, b}
    limpo, _ = _rodada(raiz, [], tipo="nfe_entrada")
    assert limpo.status == "sem_notas" and "conferencia_xml" not in limpo.detalhes


def test_respostas_incompativeis_permanecem_bloqueadas_sem_txt_e_sem_copia(tmp_path_factory, monkeypatch):
    raiz = tmp_path_factory.mktemp("xml")
    a, b = nfe(numero=1, valor=100, itens=1), nfe(numero=1, valor=150, itens=1)
    publicar = arquivos.publicar_arquivo

    def falhar_avisos(caminho, escrever):
        if caminho.name in {"Versão 2.xml", arquivos.AVISO_CONFERENCIA_XML}:
            raise PermissionError("Falha de publicação simulada")
        return publicar(caminho, escrever)

    with monkeypatch.context() as falha:
        falha.setattr(arquivos, "publicar_arquivo", falhar_avisos)
        inicial, empresa = _rodada(raiz, [], versoes=[("a.xml", a), ("b.xml", b)])
    marcador = inicial.detalhes["conferencia_xml"]["servicos"]["nfe_saida"]
    assert inicial.status == "erro" and not marcador["copias_destacadas"] and not marcador["aviso_gravado"]
    assert not (empresa / arquivos.AVISO_CONFERENCIA_XML).exists()
    for anexos in ([], _lote(a), _lote(b)):
        resultado, _ = _rodada(raiz, anexos)
        assert resultado.status == "erro" and resultado.qtd_xml == 0
        assert resultado.detalhes["nfe_saida"]["sem_notas"] is False
        assert not list((empresa / "112026").rglob("*.pdf"))
    assert (empresa / arquivos.AVISO_CONFERENCIA_XML).is_file()
    assert {p.read_bytes() for p in (empresa / "Conferir XML").rglob("*.xml")} == {a, b}
    outra_empresa, _ = _rodada(raiz, [], org="8b245ed0-a8a0-4242-bcf0-24c8eb2895c6")
    assert outra_empresa.status == "sem_notas"


@pytest.mark.usefixtures("agrupado_nfe_atf_ligado")  # PO-78-23: ramo condicional
@pytest.mark.parametrize("legivel", [False, True])
def test_conflito_retira_pdf_danificado_da_pasta_legada_e_mantem_aviso(tmp_path_factory, legivel):
    raiz = tmp_path_factory.mktemp("xml")
    a, b = nfe(numero=1, valor=100, itens=1), nfe(numero=1, valor=150, itens=1)
    outra = nfe(numero=2, valor=89, itens=1)
    _, empresa = _rodada(raiz, _lote(a, outra))
    mes = empresa / "112026"
    (pdf,) = mes.rglob("*.pdf")
    legado = mes / "NF-e Saida"
    copytree(pdf.parent.parent, legado)
    parte = legado / "PDF" / pdf.name
    if legivel:
        escritor = PdfWriter(clone_from=parte)
        escritor.add_metadata({"/Title": "Conteúdo modificado"})
        escritor.write(parte)
    else:
        parte.write_bytes(b"%PDF-1.7\ntruncado")
    danificado = parte.read_bytes()
    for anexos in (_lote(b), []):
        r, _ = _rodada(raiz, anexos)
        marcador = r.detalhes["conferencia_xml"]["servicos"]["nfe_saida"]
        assert r.status == "erro" and r.qtd_xml == 1 and marcador["pdfs_danificados_retirados"] == 1
        assert danificado not in {p.read_bytes() for p in empresa.rglob("*.pdf")}
        (novo,) = mes.rglob("*.pdf")
        assert len(PdfReader(novo).pages) == 1
        aviso = (empresa / "Aviso do Sistema.txt").read_text(encoding="utf-8")
        assert aviso.count("PDF danificado retirado · 2026-11 · NF-e Saida") == 1


@pytest.mark.usefixtures("agrupado_nfe_atf_ligado")  # PO-78-23: ramo condicional
@pytest.mark.parametrize("registro", ["integro", "ausente", "invalido"])
def test_todas_as_chaves_divergentes_retiraram_o_lote_anterior(tmp_path_factory, registro):
    raiz = tmp_path_factory.mktemp("xml")
    a, b = nfe(numero=1, valor=100, itens=1), nfe(numero=1, valor=150, itens=1)
    _, empresa = _rodada(raiz, _lote(a))
    (pdf,) = (empresa / "112026").rglob("*.pdf")
    anterior = pdf.read_bytes()
    manifesto = pdf.parent.parent / arquivos.PASTA_ESTADO / arquivos.CONJUNTO_PDF
    if registro == "ausente":
        manifesto.unlink()
    elif registro == "invalido":
        manifesto.write_text("não é um registro válido", encoding="utf-8")
    resultado, _ = _rodada(raiz, _lote(b))
    assert resultado.status == "erro" and resultado.qtd_xml == 0
    assert not list((empresa / "112026").rglob("*.pdf"))
    (copia,) = (empresa / "Conferir XML").rglob("*.pdf")
    assert copia.read_bytes() == anterior


@pytest.mark.usefixtures("agrupado_nfe_atf_ligado")  # PO-78-23: ramo condicional
def test_falha_parcial_de_renderizacao_durante_conferencia_nao_publica_grupo(tmp_path_factory, monkeypatch):
    raiz = tmp_path_factory.mktemp("xml")
    a, b = nfe(numero=1, valor=100, itens=1), nfe(numero=1, valor=150, itens=1)
    c, d = nfe(numero=2, valor=89.21, itens=1), nfe(numero=3, valor=45.67, itens=1)
    _, empresa = _rodada(raiz, _lote(a))
    _rodada(raiz, _lote(c, d))
    (pdf,) = (empresa / "112026").rglob("*.pdf")
    anterior = pdf.read_bytes()
    aviso_tardio = (pdf.parent.parent / arquivos.AVISO_DO_SISTEMA).read_bytes()
    gerar = pdf_fiscal.gerar
    with monkeypatch.context() as falha:
        falha.setattr(pdf_fiscal, "gerar", lambda xml, modelo: None if xml == d else gerar(xml, modelo))
        r, _ = _rodada(raiz, _lote(b))
    assert r.status == "erro" and r.qtd_xml == 2
    assert "os XML estão completos" not in r.mensagem
    assert "PDF das notas sem divergência ainda está incompleto" in r.detalhes["nfe_saida"]["mensagem"]
    assert not list((empresa / "112026").rglob("*.pdf"))
    conferencia = empresa / "Conferir XML" / "112026" / chave("55", 1)
    assert (conferencia / "Lote 1.pdf").read_bytes() == anterior
    assert (conferencia / "Aviso 1.txt").read_bytes() == aviso_tardio

    publicar = arquivos.publicar_arquivo

    def falhar_no_pdf(caminho, escrever):
        if caminho.parent.name == "PDF" and caminho.suffix == ".pdf":
            raise OSError("Pasta do PDF temporariamente indisponível")
        return publicar(caminho, escrever)

    with monkeypatch.context() as falha:
        falha.setattr(arquivos, "publicar_arquivo", falhar_no_pdf)
        gravacao, _ = _rodada(raiz, _lote(b))
    marcador = detalhes_finais(["nfe_saida"], gravacao, {})["conferencia_xml"]["servicos"]["nfe_saida"]
    assert gravacao.status == "erro" and marcador["aviso_gravado"] and marcador["pdf_incompleto"]
    assert not list((empresa / "112026").rglob("*.pdf"))

    recuperado, _ = _rodada(raiz, _lote(b))
    assert recuperado.status == "erro"  # o conflito de XML continua mesmo com o PDF recuperado
    assert not recuperado.detalhes["conferencia_xml"]["servicos"]["nfe_saida"]["pdf_incompleto"]
    (novo,) = (empresa / "112026").rglob("*.pdf")
    textos = [pagina.extract_text() for pagina in PdfReader(novo).pages]
    assert len(textos) == 2 and "89,21" in textos[0] and "45,67" in textos[1]
    assert chave("55", 2) in (novo.parent.parent / arquivos.AVISO_DO_SISTEMA).read_text(encoding="utf-8-sig")
    bytes_novos = novo.read_bytes()
    _rodada(raiz, _lote(b))
    assert novo.read_bytes() == bytes_novos
    assert len(list(conferencia.glob("Lote *.pdf"))) == 1
