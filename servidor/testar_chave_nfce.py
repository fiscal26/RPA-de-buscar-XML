"""Teste local: a SVRS devolve a chave verdadeira de uma NFC-e (rejeição 562) para o certificado do emitente?

Uso (no computador do escritório, com o A1 da empresa EMITENTE):
    py -m pip install requests cryptography
    py testar_chave_nfce.py --pfx empresa.pfx --chave <44 dígitos de uma NFC-e autorizada da empresa>

A senha do .pfx é pedida na tela e não é gravada. Faz no máximo 3 consultas (NFeConsultaProtocolo 4.00):
  1. controle   - a chave verdadeira: tem de voltar 100 (autorizada) ou 101/151 (cancelada);
  2. cNF errado - a mesma nota com outro código numérico: aqui está a resposta que importa;
  3. próxima    - o número seguinte da mesma série, mês e tipo de emissão, com cNF inventado
                  (só roda com --proxima; mostra se dá para DESCOBRIR uma nota que ainda não conhecemos).
Grava as respostas da SEFAZ (sem nada do certificado) em respostas_<data>/ para conferirmos depois.
"""
from __future__ import annotations

import argparse
import getpass
import io
import os
import random
import re
import ssl
import sys
import tempfile
import time
import zipfile
from datetime import datetime
from pathlib import Path

import requests
from requests.adapters import HTTPAdapter

URL = {"1": "https://nfce.svrs.rs.gov.br/ws/NfeConsulta/NfeConsulta4.asmx",
       "2": "https://nfce-homologacao.svrs.rs.gov.br/ws/NfeConsulta/NfeConsulta4.asmx"}
ACAO = "http://www.portalfiscal.inf.br/nfe/wsdl/NFeConsultaProtocolo4/nfeConsultaNF"
ICP_BRASIL = "http://acraiz.icpbrasil.gov.br/credenciadas/CertificadosAC-ICP-Brasil/ACcompactado.zip"
AQUI = Path(__file__).resolve().parent


# --------------------------------------------------------------------- chave
def dv(chave43: str) -> str:
    soma, peso = 0, 2
    for d in reversed(chave43):
        soma += int(d) * peso
        peso = 2 if peso == 9 else peso + 1
    resto = soma % 11
    return "0" if resto < 2 else str(11 - resto)


def partes(chave: str) -> dict:
    return {"cUF": chave[0:2], "AAMM": chave[2:6], "CNPJ": chave[6:20], "mod": chave[20:22], "serie": chave[22:25],
            "nNF": chave[25:34], "tpEmis": chave[34], "cNF": chave[35:43], "cDV": chave[43]}


def montar(p: dict) -> str:
    base = p["cUF"] + p["AAMM"] + p["CNPJ"] + p["mod"] + p["serie"] + p["nNF"] + p["tpEmis"] + p["cNF"]
    return base + dv(base)


def cnf_diferente(p: dict) -> str:
    while True:
        c = f"{random.randint(1, 99999999):08d}"
        if c != p["cNF"] and c != p["nNF"][-8:]:
            return c


# --------------------------------------------------------------------- conexão com o A1
def cadeia_icp() -> str | None:
    arq = AQUI / "icp-brasil.pem"
    if arq.exists() and time.time() - arq.stat().st_mtime < 30 * 86400:
        return str(arq)
    from cryptography import x509
    from cryptography.hazmat.primitives.serialization import Encoding
    try:
        conteudo = requests.get(ICP_BRASIL, timeout=60).content
        pems = []
        with zipfile.ZipFile(io.BytesIO(conteudo)) as z:
            for nome in z.namelist():
                dados = z.read(nome)
                for carregar in (x509.load_pem_x509_certificate, x509.load_der_x509_certificate):
                    try:
                        pems.append(carregar(dados).public_bytes(Encoding.PEM))
                        break
                    except ValueError:
                        continue
        arq.write_bytes(b"".join(pems))
        return str(arq)
    except Exception as e:
        print(f"Aviso: não baixei a cadeia ICP-Brasil ({e}); a conexão pode ser recusada.")
        return None


def sessao(pfx: bytes, senha: str) -> tuple[requests.Session, str]:
    from cryptography.hazmat.primitives.serialization import Encoding, NoEncryption, PrivateFormat, pkcs12
    from cryptography.x509.oid import NameOID
    chave, cert, extras = pkcs12.load_key_and_certificates(pfx, senha.encode() or None)
    cn = cert.subject.get_attributes_for_oid(NameOID.COMMON_NAME)
    nome = cn[0].value if cn else ""
    ctx = ssl.create_default_context()
    icp = cadeia_icp()
    if icp:
        ctx.load_verify_locations(icp)
    # o ssl do Python só lê o certificado de arquivo: grava num temporário e apaga logo em seguida
    fd, caminho = tempfile.mkstemp(suffix=".pem")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(chave.private_bytes(Encoding.PEM, PrivateFormat.PKCS8, NoEncryption()))
            f.write(cert.public_bytes(Encoding.PEM))
            for c in extras or []:
                f.write(c.public_bytes(Encoding.PEM))
        ctx.load_cert_chain(caminho)
    finally:
        os.remove(caminho)

    class _Adaptador(HTTPAdapter):
        def init_poolmanager(self, *a, **kw):
            kw["ssl_context"] = ctx
            return super().init_poolmanager(*a, **kw)

    s = requests.Session()
    s.mount("https://", _Adaptador())
    return s, nome


# --------------------------------------------------------------------- consulta
def consultar(s: requests.Session, chave: str, amb: str) -> tuple[str, str, str, bytes]:
    corpo = ('<?xml version="1.0" encoding="utf-8"?>'
             '<soap12:Envelope xmlns:soap12="http://www.w3.org/2003/05/soap-envelope"><soap12:Body>'
             '<nfeDadosMsg xmlns="http://www.portalfiscal.inf.br/nfe/wsdl/NFeConsultaProtocolo4">'
             '<consSitNFe xmlns="http://www.portalfiscal.inf.br/nfe" versao="4.00">'
             f"<tpAmb>{amb}</tpAmb><xServ>CONSULTAR</xServ><chNFe>{chave}</chNFe>"
             "</consSitNFe></nfeDadosMsg></soap12:Body></soap12:Envelope>")
    cab = {"Content-Type": f'application/soap+xml; charset=utf-8; action="{ACAO}"'}
    r = s.post(URL[amb], data=corpo.encode(), headers=cab, timeout=60)
    texto = r.content.decode("utf-8", "replace")
    cstat = re.search(r"<cStat>(\d+)</cStat>", texto)
    motivo = re.search(r"<xMotivo>(.*?)</xMotivo>", texto, re.S)
    # chave devolvida: no xMotivo ("[chNFe:...]") ou num chNFe diferente do enviado
    achadas = [c for c in re.findall(r"(?<!\d)(\d{44})(?!\d)", texto) if c != chave]
    return (cstat.group(1) if cstat else f"HTTP {r.status_code}", motivo.group(1).strip() if motivo else "",
            achadas[0] if achadas else "", r.content)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--pfx", required=True, help="certificado A1 da empresa emitente (.pfx/.p12)")
    ap.add_argument("--chave", required=True, help="chave de uma NFC-e autorizada dessa empresa")
    ap.add_argument("--proxima", action="store_true", help="testa também o número seguinte (descoberta)")
    ap.add_argument("--homologacao", action="store_true", help="usa o ambiente de homologação")
    a = ap.parse_args()

    chave = re.sub(r"\D", "", a.chave)
    if len(chave) != 44 or dv(chave[:43]) != chave[43]:
        print("A chave precisa ter 44 dígitos e um dígito verificador válido.")
        return 1
    p = partes(chave)
    if p["mod"] != "65":
        print(f"A chave é do modelo {p['mod']}, não de NFC-e (65).")
        return 1
    amb = "2" if a.homologacao else "1"

    senha = getpass.getpass("Senha do certificado (não aparece na tela): ")
    try:
        s, titular = sessao(Path(a.pfx).read_bytes(), senha)
    except ValueError:
        print("Não consegui abrir o certificado: confira a senha.")
        return 1
    print(f"Certificado: {titular}")
    if p["CNPJ"] not in re.sub(r"\D", "", titular) and p["CNPJ"][:8] not in re.sub(r"\D", "", titular):
        print(f"Aviso: o certificado não parece ser do CNPJ {p['CNPJ']} da chave. O teste só vale com o A1 do emitente.")

    pasta = AQUI / f"respostas_{datetime.now():%Y%m%d_%H%M%S}"
    pasta.mkdir()
    errada = montar({**p, "cNF": cnf_diferente(p)})
    testes = [("1-controle", chave, None), ("2-cnf_errado", errada, chave)]
    if a.proxima:
        prox = montar({**p, "nNF": f"{int(p['nNF']) + 1:09d}", "cNF": cnf_diferente(p)})
        testes.append(("3-proxima", prox, None))

    print(f"\nUF {p['cUF']} | CNPJ {p['CNPJ']} | série {p['serie']} | número {int(p['nNF'])} | "
          f"mês {p['AAMM'][2:]}/20{p['AAMM'][:2]} | tpEmis {p['tpEmis']} | ambiente {amb}\n")
    resultado = {}
    for nome, ch, esperada in testes:
        try:
            cstat, motivo, devolvida, bruto = consultar(s, ch, amb)
        except requests.RequestException as e:
            print(f"[{nome}] sem resposta da SVRS: {e}")
            return 2
        (pasta / f"{nome}.xml").write_bytes(bruto)
        resultado[nome] = (cstat, devolvida)
        print(f"[{nome}] enviada  {ch}")
        print(f"           cStat {cstat}: {motivo}")
        if devolvida:
            ok = " (é a chave verdadeira)" if esperada and devolvida == esperada else ""
            print(f"           chave devolvida {devolvida}{ok}")
        print()
        time.sleep(2)

    print("=" * 70)
    c1 = resultado["1-controle"][0]
    c2, dev2 = resultado["2-cnf_errado"]
    if c1 not in ("100", "101", "150", "151", "155"):
        print(f"INCONCLUSIVO: o controle não voltou autorizado/cancelado (cStat {c1}). Confira a chave e o certificado.")
    elif dev2 == chave:
        print("SIM: a SVRS devolve a chave verdadeira quando o cNF está errado. A descoberta por numeração é viável.")
    elif c2 == "562":
        print("PARCIAL: veio a rejeição 562, mas SEM a chave na resposta. Só dá para confirmar que o número existe.")
    else:
        print(f"NÃO: com o cNF errado a resposta foi cStat {c2}. Sem a chave, precisamos de outra fonte (Fluvi/emissor).")
    if "3-proxima" in resultado:
        c3, dev3 = resultado["3-proxima"]
        print(f"Número seguinte: cStat {c3}" + (f", chave {dev3}" if dev3 else ""))
    print(f"\nRespostas guardadas em {pasta}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
