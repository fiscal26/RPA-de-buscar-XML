import hashlib
import json
import io
import zipfile
from pathlib import Path

import arquivos
import mei
import pytest
from armazenamento import ContextoArmazenamento, abrir_empresa
from util import IE_EMPRESA, IE_OUTRA, chave, cte, evento, evento_cte, nfe

EMPRESA = "11222333000181"
OUTRA = "45723174000110"
CTX = ContextoArmazenamento("portal", "7b245ed0-a8a0-4242-bcf0-24c8eb2895c6", "sefaz_pb", "ie", IE_EMPRESA, "Empresa", "7")


@pytest.fixture
def tmp_path(tmp_path_factory):
    return tmp_path_factory.mktemp("a")


@pytest.fixture
def pasta_validada(tmp_path):
    with abrir_empresa(tmp_path, CTX) as pasta:
        yield pasta


def _zip(itens: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for nome, dados in itens.items():
            z.writestr(nome, dados)
    return buf.getvalue()


def test_le_nfe():
    info = arquivos.ler_xml(nfe(EMPRESA, OUTRA, 7, ie_emit=IE_EMPRESA))
    assert info.chave == chave(EMPRESA, numero=7)
    assert (info.cnpj_emit, info.cnpj_dest, info.emissao, info.modelo, info.ie_emit) == \
        (EMPRESA, OUTRA, "2026-09-15", "55", IE_EMPRESA)


def test_rejeita_lixo():
    assert arquivos.ler_xml(b"<html>erro</html>") is None
    assert arquivos.ler_xml(b"nao e xml") is None


def test_extrai_zip_dentro_de_zip():
    interno = _zip({"b.xml": nfe(EMPRESA, OUTRA, 2)})
    externo = _zip({"a.xml": nfe(EMPRESA, OUTRA, 1), "lote2.zip": interno, "leiame.txt": b"oi"})
    assert sorted(n for n, _ in arquivos.extrair(externo, "x.zip")) == ["a.xml", "b.xml"]


def test_saida_organizada_e_separa_outra_empresa(pasta_validada):
    xmls = [("1.xml", nfe(EMPRESA, OUTRA, 1, ie_emit=IE_EMPRESA)),
            ("2.xml", nfe(EMPRESA, OUTRA, 2, ie_emit=IE_EMPRESA)),
            ("3.xml", nfe(OUTRA, EMPRESA, 3, ie_emit=IE_OUTRA)), ("ruim.bin", b"ilegivel")]
    alvo = arquivos.Alvo(IE_EMPRESA, EMPRESA, ["nfe_saida"])
    por, fora, conferir = arquivos.distribuir_por_empresa(xmls, [alvo])
    assert fora == [xmls[2]] and conferir == [xmls[3]]
    r = arquivos.salvar_originais(por[(IE_EMPRESA, "nfe_saida")], pasta_validada, alvo, "nfe_saida", "2026-09")
    assert r["novos"] == 2 and r["notas"] == 2
    assert len(list(Path(r["pasta_zip"]).glob("*.xml"))) == 2
    r2 = arquivos.salvar_originais(por[(IE_EMPRESA, "nfe_saida")], pasta_validada, alvo, "nfe_saida", "2026-09")
    assert r2["novos"] == 0 and r2["repetidos"] == 2


def test_entrada_confere_destinatario_pela_ie_sem_cnpj(pasta_validada):
    alvo = arquivos.Alvo(IE_EMPRESA, "", ["nfe_entrada"])
    r = arquivos.salvar_originais([("x.xml", nfe(OUTRA, EMPRESA, 9, ie_dest=IE_EMPRESA))],
                                  pasta_validada, alvo, "nfe_entrada", "2026-09")
    assert r["novos"] == 1 and r["notas"] == 1
    assert list(Path(r["pasta_zip"]).glob("*.xml"))


def test_nfce(pasta_validada):
    alvo = arquivos.Alvo(IE_EMPRESA, EMPRESA, ["nfce"])
    r = arquivos.salvar_originais([("c.xml", nfe(EMPRESA, "", 4, modelo="65", ie_emit=IE_EMPRESA))],
                                  pasta_validada, alvo, "nfce", "2026-09")
    assert r["novos"] == 1 and r["notas"] == 1
    assert list(Path(r["pasta_zip"]).glob("*.xml"))


def test_evento_posterior_preservado_e_descontado_do_total(pasta_validada):
    alvo = arquivos.Alvo(IE_EMPRESA, EMPRESA, ["nfe_saida"])
    nota = nfe(EMPRESA, OUTRA, 1, ie_emit=IE_EMPRESA)
    arquivos.salvar_originais([("nota.xml", nota)], pasta_validada, alvo, "nfe_saida", "2026-09")
    cancelamento = evento(EMPRESA, chave(EMPRESA, numero=1))
    r = arquivos.salvar_originais([("evento.xml", cancelamento)], pasta_validada, alvo, "nfe_saida", "2026-09")
    assert r["novos"] == 1 and r["notas"] == 0 and r["valor"] == 0
    assert {p.read_bytes() for p in Path(r["pasta_zip"]).glob("*.xml")} == {nota, cancelamento}


def test_distribuir_pelo_conteudo():
    """Uma nota da Padaria (IE_EMPRESA) para o Mercado (IE_OUTRA) vai para a saída de uma e a entrada
    da outra; NFC-e pelo modelo 65; evento segue a nota; XML de empresa fora da rodada é sobra."""
    venda = nfe(EMPRESA, OUTRA, 1, ie_emit=IE_EMPRESA, ie_dest=IE_OUTRA)
    cupom = nfe(OUTRA, "", 2, modelo="65", ie_emit=IE_OUTRA)
    estranha = nfe(OUTRA, OUTRA, 3, ie_emit="161112226")
    cancel = evento(EMPRESA, chave(EMPRESA, numero=1))
    alvos = [arquivos.Alvo(IE_EMPRESA, "", ["nfe_saida", "nfe_entrada"]), arquivos.Alvo(IE_OUTRA, "", ["nfe_entrada", "nfce"])]
    por, sobras = arquivos.distribuir([("v", venda), ("c", cupom), ("e", estranha), ("ev", cancel)], alvos)
    assert [n for n, _ in por[(IE_EMPRESA, "nfe_saida")]] == ["v", "ev"]
    assert [n for n, _ in por[(IE_OUTRA, "nfe_entrada")]] == ["v", "ev"]
    assert [n for n, _ in por[(IE_OUTRA, "nfce")]] == ["c"]
    assert (IE_EMPRESA, "nfe_entrada") not in por
    assert [n for n, _ in sobras] == ["e"]


def test_pasta_id_nome(tmp_path):
    assert arquivos.pasta_empresa(tmp_path, "joao", IE_EMPRESA, "5") == tmp_path / "Arquivos baixados" / "5-joao"
    assert arquivos.pasta_empresa(tmp_path, "joao", IE_EMPRESA).name == "joao"


def test_arquivo_que_nao_e_xml_nao_se_perde(tmp_path):
    salvos = arquivos.salvar_nao_identificados([("relatorio.pdf", b"%PDF-1.4 teste")], tmp_path)
    assert salvos[0].parent == tmp_path
    assert salvos[0].read_bytes() == b"%PDF-1.4 teste" and salvos[0].suffix == ".pdf"
    assert arquivos.tipo_de_arquivo(b"%PDF-1.4") == "PDF"


ALVO_SAIDA = arquivos.Alvo(IE_EMPRESA, EMPRESA, ["nfe_saida"])


def test_gzip(tmp_path):
    import gzip
    assert [n for n, _ in arquivos.extrair(gzip.compress(nfe(EMPRESA, OUTRA, 1)), "nota.xml.gz")] == ["nota.xml"]


def test_zip_guardado_como_veio_e_total_no_nome_da_pasta(pasta_validada):
    zip1 = _zip({"a.xml": nfe(EMPRESA, OUTRA, 1, ie_emit=IE_EMPRESA, valor=1000.5),
                 "b.xml": nfe(EMPRESA, OUTRA, 2, ie_emit=IE_EMPRESA, valor=234.06),
                 "c.xml": nfe(EMPRESA, OUTRA, 3, ie_emit=IE_EMPRESA, valor=99999),
                 "cancel.xml": evento(EMPRESA, chave(EMPRESA, numero=3)).replace(b"<tpEvento>110111", b"<tpEvento>110111")})
    r = arquivos.salvar_originais([("Dados 2026.zip", zip1)], pasta_validada, arquivos.Alvo(IE_EMPRESA, EMPRESA, ["nfe_saida"]), "nfe_saida", "2026-09")
    pasta = pasta_validada / "092026" / "NF-e Saida - R$ 1.234,56"
    assert r["pasta"] == str(pasta) and (r["notas"], r["valor"]) == (2, 1234.56)  # a nota 3 foi cancelada
    arquivo = pasta.parent / "NF-e Saida 2026-09.zip"  # o ZIP fica solto na pasta da competência
    assert r["pasta_zip"] == str(pasta.parent) and arquivo.read_bytes() == zip1  # o ZIP intacto
    # dentro da pasta do tipo, só os PDFs (e o aviso do sistema: estas notas mínimas não geram DANFE)
    assert not [a for a in pasta.iterdir() if a.is_file() and a.name != arquivos.AVISO_DO_SISTEMA]

    # rodar de novo não duplica; um ZIP novo soma no total e a pasta é renomeada
    assert arquivos.salvar_originais([("x.zip", zip1)], pasta_validada, arquivos.Alvo(IE_EMPRESA, EMPRESA, ["nfe_saida"]), "nfe_saida", "2026-09")["repetidos"] == 1
    zip2 = _zip({"d.xml": nfe(EMPRESA, OUTRA, 4, ie_emit=IE_EMPRESA, valor=10)})
    r = arquivos.salvar_originais([("y.zip", zip2)], pasta_validada, arquivos.Alvo(IE_EMPRESA, EMPRESA, ["nfe_saida"]), "nfe_saida", "2026-09")
    assert r["pasta"].endswith("NF-e Saida - R$ 1.244,56")
    assert sorted(a.name for a in pasta.parent.iterdir() if a.is_file()) == ["NF-e Saida 2026-09 (2).zip", "NF-e Saida 2026-09.zip"]


def test_zip_antigo_dentro_da_pasta_do_tipo_vai_para_a_competencia(pasta_validada):
    zip1 = _zip({"a.xml": nfe(EMPRESA, OUTRA, 1, data="2026-11-15", ie_emit=IE_EMPRESA, valor=10)})
    mes = pasta_validada / "112026"
    antiga = mes / "NF-e Saida - R$ 10,00"
    antiga.mkdir(parents=True)
    (antiga / "NF-e Saida 2026-11.zip").write_bytes(zip1)
    (antiga / "NF-e Saida 2026-11 (2).zip").write_bytes(zip1)  # cópia repetida
    r = arquivos.salvar_originais([("x.zip", zip1)], pasta_validada, ALVO_SAIDA, "nfe_saida", "2026-11")
    assert r["repetidos"] == 1 and r["novos"] == 0 and (r["notas"], r["valor"]) == (1, 10.0)
    assert len([a for a in mes.iterdir() if a.is_file()]) == 1  # a cópia repetida não fica
    assert not [a for a in antiga.iterdir() if a.is_file() and a.name != arquivos.AVISO_DO_SISTEMA]


def test_script_de_migracao_simula_e_depois_move(tmp_path, capsys):
    import mover_zips_antigos as m
    zip1 = _zip({"a.xml": nfe(EMPRESA, OUTRA, 1, ie_emit=IE_EMPRESA, valor=10)})
    mes = tmp_path / "Escritorio" / "Arquivos baixados" / "015-Padaria Central" / "112026"
    saida = mes / "NF-e Saida - R$ 48.213,90"
    (saida / "PDF").mkdir(parents=True)
    (saida / "NF-e Saida 2026-11.zip").write_bytes(zip1)
    (mes / "Faturas").mkdir()
    (mes / "Faturas" / "Faturas 2026-11.zip").write_bytes(b"PK\x03\x04")  # documentos não mudam
    assert m.main([str(tmp_path)]) == 0
    assert (saida / "NF-e Saida 2026-11.zip").exists() and "1 arquivo(s) a mover" in capsys.readouterr().out
    assert m.main([str(tmp_path), "--mover"]) == 0
    assert (mes / "NF-e Saida 2026-11.zip").read_bytes() == zip1 and not (saida / "NF-e Saida 2026-11.zip").exists()
    assert (mes / "Faturas" / "Faturas 2026-11.zip").exists() and (saida / "PDF").is_dir()


def test_distribuir_arquivos_inteiros():
    venda = _zip({"v1.xml": nfe(EMPRESA, OUTRA, 1, ie_emit=IE_EMPRESA, ie_dest=IE_OUTRA),
                  "v2.xml": nfe(EMPRESA, "", 2, ie_emit=IE_EMPRESA)})
    alvos = [arquivos.Alvo(IE_EMPRESA, "", ["nfe_saida"]), arquivos.Alvo(IE_OUTRA, "", ["nfe_entrada"])]
    por, sem_empresa, nao = arquivos.distribuir_por_empresa([("z.zip", venda), ("r.pdf", b"%PDF")], alvos)
    assert set(por) == {(IE_EMPRESA, "nfe_saida"), (IE_OUTRA, "nfe_entrada")}
    assert por[(IE_EMPRESA, "nfe_saida")][0][1] == venda
    assert len(por[(IE_OUTRA, "nfe_entrada")]) == 1 and arquivos.ler_xml(por[(IE_OUTRA, "nfe_entrada")][0][1])
    assert not sem_empresa and [n for n, _ in nao] == ["r.pdf"]


def test_documento_pdf_na_pasta_do_servico(pasta_validada):
    pdf = b"%PDF-1.4\n% certidao\n%%EOF"
    r = arquivos.salvar_documentos([("Saida.pdf", pdf)], pasta_validada, "certidao", "2026-09")
    assert r["novos"] == 1
    arq = pasta_validada / "092026" / "Certidão de Débitos" / "Certidão de Débitos 2026-09.pdf"
    assert arq.read_bytes() == pdf
    # de novo: o mesmo arquivo não repete; um novo fica ao lado
    assert arquivos.salvar_documentos([("Saida.pdf", pdf)], pasta_validada, "certidao", "2026-09")["repetidos"] == 1
    arquivos.salvar_documentos([("Saida.pdf", pdf + b" ")], pasta_validada, "certidao", "2026-09")
    assert (arq.parent / "Certidão de Débitos 2026-09 (2).pdf").exists()


def test_cte_vai_para_a_destinataria_com_o_valor_da_prestacao():
    transportadora = "45723174000110"
    c1 = cte(transportadora, "11222333000181", 1, ie_dest=IE_EMPRESA, valor=120.5)
    c2 = cte(transportadora, "11222333000181", 2, ie_dest=IE_EMPRESA, valor=80.0)
    cancelado = evento_cte(transportadora, chave(transportadora, "2609", "57", 2))
    marcado = evento_cte(transportadora, chave(transportadora, "2609", "57", 1), "310610")  # MDF-e autorizado
    info = arquivos.ler_xml(c1)
    assert (info.modelo, info.ie_dest, info.valor) == ("57", IE_EMPRESA, 120.5)
    assert arquivos.ler_xml(cancelado).evento
    zip_ = io.BytesIO()
    with zipfile.ZipFile(zip_, "w") as z:
        for i, d in enumerate((c1, c2, cancelado, marcado)):
            z.writestr(f"{i}.xml", d)
    alvos = [arquivos.Alvo(IE_EMPRESA, "", ["cte_rem", "cte_dest"]), arquivos.Alvo(IE_OUTRA, "", ["cte_dest", "nfe_saida"])]
    por, sem, brutos = arquivos.distribuir_por_empresa([("CTe_XML.zip", zip_.getvalue())], alvos)
    assert list(por) == [(IE_EMPRESA, "cte_dest")] and not sem and not brutos
    # a mesma empresa como remetente vai para "CT-e Remetente"
    rem = cte("45723174000110", "", 3, cnpj_rem="11222333000181", ie_rem=IE_EMPRESA)
    assert list(arquivos.distribuir([("r.xml", rem)], alvos)[0]) == [(IE_EMPRESA, "cte_rem")]
    assert arquivos.expandir_tipos(["nfe_saida", "cte"]) == ["nfe_saida", "cte_rem", "cte_dest"]
    assert arquivos.valor_total(arquivos.extrair(zip_.getvalue())) == (1, 120.5)  # o 2 foi cancelado


REAL = [["Totais docs fiscais eletrônicos", "", "", "", ""],  # como no print do ATF (20/10/2026)
        ["Tipos de docs eletrônicos", "Qte. Entradas", "Entradas", "Qte. Saídas", "Saídas"],
        ["- NFEs:", "0", "0,00", "1", "0,00"], ["- NFAEs:", "0", "0,00", "0", "0,00"],
        ["- NFCEs:", "---", "---", "0", "0,00"], ["- NF Avulsa ATF:", "0", "0,00", "0", "0,00"],
        ["- BPe:", "---", "---", "0", "0,00"], ["TOTAIS", "", "0,00", "", "0,00"], ["- Cartão:", "---", "---", "0", "0,00"]]


def test_ler_docs_fiscais_como_no_atf():
    from atf_pb import ler_docs_fiscais
    d = ler_docs_fiscais(REAL)
    assert (d["entradas"], d["saidas"], d["qtd_saidas"], d["cartao"]) == (0.0, 0.0, 1, {"qtd": 0, "valor": 0.0})
    assert [i["tipo"] for i in d["itens"]] == ["NFEs", "NFAEs", "NFCEs", "NF Avulsa ATF", "BPe"]  # todas, mesmo zeradas
    assert d["itens"][2] == {"tipo": "NFCEs", "qtd_entradas": None, "entradas": None, "qtd_saidas": 0, "saidas": 0.0}
    assert not d["sem_movimento"]  # 1 NF-e de saída (mesmo com valor 0,00) é movimento
    zerado = [linha if linha[0] != "- NFEs:" else ["- NFEs:", "0", "0,00", "0", "0,00"] for linha in REAL]
    assert ler_docs_fiscais(zerado)["sem_movimento"]
    com_valor = [["Tipos de docs eletrônicos", "Qte. Entradas", "Entradas", "Qte. Saídas", "Saídas"],
                 ["- NFEs:", "2", "1.000,00", "3", "3.000,50"], ["- NFCEs:", "---", "---", "9", "1.200,00"],
                 ["TOTAIS", "", "1.000,00", "", "4.200,50"], ["- Cartão:", "---", "---", "4", "13.585,00"]]
    d = ler_docs_fiscais(com_valor)
    assert (d["entradas"], d["saidas"], d["cartao"]["valor"]) == (1000.0, 4200.5, 13585.0)  # cartão fora da soma
    assert ler_docs_fiscais([["outra tabela", "1,00"]])["entradas"] is None


def test_faturamento_mei_acumula_os_meses(tmp_path):
    import json
    from atf_pb import ler_docs_fiscais
    com_valor = [["Tipos de docs eletrônicos", "Qte. Entradas", "Entradas", "Qte. Saídas", "Saídas"],
                 ["- NFEs:", "1", "10,00", "5", "30.000,00"], ["TOTAIS", "", "10,00", "", "30.000,00"]]
    com_valor.append(["- Cartão:", "---", "---", "3", "2.000,00"])
    for mes, linhas in (("2026-08", com_valor), ("2026-09", REAL)):
        r = mei.salvar(tmp_path, CTX, mes, ler_docs_fiscais(linhas))
    assert (r["notas_acumulado"], r["notas_percentual"]) == (30000.0, 37.0)  # notas e cartão separados
    assert (r["cartao_acumulado"], r["cartao_percentual"]) == (2000.0, 2.5)
    pasta = Path(r["pasta"])
    dados = json.loads((pasta / "Faturamento MEI 2026.json").read_text(encoding="utf-8"))
    assert sorted(dados["meses"]) == ["2026-08", "2026-09"] and len(dados["meses"]["2026-09"]["itens"]) == 5
    from openpyxl import load_workbook
    wb = load_workbook(pasta / "Faturamento MEI 2026.xlsx")
    assert [c.value for c in wb.worksheets[0][2]][:3] == ["2026-08", "com movimento", 30000.0]
    assert [c.value for c in wb.worksheets[0][3]][8:12] == [0.0, 0, 2000.0, 0.0247]  # setembro: cartão zerado
    assert [c.value for c in wb["Por documento"][4]][:2] == ["2026-09", "NFEs"]


def test_meses_que_faltam_e_limite_proporcional(tmp_path):
    from datetime import date
    assert [p[0].month for p in mei.periodos(tmp_path, CTX, date(2026, 4, 1))] == [1, 2, 3]
    mei.salvar(tmp_path, CTX, "2026-02", {"saidas": 1.0, "entradas": 0, "qtd_saidas": 1, "qtd_entradas": 0, "sem_movimento": False, "itens": []})
    assert [p[0].month for p in mei.periodos(tmp_path, CTX, date(2026, 4, 1))] == [1, 3]
    assert len(mei.periodos(tmp_path, CTX, date(2026, 4, 1), refazer_ano=True)) == 3
    assert mei.periodos(tmp_path, CTX, date(2026, 1, 1)) == []
    assert arquivos.limite_mei(2026, None) == 81000.0
    assert arquivos.limite_mei(2026, "2026-03-10") == 67500.0  # março a dezembro: 10 x 6.750
    assert arquivos.limite_mei(2026, "2010-05-14") == 81000.0


def test_historicos_mei_para_o_painel(tmp_path):
    """O que já está salvo no PC vai para o painel: um item por empresa/ano, sem a tabela bruta."""
    for mes, saidas in (("2026-08", 1000.0), ("2026-09", 2500.5)):
        mei.salvar(tmp_path, CTX, mes,
                                        {"saidas": saidas, "entradas": 300.0, "cartao": {"qtd": 2, "valor": 90.0},
                                         "qtd_saidas": 1, "qtd_entradas": 1,
                                         "sem_movimento": False, "linhas": [["NFEs", "1"]], "inicio_atividade": "2026-03-10"})
    (h,) = mei.historicos_portal(tmp_path)
    assert h["ie"] == IE_EMPRESA and h["org_id"] == CTX.contexto_id and h["inicio_atividade"] == "2026-03-10"
    assert sorted(h["meses"]) == ["2026-08", "2026-09"] and h["meses"]["2026-09"]["saidas"] == 2500.5
    assert all("linhas" not in m for m in h["meses"].values())
    assert list(mei.historicos_portal(tmp_path / "vazio")) == []


def test_pasta_por_escritorio_e_historico_mei_dentro_dela(tmp_path):
    import json
    destino = arquivos.destino_do_escritorio(tmp_path, "Contábil Sousa / Filial", True)
    assert destino == str(tmp_path / "Contábil Sousa Filial")  # caractere proibido no Windows sai
    assert arquivos.destino_do_escritorio(tmp_path, "Contábil Sousa", False) == str(tmp_path)  # computador: como antes
    assert arquivos.destino_do_escritorio(tmp_path, "", True) == str(tmp_path)  # portal antigo sem o escritório
    for raiz in (tmp_path, tmp_path / "Contábil Sousa"):  # MEI salvo antes (sem escritório) e depois (com)
        pasta = raiz / arquivos.PASTA_BAIXADOS / "5-Joao" / "Dossiê MEI"
        pasta.mkdir(parents=True)
        (pasta / "Faturamento MEI 2026.json").write_text(json.dumps(
            {"empresa": {"ie": "16" + str(len(str(raiz))).zfill(7), "nome": "Joao"}, "meses": {"2026-01": {"saidas": 1}}}),
            encoding="utf-8")
    assert list(mei.historicos_portal(tmp_path)) == []  # dados sem identidade não são reenviados


def _paginas(arquivo: Path) -> int:
    from pypdf import PdfReader
    return len(PdfReader(str(arquivo)).pages)


@pytest.mark.usefixtures("agrupado_nfe_atf_ligado")  # PO-78-23: ramo condicional
def test_pdf_do_atf_nfe_reunida_cte_individual_e_nfce_sem_pdf(pasta_validada):
    """NF-e do ATF: os DANFEs vão num PDF só ("NF-e Saida - parte 1 de 1.pdf"); nota cancelada fica de fora;
    CT-e segue com um DACTE por chave; NFC-e não ganha PDF; rodar de novo não refaz nada."""
    import xml_completo as xc
    cancelada = xc.chave("55", 2)
    pacote = _zip({"1.xml": xc.nfe("55", 1), "2.xml": xc.nfe("55", 2), "5.xml": xc.nfe("55", 5),
                   "c.xml": evento(EMPRESA, cancelada), "3.xml": xc.nfe("65", 3), "4.xml": xc.cte(4)})
    alvo = arquivos.Alvo(IE_EMPRESA, EMPRESA, ["nfe_saida", "nfce", "cte_rem"])
    por, _, conferir = arquivos.distribuir_por_empresa([("Dados.zip", pacote)], [alvo])
    assert conferir == [("Dados.zip", pacote)]

    r = arquivos.salvar_originais(por[(IE_EMPRESA, "nfe_saida")], pasta_validada, alvo, "nfe_saida", "2026-11")
    pdfs = Path(r["pasta"]) / arquivos.PASTA_PDF
    unico = pdfs / "NF-e Saida - parte 1 de 1.pdf"
    assert r["pdfs"] == 1 and unico.read_bytes().startswith(b"%PDF") and _paginas(unico) == 2  # notas 1 e 5
    assert {p.name for p in pdfs.iterdir()} == {unico.name}  # o registro fica fora da entrega (RV78-08)
    assert (pdfs.parent / arquivos.PASTA_ESTADO / arquivos.CONJUNTO_PDF).is_file()
    antes = unico.read_bytes()
    assert arquivos.salvar_originais(por[(IE_EMPRESA, "nfe_saida")], pasta_validada, alvo, "nfe_saida", "2026-11")["pdfs"] == 0
    assert unico.read_bytes() == antes
    assert not (Path(r["pasta"]) / arquivos.AVISO_DO_SISTEMA).exists()  # nada chegou depois

    r = arquivos.salvar_originais(por[(IE_EMPRESA, "cte_rem")], pasta_validada, alvo, "cte_rem", "2026-11")
    pdfs = Path(r["pasta"]) / arquivos.PASTA_PDF
    assert r["pdfs"] == 1 and {p.name for p in pdfs.iterdir()} == {f"{xc.chave('57', 4)}.pdf"}
    assert arquivos.salvar_originais(por[(IE_EMPRESA, "cte_rem")], pasta_validada, alvo, "cte_rem", "2026-11")["pdfs"] == 0

    r = arquivos.salvar_originais(por[(IE_EMPRESA, "nfce")], pasta_validada, alvo, "nfce", "2026-11")
    assert r["notas"] == 1 and r["pdfs"] == 0 and not (Path(r["pasta"]) / arquivos.PASTA_PDF).exists()


@pytest.fixture
def pdf_de_uma_pagina(monkeypatch):
    """DANFE de teste de uma página (o desenho do DANFE tem teste próprio): isola a regra de agrupamento."""
    import pdf_fiscal
    from pypdf import PdfWriter
    def gerar(xml, modelo=None, rodape=""):
        saida = io.BytesIO()
        escritor = PdfWriter()
        escritor.add_blank_page(100, 100)
        escritor.write(saida)
        return saida.getvalue()
    monkeypatch.setattr(pdf_fiscal, "gerar", gerar)


def _salvar_nfes(pasta_validada, numeros, extra=()):
    alvo = arquivos.Alvo(IE_EMPRESA, EMPRESA, ["nfe_saida"])
    brutos = [(f"{n}.xml", nfe(EMPRESA, OUTRA, n, ie_emit=IE_EMPRESA)) for n in numeros]
    return arquivos.salvar_originais(brutos + list(extra), pasta_validada, alvo, "nfe_saida", "2026-11")


@pytest.mark.usefixtures("agrupado_nfe_atf_ligado")  # PO-78-23: ramo condicional
def test_pdf_do_atf_a_cada_50_notas_um_novo_arquivo(pasta_validada, pdf_de_uma_pagina):
    r = _salvar_nfes(pasta_validada, range(1, 102))  # 101 notas: 50 + 50 + 1
    pdfs = Path(r["pasta"]) / arquivos.PASTA_PDF
    nomes = [f"NF-e Saida - parte {i} de 3.pdf" for i in (1, 2, 3)]
    assert r["notas"] == 101 and r["pdfs"] == 3
    assert sorted(p.name for p in pdfs.iterdir() if p.suffix == ".pdf") == nomes
    assert [_paginas(pdfs / n) for n in nomes] == [50, 50, 1]


@pytest.mark.usefixtures("agrupado_nfe_atf_ligado")  # PO-78-23: ramo condicional
def test_pdf_do_atf_nota_que_chega_depois_refaz_o_conjunto_e_vai_para_o_aviso(pasta_validada, pdf_de_uma_pagina, monkeypatch):
    monkeypatch.setattr(arquivos, "NOTAS_POR_PDF", 3)
    r = _salvar_nfes(pasta_validada, [1, 2, 3])
    pdfs = Path(r["pasta"]) / arquivos.PASTA_PDF
    solto = pdfs / f"{chave(EMPRESA, numero=1)}.pdf"  # PDF avulso de antes desta regra: o conjunto o substitui
    solto.write_bytes(b"%PDF-antigo")
    assert sorted(p.name for p in pdfs.glob("*.pdf")) == sorted([solto.name, "NF-e Saida - parte 1 de 1.pdf"])
    r = _salvar_nfes(pasta_validada, [1, 2, 3, 4, 5])  # as notas 4 e 5 chegam depois
    pdfs = Path(r["pasta"]) / arquivos.PASTA_PDF
    assert r["pdfs"] == 2 and sorted(p.name for p in pdfs.glob("*.pdf")) == ["NF-e Saida - parte 1 de 2.pdf", "NF-e Saida - parte 2 de 2.pdf"]
    assert [_paginas(pdfs / f"NF-e Saida - parte {i} de 2.pdf") for i in (1, 2)] == [3, 2]
    aviso = (Path(r["pasta"]) / arquivos.AVISO_DO_SISTEMA).read_text(encoding="utf-8-sig")
    assert "chegaram depois" in aviso
    assert chave(EMPRESA, numero=4) in aviso and chave(EMPRESA, numero=5) in aviso
    assert all(chave(EMPRESA, numero=n) not in aviso for n in (1, 2, 3))
    # repetir não refaz nem mexe no aviso
    antes = {p.name: p.read_bytes() for p in Path(r["pasta"]).rglob("*") if p.is_file()}
    assert _salvar_nfes(pasta_validada, [1, 2, 3, 4, 5])["pdfs"] == 0
    assert {p.name: p.read_bytes() for p in Path(r["pasta"]).rglob("*") if p.is_file()} == antes
    # o ZIP/XML original continua como veio
    assert len(list(Path(r["pasta_zip"]).glob("NF-e Saida 2026-11*.xml"))) == 5


@pytest.mark.usefixtures("agrupado_nfe_atf_ligado")  # PO-78-23: ramo condicional
def test_pdf_do_atf_cancelamento_encolhe_o_conjunto_sem_deixar_arquivo_velho(pasta_validada, pdf_de_uma_pagina, monkeypatch):
    monkeypatch.setattr(arquivos, "NOTAS_POR_PDF", 2)
    r = _salvar_nfes(pasta_validada, [1, 2, 3])
    pdfs = Path(r["pasta"]) / arquivos.PASTA_PDF
    assert sorted(p.name for p in pdfs.glob("*.pdf")) == ["NF-e Saida - parte 1 de 2.pdf", "NF-e Saida - parte 2 de 2.pdf"]
    r = _salvar_nfes(pasta_validada, [1, 2, 3], extra=[("c.xml", evento(EMPRESA, chave(EMPRESA, numero=3)))])
    pdfs = Path(r["pasta"]) / arquivos.PASTA_PDF
    assert sorted(p.name for p in pdfs.glob("*.pdf")) == ["NF-e Saida - parte 1 de 1.pdf"]
    assert _paginas(pdfs / "NF-e Saida - parte 1 de 1.pdf") == 2


def _aviso(r) -> str:
    return (Path(r["pasta"]) / arquivos.AVISO_DO_SISTEMA).read_text(encoding="utf-8-sig")


@pytest.mark.usefixtures("agrupado_nfe_atf_ligado")  # PO-78-23: ramo condicional
def test_pdf_do_atf_queda_na_gravacao_do_aviso_nao_o_perde_na_reexecucao(pasta_validada, pdf_de_uma_pagina, monkeypatch):
    _salvar_nfes(pasta_validada, [1, 2, 3])
    original = arquivos.publicar_arquivo

    def cai_no_registro(caminho, escrever):
        if caminho.name == arquivos.AVISO_DO_SISTEMA:
            raise OSError("queda simulada")
        return original(caminho, escrever)

    monkeypatch.setattr(arquivos, "publicar_arquivo", cai_no_registro)
    with pytest.raises(OSError):
        _salvar_nfes(pasta_validada, [1, 2, 3, 4, 5])
    monkeypatch.setattr(arquivos, "publicar_arquivo", original)
    r = _salvar_nfes(pasta_validada, [1, 2, 3, 4, 5])  # reexecução depois da queda
    assert chave(EMPRESA, numero=4) in _aviso(r) and chave(EMPRESA, numero=5) in _aviso(r)
    assert _paginas(Path(r["pasta"]) / arquivos.PASTA_PDF / "NF-e Saida - parte 1 de 1.pdf") == 5


@pytest.mark.usefixtures("agrupado_nfe_atf_ligado")  # PO-78-23: ramo condicional
@pytest.mark.parametrize("conteudo", ["[]", "null", "lixo{", "", '{"chaves": 1}', '{"chaves": [], "sem_pdf": [], "depois": [{"chave": "x"}]}', None])
def test_pdf_do_atf_registro_ilegivel_ou_apagado_nao_quebra_nem_apaga_o_aviso(pasta_validada, pdf_de_uma_pagina, conteudo):
    r = _salvar_nfes(pasta_validada, [1, 2])
    _salvar_nfes(pasta_validada, [1, 2, 3])
    aviso = _aviso(r := _salvar_nfes(pasta_validada, [1, 2, 3]))
    assert chave(EMPRESA, numero=3) in aviso
    registro = Path(r["pasta"]) / arquivos.PASTA_ESTADO / arquivos.CONJUNTO_PDF
    if conteudo is None:
        registro.unlink()
    else:
        registro.write_text(conteudo, encoding="utf-8")
    r = _salvar_nfes(pasta_validada, [1, 2, 3, 4])  # não levanta e o aviso que já existia continua lá
    assert chave(EMPRESA, numero=3) in _aviso(r)
    r = _salvar_nfes(pasta_validada, [1, 2, 3, 4, 5])  # e o histórico dele sobrevive à próxima reescrita
    assert chave(EMPRESA, numero=3) in _aviso(r) and chave(EMPRESA, numero=5) in _aviso(r)  # o registro voltou a valer
    assert _paginas(Path(r["pasta"]) / arquivos.PASTA_PDF / "NF-e Saida - parte 1 de 1.pdf") == 5


@pytest.mark.usefixtures("agrupado_nfe_atf_ligado")  # PO-78-23: ramo condicional
def test_pdf_do_atf_pdf_ou_aviso_apagado_volta_na_proxima_execucao(pasta_validada, pdf_de_uma_pagina):
    _salvar_nfes(pasta_validada, [1, 2])
    r = _salvar_nfes(pasta_validada, [1, 2, 3])
    pdf = Path(r["pasta"]) / arquivos.PASTA_PDF / "NF-e Saida - parte 1 de 1.pdf"
    pdf.unlink()
    assert _salvar_nfes(pasta_validada, [1, 2, 3])["pdfs"] == 1 and _paginas(pdf) == 3
    (Path(r["pasta"]) / arquivos.AVISO_DO_SISTEMA).unlink()
    assert chave(EMPRESA, numero=3) in _aviso(_salvar_nfes(pasta_validada, [1, 2, 3]))


@pytest.mark.usefixtures("agrupado_nfe_atf_ligado")  # PO-78-23: ramo condicional
def test_pdf_do_atf_nota_tardia_cancelada_sai_do_aviso_e_todas_canceladas_limpa_o_conjunto(pasta_validada, pdf_de_uma_pagina):
    _salvar_nfes(pasta_validada, [1, 2])
    r = _salvar_nfes(pasta_validada, [1, 2, 3])
    assert chave(EMPRESA, numero=3) in _aviso(r)
    cancela = lambda n: ("c%d.xml" % n, evento(EMPRESA, chave(EMPRESA, numero=n)))
    r = _salvar_nfes(pasta_validada, [1, 2, 3], extra=[cancela(3)])
    assert not (Path(r["pasta"]) / arquivos.AVISO_DO_SISTEMA).exists()  # o aviso não cita mais a nota cancelada
    assert _paginas(Path(r["pasta"]) / arquivos.PASTA_PDF / "NF-e Saida - parte 1 de 1.pdf") == 2
    r = _salvar_nfes(pasta_validada, [1, 2, 3], extra=[cancela(1), cancela(2), cancela(3)])
    assert r["notas"] == 0 and not list((Path(r["pasta"]) / arquivos.PASTA_PDF).glob("*"))  # nenhum PDF de nota cancelada


@pytest.mark.usefixtures("agrupado_nfe_atf_ligado")  # PO-78-23: ramo condicional
def test_pdf_do_atf_sem_biblioteca_nao_apaga_o_conjunto_existente(pasta_validada, pdf_de_uma_pagina, monkeypatch):
    import pdf_fiscal
    r = _salvar_nfes(pasta_validada, [1, 2])
    pdfs = Path(r["pasta"]) / arquivos.PASTA_PDF
    unico = pdfs / "NF-e Saida - parte 1 de 1.pdf"
    antes = unico.read_bytes()
    monkeypatch.setattr(pdf_fiscal, "gerar", lambda *a, **k: None)
    r = _salvar_nfes(pasta_validada, [1, 2, 3])  # o total muda e a pasta é renomeada com o conteúdo dentro
    assert r["pdfs"] == 0 and r["notas"] == 3
    pdfs = Path(r["pasta"]) / arquivos.PASTA_PDF
    assert (pdfs / unico.name).read_bytes() == antes and [p.name for p in pdfs.glob("*.pdf")] == [unico.name]


@pytest.mark.usefixtures("agrupado_nfe_atf_ligado")  # PO-78-23: ramo condicional
def test_pdf_do_atf_nota_sem_pdf_vai_para_o_aviso_e_e_tentada_de_novo(pasta_validada, monkeypatch):
    import pdf_fiscal
    from pypdf import PdfWriter
    def gerar(xml, modelo=None, rodape=""):
        if chave(EMPRESA, numero=2).encode() in xml:
            return None  # o desenho desta nota falha
        saida = io.BytesIO()
        escritor = PdfWriter()
        escritor.add_blank_page(100, 100)
        escritor.write(saida)
        return saida.getvalue()
    monkeypatch.setattr(pdf_fiscal, "gerar", gerar)
    r = _salvar_nfes(pasta_validada, [1, 2, 3])
    pdfs = Path(r["pasta"]) / arquivos.PASTA_PDF
    assert _paginas(pdfs / "NF-e Saida - parte 1 de 1.pdf") == 2 and r["notas"] == 3  # o total ainda conta as 3
    antes = {p.name: p.read_bytes() for p in pdfs.iterdir()}
    assert _salvar_nfes(pasta_validada, [1, 2, 3])["pdfs"] == 0  # a falha repetida não refaz o conjunto
    assert {p.name: p.read_bytes() for p in pdfs.iterdir()} == antes
    aviso = (Path(r["pasta"]) / arquivos.AVISO_DO_SISTEMA).read_text(encoding="utf-8-sig")
    assert "Não foi possível gerar o PDF" in aviso and chave(EMPRESA, numero=2) in aviso
    (Path(r["pasta"]) / arquivos.AVISO_DO_SISTEMA).unlink()
    assert chave(EMPRESA, numero=2) in _aviso(_salvar_nfes(pasta_validada, [1, 2, 3]))  # aviso só de falha também volta
    monkeypatch.setattr(pdf_fiscal, "gerar", lambda *a, **k: (lambda w, b: (w.add_blank_page(9, 9), w.write(b), b.getvalue())[2])(PdfWriter(), io.BytesIO()))
    r = _salvar_nfes(pasta_validada, [1, 2, 3])  # volta a funcionar: o conjunto fecha com as 3 e o aviso some
    assert _paginas(Path(r["pasta"]) / arquivos.PASTA_PDF / "NF-e Saida - parte 1 de 1.pdf") == 3
    assert not (Path(r["pasta"]) / arquivos.AVISO_DO_SISTEMA).exists()


def test_sem_pdf_quando_desligado(pasta_validada, monkeypatch):
    import xml_completo as xc
    monkeypatch.setattr(arquivos, "GERAR_PDF", False)
    r = arquivos.salvar_originais([("a.xml", xc.nfe("55", 1))], pasta_validada, arquivos.Alvo(IE_EMPRESA, EMPRESA, ["nfe_saida"]), "nfe_saida", "2026-11")
    assert r["pdfs"] == 0 and not (Path(r["pasta"]) / arquivos.PASTA_PDF).exists()


def test_cte_com_nfe_transportada_continua_sendo_cte():
    import xml_completo as xc
    info = arquivos.ler_xml(xc.cte(4))
    assert info and info.modelo == "57" and info.chave == xc.chave("57", 4) and info.valor == 80.0


def test_danfe_com_rodape_da_lotivisse():
    import pdf_fiscal
    import xml_completo as xc
    pdf = pdf_fiscal.gerar(xc.nfe("55", 1), rodape=pdf_fiscal.RODAPE_MONITOR)
    sem = pdf_fiscal.gerar(xc.nfe("55", 1), rodape="")
    assert pdf.startswith(b"%PDF") and len(pdf) > len(sem)  # o rodapé (texto e símbolo) entra no PDF
    assert pdf_fiscal.simbolo_png().startswith(b"\x89PNG")


def test_zip_legado_truncado_nao_impede_os_totais_dos_validos(pasta_validada):
    """Revisão do PR 63 (P1): um ZIP antigo truncado na competência não pode derrubar a recomposição dos totais."""
    valido = _zip({"a.xml": nfe(EMPRESA, OUTRA, 1, ie_emit=IE_EMPRESA, valor=10)})
    truncado = _zip({"b.xml": nfe(EMPRESA, OUTRA, 2, ie_emit=IE_EMPRESA, valor=99)})[:60]
    mes = pasta_validada / "112026"
    antiga = mes / "NF-e Saida - R$ 99,00"
    antiga.mkdir(parents=True)
    (antiga / "NF-e Saida 2026-11.zip").write_bytes(truncado)
    r = arquivos.salvar_originais([("novo.zip", valido)], pasta_validada, ALVO_SAIDA, "nfe_saida", "2026-11")
    assert (r["notas"], r["valor"]) == (1, 10.0) and r["novos"] == 1
    assert r["ilegiveis"] == ["NF-e Saida 2026-11.zip"]  # sinaliza: a competência não está conciliada
    guardados = {a.name: a.read_bytes() for a in mes.iterdir() if a.is_file()}
    assert guardados == {"NF-e Saida 2026-11.zip": truncado, "NF-e Saida 2026-11 (2).zip": valido}  # original preservado
    # reprocessar não duplica nem perde nada e continua sinalizando
    r2 = arquivos.salvar_originais([("novo.zip", valido)], pasta_validada, ALVO_SAIDA, "nfe_saida", "2026-11")
    assert (r2["repetidos"], r2["notas"], r2["valor"], r2["ilegiveis"]) == (1, 1, 10.0, ["NF-e Saida 2026-11.zip"])
    assert {a.name: a.read_bytes() for a in mes.iterdir() if a.is_file()} == guardados


def test_zip_com_item_corrompido_fica_inteiro_para_conferencia(pasta_validada):
    """Um ZIP com CRC errado não entra pela metade no total: fica intacto e é sinalizado; os outros contam."""
    valido = _zip({"a.xml": nfe(EMPRESA, OUTRA, 1, ie_emit=IE_EMPRESA, valor=10)})
    dados = bytearray(_zip({"b.xml": nfe(EMPRESA, OUTRA, 2, ie_emit=IE_EMPRESA, valor=99),
                            "c.xml": nfe(EMPRESA, OUTRA, 3, ie_emit=IE_EMPRESA, valor=5)}))
    i = dados.find(b"<nNF>2</nNF>")  # estraga o conteúdo do item b.xml (o CRC deixa de bater)
    dados[i + 5] = ord("7")
    r = arquivos.salvar_originais([("x.zip", valido), ("y.zip", bytes(dados))], pasta_validada, ALVO_SAIDA,
                                  "nfe_saida", "2026-11")
    assert (r["novos"], r["notas"], r["valor"], r["ilegiveis"]) == (2, 1, 10.0, ["NF-e Saida 2026-11 (2).zip"])
    assert (pasta_validada / "112026" / "NF-e Saida 2026-11 (2).zip").read_bytes() == bytes(dados)


class DriveFalso:
    """rclone de mentira: "gdrive:RPA/<caminho>" é uma pasta local. falhar = conjunto de comandos que falham."""

    def __init__(self, pasta: Path):
        self.pasta, self.falhar, self.chamadas = pasta, set(), []

    def _local(self, caminho: str) -> Path:
        return self.pasta / caminho.split(":", 1)[1].split("/", 1)[1]

    def __call__(self, *args):
        import hashlib
        import json
        import subprocess
        self.chamadas.append(args)
        ok = lambda saida="": subprocess.CompletedProcess(args, 0, saida, "")
        if args[0] in self.falhar:
            return subprocess.CompletedProcess(args, 1, "", "Failed: googleapi: Error 503: Backend Error")
        if args[0] == "lsjson":
            arq = self._local(args[-1])
            if not arq.is_file():
                return subprocess.CompletedProcess(args, 3, "", "error listing: directory not found")
            return ok(json.dumps([{"Name": arq.name, "Size": arq.stat().st_size,
                                   "Hashes": {"md5": hashlib.md5(arq.read_bytes()).hexdigest()}}]))
        if args[0] == "moveto":
            de, para = self._local(args[1]), self._local(args[2])
            para.parent.mkdir(parents=True, exist_ok=True)
            de.rename(para)
        elif args[0] == "copyto":
            para = self._local(args[2])
            para.parent.mkdir(parents=True, exist_ok=True)
            para.write_bytes(Path(args[1]).read_bytes())
        elif args[0] == "deletefile":
            self._local(args[1]).unlink()
        return ok()


def _cenario_drive(tmp_path, monkeypatch):
    import mover_zips_antigos as m
    raiz, nuvem = tmp_path / "local", tmp_path / "nuvem"
    drive = DriveFalso(nuvem)
    monkeypatch.setattr(m, "_rclone", drive)
    org = "00000000-0000-4000-8000-000000000001"
    monkeypatch.setattr(m.suspensos_banco, "ativo_agora", lambda id_, config: id_ == org)
    rel = Path(m.PASTA_CONTEXTOS) / "portal" / f"org_{org}" / "sefaz_pb" / "015-Padaria" / "112026"
    antiga = rel / "NF-e Saida - R$ 10,00" / "NF-e Saida 2026-11.zip"
    nova = rel / "NF-e Saida 2026-11.zip"
    dados = _zip({"a.xml": nfe(EMPRESA, OUTRA, 1, ie_emit=IE_EMPRESA, valor=10)})
    for base in (raiz, nuvem):  # o Drive tem a cópia do layout antigo
        (base / antiga).parent.mkdir(parents=True)
        (base / antiga).write_bytes(dados)
    return m, raiz, nuvem, drive, antiga, nova, dados


def test_migracao_drive_respeita_suspensao_na_partida_e_na_retomada(tmp_path, monkeypatch):
    m, raiz, nuvem, drive, antiga, nova, dados = _cenario_drive(tmp_path, monkeypatch)
    args = [str(raiz), "--mover", "--drive", "gdrive:RPA"]
    with monkeypatch.context() as mp:
        mp.setattr(m.suspensos_banco, "ativo_agora", lambda *_: False)
        assert m.main(args) == 1 and (raiz / antiga).exists()
    drive.falhar = {"moveto", "copyto"}
    assert m.main(args) == 1 and (raiz / nova).exists()
    drive.falhar.clear()
    monkeypatch.setattr(m.suspensos_banco, "ativo_agora", lambda *_: False)
    assert m.main(args) == 1
    assert (nuvem / antiga).read_bytes() == dados and not (nuvem / nova).exists()


def test_migracao_drive_falha_fica_pendente_e_retoma(tmp_path, monkeypatch, capsys):
    """Revisão do PR 63 (P2): falha remota depois do movimento local não pode terminar com código zero nem
    perder a pendência; a próxima execução retoma e confere o destino antes de apagar a origem."""
    m, raiz, nuvem, drive, antiga, nova, dados = _cenario_drive(tmp_path, monkeypatch)
    drive.falhar = {"moveto", "copyto"}
    assert m.main([str(raiz), "--mover", "--drive", "gdrive:RPA"]) == 1
    assert (raiz / nova).read_bytes() == dados and not (raiz / antiga).exists()  # local já movido
    assert (nuvem / antiga).exists() and not (nuvem / nova).exists()  # Drive não mudou
    pend = json.loads((raiz.parent / m.PENDENCIAS).read_text())
    assert pend == [{"origem": antiga.as_posix(), "destino": nova.as_posix(), "md5": hashlib.md5(dados).hexdigest()}]
    assert not list(raiz.rglob("*.json")) and not list(nuvem.rglob("*.json"))  # a anotação não vai para o Drive
    assert "pendente" in capsys.readouterr().out

    drive.falhar = set()  # o Drive voltou: o caminho original local já não existe, mas a pendência basta
    assert m.main([str(raiz), "--mover", "--drive", "gdrive:RPA"]) == 0
    assert (nuvem / nova).read_bytes() == dados and not (nuvem / antiga).exists()
    assert not (raiz.parent / m.PENDENCIAS).exists()

    drive.chamadas.clear()  # idempotente: rodar de novo não mexe em nada
    assert m.main([str(raiz), "--mover", "--drive", "gdrive:RPA"]) == 0
    assert drive.chamadas == [] and (nuvem / nova).read_bytes() == dados


def test_migracao_drive_falha_na_consulta_e_na_remocao(tmp_path, monkeypatch):
    m, raiz, nuvem, drive, antiga, nova, dados = _cenario_drive(tmp_path, monkeypatch)
    drive.falhar = {"deletefile"}
    (nuvem / nova).write_bytes(dados)  # envio automático já mandou o novo; falta só apagar o antigo
    assert m.main([str(raiz), "--mover", "--drive", "gdrive:RPA"]) == 1
    assert (nuvem / antiga).exists() and (raiz.parent / m.PENDENCIAS).exists()
    drive.falhar = {"lsjson"}  # sem acesso: continua pendente
    assert m.main([str(raiz), "--mover", "--drive", "gdrive:RPA"]) == 1
    drive.falhar = set()
    assert m.main([str(raiz), "--mover", "--drive", "gdrive:RPA"]) == 0
    assert not (nuvem / antiga).exists() and (nuvem / nova).read_bytes() == dados


def test_migracao_drive_fora_da_janela_envia_o_local(tmp_path, monkeypatch):
    m, raiz, nuvem, drive, antiga, nova, dados = _cenario_drive(tmp_path, monkeypatch)
    (nuvem / antiga).unlink()  # o Drive não tem nem o antigo nem o novo
    assert m.main([str(raiz), "--mover", "--drive", "gdrive:RPA"]) == 0
    assert (nuvem / nova).read_bytes() == dados and any(c[0] == "copyto" for c in drive.chamadas)


def test_migracao_drive_nao_apaga_duplicata_sem_conferir_o_destino(tmp_path, monkeypatch):
    m, raiz, nuvem, drive, antiga, nova, dados = _cenario_drive(tmp_path, monkeypatch)
    (raiz / nova).write_bytes(dados)  # no servidor já há igual na competência: a antiga é cópia repetida
    (nuvem / nova).write_bytes(dados[:-1] + bytes([dados[-1] ^ 1]))  # mesmo tamanho, conteúdo diferente
    # Sem MD5 no destino o comando também não pode declarar sucesso e apagar a origem boa.
    estado = m.estado_remoto
    with monkeypatch.context() as mp:
        mp.setattr(m, "estado_remoto", lambda caminho: {"md5": "", "tamanho": len(dados)}
                   if caminho.endswith(nova.as_posix()) else estado(caminho))
        assert m.main([str(raiz), "--mover", "--drive", "gdrive:RPA"]) == 1
        assert (nuvem / antiga).read_bytes() == dados
    assert m.main([str(raiz), "--mover", "--drive", "gdrive:RPA"]) == 1
    assert (nuvem / antiga).read_bytes() == dados  # não apagou a única cópia boa do Drive
    assert not any(c[0] == "deletefile" for c in drive.chamadas)
    (nuvem / nova).unlink()  # conferido à mão: o destino errado saiu; a retomada leva a cópia boa para lá
    assert m.main([str(raiz), "--mover", "--drive", "gdrive:RPA"]) == 0
    assert (nuvem / nova).read_bytes() == dados and not (nuvem / antiga).exists()


def test_migracao_sem_drive_avisa_pendencias(tmp_path, monkeypatch, capsys):
    m, raiz, nuvem, drive, antiga, nova, dados = _cenario_drive(tmp_path, monkeypatch)
    drive.falhar = {"moveto", "copyto"}
    assert m.main([str(raiz), "--mover", "--drive", "gdrive:RPA"]) == 1
    capsys.readouterr()
    assert m.main([str(raiz)]) == 1 and "--mover --drive" in capsys.readouterr().out
