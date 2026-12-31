"""Leitura do PDF "Imprimir DANFE NFC-e" da SEFAZ-RN e XML de importação, com texto e dados fictícios no leiaute
real (descrição longa quebrada em três linhas e pagamentos numerados, como nas notas 2574 e 2583 do RN)."""
import xml.etree.ElementTree as ET

import pytest

import nfce_rn_consulta as rn
import nfce_xml_importacao as xi
from test_nfce import CNPJ, _modelo_xml, chave

NS = "{http://www.portalfiscal.inf.br/nfe}"


def _texto(ch: str) -> str:
    return f"""GOVERNO DO ESTADO DO RIO GRANDE DO NORTE
DANFE NFC-e - Documento Auxiliar da Nota Fiscal do Consumidor Eletrônica
NÚMERO: 2574 SÉRIE: 001
Emitente:
RAZÃO SOCIAL: LOJA EXEMPLO - ME
CNPJ: 11.222.333/0001-81
IE: 20.000.000-0
ENDEREÇO: RUA EXEMPLO, 10, CENTRO, NATAL, RN, 59000-000
Destinatário:
NOME: CLIENTE EXEMPLO
CPF: 111.222.333-96
ENDEREÇO: RUA DOIS, 20, CENTRO, NATAL, RN, 59000-000
Item Código Descrição CFOP NCM CST/CSOSN Qtde Un Vl. unid. Bc Icms Alíquota Icms Vl. total
1 5078 VALV L200 TRITON/PAJERO FULL 3.216V 4M41 ADM 5102 84099914 102 8 UND 40,00 0,00 0,00 0,00 320,00
2 5079 VALV L200 TRITON/PAJERO FULL 3.216V 4M41 ESC 5102 84099914 102 8 UND 54,00 0,00 0,00 0,00 432,00
3 5080 RETENTOR VALV L200 TRITON/PAJERO FULL 3.216V
4M41
5102 84879000 102 16 UND 8,00 0,00 0,00 0,00 128,00
4 5082 CABECOTE MT PAJERO FULL 3.2 16V 4M41 5102 84099951 102 1 UND 3.960,00 0,00 0,00 0,00 3.960,00
 Valor Total BC ICMS (R$) R$ 0,00
 Valor Total ICMS (R$) R$ 0,00
 Valor Total BC ST (R$) R$ 0,00
 Valor Total ICMS ST (R$) R$ 0,00
 Valor Descontos (R$) R$ 40,00
 Valor Total da Nota (R$) R$ 4.800,00
 Forma Pagamento - 1 Cartão de Crédito R$ 4.000,00
 - 2 Não catalogado R$ 800,00
 Valor Pago (R$) R$ 4.800,00
CHAVE DE ACESSO NFCe
{ch}
Data de Emissão: 06/11/2026 17:25:07
Data de Autorização: 06/11/2026 17:25:07
Protocolo: 224260408348833
Situação: Autorizada
"""


def test_pdf_com_descricao_quebrada_e_dois_pagamentos(monkeypatch):
    ch = chave(2574)
    monkeypatch.setattr(rn, "texto_do_pdf", lambda pdf: _texto(ch))
    d = rn.ler_pdf(b"")
    assert d["chave"] == ch and d["conferencia"] == [] and d["nao_lidas"] == []
    assert [(i["codigo"], i["ncm"], i["valor_total"]) for i in d["itens"]] == [
        ("5078", "84099914", 320.0), ("5079", "84099914", 432.0), ("5080", "84879000", 128.0), ("5082", "84099951", 3960.0)]
    assert d["itens"][2]["descricao"] == "RETENTOR VALV L200 TRITON/PAJERO FULL 3.216V 4M41"
    assert d["pagamentos"] == [{"forma": "Cartão de Crédito", "valor": 4000.0}, {"forma": "Não catalogado", "valor": 800.0}]
    assert d["destinatario"]["cpf_cnpj"] == "11122233396"


def test_contas_que_nao_fecham_aparecem_na_conferencia(monkeypatch):
    texto = _texto(chave(2574)).replace("5 CABECOTE", "5 CABECOTE").replace("3.960,00 0,00 0,00 0,00 3.960,00", "3.960,00 0,00 0,00 0,00 3.832,00")
    monkeypatch.setattr(rn, "texto_do_pdf", lambda pdf: texto)
    assert any("não fecham" in c for c in rn.ler_pdf(b"")["conferencia"])


def test_xml_de_importacao_sem_assinatura_com_desconto_rateado(monkeypatch):
    monkeypatch.setattr(rn, "texto_do_pdf", lambda pdf: _texto(chave(2574)))
    d = rn.ler_pdf(b"")
    modelo = xi.modelo_emitente(_modelo_xml())
    xml, avisos = xi.montar_xml(d, modelo)
    raiz = ET.fromstring(xml)
    assert "consulta publica da SEFAZ-RN. Nao e o XML autorizado" in raiz.findtext(f".//{NS}infCpl"), "sem a hora: reler não pode criar versão nova"
    assert raiz.find(f".//{{http://www.w3.org/2000/09/xmldsig#}}Signature") is None
    assert raiz.findtext(f".//{NS}verAplic") == "LOTIVISSE-CONSULTA" and "ARQUIVO DE IMPORTACAO" in raiz.findtext(f".//{NS}infCpl")
    descontos = [float(x.text) for x in raiz.iter(f"{NS}vDesc")][:-1]  # o último é o total
    assert round(sum(descontos), 2) == 40.0 and raiz.findtext(f".//{NS}vNF") == "4800.00"
    assert [p.findtext(f"{NS}tPag") for p in raiz.iter(f"{NS}detPag")] == ["03", "18"]
    assert raiz.findtext(f".//{NS}dest/{NS}CPF") == "11122233396" and raiz.findtext(f".//{NS}emit/{NS}CNPJ") == CNPJ
    assert any("rateado" in a for a in avisos)
    with pytest.raises(ValueError):
        xi.montar_xml({**d, "chave": d["chave"].replace(CNPJ, "99999999000191")}, modelo)


def test_danfce_de_bobina(monkeypatch):
    pytest.importorskip("fpdf")
    pytest.importorskip("qrcode")
    pytest.importorskip("pypdf")
    monkeypatch.setattr(rn, "texto_do_pdf", lambda pdf: _texto(chave(2574)))
    pdf = rn.danfce_bobina(rn.ler_pdf(b""))
    assert pdf[:5] == b"%PDF-"
