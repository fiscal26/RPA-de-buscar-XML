"""Teste local: abre o DANFC-e da consulta pública da SEFAZ-RN passando o captcha de imagem.

Caminho (visto em 30/11/2026):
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
    py -m pip install requests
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
    """Campos <input> do formulário, a ação dele e o endereço da imagem do captcha."""

    def __init__(self):
        super().__init__()
        self.campos: dict[str, str] = {}
        self.acao = ""
        self.imagem = ""

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "form" and a.get("id") == "form1":
            self.acao = html.unescape(a.get("action") or "")
        elif tag == "input" and a.get("name") and a.get("type") in ("hidden", "text", None):
            self.campos[a["name"]] = a.get("value") or ""
        elif tag == "img" and a.get("id") == "img_captcha":
            self.imagem = a.get("src") or ""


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

    def resolver(self, imagem: bytes, nome: str) -> str:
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
            "min_len": 4, "max_len": 6, "language": 2, "lang": "pt"})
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
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--chave", help="uma chave de NFC-e do RN")
    g.add_argument("--chaves", help="índice .json, CSV da competência ou .txt com chaves")
    ap.add_argument("--mes", metavar="MM/AAAA", help="só as chaves desse mês de emissão")
    ap.add_argument("--max", type=int, default=20, help="máximo de notas nesta rodada (padrão 20)")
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

    pasta = AQUI / f"captcha_{datetime.now():%Y%m%d_%H%M%S}"
    pasta.mkdir()
    captcha = Captcha(a.captcha, chave_api, pasta)
    linhas = ["numero;chave;resultado;itens;valor_pago;situacao;protocolo"]
    bons = 0
    print(f"\n{len(chaves)} nota(s), captcha {a.captcha}\n")
    for chave in chaves:
        numero = int(chave[25:34])
        try:
            pagina, resultado = abrir_danfe(chave, captcha, pasta)
        except (requests.RequestException, RuntimeError) as e:
            pagina, resultado = "", f"erro: {e}"
        dados = {}
        if pagina:
            (pasta / f"{chave}.html").write_text(pagina, encoding="utf-8")
            dados = ler_danfe(pagina)
            (pasta / f"{chave}.json").write_text(json.dumps(dados, ensure_ascii=False, indent=1), encoding="utf-8")
            if dados["chave"] != chave:
                resultado = f"a página trouxe outra chave ({dados['chave']})"
            else:
                bons += 1
        print(f"  nº {numero}: {resultado}"
              + (f" | {len(dados['itens'])} item(ns), pago R$ {dados['valor_pago']}, {dados['situacao']}" if dados else ""))
        linhas.append(f"{numero};{chave};{resultado};{len(dados.get('itens', []))};{dados.get('valor_pago', '')};"
                      f"{dados.get('situacao', '')};{dados.get('protocolo', '')}")
        time.sleep(INTERVALO)
    (pasta / "resumo.csv").write_text("\n".join(linhas) + "\n", encoding="utf-8-sig")
    print("=" * 70)
    print(f"{bons} de {len(chaves)} DANFE aberto(s)." + (f" Captchas enviados ao 2Captcha: {captcha.gasto}." if a.captcha == "2captcha" else ""))
    print(f"Arquivos em {pasta}")
    return 0 if bons else 2


if __name__ == "__main__":
    sys.exit(main())
