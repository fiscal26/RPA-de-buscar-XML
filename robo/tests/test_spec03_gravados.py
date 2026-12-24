"""Spec 03, passo 4: o que a rodada guardou no disco, para a entrega registrar também o serviço que terminou com erro."""
import hashlib
import io
from datetime import date

import pytest
from pypdf import PdfWriter

import arquivos
import robo_xml
from armazenamento import ContextoArmazenamento
from test_spec03_publicador_pg import CNPJ, IE, zipar
from util import nfe
from xml_completo import cte

ORG = "00000000-0000-4000-8000-0000000000a1"
OUTRO = "99888777000166"


def _pdf():
    saida = io.BytesIO()
    w = PdfWriter()
    w.add_blank_page(100, 100)
    w.write(saida)
    return saida.getvalue()


PDF = _pdf()


@pytest.fixture
def executor(tmp_path, monkeypatch):
    monkeypatch.setattr(arquivos, "GERAR_PDF", False)
    e = robo_xml.Executor.__new__(robo_xml.Executor)
    e.cfg, e.ao_mei, e.recusados, e.atf, e.chrome = {"pastas": {"destino": str(tmp_path)}}, None, set(), None, None
    return e


def trabalho(tipos=("nfe_saida",), mes=9):
    return robo_xml.Trabalho(IE, "Padaria", "login", "senha", list(tipos), date(2026, mes, 1), date(2026, mes, 30), CNPJ, "7",
                             contexto=ContextoArmazenamento("portal", ORG, "sefaz_pb", "ie", IE, "Padaria", "7", "Contábil"))


def no_disco(raiz, gravados):
    """Cada caminho informado existe com aquele md5. Devolve só os nomes."""
    for caminho, md5 in gravados.items():
        assert hashlib.md5((raiz / caminho).read_bytes()).hexdigest() == md5
    return sorted(c.rsplit("/", 1)[1] for c in gravados)


def test_original_novo_repetido_e_ilegivel_sao_informados(executor, tmp_path):
    bom, ruim = zipar(nfe(CNPJ, OUTRO, 1, ie_emit=IE)), zipar(nfe(CNPJ, OUTRO, 2, ie_emit=IE))[:-30]
    executor._salvar_originais(trabalho(), "nfe_saida", [("a.zip", bom)])
    t = trabalho()
    executor._salvar_originais(t, "nfe_saida", [("x.zip", bom), ("y.zip", ruim)])
    assert no_disco(tmp_path, t.gravados["nfe_saida"]) == ["NF-e Saida 2026-09 (2).zip", "NF-e Saida 2026-09.zip"]


def test_o_que_ja_estava_no_acervo_e_o_pedido_nao_trouxe_nao_e_informado(executor, tmp_path):
    executor._salvar_originais(trabalho(), "nfe_saida", [("a.zip", zipar(nfe(CNPJ, OUTRO, 1, ie_emit=IE)))])
    t = trabalho()
    executor._salvar_originais(t, "nfe_saida", [("b.zip", zipar(nfe(CNPJ, OUTRO, 2, ie_emit=IE)))])
    assert no_disco(tmp_path, t.gravados["nfe_saida"]) == ["NF-e Saida 2026-09 (2).zip"]


def test_documentos_novos_e_repetidos_sao_informados(executor, tmp_path):
    executor._salvar_documentos(trabalho(["certidao"]), "certidao", [("c.pdf", b"%PDF-1")])
    t = trabalho(["certidao"])
    executor._salvar_documentos(t, "certidao", [("c.pdf", b"%PDF-1"), ("d.pdf", b"%PDF-2")])
    assert len(no_disco(tmp_path, t.gravados["certidao"])) == 2


def test_dacte_acompanha_a_pasta_que_muda_de_nome_e_a_segunda_gravacao_nao_esquece_a_primeira(executor, tmp_path, monkeypatch):
    import pdf_fiscal
    monkeypatch.setattr(arquivos, "GERAR_PDF", True)
    monkeypatch.setattr(pdf_fiscal, "gerar", lambda dados, modelo: PDF)
    t = trabalho(["cte_rem"], mes=11)
    t.cnpj = OUTRO  # a remetente do CT-e de teste
    for numero in (1, 2):
        lote = zipar(cte(numero, valor=100.0 * numero))
        executor._salvar_originais(t, "cte_rem", [(f"{numero}.zip", lote)])
    nomes = no_disco(tmp_path, t.gravados["cte_rem"])
    assert sum(n.endswith(".pdf") for n in nomes) == 2 and sum(n.endswith(".zip") for n in nomes) == 2


def test_planilha_do_mei_e_informada(executor, tmp_path, monkeypatch):
    pasta = tmp_path / "Dossiê MEI"
    pasta.mkdir()
    (pasta / "Faturamento MEI 2026.xlsx").write_bytes(b"planilha")
    for pendente in (True, False):
        t = trabalho(["mei"])
        monkeypatch.setattr(robo_xml.mei, "salvar", lambda *a, **k: {"pasta": str(pasta), "planilha_pendente": pendente})
        executor._salvar_mei(t, robo_xml.Emissao(IE, "mei", dados={"x": 1}))
        assert ("mei" in t.gravados) is not pendente


@pytest.mark.parametrize("erro", [robo_xml.SiteForaDoAr("caiu"), robo_xml.EtapaNaoConcluida("etapa"), RuntimeError("x")])
def test_rodada_que_cai_no_meio_ainda_diz_o_que_guardou(executor, monkeypatch, erro):
    t = trabalho()

    def rodada(trabalhos):
        executor._salvar_originais(trabalhos[0], "nfe_saida", [("a.zip", zipar(nfe(CNPJ, OUTRO, 1, ie_emit=IE)))])
        raise erro
    monkeypatch.setattr(executor, "_rodada", rodada)
    monkeypatch.setattr(executor, "_garantir_chrome", lambda *a: None)
    [r] = executor.executar_rodada([t])
    assert r.status in ("erro", "fora_do_ar") and list(r.gravados) == ["nfe_saida"]


def test_reserva_perdida_nao_entrega_nada(executor, monkeypatch):
    """Quem suspendeu ou cancelou decidiu parar: o que ficou no disco não vai para a entrega."""
    t = trabalho()

    def rodada(trabalhos):
        executor._salvar_originais(trabalhos[0], "nfe_saida", [("a.zip", zipar(nfe(CNPJ, OUTRO, 1, ie_emit=IE)))])
        trabalhos[0].perder_reserva()
        return [robo_xml.Resultado("erro", "Reserva ATF encerrada.")]
    monkeypatch.setattr(executor, "_rodada", rodada)
    monkeypatch.setattr(executor, "_garantir_chrome", lambda *a: None)
    [r] = executor.executar_rodada([t])
    assert r.gravados == {}
