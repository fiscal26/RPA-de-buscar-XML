"""NFC-e do RN pela consulta pública da SEFAZ-RN: lê o PDF "Imprimir DANFE NFC-e" e desenha o DANFC-e de bobina.

O PDF da consulta por chave (portalDFE/NFCe/ConsultaNFCe.aspx, botão "Imprimir DANFE NFC-e") é o mais completo
que a SEFAZ-RN mostra sem o XML: por item, código, descrição, CFOP, NCM, CST/CSOSN, quantidade, unidade, valor
unitário, BC, alíquota e valor do ICMS e valor total; os totais; as formas de pagamento; o destinatário; a chave,
as datas, o protocolo e a situação.

O DANFC-e de bobina (80 mm) é montado só com esses dados. O que a SEFAZ não mostra (troco, tributos aproximados
da Lei 12.741, informações complementares) fica de fora, e o rodapé diz que o documento foi reproduzido da
consulta pública e não substitui o XML. O QR Code é o da versão 3 (só a chave), que abre a consulta da SEFAZ-RN.
"""
from __future__ import annotations

import base64
import html
import io
import re
import time
from datetime import datetime
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urljoin

URL_QR_RN = "https://nfce.sefaz.rn.gov.br/consultarNFCe.aspx"
URL_CHAVE_RN = "www.set.rn.gov.br/nfce/consulta"  # tabela da ENCAT, "consulta chave - QR Code 2.0"

_NUM = r"-?[\d.]+,\d{1,4}|-?\d+"
_ITEM = re.compile(
    rf"^\s*(?P<item>\d+)\s+(?P<codigo>\S+)\s+(?P<descricao>.+?)\s+(?P<cfop>\d{{4}})\s+(?P<ncm>\d{{8}}|\d{{2}}|-)\s+"
    rf"(?P<cst>\d{{2,4}})\s+(?P<qtde>{_NUM})\s+(?P<un>\S+)\s+(?P<vunit>{_NUM})\s+(?P<bc>{_NUM})\s+"
    rf"(?P<aliq>{_NUM})\s+(?P<icms>{_NUM})\s+(?P<total>{_NUM})\s*$")
# descrição longa: a SEFAZ quebra a linha do item (nº, código e começo da descrição / resto / CFOP e valores)
_CABECA = re.compile(r"^\s*(?P<item>\d+)\s+(?P<codigo>\S+)\s+(?P<descricao>.+?)\s*$")
_CAUDA = re.compile(
    rf"^\s*(?P<resto>.*?)\s*(?P<cfop>\d{{4}})\s+(?P<ncm>\d{{8}}|\d{{2}}|-)\s+"
    rf"(?P<cst>\d{{2,4}})\s+(?P<qtde>{_NUM})\s+(?P<un>\S+)\s+(?P<vunit>{_NUM})\s+(?P<bc>{_NUM})\s+"
    rf"(?P<aliq>{_NUM})\s+(?P<icms>{_NUM})\s+(?P<total>{_NUM})\s*$")
_PAG = re.compile(r"^\s*(?:-\s*\d+\s*[-–]?\s*)?(?P<forma>.*?)\s*(?:R\$\s*)?(?P<valor>" + _NUM + r")?\s*$")


def valor(t: str) -> float | None:
    t = (t or "").replace("R$", "").strip()
    if not t:
        return None
    try:
        return round(float(t.replace(".", "").replace(",", ".")) if "," in t else float(t), 4)
    except ValueError:
        return None


def texto_do_pdf(pdf: bytes) -> str:
    from pypdf import PdfReader
    leitor = PdfReader(io.BytesIO(pdf))
    return "\n".join(p.extract_text() or "" for p in leitor.pages)


def _campo(texto: str, rotulo: str) -> str:
    m = re.search(rf"^\s*{rotulo}\s*:?\s*(.*)$", texto, re.M | re.I)
    return m.group(1).strip() if m else ""


def ler_pdf(pdf: bytes) -> dict:
    """Os dados do PDF da SEFAZ-RN. 'nao_lidas' traz as linhas da tabela de itens que não foram entendidas."""
    texto = texto_do_pdf(pdf)
    linhas = [l.rstrip() for l in texto.splitlines()]
    num = re.search(r"N[ÚU]MERO:\s*(\d+)\s*S[ÉE]RIE:\s*(\d+)", texto, re.I)
    chave = re.search(r"(?<!\d)(\d{44})(?!\d)", texto)

    # blocos: emitente, destinatário, itens, totais
    def bloco(inicio: str, fim: str) -> list[str]:
        dentro, saida = False, []
        for l in linhas:
            if not dentro and re.match(rf"^\s*{inicio}", l, re.I):
                dentro = True
                continue
            if dentro and re.match(rf"^\s*{fim}", l, re.I):
                break
            if dentro and l.strip():
                saida.append(l.strip())
        return saida

    emit = "\n".join(bloco("Emitente:", "Destinat"))
    dest = "\n".join(bloco("Destinat[áa]rio:", "Item\\s+C[óo]digo"))
    itens, nao_lidas = [], []
    def fechar(cab: dict, c: dict) -> dict:
        return {"item": int(cab["item"]), "codigo": cab["codigo"], "descricao": re.sub(r"\s+", " ", cab["descricao"]).strip(),
                "cfop": c["cfop"], "ncm": c["ncm"], "cst_csosn": c["cst"], "quantidade": valor(c["qtde"]),
                "unidade": c["un"], "valor_unitario": valor(c["vunit"]), "bc_icms": valor(c["bc"]),
                "aliquota_icms": valor(c["aliq"]), "valor_icms": valor(c["icms"]), "valor_total": valor(c["total"])}

    pendente: dict | None = None  # item cuja linha veio quebrada, esperando o CFOP e os valores
    for l in bloco("Item\\s+C[óo]digo", "Valor Total BC ICMS|CHAVE DE ACESSO"):
        m = _ITEM.match(l)
        cab = _CABECA.match(l)
        novo_item = cab and int(cab["item"]) == len(itens) + 1 + (1 if pendente else 0)
        if m and int(m["item"]) == len(itens) + 1 and not pendente:
            itens.append(fechar(m.groupdict(), m.groupdict()))
            continue
        cauda = _CAUDA.match(l)
        if pendente and cauda:
            pendente["descricao"] += " " + cauda["resto"]
            itens.append(fechar(pendente, cauda.groupdict()))
            pendente = None
        elif not pendente and novo_item and not re.search(rf"{_NUM}\s*$", l.split(cab["codigo"], 1)[1]):
            pendente = cab.groupdict()
        elif pendente:
            pendente["descricao"] += " " + l.strip()
        elif itens and not re.search(r"\d+,\d{2}\s*$", l):
            itens[-1]["descricao"] += " " + l.strip()  # resto da descrição depois da linha completa
        else:
            nao_lidas.append(l)
    if pendente:
        nao_lidas.append(f"item {pendente['item']} sem CFOP e valores: {pendente['descricao']}")

    def total(rotulo: str) -> float | None:
        m = re.search(rf"{rotulo}\s*\(R\$\)\s*R?\$?\s*({_NUM})", texto, re.I)
        return valor(m.group(1)) if m else None

    # formas de pagamento: da linha "Forma Pagamento" até a chave, menos a linha "Valor Pago". Com mais de uma,
    # a SEFAZ numera ("- 1 Cartão de Crédito R$ 1.397,98", "- 2 Não catalogado R$ 82,02").
    pagamentos = []
    m = re.search(r"Forma Pagamento(.*?)(?:CHAVE DE ACESSO|$)", texto, re.S | re.I)
    if m:
        for parte in m.group(1).splitlines():
            parte = parte.strip()
            if not parte or re.match(r"Valor Pago", parte, re.I):
                continue
            v = _PAG.match(parte)
            forma = (v["forma"] if v else parte).strip(" -")
            if forma:
                pagamentos.append({"forma": forma, "valor": valor(v["valor"]) if v and v["valor"] else None})
    if len(pagamentos) == 1 and pagamentos[0]["valor"] is None:
        pagamentos[0]["valor"] = total("Valor Pago")

    dados = {
        "chave": chave.group(1) if chave else "",
        "numero": num.group(1) if num else "",
        "serie": num.group(2) if num else "",
        "emitente": {
            "razao_social": _campo(emit, "RAZ[ÃA]O SOCIAL"),
            "nome_fantasia": _campo(emit, "NOME FANTASIA"),
            "cnpj": re.sub(r"\D", "", _campo(emit, "CNPJ").split("|")[0]),
            "ie": re.sub(r"\D", "", _campo(emit, "IE") or (emit.split("IE:")[1] if "IE:" in emit else "")),
            "endereco": _campo(emit, "ENDERE[ÇC]O"),
        },
        "destinatario": {
            "nome": _campo(dest, "NOME"),
            "cpf_cnpj": re.sub(r"\D", "", _campo(dest, "CPF") or _campo(dest, "CNPJ")),
            "endereco": _campo(dest, "ENDERE[ÇC]O"),
        },
        "itens": itens,
        "bc_icms": total("Valor Total BC ICMS"),
        "icms": total("Valor Total ICMS"),
        "bc_st": total("Valor Total BC ST"),
        "icms_st": total("Valor Total ICMS ST"),
        "descontos": total("Valor Descontos"),
        "valor_nota": total("Valor Total da Nota"),
        "valor_pago": total("Valor Pago"),
        "pagamentos": pagamentos,
        "emissao": _campo(texto, "Data de Emiss[ãa]o"),
        "autorizacao": _campo(texto, "Data de Autoriza[çc][ãa]o"),
        "protocolo": re.sub(r"\D", "", _campo(texto, "Protocolo")),
        "situacao": _campo(texto, "Situa[çc][ãa]o"),
        "nao_lidas": nao_lidas,
    }
    dados["conferencia"] = conferir(dados)
    return dados


def conferir(d: dict) -> list[str]:
    """Contas que precisam fechar; cada problema vira uma linha (vazio = tudo certo)."""
    avisos = []
    if len(d.get("chave", "")) != 44:
        avisos.append("chave não encontrada no PDF")
    if not d["itens"]:
        avisos.append("nenhum item lido")
    soma = round(sum(i["valor_total"] or 0 for i in d["itens"]), 2)
    desc = d.get("descontos") or 0
    if d.get("valor_nota") is not None and abs(soma - desc - d["valor_nota"]) > 0.01:
        avisos.append(f"itens R$ {soma:.2f} - descontos R$ {desc:.2f} não fecham com o total R$ {d['valor_nota']:.2f}")
    pagos = [p["valor"] for p in d["pagamentos"] if p["valor"] is not None]
    if pagos and d.get("valor_pago") is not None and abs(round(sum(pagos), 2) - d["valor_pago"]) > 0.01 \
            and len(pagos) > 1:
        avisos.append(f"formas de pagamento somam R$ {sum(pagos):.2f}, valor pago R$ {d['valor_pago']:.2f}")
    if d.get("nao_lidas"):
        avisos.append(f"{len(d['nao_lidas'])} linha(s) da tabela de itens não lidas")
    return avisos


# ====================================================================== DANFC-e de bobina
def _moeda(v: float | None, casas: int = 2) -> str:
    if v is None:
        return ""
    s = f"{v:,.{casas}f}"
    return s.replace(",", "X").replace(".", ",").replace("X", ".")


def _qtde(v: float | None) -> str:
    if v is None:
        return ""
    return _moeda(v, 4).rstrip("0").rstrip(",") if v != int(v) else str(int(v))


def _doc(n: str) -> str:
    n = re.sub(r"\D", "", n or "")
    if len(n) == 14:
        return f"{n[:2]}.{n[2:5]}.{n[5:8]}/{n[8:12]}-{n[12:]}"
    if len(n) == 11:
        return f"{n[:3]}.{n[3:6]}.{n[6:9]}-{n[9:]}"
    return n


def danfce_bobina(d: dict, consultado_em: datetime | None = None) -> bytes:
    """PDF de 80 mm no leiaute do DANFC-e (Manual do DANFE NFC-e), com os dados lidos da consulta pública."""
    import qrcode
    from fpdf import FPDF

    largura, margem = 80, 4
    util = largura - 2 * margem
    pdf = FPDF(unit="mm", format=(largura, 1000))
    pdf.set_auto_page_break(False)
    pdf.set_margins(margem, 4, margem)
    pdf.add_page()

    def fonte(tam: float, estilo: str = "") -> None:
        pdf.set_font("Helvetica", estilo, tam)

    def linha_txt(texto: str, tam: float = 7, estilo: str = "", alinh: str = "C", alt: float = 3.2) -> None:
        fonte(tam, estilo)
        pdf.multi_cell(util, alt, texto, align=alinh, new_x="LMARGIN", new_y="NEXT")

    def tracejado() -> None:
        y = pdf.get_y() + 1
        pdf.set_dash_pattern(dash=0.8, gap=0.6)
        pdf.line(margem, y, largura - margem, y)
        pdf.set_dash_pattern()
        pdf.set_y(y + 1.5)

    e = d["emitente"]
    # Divisão I: emitente
    linha_txt(e["razao_social"] or e["nome_fantasia"], 8, "B")
    linha_txt(f"CNPJ: {_doc(e['cnpj'])}  IE: {e['ie']}")
    linha_txt(e["endereco"])
    tracejado()
    # Divisão II: identificação do DANFE
    linha_txt("Documento Auxiliar da Nota Fiscal de Consumidor Eletrônica", 7, "B")
    linha_txt("Não permite aproveitamento de crédito de ICMS", 6.5)
    tracejado()
    # Divisão III: itens
    fonte(6, "B")
    col = [10, 31, 8, 7, 8, 8]  # código, descrição, qtde, un, vl unit, vl total (somam 72)
    for w, t, a in zip(col, ("Código", "Descrição", "Qtde", "UN", "Vl Unit", "Vl Total"), "LLRCRR"):
        pdf.cell(w, 3, t, align=a)
    pdf.ln(3.2)
    fonte(6)
    for i in d["itens"]:
        y0 = pdf.get_y()
        pdf.set_xy(margem + col[0], y0)
        pdf.multi_cell(col[1], 2.8, i["descricao"], align="L", new_x="LMARGIN", new_y="NEXT")
        y_fim = pdf.get_y()
        pdf.set_xy(margem, y0)
        pdf.cell(col[0], 2.8, i["codigo"][:9])
        pdf.set_x(margem + col[0] + col[1])
        pdf.cell(col[2], 2.8, _qtde(i["quantidade"]), align="R")
        pdf.cell(col[3], 2.8, i["unidade"][:4], align="C")
        pdf.cell(col[4], 2.8, _moeda(i["valor_unitario"]), align="R")
        pdf.cell(col[5], 2.8, _moeda(i["valor_total"]), align="R")
        pdf.set_y(max(y_fim, y0 + 2.8) + 0.6)
    tracejado()

    # Divisão IV: totais
    def par(rot: str, v: str, tam: float = 7, estilo: str = "") -> None:
        fonte(tam, estilo)
        pdf.cell(util * 0.6, 3.6, rot)
        pdf.cell(util * 0.4, 3.6, v, align="R", new_x="LMARGIN", new_y="NEXT")

    soma = sum(i["valor_total"] or 0 for i in d["itens"])
    par("Qtde total de itens", str(len(d["itens"])))
    par("Valor Total R$", _moeda(soma))
    if d.get("descontos"):
        par("Desconto R$", _moeda(d["descontos"]))
    par("Valor a Pagar R$", _moeda(d.get("valor_nota") if d.get("valor_nota") is not None else d.get("valor_pago")),
        8.5, "B")
    par("FORMA PAGAMENTO", "VALOR PAGO R$", 6.5, "B")
    for p in d["pagamentos"]:
        par(p["forma"].upper(), _moeda(p["valor"]), 6.5)
    tracejado()

    # Divisão V/VI: consulta e chave
    linha_txt("Consulte pela Chave de Acesso em:", 7, "B")
    linha_txt(URL_CHAVE_RN, 6.5)
    ch = d["chave"]
    linha_txt(" ".join(ch[i:i + 4] for i in range(0, 44, 4)), 6.5)
    tracejado()

    # Divisão VII: consumidor
    dest = d["destinatario"]
    if dest.get("cpf_cnpj") or dest.get("nome"):
        rot = "CPF" if len(dest.get("cpf_cnpj", "")) == 11 else "CNPJ"
        linha_txt(f"CONSUMIDOR - {rot} {_doc(dest.get('cpf_cnpj', ''))} - {dest.get('nome', '')}".strip(" -"), 6.5)
        if dest.get("endereco"):
            linha_txt(dest["endereco"], 6.5)
    else:
        linha_txt("CONSUMIDOR NÃO IDENTIFICADO", 6.5)
    # Divisão VIII: identificação da NFC-e e protocolo
    linha_txt(f"NFC-e n. {int(d['numero'] or 0):09d} Série {d['serie']} {d.get('emissao', '')}", 7, "B")
    linha_txt(f"Protocolo de Autorização: {d.get('protocolo', '')}", 6.5)
    linha_txt(f"Data de Autorização: {d.get('autorizacao', '')}", 6.5)
    if d.get("situacao") and d["situacao"].lower() != "autorizada":
        linha_txt(f"SITUAÇÃO: {d['situacao'].upper()}", 9, "B")
    pdf.ln(1)

    # Divisão IX: QR Code (versão 3: só a chave)
    img = qrcode.make(f"{URL_QR_RN}?p={ch}|3|1", box_size=6, border=1)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    lado = 30
    pdf.image(buf, x=(largura - lado) / 2, y=pdf.get_y(), w=lado, h=lado)
    pdf.set_y(pdf.get_y() + lado + 1.5)
    tracejado()

    quando = (consultado_em or datetime.now()).strftime("%d/%m/%Y %H:%M")
    linha_txt(f"Reproduzido em {quando} a partir da consulta pública da NFC-e na SEFAZ-RN. "
              "Não é a via original do DANFC-e e não substitui o XML da NFC-e.", 5.5, "I")
    altura = pdf.get_y() + 4
    saida = pdf.output()
    return _cortar(bytes(saida), altura)


def _cortar(pdf: bytes, altura_mm: float) -> bytes:
    """Ajusta a altura da página (bobina) ao conteúdo."""
    from pypdf import PdfReader, PdfWriter
    leitor = PdfReader(io.BytesIO(pdf))
    pag = leitor.pages[0]
    topo = float(pag.mediabox.top)
    pag.mediabox.lower_left = (0, topo - altura_mm * 72 / 25.4)
    pag.cropbox.lower_left = pag.mediabox.lower_left
    escritor = PdfWriter()
    escritor.add_page(pag)
    out = io.BytesIO()
    escritor.write(out)
    return out.getvalue()


# ====================================================================== consulta por chave (captcha + Imprimir)
class _Formulario(HTMLParser):
    """Campos <input> do formulário, a ação dele, a imagem do captcha e os controles que imprimem o DANFE."""

    def __init__(self):
        super().__init__()
        self.campos: dict[str, str] = {}
        self.acao = ""
        self.imagem = ""
        self.imprimir: list[dict] = []  # botões, links e scripts com "Imprimir"
        self._link: dict | None = None

    def handle_starttag(self, tag, attrs):
        a = {k: html.unescape(v or "") for k, v in attrs}
        if tag == "form" and not self.acao:
            self.acao = a.get("action") or ""
        elif tag == "input" and a.get("name") and a.get("type", "text").lower() in ("hidden", "text"):
            self.campos[a["name"]] = a.get("value") or ""
        elif tag == "img" and a.get("id") == "img_captcha":
            self.imagem = a.get("src") or ""
        if tag in ("input", "button") and "imprimir" in (a.get("value", "") + a.get("id", "")).lower():
            self.imprimir.append({"tipo": tag, **a})
        elif tag == "a":
            self._link = {"tipo": "a", **a, "texto": ""}

    def handle_data(self, data):
        if self._link is not None:
            self._link["texto"] += data

    def handle_endtag(self, tag):
        if tag == "a" and self._link is not None:
            if "imprimir" in (self._link["texto"] + self._link.get("id", "")).lower():
                self.imprimir.append(self._link)
            self._link = None


DOISCAPTCHA = "https://2captcha.com"


class DoisCaptcha:
    """Resolve o captcha de imagem pelo 2Captcha (a chave da API fica no config.json do robô)."""

    def __init__(self, chave_api: str, dormir=time.sleep, http=None):
        import requests
        self.chave_api = chave_api
        self.dormir = dormir
        self.http = http or requests
        self.ultimo_id = ""
        self.gasto = 0

    def _chamar(self, pedir, rota: str, **k) -> dict:
        """O erro da biblioteca traz o endereço, com a chave da API, e iria para o registro e para a mensagem do portal."""
        try:
            return pedir(f"{DOISCAPTCHA}/{rota}", **k).json()
        except Exception as e:
            falha = type(e).__name__
        raise RuntimeError(f"sem contato com o 2Captcha ({falha})")

    def _consultar(self, timeout: int = 60, **params) -> dict:
        return self._chamar(self.http.get, "res.php", timeout=timeout, params={"key": self.chave_api, "json": 1, **params})

    def resolver(self, imagem: bytes, nome: str = "", numerico: bool = False) -> str:
        d = self._chamar(self.http.post, "in.php", timeout=60, data={
            "key": self.chave_api, "method": "base64", "body": base64.b64encode(imagem).decode(), "json": 1,
            "min_len": 4, "max_len": 6, "language": 2, "lang": "pt", "numeric": 1 if numerico else 0})
        if d.get("status") != 1:
            raise RuntimeError(f"2Captcha recusou o envio: {d.get('request')}")
        self.ultimo_id = d["request"]
        self.gasto += 1
        for _ in range(24):  # até ~2 minutos
            self.dormir(5)
            d = self._consultar(action="get", id=self.ultimo_id)
            if d.get("status") == 1:
                return str(d["request"]).strip()
            if d.get("request") != "CAPCHA_NOT_READY":
                raise RuntimeError(f"2Captcha: {d.get('request')}")
        raise RuntimeError("2Captcha não respondeu em 2 minutos")

    def saldo(self) -> float:
        """Saldo da conta do 2Captcha, em dólares (rota getbalance)."""
        d = self._consultar(timeout=30, action="getbalance")
        if d.get("status") != 1:
            raise RuntimeError(f"o 2Captcha recusou a chave da API ({d.get('request')}); confira a chave no config.json")
        return float(d["request"])

    def errou(self) -> None:
        if self.ultimo_id:
            try:
                self._consultar(timeout=30, action="reportbad", id=self.ultimo_id)
            except RuntimeError:
                pass


POR_CHAVE = "https://nfce.sefaz.rn.gov.br/portalDFE/NFCe/ConsultaNFCe.aspx"
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/124 Safari/537.36"


def _alvo_postback(controle: dict) -> str:
    js = controle.get("href", "") + " " + controle.get("onclick", "")
    m = re.search(r"""(?:__doPostBack\(|PostBackOptions\()\s*['"]([^'"]+)['"]""", js)
    return m.group(1) if m else ""


def baixar_pdf(s, r, pasta: Path | None, chave: str) -> tuple[bytes, str]:
    """Clica em "Imprimir DANFE NFC-e" na página do DANFE. (bytes do PDF ou b"", como foi)."""
    f = _Formulario()
    f.feed(r.text)
    if not f.imprimir:
        return b"", "a página do DANFE não tem o botão Imprimir"
    tentou = []
    for c in f.imprimir:
        dados = dict(f.campos)
        url = urljoin(r.url, f.acao or r.url)
        js = c.get("onclick", "") + " " + c.get("href", "")
        direto = re.search(r"""(?:window\.open|location(?:\.href)?\s*=)\s*\(?\s*['"]([^'"]+)['"]""", js)
        if direto:
            resp = s.get(urljoin(r.url, direto.group(1)), timeout=90)
            tentou.append(f"abriu {direto.group(1)[:60]}")
        elif c["tipo"] in ("input", "button") and c.get("name"):
            dados.update({c["name"]: c.get("value", ""), "__EVENTTARGET": "", "__EVENTARGUMENT": ""})
            resp = s.post(url, data=dados, timeout=90)
            tentou.append(f"botão {c['name']}")
        elif _alvo_postback(c):
            dados.update({"__EVENTTARGET": _alvo_postback(c), "__EVENTARGUMENT": ""})
            resp = s.post(url, data=dados, timeout=90)
            tentou.append(f"postback {_alvo_postback(c)}")
        elif c.get("href") and not c["href"].startswith("javascript"):
            resp = s.get(urljoin(r.url, c["href"]), timeout=90)
            tentou.append(f"link {c['href'][:60]}")
        else:
            continue
        if resp.content[:5] == b"%PDF-":
            return resp.content, " / ".join(tentou)
        if pasta:
            (pasta / f"{chave}_imprimir.html").write_bytes(resp.content)
    return b"", "o Imprimir não devolveu PDF (" + " / ".join(tentou) + ")"


def abrir_por_chave(chave: str, captcha, pasta: Path | None = None, tentativas: int = 3, sessao=None, avisar=print):
    """Consulta por chave + Imprimir. (html do DANFE, pdf da SEFAZ ou b"", situação).
    `captcha` tem resolver(imagem, nome, numerico) e errou(); `pasta` guarda as páginas inesperadas (diagnóstico)."""
    import requests
    s = sessao or requests.Session()
    s.headers["User-Agent"] = UA
    r = s.get(POR_CHAVE, timeout=60)
    for tentativa in range(1, tentativas + 1):
        f = _Formulario()
        f.feed(r.text)
        campo_chave = next((k for k in f.campos if k.endswith("txt_chave_acesso")), "")
        if not f.imagem or not campo_chave:
            if pasta:
                (pasta / f"{chave}_inesperada.html").write_text(r.text, encoding="utf-8")
            return "", b"", f"a consulta da SEFAZ mudou de tela (HTTP {r.status_code})"
        imagem = s.get(urljoin(r.url, f.imagem), timeout=60).content
        codigo = captcha.resolver(imagem, f"{chave[25:34].lstrip('0')}_{tentativa}", numerico=True)
        dados = dict(f.campos)
        dados.update({campo_chave: chave, "txt_cod_antirobo": codigo, "btn_consulta_resumida": "Consulta DANFE NFC-e",
                      "__EVENTTARGET": "", "__EVENTARGUMENT": "", "__LASTFOCUS": ""})
        r = s.post(urljoin(r.url, f.acao or POR_CHAVE), data=dados, timeout=60)
        if chave in re.sub(r"\D", "", re.sub(r"<input[^>]*>", "", r.text)) and "txt_cod_antirobo" not in r.text:
            pdf, como = baixar_pdf(s, r, pasta, chave)
            sit = "ok" if tentativa == 1 else f"ok na {tentativa}ª tentativa"
            return r.text, pdf, sit + (f"; PDF: {como}" if not pdf else "")
        captcha.errou()
        avisar(f"      código não aceito ({tentativa}/{tentativas})")
    if pasta:
        (pasta / f"{chave}_ultima.html").write_text(r.text, encoding="utf-8")
    return "", b"", "captcha não aceito"
