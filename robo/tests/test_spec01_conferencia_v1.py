"""C10-P2-04: os contratos de XML da conferência no caminho que vai para produção (PO-78-23, agrupado de NF-e do ATF
desligado). Os testes de test_conferencia_xml.py ficam com a constante ligada (ramo condicional); aqui o mesmo
cenário roda sem ela, com a pasta do tipo indicada pelo caminho (não pelo PDF) e a prova de que nenhum DANFE
agrupado de NF-e é gerado."""
from hashlib import sha256
from xml.etree import ElementTree as ET

import pytest

import drive_pdfs
from test_conferencia_xml import CNPJ, _lote, _rodada
from util import IE_EMPRESA, nfe as nfe_de_teste
from xml_completo import chave, nfe

OUTRO_ESCRITORIO = "8b245ed0-a8a0-4242-bcf0-24c8eb2895c6"


@pytest.fixture(autouse=True)
def _caminho_v1():
    assert drive_pdfs.AGRUPADO_NFE_ATF is False, "pré-condição: V1 com o agrupado de NF-e do ATF desligado"


def _sem_danfe_agrupado(empresa):
    assert not [p for p in empresa.rglob("*.pdf") if "Conferir XML" not in p.parts], "V1 não gera DANFE agrupado"


@pytest.mark.parametrize("inverter", [False, True])
def test_v1_divergentes_destacados_com_subtotal(tmp_path_factory, inverter):
    raiz = tmp_path_factory.mktemp("xml")
    a, b = nfe(numero=1, valor=100, itens=1), nfe(numero=1, valor=150, itens=1)
    outra = nfe(numero=2, valor=89.21, itens=1)
    lote = _lote(*(b, a, outra) if inverter else (a, b, outra))
    r, empresa = _rodada(raiz, lote)
    from robo_xml import detalhes_finais
    assert r.status == "erro" and r.qtd_xml == 1
    detalhes = detalhes_finais(["nfe_saida"], r, {})
    assert detalhes["nfe_saida"]["valor"] == 89.21 and detalhes["nfe_saida"]["sem_notas"] is False
    assert "Subtotal parcial de R$ 89,21" in detalhes["nfe_saida"]["mensagem"]
    dados = detalhes["conferencia_xml"]["servicos"]["nfe_saida"]
    assert dados["quantidade"] == 1 and dados["aviso_gravado"] and dados["copias_destacadas"]
    assert dados["a_conferir"] == [chave("55", 1)]
    assert dados["importaveis"] == {chave("55", 2): sha256(outra).hexdigest()}
    mes = empresa / "112026"
    assert (mes / "NF-e Saida 2026-11.zip").read_bytes() == lote[0][1]
    xmls = empresa / "Conferir XML" / "112026" / chave("55", 1)
    assert {p.read_bytes() for p in xmls.glob("*.xml")} == {a, b}
    txt = (empresa / "Aviso do Sistema.txt").read_text(encoding="utf-8")
    assert f"Competência 2026-11 · NF-e Saida · chave {chave('55', 1)}" in txt and "Conferir XML/112026/" in txt
    _sem_danfe_agrupado(empresa)
    conteudo = (empresa / "Aviso do Sistema.txt").read_bytes()
    r2, _ = _rodada(raiz, lote)
    assert r2.status == "erro" and r2.detalhes["conferencia_xml"] == detalhes["conferencia_xml"]
    assert (empresa / "Aviso do Sistema.txt").read_bytes() == conteudo and len(list(xmls.glob("*.xml"))) == 2


def test_v1_conflito_tardio_e_outro_escritorio_intocado(tmp_path_factory):
    raiz = tmp_path_factory.mktemp("xml")
    a = nfe(numero=1, valor=100, itens=1)
    antes, empresa = _rodada(raiz, _lote(a))
    assert antes.status == "concluido"
    _sem_danfe_agrupado(empresa)
    divergente = a.replace(b"EMITENTE TESTE LTDA", b"EMITENTE ALTERADO LTDA")
    depois, _ = _rodada(raiz, _lote(divergente))
    assert depois.status == "erro" and depois.qtd_xml == 0
    a65, b65 = nfe("65", 3, 10, 1), nfe("65", 3, 20, 1)
    _rodada(raiz, _lote(a65, b65), tipo="nfce")
    aviso = (empresa / "Aviso do Sistema.txt").read_text(encoding="utf-8")
    assert aviso.count(chave("55", 1)) == 2 and chave("65", 3) in aviso
    ok, outro = _rodada(raiz, _lote(a), org=OUTRO_ESCRITORIO)
    assert ok.status == "concluido" and outro != empresa and not (outro / "Aviso do Sistema.txt").exists()


def test_v1_mesma_nota_com_outro_envelope_nao_vira_divergencia(tmp_path_factory):
    a = nfe(numero=1, valor=100, itens=1)
    nota = ET.fromstring(a).find("{*}NFe")
    ET.indent(nota)
    r, empresa = _rodada(tmp_path_factory.mktemp("xml"), _lote(ET.tostring(nota, encoding="utf-8"), a))
    assert r.status == "concluido" and r.qtd_xml == 1 and r.detalhes["nfe_saida"]["valor"] == 100
    assert not (empresa / "Aviso do Sistema.txt").exists()
    _sem_danfe_agrupado(empresa)


def test_v1_xml_legado_sem_chave_corrente_nao_entra_na_apuracao(tmp_path_factory):
    raiz = tmp_path_factory.mktemp("xml")
    nota_atual = nfe(numero=1, valor=100, itens=1)
    _, empresa = _rodada(raiz, _lote(nota_atual))
    tipo = empresa / "112026" / "NF-e Saida"
    tipo.mkdir(exist_ok=True)
    legado = tipo / "antigo.xml"
    legado.write_bytes(nfe(numero=2, valor=30, itens=1))
    r, _ = _rodada(raiz, _lote(nota_atual))
    assert r.status == "concluido" and r.qtd_xml == 1 and r.detalhes["nfe_saida"]["valor"] == 100
    assert legado.exists() and not (empresa / "Aviso do Sistema.txt").exists()
    _sem_danfe_agrupado(empresa)


@pytest.mark.parametrize("local", ["tipo", "raiz", "numerado"])
def test_v1_legado_da_chave_corrente_continua_localizavel(tmp_path_factory, local):
    raiz = tmp_path_factory.mktemp("xml")
    a, b = nfe(numero=1, valor=100, itens=1), nfe(numero=1, valor=150, itens=1)
    limpa = nfe(numero=2, valor=89, itens=1)
    _, empresa = _rodada(raiz, _lote(limpa))
    mes = empresa / "112026"
    tipo = mes / "NF-e Saida"
    tipo.mkdir(exist_ok=True)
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
    assert (tipo / controle.name).read_bytes() == b"arquivo do cliente"
    assert (tipo / sem_par.name).read_bytes() == xml_sem_par
    original = (mes / "NF-e Saida 2026-11 (3).xml" if local == "numerado"
                else (mes if local == "raiz" else tipo) / nome)
    assert original.read_bytes() == a
    _sem_danfe_agrupado(empresa)


@pytest.mark.parametrize("na_raiz", [False, True])
def test_v1_nome_legado_canonico_nao_promove_nota_de_outra_competencia(tmp_path_factory, na_raiz):
    raiz = tmp_path_factory.mktemp("xml")
    limpa = nfe(numero=2, valor=89, itens=1)
    _, empresa = _rodada(raiz, _lote(limpa))
    mes = empresa / "112026"
    tipo = mes / "NF-e Saida"
    tipo.mkdir(exist_ok=True)
    legado = (mes if na_raiz else tipo) / "NF-e Saida 2026-11 (2).zip"
    outubro = nfe_de_teste(CNPJ, "12345678000195", data="2026-10-05", ie_emit=IE_EMPRESA, valor=666)
    dados = _lote(outubro)[0][1]
    legado.write_bytes(dados)
    resultado, _ = _rodada(raiz, _lote(limpa))
    assert resultado.status == "concluido" and resultado.qtd_xml == 1
    assert resultado.detalhes["nfe_saida"]["valor"] == 89
    assert legado.read_bytes() == dados
    _sem_danfe_agrupado(empresa)


def test_v1_falha_da_biblioteca_de_pdf_nao_aponta_danfe_de_nfe_pendente(tmp_path_factory, monkeypatch):
    """Na V1 não há DANFE de NF-e do ATF: a falha da biblioteca de PDF não pode listá-lo como pendente, e o XML
    conclui sem esperar PDF (Spec 01 / PO-78-23)."""
    import arquivos

    def quebra(*a, **k):
        raise RuntimeError("biblioteca de PDF indisponível (simulada)")
    monkeypatch.setattr(arquivos, "gerar_pdfs", quebra)
    r, empresa = _rodada(tmp_path_factory.mktemp("xml"), _lote(nfe(numero=1, valor=100, itens=1)))
    assert r.status == "concluido" and r.qtd_xml == 1 and r.detalhes["nfe_saida"]["valor"] == 100
    assert "pdf" not in r.detalhes["nfe_saida"], "nenhum DANFE de NF-e pendente na V1"
    assert (empresa / "112026" / "NF-e Saida 2026-11.zip").is_file()
