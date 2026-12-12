"""Teste local: a SVRS devolve a chave verdadeira de uma NFC-e (rejeições 562/613) para o certificado do emitente?

Resultado de 30/11/2026 no RN: SIM. Com o cNF errado a SVRS responde 613 e traz a chave verdadeira entre colchetes.

Uso (no computador do escritório, com o A1 da empresa EMITENTE):
    py -m pip install requests cryptography
    py testar_chave_nfce.py --pfx empresa.pfx --chave <44 dígitos de uma NFC-e autorizada da empresa>

A senha do .pfx é pedida na tela e não é gravada. Faz no máximo 3 consultas (NFeConsultaProtocolo 4.00):
  1. controle   - a chave verdadeira: tem de voltar 100 (autorizada) ou 101/151 (cancelada);
  2. cNF errado - a mesma nota com outro código numérico: aqui está a resposta que importa;
  3. próxima    - o número seguinte da mesma série, mês e tipo de emissão, com cNF inventado
                  (só roda com --proxima; mostra se dá para DESCOBRIR uma nota que ainda não conhecemos).

Varredura (--varrer N): percorre até N números depois da nota de referência e mostra o que a SVRS responde
em cada um. Antes, faz uma consulta da própria nota de referência com o MÊS errado, para saber se o mês da
chave precisa ser acertado. Em cada número tenta o mês da referência e, se não achar, o mês seguinte. Para
depois de 3 números seguidos sem nota. Uma consulta por segundo.
    py testar_chave_nfce.py --pfx empresa.pfx --chave <chave> --varrer 30
Resultado de 30/11/2026: o mês da chave NÃO importa (a SVRS acha a nota pela série e pelo número).

Um número só (--numero N): procura a nota com esse número na mesma série da chave informada, antes ou depois
dela (ex.: tenho a 14792 e preciso da 14871). São 2 consultas: a chave verdadeira e a situação.
    py testar_chave_nfce.py --pfx empresa.pfx --chave <chave> --numero 14871

Competência (--competencia MM/AAAA): levanta todas as NFC-e da série naquele mês e grava competencia_<AAAAMM>.csv.
Guarda o que acha em indice_nfce/<CNPJ>_<série>.json: número já achado não é procurado de novo; número vago é
conferido de novo em toda rodada, porque o emissor pode reaproveitá-lo (a nº 2566 foi emitida em 12/11/2026, no
meio da 2577 e da 2578). Na primeira vez olha --historico números para trás (padrão 300).
Cuidados com a SVRS: uma consulta a cada 2 s (--intervalo), no máximo 150 por rodada (--limite; a próxima
rodada continua de onde parou) e parada imediata na rejeição 656 (consumo indevido) ou em HTTP 403/429/503.
Resultados de 30/11/2026: o mês e o tpEmis da chave NÃO importam; a nota é achada pela série e pelo número.
    py testar_chave_nfce.py --pfx empresa.pfx --chave <chave> --competencia 11/2026
Grava as respostas da SEFAZ (sem nada do certificado) em respostas_<data>/ para conferirmos depois.
"""
from __future__ import annotations

import argparse
import getpass
import io
import json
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
INTERVALO = 2.0  # segundos entre uma consulta e outra (--intervalo)
LIMITE = 150     # consultas por rodada (--limite); o resto fica para a próxima


class Pausa(Exception):
    """A SVRS pediu para parar (656 consumo indevido) ou a rodada chegou ao limite."""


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
    if cstat and cstat.group(1) == "656":
        raise Pausa("a SVRS respondeu 656 (consumo indevido): espere pelo menos 1 hora antes de rodar de novo")
    if r.status_code in (403, 429, 503):
        raise Pausa(f"a SVRS recusou a consulta (HTTP {r.status_code}): espere antes de rodar de novo")
    return (cstat.group(1) if cstat else f"HTTP {r.status_code}", motivo.group(1).strip() if motivo else "",
            achadas[0] if achadas else "", r.content)


def mes_somar(aamm: str, n: int) -> str:
    ano, mes = 2000 + int(aamm[:2]), int(aamm[2:]) + n
    while mes > 12:
        ano, mes = ano + 1, mes - 12
    while mes < 1:
        ano, mes = ano - 1, mes + 12
    return f"{ano % 100:02d}{mes:02d}"


def achar(s, p: dict, numero: int, aamm: str, amb: str, pasta: Path) -> tuple[str, str, str]:
    """Consulta um número com cNF inventado. Devolve (cStat, motivo, chave verdadeira ou "")."""
    q = {**p, "nNF": f"{numero:09d}", "AAMM": aamm, "cNF": cnf_diferente(p)}
    ch = montar(q)
    cstat, motivo, devolvida, bruto = consultar(s, ch, amb)
    (pasta / f"{numero}_{aamm}.xml").write_bytes(bruto)
    time.sleep(INTERVALO)
    if cstat in ("100", "101", "150", "151", "155"):  # acertou o cNF por acaso
        devolvida = ch
    if devolvida and (devolvida[6:20] != ch[6:20] or devolvida[20:34] != ch[20:34]):
        devolvida = ""  # só vale a chave do mesmo CNPJ, modelo, série e número
    return cstat, motivo, devolvida


def varrer(s, p: dict, chave: str, amb: str, n: int, pasta: Path) -> int:
    print(f"\nUF {p['cUF']} | CNPJ {p['CNPJ']} | série {p['serie']} | a partir do número {int(p['nNF'])} | "
          f"mês {p['AAMM'][2:]}/20{p['AAMM'][:2]}\n")
    errado = mes_somar(p["AAMM"], -1)
    cstat, motivo, dev = achar(s, p, int(p["nNF"]), errado, amb, pasta)
    mes_importa = dev != chave
    print(f"Mês errado ({errado[2:]}/20{errado[:2]}) na nota de referência: cStat {cstat}: {motivo}")
    print("  -> o mês da chave " + ("PRECISA ser acertado" if mes_importa else "NÃO importa: a chave volta mesmo assim") + "\n")

    aamm, vazios, achadas, consultas = p["AAMM"], 0, [], 1
    print(f"{'número':>8}  {'mês':>7}  cStat  resultado")
    for numero in range(int(p["nNF"]) + 1, int(p["nNF"]) + 1 + n):
        meses = [aamm] if not mes_importa else [aamm, mes_somar(aamm, 1)]
        achou = False
        for m in meses:
            cstat, motivo, dev = achar(s, p, numero, m, amb, pasta)
            consultas += 1
            if dev:
                aamm = dev[2:6]
                achadas.append(dev)
                print(f"{numero:>8}  {aamm[2:]}/20{aamm[:2]}  {cstat:>5}  {dev}")
                achou = True
                break
        if achou:
            vazios = 0
            continue
        vazios += 1
        print(f"{numero:>8}  {'-':>7}  {cstat:>5}  sem nota ({motivo[:70]})")
        if vazios >= 3:
            print("\n3 números seguidos sem nota: fim da numeração conhecida (ou números inutilizados).")
            break
    print("=" * 70)
    print(f"{len(achadas)} nota(s) descoberta(s) em {consultas} consultas. Respostas em {pasta}")
    (pasta / "chaves.txt").write_text("\n".join(achadas) + ("\n" if achadas else ""), encoding="utf-8")
    return 0


SITUACAO = {"100": "autorizada", "150": "autorizada fora do prazo", "101": "cancelada",
            "151": "cancelada fora do prazo", "155": "cancelada (extemporâneo)"}


def situacao(s, chave: str, amb: str, pasta: Path, contar=None) -> tuple[str, str, str, str]:
    """Consulta a chave verdadeira: (cStat, situação, protocolo, data da autorização)."""
    if contar:
        contar()
    cstat, motivo, _, bruto = consultar(s, chave, amb)
    (pasta / f"situacao_{chave[25:34].lstrip('0')}.xml").write_bytes(bruto)
    time.sleep(INTERVALO)
    texto = bruto.decode("utf-8", "replace")
    prot = re.search(r"<nProt>(\d+)</nProt>", texto)
    receb = re.findall(r"<dhRecbto>([^<]+)</dhRecbto>", texto)
    return (cstat, SITUACAO.get(cstat, motivo), prot.group(1) if prot else "",
            receb[-1] if len(receb) > 1 else "")


def procurar_numero(s, p: dict, amb: str, numero: int, pasta: Path) -> int:
    """Procura UMA nota da série pelo número (antes ou depois da referência): 1 consulta para achar a chave
    verdadeira e, se achar, mais 1 para a situação. Grava a chave em chaves.txt."""
    if not 1 <= numero <= 999_999_999:
        print("O número da nota precisa estar entre 1 e 999999999.")
        return 1
    print(f"\nUF {p['cUF']} | CNPJ {p['CNPJ']} | série {p['serie']} | procurando o número {numero}\n")
    cstat, motivo, dev = achar(s, p, numero, p["AAMM"], amb, pasta)
    if not dev:
        print(f"Nº {numero}: sem nota na SVRS (cStat {cstat}: {motivo[:90]}).")
        print("Confira se o número é da mesma série da chave informada, ou se foi inutilizado.")
        return 4
    cstat, sit, prot, quando = situacao(s, dev, amb, pasta)
    print(f"Nº {numero}: ACHADA")
    print(f"  chave      {dev}")
    print(f"  emitida em {dev[4:6]}/20{dev[2:4]}")
    print(f"  situação   {sit} (cStat {cstat}) protocolo {prot or '-'} {quando}")
    (pasta / "chaves.txt").write_text(dev + "\n", encoding="utf-8")
    print(f"\nChave gravada em {pasta / 'chaves.txt'}")
    return 0


INDICE = AQUI / "indice_nfce"  # o que já foi achado, por CNPJ e série (no portal, isso fica no banco)


def carregar_indice(p: dict) -> tuple[Path, dict]:
    arq = INDICE / f"{p['CNPJ']}_{p['serie']}.json"
    try:
        dados = json.loads(arq.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        dados = {}
    dados.setdefault("notas", {})    # número -> {chave, mes, cstat, situacao, protocolo, autorizacao}
    dados.setdefault("vagos", {})    # número -> data da última consulta sem nota
    dados.setdefault("menor_consultado", None)
    return arq, dados


def gravar_indice(arq: Path, dados: dict) -> None:
    arq.parent.mkdir(exist_ok=True)
    arq.write_text(json.dumps(dados, ensure_ascii=False, indent=1, sort_keys=True), encoding="utf-8")


def competencia(s, p: dict, chave: str, amb: str, mes_ano: str, tolerancia: int, historico: int,
                reconsultar: bool, pasta: Path) -> int:
    """Levanta a competência sem repetir consultas: guarda tudo o que acha no índice da série.

    - números já achados não são procurados de novo (só com --reconsultar, a pedido do cliente);
    - números vagos (sem nota) são procurados de novo em toda rodada: o emissor pode reaproveitar um número
      antigo (caso real: a nº 2566 foi emitida em 12/11/2026, entre a 2577 e a 2578);
    - na primeira vez, olha `historico` números para trás da referência, sem parar no mês anterior;
    - para a frente, vai do maior número conhecido até `tolerancia` números seguidos sem nota.
    """
    m = re.fullmatch(r"(\d{1,2})/(\d{4})", mes_ano.strip())
    if not m:
        print("Use --competencia MM/AAAA, por exemplo 11/2026.")
        return 1
    alvo = f"{int(m.group(2)) % 100:02d}{int(m.group(1)):02d}"
    arq, ind = carregar_indice(p)
    notas, vagos = ind["notas"], ind["vagos"]
    hoje = datetime.now().strftime("%Y-%m-%d %H:%M")
    consultas = 0
    novas: list[int] = []
    nesta_rodada: set[int] = set()

    def provar(numero: int) -> bool:
        nonlocal consultas
        if consultas >= LIMITE:
            raise Pausa(f"limite de {LIMITE} consultas desta rodada")
        cstat, motivo, dev = achar(s, p, numero, p["AAMM"], amb, pasta)
        consultas += 1
        nesta_rodada.add(numero)
        if consultas % 50 == 0:
            print(f"  ... {consultas} consultas")
        if dev:
            notas[str(numero)] = {"chave": dev, "mes": dev[2:6]}
            vagos.pop(str(numero), None)
            novas.append(numero)
            if dev[2:6] == alvo:
                print(f"  nº {numero}: {dev} (da competência)")
            return True
        if cstat != "217":
            print(f"  nº {numero}: resposta inesperada cStat {cstat}: {motivo[:80]}")
        vagos[str(numero)] = hoje
        return False

    ref = int(p["nNF"])
    if str(ref) not in notas:
        notas[str(ref)] = {"chave": chave, "mes": p["AAMM"]}
        novas.append(ref)
    print(f"\nUF {p['cUF']} | CNPJ {p['CNPJ']} | série {p['serie']} | competência {alvo[2:]}/20{alvo[:2]}")
    print(f"Índice: {len(notas)} nota(s) e {len(vagos)} número(s) vago(s) já conhecidos ({arq.name})\n")

    def contar_mais() -> None:
        nonlocal consultas
        if consultas >= LIMITE:
            raise Pausa(f"limite de {LIMITE} consultas desta rodada")
        consultas += 1

    try:
        return _etapas(s, p, amb, alvo, ref, historico, tolerancia, reconsultar, pasta, arq, ind, provar,
                       nesta_rodada, novas, hoje, lambda: consultas, contar_mais)
    except Pausa as e:
        gravar_indice(arq, ind)
        print(f"\nPAROU: {e}.")
        print(f"O que já foi achado ficou guardado em {arq.name}; rode o mesmo comando depois para continuar.")
        return 3


def _etapas(s, p, amb, alvo, ref, historico, tolerancia, reconsultar, pasta, arq, ind, provar,
            nesta_rodada, novas, hoje, contar, contar_mais) -> int:
    notas, vagos = ind["notas"], ind["vagos"]
    # 1. histórico para trás (só o que ainda não foi olhado)
    menor = ind["menor_consultado"] or ref
    ate = max(1, ref - historico)
    if ate < menor:
        print(f"Histórico: nº {menor - 1} até nº {ate} (mostra só as notas da competência)")
        for numero in range(menor - 1, ate - 1, -1):
            if str(numero) not in notas:
                provar(numero)
            ind["menor_consultado"] = numero  # se a rodada parar no meio, a próxima continua daqui
        print()

    # 2. números vagos: o emissor pode ter usado depois
    conhecidos = [int(x) for x in notas]
    antigos = sorted(int(n) for n in vagos
                     if min(conhecidos) < int(n) < max(conhecidos) and int(n) not in nesta_rodada)
    if antigos:
        print(f"Números vagos conferidos de novo: {len(antigos)}")
        for numero in antigos:
            provar(numero)
        print()

    # 3. para a frente, a partir do maior número conhecido
    numero, vazios = max(int(x) for x in notas) + 1, 0
    print(f"Para a frente, a partir do nº {numero}")
    while vazios < tolerancia:
        vazios = 0 if provar(numero) else vazios + 1
        numero += 1
    print()

    # 4. situação: só das notas da competência que ainda não têm (ou todas, com --reconsultar)
    do_mes = sorted(int(n) for n, d in notas.items() if d["mes"] == alvo)
    pendentes = [n for n in do_mes if reconsultar or "cstat" not in notas[str(n)]]
    if pendentes:
        print(f"Situação de {len(pendentes)} nota(s):")
    for numero in pendentes:
        d = notas[str(numero)]
        cstat, sit, prot, quando = situacao(s, d["chave"], amb, pasta, contar_mais)
        d.update(cstat=cstat, situacao=sit, protocolo=prot, autorizacao=quando, consultada_em=hoje)
        print(f"  nº {numero}: {sit} (cStat {cstat}) protocolo {prot or '-'} {quando}")
    gravar_indice(arq, ind)

    linhas = ["numero;chave;mes_emissao;cstat;situacao;protocolo;autorizacao;nova_nesta_rodada"]
    resumo: dict[str, int] = {}
    for numero in sorted(do_mes, key=lambda n: (notas[str(n)].get("autorizacao", ""), n)):
        d = notas[str(numero)]
        resumo[d.get("situacao", "?")] = resumo.get(d.get("situacao", "?"), 0) + 1
        linhas.append(f"{numero};{d['chave']};{alvo[2:]}/20{alvo[:2]};{d.get('cstat', '')};{d.get('situacao', '')};"
                      f"{d.get('protocolo', '')};{d.get('autorizacao', '')};{'sim' if numero in novas else ''}")
    saida = pasta / f"competencia_20{alvo[:2]}{alvo[2:]}.csv"
    saida.write_text("\n".join(linhas) + "\n", encoding="utf-8-sig")

    fora_de_ordem = []
    ordem = sorted(do_mes, key=lambda n: notas[str(n)].get("autorizacao", ""))
    maior = 0
    for n in ordem:
        if n < maior:
            fora_de_ordem.append(n)
        maior = max(maior, n)
    vagos_faixa = sorted(int(n) for n in vagos if do_mes and min(do_mes) < int(n) < max(do_mes))
    print("=" * 70)
    if do_mes:
        print(f"{len(do_mes)} nota(s) na competência: " + ", ".join(f"{v} {k}" for k, v in resumo.items()))
    else:
        print("Nenhuma nota da série nessa competência.")
    if fora_de_ordem:
        print(f"Números reaproveitados (emitidos fora da sequência): {fora_de_ordem}")
    if vagos_faixa:
        print(f"Números vagos dentro da faixa do mês (confirmar inutilização): {vagos_faixa}")
    print(f"{contar()} consultas nesta rodada. Planilha: {saida}")
    return 0


def main() -> int:
    global INTERVALO, LIMITE
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--pfx", required=True, help="certificado A1 da empresa emitente (.pfx/.p12)")
    ap.add_argument("--chave", required=True, help="chave de uma NFC-e autorizada dessa empresa")
    ap.add_argument("--proxima", action="store_true", help="testa também o número seguinte (descoberta)")
    ap.add_argument("--varrer", type=int, default=0, metavar="N",
                    help="percorre até N números depois da referência (descoberta de uma competência)")
    ap.add_argument("--numero", type=int, metavar="N",
                    help="procura só a nota com esse número, na mesma série da chave (antes ou depois dela)")
    ap.add_argument("--competencia", metavar="MM/AAAA", help="levanta todas as notas da série nesse mês")
    ap.add_argument("--tolerancia", type=int, default=5, metavar="N",
                    help="números seguidos sem nota antes de parar (padrão 5: cobre inutilizações)")
    ap.add_argument("--intervalo", type=float, default=INTERVALO, metavar="SEG",
                    help=f"segundos entre consultas (padrão {INTERVALO:g})")
    ap.add_argument("--limite", type=int, default=LIMITE, metavar="N",
                    help=f"máximo de consultas por rodada (padrão {LIMITE}); o resto fica para a próxima")
    ap.add_argument("--historico", type=int, default=300, metavar="N",
                    help="na primeira vez, quantos números olhar para trás da referência (padrão 300)")
    ap.add_argument("--reconsultar", action="store_true",
                    help="consulta de novo a situação das notas já conhecidas (pedido do cliente)")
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
    INTERVALO, LIMITE = max(1.0, a.intervalo), max(10, a.limite)
    if a.numero is not None:
        try:
            return procurar_numero(s, p, amb, a.numero, pasta)
        except Pausa as e:
            print(f"PAROU: {e}.")
            return 3
    if a.competencia:
        return competencia(s, p, chave, amb, a.competencia, a.tolerancia, a.historico, a.reconsultar, pasta)
    if a.varrer:
        try:
            return varrer(s, p, chave, amb, a.varrer, pasta)
        except Pausa as e:
            print(f"PAROU: {e}.")
            return 3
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
        except Pausa as e:
            print(f"[{nome}] PAROU: {e}.")
            return 3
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
    elif c2 in ("562", "613"):
        print(f"PARCIAL: veio a rejeição {c2}, mas SEM a chave na resposta. Só dá para confirmar que o número existe.")
    else:
        print(f"NÃO: com o cNF errado a resposta foi cStat {c2}. Sem a chave, precisamos de outra fonte (Fluvi/emissor).")
    if "3-proxima" in resultado:
        c3, dev3 = resultado["3-proxima"]
        print(f"Número seguinte: cStat {c3}" + (f", chave {dev3}" if dev3 else ""))
    print(f"\nRespostas guardadas em {pasta}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
