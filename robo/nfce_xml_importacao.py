"""XML de IMPORTAÇÃO da NFC-e para o sistema contábil, montado com os dados da consulta pública da SEFAZ-RN.

Não é o XML autorizado: esse é assinado pelo emitente na venda e só ele (ou o sistema emissor) tem. Este arquivo
leva para a escrituração, em lote, as informações verdadeiras da nota no leiaute que a Domínio importa (nfeProc
4.00), e se identifica como cópia de importação:

- sem <Signature> (nenhum validador o confunde com o original);
- protNFe com a chave, o protocolo, a data e a situação lidos da SEFAZ, sem o digVal (não conhecido);
  verAplic = "LOTIVISSE-CONSULTA";
- infCpl avisando que os dados vieram da consulta pública e que não é o XML autorizado.

De onde vem cada dado:
- da nota (PDF "Imprimir DANFE NFC-e" da SEFAZ-RN, nfce_rn_consulta.ler_pdf): chave, número, série, emissão,
  destinatário, itens (código, descrição, CFOP, NCM, CST/CSOSN, quantidade, unidade, valores, ICMS), totais,
  pagamentos, protocolo e situação;
- da chave: cUF, AAMM, CNPJ, modelo, série, número, tpEmis, cNF e cDV;
- de um XML verdadeiro do MESMO emitente (modelo_emitente): o grupo <emit> inteiro, natOp, idDest, cMunFG, tpImp,
  indFinal, indPres, indIntermed, procEmi, verProc e a origem da mercadoria (orig) mais usada;
- calculado: o desconto da nota rateado entre os itens pelo valor (a SEFAZ só mostra o total), com o centavo
  que sobrar no último item; o troco, quando os pagamentos passam do valor da nota.

O que a SEFAZ não mostra fica de fora (tributos aproximados vTotTrib, informações complementares originais, GTIN:
vai "SEM GTIN"). Cada suposição feita fica em `avisos`.
"""
from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from collections import Counter
from datetime import datetime

NS = "http://www.portalfiscal.inf.br/nfe"
ET.register_namespace("", NS)
URL_QR_RN = "https://nfce.sefaz.rn.gov.br/consultarNFCe.aspx"
URL_CHAVE_RN = "www.set.rn.gov.br/nfce/consulta"
VER_APLIC = "LOTIVISSE-CONSULTA"

# formas de pagamento como a SEFAZ-RN escreve -> tPag (NT 2020.006). "Não catalogado" é o que a página mostra
# para os códigos novos (16 a 20, 90, 91): sai o código que o emitente usa no XML de referência, ou 99 (Outros).
TPAG = {"dinheiro": "01", "cheque": "02", "cartão de crédito": "03", "cartao de credito": "03",
        "cartão de débito": "04", "cartao de debito": "04", "crédito loja": "05", "credito loja": "05",
        "vale alimentação": "10", "vale refeição": "11", "vale presente": "12", "vale combustível": "13",
        "boleto bancário": "15", "boleto bancario": "15", "depósito bancário": "16", "deposito bancario": "16",
        "pix": "17", "pagamento instantâneo (pix)": "17", "transferência bancária, carteira digital": "18",
        "programa de fidelidade": "19", "sem pagamento": "90", "outros": "99"}
CODIGOS_NOVOS = {"16", "17", "18", "19", "20", "90", "91"}
SITUACAO_CSTAT = {"autorizada": ("100", "Autorizado o uso da NF-e"), "cancelada": ("101", "Cancelamento de NF-e homologado")}


def _q(tag: str) -> str:
    return f"{{{NS}}}{tag}"


def _sub(pai, tag: str, texto=None):
    e = ET.SubElement(pai, _q(tag))
    if texto is not None:
        e.text = str(texto)
    return e


def _v(n, casas: int = 2) -> str:
    return f"{(n or 0):.{casas}f}"


def _data_iso(texto: str) -> str:
    """'12/11/2026 13:46:08' -> '2026-11-12T13:46:08-03:00' (RN não tem horário de verão)."""
    m = re.search(r"(\d{2})/(\d{2})/(\d{4})\s+(\d{2}):(\d{2}):?(\d{2})?", texto or "")
    if not m:
        return ""
    d, mes, a, h, mi, s = m.groups()
    return f"{a}-{mes}-{d}T{h}:{mi}:{s or '00'}-03:00"


# ====================================================================== modelo do emitente
def modelo_emitente(xml_ref: bytes) -> dict:
    """Campos fixos do emitente tirados de um XML autorizado dele (qualquer NFC-e recente)."""
    raiz = ET.fromstring(xml_ref)
    inf = raiz.find(f".//{_q('infNFe')}")
    if inf is None:
        raise ValueError("o XML de referência não é uma NF-e/NFC-e")
    ide = inf.find(_q("ide"))
    pega = lambda t: (ide.findtext(_q(t)) or "").strip()  # noqa: E731
    origens = Counter(o.text for o in inf.iter(_q("orig")) if o.text)
    tpags = [t.text for t in inf.iter(_q("tPag")) if t.text in CODIGOS_NOVOS]
    return {
        "cnpj": (inf.findtext(f"{_q('emit')}/{_q('CNPJ')}") or "").strip(),
        "emit": ET.tostring(inf.find(_q("emit")), encoding="unicode"),
        "natOp": pega("natOp"), "idDest": pega("idDest") or "1", "cMunFG": pega("cMunFG"),
        "tpImp": pega("tpImp") or "4", "indFinal": pega("indFinal") or "1", "indPres": pega("indPres") or "1",
        "indIntermed": pega("indIntermed"), "procEmi": pega("procEmi") or "0", "verProc": pega("verProc"),
        "orig": origens.most_common(1)[0][0] if origens else "0",
        "tpag_nao_catalogado": tpags[0] if len(set(tpags)) == 1 else "",
    }


# ====================================================================== nota
def _icms(imposto, item: dict, orig: str, avisos: list[str]) -> None:
    cst = item.get("cst_csosn") or ""
    grupo = _sub(imposto, "ICMS")
    if cst in ("102", "103", "300", "400"):
        g = _sub(grupo, "ICMSSN102"); _sub(g, "orig", orig); _sub(g, "CSOSN", cst)
    elif cst == "500":
        g = _sub(grupo, "ICMSSN500"); _sub(g, "orig", orig); _sub(g, "CSOSN", cst)
    elif cst == "900":
        g = _sub(grupo, "ICMSSN900"); _sub(g, "orig", orig); _sub(g, "CSOSN", cst)
        if item.get("bc_icms"):
            _sub(g, "modBC", "3"); _sub(g, "vBC", _v(item["bc_icms"]))
            _sub(g, "pICMS", _v(item.get("aliquota_icms"), 4)); _sub(g, "vICMS", _v(item.get("valor_icms")))
    elif cst == "00":
        g = _sub(grupo, "ICMS00"); _sub(g, "orig", orig); _sub(g, "CST", cst); _sub(g, "modBC", "3")
        _sub(g, "vBC", _v(item.get("bc_icms"))); _sub(g, "pICMS", _v(item.get("aliquota_icms"), 4))
        _sub(g, "vICMS", _v(item.get("valor_icms")))
    elif cst in ("40", "41", "50"):
        g = _sub(grupo, "ICMS40"); _sub(g, "orig", orig); _sub(g, "CST", cst)
    elif cst == "60":
        g = _sub(grupo, "ICMS60"); _sub(g, "orig", orig); _sub(g, "CST", cst)
    else:
        g = _sub(grupo, "ICMS90"); _sub(g, "orig", orig); _sub(g, "CST", (cst or "90")[-2:])
        avisos.append(f"item {item['item']}: CST/CSOSN {cst or '?'} levado no grupo ICMS90, só com orig e CST")


def _ratear(total: float, valores: list[float]) -> list[float]:
    base = sum(valores)
    if not total or not base:
        return [0.0] * len(valores)
    partes = [round(total * v / base, 2) for v in valores]
    partes[-1] = round(partes[-1] + round(total - sum(partes), 2), 2)
    return partes


def montar_xml(d: dict, modelo: dict, cstat: str = "", consultado_em: datetime | None = None) -> tuple[bytes, list[str]]:
    """(XML de importação, avisos). `d` é o que nfce_rn_consulta.ler_pdf devolve."""
    avisos: list[str] = []
    ch = d["chave"]
    if len(ch) != 44:
        raise ValueError("sem a chave de acesso")
    if modelo.get("cnpj") and modelo["cnpj"] != ch[6:20]:
        raise ValueError(f"o XML de referência é do CNPJ {modelo['cnpj']}, a nota é do {ch[6:20]}")

    nfe_proc = ET.Element(_q("nfeProc"), {"versao": "4.00"})
    nfe = _sub(nfe_proc, "NFe")
    inf = _sub(nfe, "infNFe")
    inf.set("Id", f"NFe{ch}")
    inf.set("versao", "4.00")

    ide = _sub(inf, "ide")
    for tag, val in (("cUF", ch[:2]), ("cNF", ch[35:43]), ("natOp", modelo["natOp"] or "VENDA"), ("mod", "65"),
                     ("serie", str(int(ch[22:25]))), ("nNF", str(int(ch[25:34]))), ("dhEmi", _data_iso(d["emissao"])),
                     ("tpNF", "1"), ("idDest", modelo["idDest"]), ("cMunFG", modelo["cMunFG"]),
                     ("tpImp", modelo["tpImp"]), ("tpEmis", ch[34]), ("cDV", ch[43]), ("tpAmb", "1"),
                     ("finNFe", "1"), ("indFinal", modelo["indFinal"]), ("indPres", modelo["indPres"])):
        _sub(ide, tag, val)
    if modelo.get("indIntermed"):
        _sub(ide, "indIntermed", modelo["indIntermed"])
    _sub(ide, "procEmi", modelo["procEmi"])
    _sub(ide, "verProc", modelo["verProc"] or VER_APLIC)
    if not modelo["natOp"]:
        avisos.append("natOp não veio no XML de referência: usado VENDA")

    emit = ET.fromstring(modelo["emit"])
    inf.append(emit)

    dest_d = d.get("destinatario") or {}
    doc = re.sub(r"\D", "", dest_d.get("cpf_cnpj") or "")
    if doc:
        dest = _sub(inf, "dest")
        _sub(dest, "CPF" if len(doc) == 11 else "CNPJ", doc)
        if dest_d.get("nome"):
            _sub(dest, "xNome", dest_d["nome"][:60])
        _sub(dest, "indIEDest", "9")
        if dest_d.get("endereco"):
            avisos.append("endereço do consumidor não levado (a SEFAZ mostra numa linha só)")

    itens = d["itens"]
    descontos = _ratear(d.get("descontos") or 0, [i["valor_total"] or 0 for i in itens])
    if (d.get("descontos") or 0) and len(itens) > 1:
        avisos.append(f"desconto de R$ {d['descontos']:.2f} rateado entre os itens pelo valor")
    for n, (it, desc) in enumerate(zip(itens, descontos), 1):
        det = _sub(inf, "det")
        det.set("nItem", str(n))
        prod = _sub(det, "prod")
        q = it["quantidade"] or 0
        vprod = it["valor_total"] or 0
        vun = it["valor_unitario"] if it["valor_unitario"] is not None else (vprod / q if q else 0)
        for tag, val in (("cProd", it["codigo"]), ("cEAN", "SEM GTIN"), ("xProd", it["descricao"][:120]),
                         ("NCM", it["ncm"] if re.fullmatch(r"\d{8}", it.get("ncm") or "") else "00000000"),
                         ("CFOP", it["cfop"]), ("uCom", it["unidade"]), ("qCom", _v(q, 4)), ("vUnCom", _v(vun, 10)),
                         ("vProd", _v(vprod)), ("cEANTrib", "SEM GTIN"), ("uTrib", it["unidade"]), ("qTrib", _v(q, 4)),
                         ("vUnTrib", _v(vun, 10))):
            _sub(prod, tag, val)
        if desc:
            _sub(prod, "vDesc", _v(desc))
        _sub(prod, "indTot", "1")
        if not re.fullmatch(r"\d{8}", it.get("ncm") or ""):
            avisos.append(f"item {n}: NCM '{it.get('ncm')}' não é válido; levado 00000000")
        _icms(_sub(det, "imposto"), it, modelo["orig"], avisos)

    vprod_total = round(sum(i["valor_total"] or 0 for i in itens), 2)
    vdesc = round(d.get("descontos") or 0, 2)
    vnf = d.get("valor_nota") if d.get("valor_nota") is not None else round(vprod_total - vdesc, 2)
    tot = _sub(_sub(inf, "total"), "ICMSTot")
    for tag, val in (("vBC", d.get("bc_icms")), ("vICMS", d.get("icms")), ("vICMSDeson", 0), ("vFCP", 0),
                     ("vBCST", d.get("bc_st")), ("vST", d.get("icms_st")), ("vFCPST", 0), ("vFCPSTRet", 0),
                     ("vProd", vprod_total), ("vFrete", 0), ("vSeg", 0), ("vDesc", vdesc), ("vII", 0), ("vIPI", 0),
                     ("vIPIDevol", 0), ("vPIS", 0), ("vCOFINS", 0), ("vOutro", 0), ("vNF", vnf)):
        _sub(tot, tag, _v(val))

    _sub(_sub(inf, "transp"), "modFrete", "9")

    pag = _sub(inf, "pag")
    pagos = d.get("pagamentos") or [{"forma": "Outros", "valor": vnf}]
    for p in pagos:
        forma = (p.get("forma") or "").strip()
        codigo = TPAG.get(forma.lower())
        if not codigo and forma.lower().startswith("não catalogado"):
            codigo = modelo.get("tpag_nao_catalogado") or "99"
            avisos.append(f"pagamento '{forma}' levado com tPag {codigo}"
                          + (" (o que o emitente usa no XML de referência)" if codigo != "99" else ""))
        elif not codigo:
            codigo = "99"
            avisos.append(f"pagamento '{forma}' sem código conhecido: tPag 99 (Outros)")
        det_pag = _sub(pag, "detPag")
        _sub(det_pag, "tPag", codigo)
        if codigo == "99":
            _sub(det_pag, "xPag", forma[:60] or "Outros")
        _sub(det_pag, "vPag", _v(p.get("valor") if p.get("valor") is not None else vnf))
    troco = round(sum((p.get("valor") or 0) for p in pagos) - vnf, 2)
    if troco > 0:
        _sub(pag, "vTroco", _v(troco))

    quando = (consultado_em or datetime.now()).strftime("%d/%m/%Y %H:%M")
    _sub(_sub(inf, "infAdic"), "infCpl",
         f"ARQUIVO DE IMPORTACAO: dados da NFC-e obtidos na consulta publica da SEFAZ-RN em {quando}. "
         "Nao e o XML autorizado da NFC-e (sem assinatura digital).")

    supl = _sub(nfe, "infNFeSupl")
    _sub(supl, "qrCode", f"{URL_QR_RN}?p={ch}|3|1")
    _sub(supl, "urlChave", URL_CHAVE_RN)

    sit = (d.get("situacao") or "").lower()
    cs, motivo = SITUACAO_CSTAT.get(sit, ("", ""))
    cs = cstat or cs
    if cstat and cstat in ("100", "101", "150", "151", "155"):
        motivo = {"100": "Autorizado o uso da NF-e", "150": "Autorizado o uso da NF-e, autorizacao fora de prazo"}.get(
            cstat, "Cancelamento de NF-e homologado")
    if not cs:
        avisos.append(f"situação '{d.get('situacao')}' sem cStat conhecido")
    prot = _sub(nfe_proc, "protNFe")
    prot.set("versao", "4.00")
    ip = _sub(prot, "infProt")
    for tag, val in (("tpAmb", "1"), ("verAplic", VER_APLIC), ("chNFe", ch), ("dhRecbto", _data_iso(d["autorizacao"])),
                     ("nProt", d.get("protocolo", "")), ("cStat", cs), ("xMotivo", motivo)):
        _sub(ip, tag, val)

    xml = b'<?xml version="1.0" encoding="UTF-8"?>' + ET.tostring(nfe_proc, encoding="utf-8", xml_declaration=False)
    return xml, avisos
