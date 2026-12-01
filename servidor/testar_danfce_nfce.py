"""Teste local: dá para tirar o DANFC-e (e o XML) das NFC-e descobertas, só com a chave?

A consulta de protocolo da SVRS devolve a chave, a situação e o protocolo, mas não o XML. O DANFC-e de qualquer
NFC-e pode ser aberto na consulta pública da SEFAZ pelo endereço do QR Code. Este script testa três formas:

  qr3   - QR Code versão 3: chave|3|tpAmb, sem hash. Se a SEFAZ-RN aceitar, basta a chave descoberta.
  csc   - QR Code versão 2: chave|2|tpAmb|idCSC|hash. O hash usa o CSC (código de segurança do contribuinte) da
          empresa, que fica no sistema emissor ou no cadastro da SEFAZ. Com --xml-referencia o script confere
          primeiro, sem consultar nada, se o CSC informado gera o mesmo hash do QR Code de uma nota real.
  xml   - o endereço do QR Code de um XML que você já tem (para ver como a página é).
  enderecos - o QR Code do XML de referência, na versão 2 e na 3, em vários endereços (o do XML, https e os da
          SVRS), mostrando o que cada um responde. Use quando o navegador não abrir a consulta.

Uso (no computador do escritório):
    py -m pip install requests playwright
    py testar_danfce_nfce.py --modo xml --xml-referencia NFCe_2426...xml
    py testar_danfce_nfce.py --modo qr3 --chaves servidor\\indice_nfce\\09415886000290_001.json --mes 11/2026
    py testar_danfce_nfce.py --modo csc --id-csc 1 --xml-referencia NFCe_2426...xml --chaves <índice ou CSV>

O CSC é pedido na tela e não é gravado. Para cada chave o script salva a página (HTML) e, se o Playwright
estiver instalado, o PDF dela em danfce_<data>/. No fim diz quantas páginas trouxeram a nota de verdade.
"""
from __future__ import annotations

import argparse
import csv
import getpass
import hashlib
import json
import re
import sys
import time
from datetime import datetime
from pathlib import Path

import requests

AQUI = Path(__file__).resolve().parent
# RN: a SET virou SEFAZ e o domínio mudou para sefaz.rn.gov.br (o antigo nfce.set.rn.gov.br responde com o
# certificado do novo e o navegador recusa). A consulta por chave (portalDFE/NFCe/ConsultaNFCe.aspx) tem captcha;
# a do QR Code (consultarNFCe.aspx?p=...) é a que o celular abre e não deveria ter.
CONSULTA_QR = {"24": "https://nfce.sefaz.rn.gov.br/consultarNFCe.aspx"}  # outras UFs: --url
# Endereços testados no modo "enderecos": o do XML (http), o mesmo em https e os da SVRS, que autoriza a NFC-e do RN.
# O navegador força https no domínio da SET-RN (HSTS) e o certificado não vale para esse nome; o Python não força.
CANDIDATOS = [
    "https://nfce.sefaz.rn.gov.br/consultarNFCe.aspx",
    "http://nfce.sefaz.rn.gov.br/consultarNFCe.aspx",
    "http://nfce.set.rn.gov.br/consultarNFCe.aspx",
    "https://nfce.set.rn.gov.br/consultarNFCe.aspx",
    "https://www.sefaz.rs.gov.br/NFCE/NFCE-COM.aspx",  # SVRS: só notas do RS (responde 247 para o RN)
]


def so_digitos(t: str) -> str:
    return re.sub(r"\D", "", t or "")


def ler_chaves(caminho: str, mes: str | None) -> list[str]:
    """Aceita o índice do testar_chave_nfce.py (.json), o CSV da competência ou um .txt com uma chave por linha."""
    arq = Path(caminho)
    chaves: list[str] = []
    if arq.suffix.lower() == ".json":
        dados = json.loads(arq.read_text(encoding="utf-8"))
        chaves = [d["chave"] for _, d in sorted(dados.get("notas", {}).items(), key=lambda x: int(x[0]))]
    elif arq.suffix.lower() == ".csv":
        with arq.open(encoding="utf-8-sig") as f:
            chaves = [linha["chave"] for linha in csv.DictReader(f, delimiter=";")]
    else:
        chaves = re.findall(r"(?<!\d)\d{44}(?!\d)", arq.read_text(encoding="utf-8"))
    if mes:
        m = re.fullmatch(r"(\d{1,2})/(\d{4})", mes.strip())
        aamm = f"{int(m.group(2)) % 100:02d}{int(m.group(1)):02d}" if m else ""
        chaves = [c for c in chaves if c[2:6] == aamm]
    return [c for c in chaves if len(c) == 44 and c[20:22] == "65"]


def qr_do_xml(caminho: str) -> tuple[str, str]:
    """(endereço do QR Code, chave) de um XML de NFC-e."""
    texto = Path(caminho).read_text(encoding="utf-8", errors="replace")
    qr = re.search(r"<qrCode>\s*(?:<!\[CDATA\[)?\s*(.*?)\s*(?:\]\]>)?\s*</qrCode>", texto, re.S)
    chave = re.search(r'Id="NFe(\d{44})"', texto)
    if not qr or not chave:
        if "retConsSitNFe" in texto:
            raise SystemExit("Esse arquivo é a resposta da SEFAZ (gravada pelo testar_chave_nfce.py), não o XML da nota.\n"
                             "Use o XML da NFC-e (nfeProc, ex.: NFCe_<chave>.xml) ou só --chave <44 dígitos>.")
        raise SystemExit("Não achei o qrCode ou a chave nesse XML. Use o XML da NFC-e ou --chave <44 dígitos>.")
    return qr.group(1).replace("&amp;", "&").strip(), chave.group(1)


def hash_v2(chave: str, amb: str, id_csc: str, csc: str) -> str:
    return hashlib.sha1(f"{chave}|2|{amb}|{int(id_csc)}{csc}".encode()).hexdigest().upper()


def endereco(base: str, modo: str, chave: str, amb: str, id_csc: str = "", csc: str = "") -> str:
    if modo == "qr3":
        return f"{base}?p={chave}|3|{amb}"
    return f"{base}?p={chave}|2|{amb}|{int(id_csc)}|{hash_v2(chave, amb, id_csc, csc)}"


def parece_nota(html: str, chave: str) -> tuple[bool, str]:
    """A página trouxe a nota? Procura a chave (com ou sem espaços) e um valor total."""
    texto = re.sub(r"<[^>]+>", " ", html)
    texto = re.sub(r"\s+", " ", texto)
    tem_chave = chave in so_digitos(texto) or chave in re.sub(r"\s", "", texto)
    total = re.search(r"(Valor (?:a pagar|total)[^0-9]{0,40})([\d.]+,\d{2})", texto, re.I)
    erro = re.search(r"(rejei\w+|inv[aá]lid\w+|n[aã]o (?:foi )?encontrad\w+|erro)[^.]{0,120}", texto, re.I)
    if tem_chave and total:
        return True, f"nota encontrada, valor {total.group(2)}"
    if erro:
        return False, erro.group(0)[:140]
    return False, "a página não mostra a chave da nota" + (" nem o valor" if not total else "")


def testar_enderecos(xml: str | None, chave: str | None) -> int:
    if xml:
        url, chave = qr_do_xml(xml)
        v2 = url.split("?", 1)[1]
    else:
        v2 = ""  # sem o XML não há o hash da versão 2: testa só a versão 3
    v3 = f"p={chave}|3|1"
    pasta = AQUI / f"danfce_{datetime.now():%Y%m%d_%H%M%S}"
    pasta.mkdir()
    sessao = requests.Session()
    sessao.headers["User-Agent"] = "Mozilla/5.0 (teste de consulta NFC-e)"
    achou = []
    print(f"\nNota nº {int(chave[25:34])}, chave {chave}\n")
    for i, base in enumerate(CANDIDATOS, 1):
        for versao, query in (("v2", v2), ("v3", v3)):
            if not query:
                continue
            alvo = f"{base}?{query}"
            rotulo = f"[{i}{versao}] {base}"
            try:
                r = sessao.get(alvo, timeout=40)
            except requests.exceptions.SSLError as e:
                print(f"{rotulo}\n      certificado recusado: {str(e)[:150]}")
                continue
            except requests.RequestException as e:
                print(f"{rotulo}\n      sem resposta: {type(e).__name__}: {str(e)[:120]}")
                continue
            html = r.content.decode(r.encoding or "utf-8", "replace")
            arq = pasta / f"{i}{versao}.html"
            arq.write_text(html, encoding="utf-8")
            ok, detalhe = parece_nota(html, chave)
            redir = f" -> {r.url[:90]}" if r.url.split("?")[0] != base else ""
            print(f"{rotulo}\n      HTTP {r.status_code}{redir} | {'OK ' if ok else 'NÃO'} {detalhe} | {arq.name}")
            if ok:
                achou.append(f"{base} ({versao})")
            time.sleep(2)
    print("=" * 70)
    if achou:
        print("A nota abriu em: " + "; ".join(achou))
    else:
        print("Nenhum endereço trouxe a nota. Me mande a pasta " + pasta.name + " (os .html mostram a resposta).")
    print(f"Páginas salvas em {pasta}")
    return 0 if achou else 2


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--modo", choices=["qr3", "csc", "xml", "enderecos"], required=True)
    ap.add_argument("--chave", help="uma chave só (modo enderecos, testa a versão 3 do QR Code)")
    ap.add_argument("--chaves", help="índice .json, CSV da competência ou .txt com chaves")
    ap.add_argument("--mes", metavar="MM/AAAA", help="só as chaves desse mês de emissão")
    ap.add_argument("--xml-referencia", help="XML de uma NFC-e da empresa (tem o QR Code verdadeiro)")
    ap.add_argument("--id-csc", default="", help="identificador do CSC (o 4º campo do QR Code; ex.: 1)")
    ap.add_argument("--url", help="endereço da consulta por QR Code (padrão: o da UF da chave)")
    ap.add_argument("--max", type=int, default=20, help="máximo de chaves nesta rodada (padrão 20)")
    ap.add_argument("--sem-pdf", action="store_true", help="só salva o HTML")
    a = ap.parse_args()

    pasta = AQUI / f"danfce_{datetime.now():%Y%m%d_%H%M%S}"
    alvos: list[tuple[str, str]] = []  # (chave, endereço)
    amb = "1"

    if a.modo == "enderecos":
        chave = so_digitos(a.chave or "")
        if not a.xml_referencia and len(chave) != 44:
            print("Informe --xml-referencia (o XML da nota) ou --chave <44 dígitos>.")
            return 1
        return testar_enderecos(a.xml_referencia, chave or None)
    if a.modo == "xml":
        if not a.xml_referencia:
            print("Informe --xml-referencia.")
            return 1
        url, chave = qr_do_xml(a.xml_referencia)
        alvos.append((chave, url))
    else:
        if not a.chaves:
            print("Informe --chaves (o índice .json, o CSV da competência ou um .txt).")
            return 1
        chaves = ler_chaves(a.chaves, a.mes)[: a.max]
        if not chaves:
            print("Nenhuma chave de NFC-e encontrada nesse arquivo (confira --mes).")
            return 1
        base = a.url or CONSULTA_QR.get(chaves[0][:2])
        if not base:
            print(f"Não conheço o endereço da consulta da UF {chaves[0][:2]}: informe --url.")
            return 1
        csc = ""
        if a.modo == "csc":
            if not a.id_csc:
                print("Informe --id-csc (o número do CSC, o 4º campo do QR Code; no XML de referência é o 1).")
                return 1
            csc = getpass.getpass("CSC da empresa (não aparece na tela): ").strip()
            if a.xml_referencia:
                url_ref, chave_ref = qr_do_xml(a.xml_referencia)
                campos = url_ref.split("p=", 1)[-1].split("|")
                if len(campos) >= 5 and campos[1] == "2":
                    certo = campos[4].upper() == hash_v2(chave_ref, campos[2], campos[3], csc)
                    print("Conferência do CSC com o XML de referência: "
                          + ("OK, gera o mesmo hash" if certo else "NÃO confere: o CSC ou o id está errado"))
                    if not certo:
                        return 1
                    a.id_csc = campos[3]
                else:
                    print("O XML de referência não tem QR Code versão 2; sigo sem conferir o CSC.")
        alvos = [(c, endereco(base, a.modo, c, amb, a.id_csc, csc)) for c in chaves]

    pasta.mkdir()
    sessao = requests.Session()
    sessao.headers["User-Agent"] = "Mozilla/5.0 (teste de consulta NFC-e)"
    resultados = []
    print(f"\n{len(alvos)} consulta(s) pública(s), modo {a.modo}\n")
    for chave, url in alvos:
        try:
            r = sessao.get(url, timeout=60)
            html = r.content.decode(r.encoding or "utf-8", "replace")
        except requests.RequestException as e:
            print(f"  nº {int(chave[25:34])}: sem resposta ({e})")
            resultados.append(False)
            continue
        (pasta / f"{chave}.html").write_text(html, encoding="utf-8")
        ok, detalhe = parece_nota(html, chave)
        resultados.append(ok)
        print(f"  nº {int(chave[25:34])}: {'OK  ' if ok else 'NÃO '} {detalhe}")
        time.sleep(2)

    if not a.sem_pdf and any(resultados):
        try:
            from playwright.sync_api import sync_playwright
        except ImportError:
            print("\nPlaywright não instalado: fiquei só com o HTML (py -m pip install playwright).")
        else:
            print("\nGerando os PDFs pelo navegador...")
            with sync_playwright() as pw:
                try:
                    nav = pw.chromium.launch(channel="chrome")
                except Exception:
                    nav = pw.chromium.launch()
                pagina = nav.new_page()
                for (chave, url), ok in zip(alvos, resultados):
                    if not ok:
                        continue
                    try:
                        pagina.goto(url, wait_until="networkidle", timeout=60000)
                        pagina.pdf(path=str(pasta / f"{chave}.pdf"), format="A4", print_background=True)
                    except Exception as e:
                        print(f"  nº {int(chave[25:34])}: PDF não gerado ({e})")
                    time.sleep(2)
                nav.close()

    print("=" * 70)
    total, bons = len(resultados), sum(resultados)
    if bons == total:
        print(f"SIM: {bons} de {total} DANFC-e abertos pela consulta pública no modo {a.modo}.")
    elif bons:
        print(f"PARCIAL: {bons} de {total} DANFC-e abertos no modo {a.modo}.")
    else:
        print(f"NÃO: nenhuma página trouxe a nota no modo {a.modo}.")
    print(f"Páginas salvas em {pasta}")
    print("Abra uma das páginas no navegador e veja se há botão de download do XML.")
    return 0 if bons else 2


if __name__ == "__main__":
    sys.exit(main())
