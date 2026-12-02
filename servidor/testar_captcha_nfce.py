"""Teste local: abre o DANFC-e da consulta pública da SEFAZ-RN passando o captcha de imagem.

Duas telas (vistas em 30/11/2026), escolhidas com --fonte:

chave (padrão) - a consulta por chave, portalDFE/NFCe/ConsultaNFCe.aspx: chave + captcha numérico de 6 dígitos,
  botão "Consulta DANFE NFC-e"; na página do DANFE, o botão "Imprimir DANFE NFC-e" baixa o PDF da SEFAZ, que traz
  por item código, CFOP, NCM, CST/CSOSN e ICMS. O script lê esse PDF (nfce_rn_consulta.py) e monta o DANFC-e de
  bobina (80 mm). Grava <chave>_sefaz.pdf (o original), <chave>_bobina.pdf e <chave>.json.
  Com --xml-referencia (um XML autorizado do mesmo emitente), monta também o XML de IMPORTAÇÃO de cada nota
  (nfce_xml_importacao.py: leiaute nfeProc, sem assinatura, marcado como cópia de importação) e, no fim, o pacote
  da competência para o sistema contábil: NFC-e <AAAA-MM> importacao.zip com todos os XML.

qrcode - a consulta pelo QR Code (só os dados resumidos, sem o PDF):
  1. GET https://nfce.sefaz.rn.gov.br/consultarNFCe.aspx?p=<chave>|3|1  (QR Code versão 3: só a chave)
     -> redireciona para portalDFE/NFCe/mDadosNFCe.aspx, que mostra a "Validação de Segurança";
  2. a imagem do captcha (JpegImage.aspx, 6 caracteres) sai na MESMA sessão (cookies);
  3. POST do formulário (campos ocultos do ASP.NET + txt_cod_antirobo + btnVerDanfe) para mDadosNFCeV2.aspx;
  4. a resposta é o DANFE NFC-e em HTML: emitente, destinatário, itens, totais, chave, protocolo e situação.

O captcha é resolvido pelo 2Captcha (--captcha 2captcha; a chave da API é lida da variável de ambiente
DOISCAPTCHA_CHAVE ou pedida na tela, nunca gravada) ou digitado por você (--captcha manual: o script abre a imagem
e pergunta; serve para testar o caminho sem gastar). Até 3 tentativas por nota; resposta errada é devolvida ao
2Captcha como incorreta.

Uso:
    py -m pip install requests pypdf fpdf2 qrcode
    py testar_captcha_nfce.py --captcha manual --chave 24261109415886000290650010000025661539189016
    py testar_captcha_nfce.py --captcha 2captcha --chaves servidor\\indice_nfce\\09415886000290_001.json --mes 11/2026

Grava em captcha_<data>/: <chave>.html (a página) e <chave>.json (os dados lidos), e um resumo.csv.
Uma nota a cada 5 segundos, no máximo 20 por rodada (--max).
"""
from __future__ import annotations

import argparse
import base64
import csv
import getpass
import html
import json
import os
import re
import sys
import tempfile
import time
import webbrowser
from datetime import datetime
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urljoin

import requests

AQUI = Path(__file__).resolve().parent
CONSULTA = "https://nfce.sefaz.rn.gov.br/consultarNFCe.aspx"
DOISCAPTCHA = "https://2captcha.com"
INTERVALO = 5


# --------------------------------------------------------------------- página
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


class _Spans(HTMLParser):
    """Texto de cada elemento com id (os <span id="lbl..."> da página do DANFE) e o texto do bloco do destinatário."""

    def __init__(self):
        super().__init__()
        self.textos: dict[str, str] = {}
        self._pilha: list[str | None] = []
        self._abertos: dict[str, list[str]] = {}

    def handle_starttag(self, tag, attrs):
        if tag in ("br", "img", "input", "meta", "link"):
            return
        i = dict(attrs).get("id")
        self._pilha.append(i)
        if i:
            self._abertos[i] = []

    def handle_endtag(self, tag):
        if tag in ("br", "img", "input", "meta", "link") or not self._pilha:
            return
        i = self._pilha.pop()
        if i and i in self._abertos:
            self.textos[i] = re.sub(r"\s+", " ", "".join(self._abertos.pop(i))).strip()

    def handle_data(self, data):
        for partes in self._abertos.values():
            partes.append(data)


def _valor(t: str) -> float | None:
    t = (t or "").replace("R$", "").strip()
    try:
        return round(float(t.replace(".", "").replace(",", ".")), 4)
    except ValueError:
        return None


def _depois(texto: str, rotulo: str) -> str:
    return texto.split(":", 1)[1].strip() if ":" in texto else texto.replace(rotulo, "").strip()


def ler_danfe(pagina: str) -> dict:
    """Os dados do DANFE NFC-e da página de consulta da SEFAZ-RN."""
    p = _Spans()
    p.feed(pagina)
    t = p.textos
    itens = []
    n = 0
    while f"tbItensList_lblTbItensDescricao_{n}" in t:
        g = lambda campo: t.get(f"tbItensList_lbl{campo}_{n}", "")  # noqa: E731
        itens.append({"item": g("TbItensCodigo"), "descricao": g("TbItensDescricao"),
                      "quantidade": _valor(g("TbItensQtde")), "unidade": g("TbItensUnidade"),
                      "valor_unitario": _valor(g("TbItensValorUnid")), "desconto": _valor(g("TbDesconto")),
                      "valor_total": _valor(g("TbItensValorTotal"))})
        n += 1
    numero = re.search(r"N[ÚU]MERO:\s*(\d+)\s*S[ÉE]RIE:\s*(\d+)", t.get("lblNumeroSerie", ""), re.I)
    dados = {
        "chave": re.sub(r"\D", "", t.get("lblChave", "")),
        "numero": numero.group(1) if numero else "",
        "serie": numero.group(2) if numero else "",
        "emitente": {
            "razao_social": _depois(t.get("lblRazaoSocialEmitente", ""), "RAZÃO SOCIAL"),
            "nome_fantasia": _depois(t.get("lblNomeFantasia", ""), "NOME FANTASIA"),
            "cnpj": re.sub(r"\D", "", t.get("lblCPFCNPJEmitente", "")),
            "ie": re.sub(r"\D", "", t.get("lblInscricaoEstadualEmitente", "")),
            "endereco": _depois(t.get("lblEnderecoEmitente", ""), "ENDEREÇO"),
        },
        "destinatario": {k: v for k, v in t.items()
                         if re.search(r"Consumidor|Destinat|CPFCNPJDest|lblNomeDest|lblEnderecoDest", k, re.I)},
        "itens": itens,
        "total_produtos": _valor(t.get("lblValorTotal", "")),
        "descontos": _valor(t.get("lblValorDesconto", "")),
        "valor_pago": _valor(t.get("lblValorPago", "")),
        "forma_pagamento": t.get("lblFormaPagamento", ""),
        "emissao": _depois(t.get("lblDataEmissao", ""), "Data de Emissão"),
        "autorizacao": _depois(t.get("lblDataAutorizacaoDenegacao", ""), "Data de Autorização"),
        "protocolo": re.sub(r"\D", "", t.get("lblProtocolo", "")),
        "situacao": _depois(t.get("lblSituacao", ""), "Situação"),
        # tudo o que tem id na página: mostra campos que ainda não conhecemos (outras formas de pagamento, CPF...)
        "campos_da_pagina": {k: v for k, v in t.items() if k.startswith(("lbl", "tbItensList_lbl")) and v},
    }
    return dados


# --------------------------------------------------------------------- captcha
class Captcha:
    def __init__(self, modo: str, chave_api: str = "", pasta: Path | None = None):
        self.modo, self.chave_api, self.pasta = modo, chave_api, pasta
        self.ultimo_id = ""
        self.gasto = 0

    def resolver(self, imagem: bytes, nome: str, numerico: bool = False) -> str:
        if self.modo == "manual":
            arq = (self.pasta or Path(tempfile.gettempdir())) / f"captcha_{nome}.jpg"
            arq.write_bytes(imagem)
            try:
                webbrowser.open(arq.as_uri())
            except Exception:
                pass
            return input(f"      Digite o código da imagem ({arq.name}): ").strip()
        r = requests.post(f"{DOISCAPTCHA}/in.php", timeout=60, data={
            "key": self.chave_api, "method": "base64", "body": base64.b64encode(imagem).decode(), "json": 1,
            "min_len": 4, "max_len": 6, "language": 2, "lang": "pt", "numeric": 1 if numerico else 0})
        d = r.json()
        if d.get("status") != 1:
            raise RuntimeError(f"2Captcha recusou o envio: {d.get('request')}")
        self.ultimo_id = d["request"]
        self.gasto += 1
        for _ in range(24):  # até ~2 minutos
            time.sleep(5)
            d = requests.get(f"{DOISCAPTCHA}/res.php", timeout=60, params={
                "key": self.chave_api, "action": "get", "id": self.ultimo_id, "json": 1}).json()
            if d.get("status") == 1:
                return str(d["request"]).strip()
            if d.get("request") != "CAPCHA_NOT_READY":
                raise RuntimeError(f"2Captcha: {d.get('request')}")
        raise RuntimeError("2Captcha não respondeu em 2 minutos")

    def errou(self) -> None:
        if self.modo == "2captcha" and self.ultimo_id:
            try:
                requests.get(f"{DOISCAPTCHA}/res.php", timeout=30, params={
                    "key": self.chave_api, "action": "reportbad", "id": self.ultimo_id, "json": 1})
            except requests.RequestException:
                pass


POR_CHAVE = "https://nfce.sefaz.rn.gov.br/portalDFE/NFCe/ConsultaNFCe.aspx"
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/124 Safari/537.36"


def _alvo_postback(controle: dict) -> str:
    js = controle.get("href", "") + " " + controle.get("onclick", "")
    m = re.search(r"""(?:__doPostBack\(|PostBackOptions\()\s*['"]([^'"]+)['"]""", js)
    return m.group(1) if m else ""


def baixar_pdf(s: requests.Session, r: requests.Response, pasta: Path, chave: str) -> tuple[bytes, str]:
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
        (pasta / f"{chave}_imprimir.html").write_bytes(resp.content)
    return b"", "o Imprimir não devolveu PDF (" + " / ".join(tentou) + f"); resposta em {chave}_imprimir.html"


def abrir_por_chave(chave: str, captcha: Captcha, pasta: Path, tentativas: int = 3):
    """Consulta por chave + Imprimir. (html do DANFE, pdf da SEFAZ ou b"", situação)."""
    s = requests.Session()
    s.headers["User-Agent"] = UA
    r = s.get(POR_CHAVE, timeout=60)
    for tentativa in range(1, tentativas + 1):
        f = _Formulario()
        f.feed(r.text)
        campo_chave = next((k for k in f.campos if k.endswith("txt_chave_acesso")), "")
        if not f.imagem or not campo_chave:
            (pasta / f"{chave}_inesperada.html").write_text(r.text, encoding="utf-8")
            return "", b"", f"página inesperada (HTTP {r.status_code}), salva em {chave}_inesperada.html"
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
        print(f"      código não aceito ({tentativa}/{tentativas})")
    (pasta / f"{chave}_ultima.html").write_text(r.text, encoding="utf-8")
    return "", b"", "captcha não aceito (última página salva)"


def abrir_danfe(chave: str, captcha: Captcha, pasta: Path, tentativas: int = 3) -> tuple[str, str]:
    """(html da página do DANFE, situação do teste). Uma sessão nova por nota."""
    s = requests.Session()
    s.headers["User-Agent"] = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/124 Safari/537.36"
    r = s.get(f"{CONSULTA}?p={chave}|3|1", timeout=60)
    for tentativa in range(1, tentativas + 1):
        if "lblChave" in r.text:
            return r.text, "ok"
        f = _Formulario()
        f.feed(r.text)
        if not f.imagem or "txt_cod_antirobo" not in f.campos:
            (pasta / f"{chave}_inesperada.html").write_text(r.text, encoding="utf-8")
            return "", f"página inesperada (HTTP {r.status_code}), salva em {chave}_inesperada.html"
        imagem = s.get(urljoin(r.url, f.imagem), timeout=60).content
        codigo = captcha.resolver(imagem, f"{chave[25:34].lstrip('0')}_{tentativa}")
        dados = dict(f.campos)
        dados.update({"txt_cod_antirobo": codigo, "btnVerDanfe": "Ver DANFE", "__EVENTTARGET": "", "__EVENTARGUMENT": ""})
        r = s.post(urljoin(r.url, f.acao), data=dados, timeout=60)
        if "lblChave" in r.text:
            return r.text, "ok" if tentativa == 1 else f"ok na {tentativa}ª tentativa"
        captcha.errou()
        print(f"      código não aceito ({tentativa}/{tentativas})")
    return "", "captcha não aceito"


# --------------------------------------------------------------------- chaves
def ler_chaves(a) -> list[str]:
    if a.chave:
        return [re.sub(r"\D", "", a.chave)]
    arq = Path(a.chaves)
    if arq.suffix.lower() == ".json":
        notas = json.loads(arq.read_text(encoding="utf-8")).get("notas", {})
        chaves = [d["chave"] for _, d in sorted(notas.items(), key=lambda x: int(x[0]))]
    elif arq.suffix.lower() == ".csv":
        with arq.open(encoding="utf-8-sig") as f:
            chaves = [linha["chave"] for linha in csv.DictReader(f, delimiter=";")]
    else:
        chaves = re.findall(r"(?<!\d)\d{44}(?!\d)", arq.read_text(encoding="utf-8"))
    if a.mes:
        m = re.fullmatch(r"(\d{1,2})/(\d{4})", a.mes.strip())
        aamm = f"{int(m.group(2)) % 100:02d}{int(m.group(1)):02d}" if m else ""
        chaves = [c for c in chaves if c[2:6] == aamm]
    return chaves


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--captcha", choices=["manual", "2captcha"], required=True)
    ap.add_argument("--fonte", choices=["chave", "qrcode"], default="chave",
                    help="chave: consulta por chave + PDF do Imprimir (padrão); qrcode: só a página resumida")
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--chave", help="uma chave de NFC-e do RN")
    g.add_argument("--chaves", help="índice .json, CSV da competência ou .txt com chaves")
    ap.add_argument("--mes", metavar="MM/AAAA", help="só as chaves desse mês de emissão")
    ap.add_argument("--max", type=int, default=20, help="máximo de notas nesta rodada (padrão 20)")
    ap.add_argument("--xml-referencia", help="XML autorizado de uma NFC-e do mesmo emitente: liga o XML de importação")
    a = ap.parse_args()

    chaves = [c for c in ler_chaves(a) if len(c) == 44 and c[20:22] == "65" and c[:2] == "24"][: a.max]
    if not chaves:
        print("Nenhuma chave de NFC-e do RN (UF 24, modelo 65) para consultar.")
        return 1
    chave_api = ""
    if a.captcha == "2captcha":
        chave_api = os.environ.get("DOISCAPTCHA_CHAVE", "").strip() or getpass.getpass(
            "Chave da API do 2Captcha (não aparece na tela): ").strip()
        try:
            saldo = requests.get(f"{DOISCAPTCHA}/res.php", timeout=30,
                                 params={"key": chave_api, "action": "getbalance", "json": 1}).json()
            print(f"Saldo no 2Captcha: US$ {saldo.get('request')}")
        except Exception as e:
            print(f"Não consegui ver o saldo do 2Captcha ({e}).")

    modelo = None
    if a.xml_referencia:
        import nfce_xml_importacao as xi
        try:
            modelo = xi.modelo_emitente(Path(a.xml_referencia).read_bytes())
        except (OSError, ValueError) as e:
            print(f"XML de referência não lido: {e}")
            return 1
    pasta = AQUI / f"captcha_{datetime.now():%Y%m%d_%H%M%S}"
    pasta.mkdir()
    captcha = Captcha(a.captcha, chave_api, pasta)
    importacao: dict[str, bytes] = {}
    pendentes: list[str] = []
    linhas = ["numero;chave;resultado;itens;valor_pago;situacao;protocolo"]
    bons = 0
    print(f"\n{len(chaves)} nota(s), captcha {a.captcha}\n")
    for chave in chaves:
        numero = int(chave[25:34])
        pdf = b""
        try:
            if a.fonte == "chave":
                pagina, pdf, resultado = abrir_por_chave(chave, captcha, pasta)
            else:
                pagina, resultado = abrir_danfe(chave, captcha, pasta)
        except (requests.RequestException, RuntimeError) as e:
            pagina, resultado = "", f"erro: {e}"
        dados = {}
        if pagina:
            (pasta / f"{chave}.html").write_text(pagina, encoding="utf-8")
            dados = ler_danfe(pagina)
            if pdf:
                (pasta / f"{chave}_sefaz.pdf").write_bytes(pdf)
                try:
                    import nfce_rn_consulta as rn
                    completos = rn.ler_pdf(pdf)
                    dados = {**completos, "pagina": dados}
                    (pasta / f"{chave}_bobina.pdf").write_bytes(rn.danfce_bobina(completos))
                    if modelo:
                        xml_imp, avisos_xml = xi.montar_xml(completos, modelo)
                        if completos["conferencia"]:  # contas que não fecham: o XML não vai para o pacote
                            (pasta / f"{chave}_importacao_NAO_CONFERE.xml").write_bytes(xml_imp)
                            pendentes.append(chave)
                        else:
                            (pasta / f"{chave}_importacao.xml").write_bytes(xml_imp)
                            importacao[chave] = xml_imp
                        if avisos_xml:
                            (pasta / f"{chave}_importacao_avisos.txt").write_text("\n".join(avisos_xml) + "\n",
                                                                                   encoding="utf-8")
                    if completos["conferencia"]:
                        resultado += "; conferir: " + "; ".join(completos["conferencia"])
                except Exception as e:  # PDF diferente do esperado: fica o original
                    resultado += f"; PDF salvo, mas não lido ({e})"
            (pasta / f"{chave}.json").write_text(json.dumps(dados, ensure_ascii=False, indent=1), encoding="utf-8")
            if dados.get("chave") != chave:
                resultado = f"a página trouxe outra chave ({dados.get('chave')})"
            else:
                bons += 1
        print(f"  nº {numero}: {resultado}"
              + (f" | {len(dados.get('itens', []))} item(ns), pago R$ {dados.get('valor_pago')}, {dados.get('situacao')}"
                 + (" | PDF ok" if pdf else "") if dados else ""))
        linhas.append(f"{numero};{chave};{resultado};{len(dados.get('itens', []))};{dados.get('valor_pago', '')};"
                      f"{dados.get('situacao', '')};{dados.get('protocolo', '')}")
        time.sleep(INTERVALO)
    (pasta / "resumo.csv").write_text("\n".join(linhas) + "\n", encoding="utf-8-sig")
    if importacao:
        import zipfile
        por_mes: dict[str, list[str]] = {}
        for ch in importacao:
            por_mes.setdefault(f"20{ch[2:4]}-{ch[4:6]}", []).append(ch)
        for mes, chs in sorted(por_mes.items()):
            arq = pasta / f"NFC-e {mes} importacao.zip"
            with zipfile.ZipFile(arq, "w", zipfile.ZIP_DEFLATED) as z:
                for ch in sorted(chs, key=lambda c: int(c[25:34])):
                    z.writestr(f"{ch}-nfce.xml", importacao[ch])
            print(f"Pacote para o sistema contábil: {arq.name} ({len(chs)} XML)")
    if pendentes:
        print("FORA DO PACOTE (as contas não fecham; veja o .json e o PDF da SEFAZ): "
              + ", ".join(f"nº {int(c[25:34])}" for c in pendentes))
    print("=" * 70)
    print(f"{bons} de {len(chaves)} DANFE aberto(s)." + (f" Captchas enviados ao 2Captcha: {captcha.gasto}." if a.captcha == "2captcha" else ""))
    print(f"Arquivos em {pasta}")
    return 0 if bons else 2


if __name__ == "__main__":
    sys.exit(main())
