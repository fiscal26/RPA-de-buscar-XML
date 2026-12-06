"""Leitura das páginas da consulta completa da NF-e no Portal Nacional (www.nfe.fazenda.gov.br), para o teste local
servidor/testar_nfe_completa_an.py.

Só funções puras: recebem o HTML e devolvem um resumo que pode ir para a tela e para o chat, porque guarda apenas
endereço, nomes de campos, textos de botões e abas, contagem de produtos e a mensagem de erro do portal. Nada de
nome, CNPJ, valor ou produto da nota.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlparse

# A consulta "resumo" do portal mostra a nota inteira e o botão "Download do documento" (pede o certificado);
# foi o caminho que funcionou à mão em 06/12/2026.
CONSULTA_NFE = "https://www.nfe.fazenda.gov.br/portal/consultaRecaptcha.aspx?tipoConsulta=resumo&tipoConteudo=7PhJ+gAVw2g="
ORIGENS_CERTIFICADO = (
    "https://www.nfe.fazenda.gov.br",
    "https://dfe-portal.svrs.rs.gov.br",
    "https://sso.acesso.gov.br",
    "https://certificado.sso.acesso.gov.br",
)
PLAYWRIGHT_MINIMO = (1, 46)

_ABA = re.compile(r"aba|tab", re.I)
_ERRO = re.compile(r"erro|mensage|alert|aviso", re.I)
_PRODUTOS = re.compile(r"produtos\s+e\s+servi", re.I)
_DOWNLOAD = re.compile(r"download|baixar", re.I)
_CHAVE = re.compile(r"chave", re.I)
_CHAVE_ACESSO = re.compile(r"chave\s*_?acesso", re.I)
_BUSCA = re.compile(r"palavra|busca", re.I)


@dataclass
class ResumoPagina:
    endereco: str
    titulo: str = ""
    captcha: str = ""
    campo_chave: str = ""
    botoes: list[str] = field(default_factory=list)
    abas: list[str] = field(default_factory=list)
    produtos: int = 0
    download: str = ""
    erro: str = ""

    @property
    def tem_produtos(self) -> bool:
        return any(_PRODUTOS.search(a) for a in self.abas)

    def texto(self) -> str:
        linhas = [self.endereco, f"   título: {self.titulo or '-'}", f"   captcha: {self.captcha or 'não'}",
                  f"   campo da chave: {self.campo_chave or 'não'}",
                  f"   botões: {', '.join(self.botoes[:15]) or 'nenhum'}",
                  f"   abas: {', '.join(self.abas) or 'nenhuma'}"]
        if self.tem_produtos:
            linhas.append(f"   produtos na nota: {self.produtos}")
        if self.download:
            linhas.append(f"   botão de download: {self.download}")
        if self.erro:
            linhas.append(f"   mensagem do portal: {self.erro}")
        return "\n".join(linhas)


def _limpo(texto: str) -> str:
    return re.sub(r"\s+", " ", texto or "").strip()


def _doc(html: str):
    import lxml.html

    if not html.strip():
        return None
    return lxml.html.fromstring(html)


def captcha(html: str) -> str:
    baixo = (html or "").lower()
    if "hcaptcha" in baixo or "h-captcha" in baixo:
        return "hCaptcha"
    if "recaptcha" in baixo:
        return "reCAPTCHA"
    return ""


_CERTIFICADO_GOVBR = re.compile(r"certificado\s+digital", re.I)


def proximo_clique(r: "ResumoPagina") -> str | None:
    """No login do gov.br, o botão do acesso pelo certificado digital do próprio cliente. Nada mais: com captcha na
    tela, ou fora do gov.br, quem age é a pessoa na janela."""
    if r.captcha or "acesso.gov.br" not in r.endereco:
        return None
    return next((b for b in r.botoes if _CERTIFICADO_GOVBR.search(b)), None)


def ambiente_com_cadeia(ambiente: dict, cadeia: Path | None) -> dict:
    """O Playwright confere o servidor com a lista do próprio Node, que não tem a ICP-Brasil (é o erro "unable to get
    local issuer certificate"). Acrescenta a cadeia oficial do ITI, sem desligar a conferência."""
    if cadeia is None:
        return dict(ambiente)
    return {**ambiente, "NODE_EXTRA_CA_CERTS": str(cadeia)}


def playwright_aceita_certificado(versao: str) -> bool:
    partes = re.findall(r"\d+", versao or "")
    if len(partes) < 2:
        return False
    return (int(partes[0]), int(partes[1])) >= PLAYWRIGHT_MINIMO


def _botoes(doc) -> list[str]:
    textos = []
    for el in doc.iter("input", "button"):
        padrao = "submit" if el.tag == "button" else ""
        tipo = (el.get("type") or padrao).lower()
        if tipo not in ("submit", "button", "image"):
            continue
        t = _limpo(el.get("value") or el.text_content() or el.get("title") or el.get("alt") or "")
        if t and t not in textos:
            textos.append(t)
    return textos


def _abas(doc) -> list[str]:
    abas = []
    for a in doc.iter("a"):
        alvo = a.get("href") or ""
        pai = a.getparent()
        avo = pai.getparent() if pai is not None else None
        perto = " ".join(x.get("id", "") + " " + x.get("class", "") for x in (pai, avo) if x is not None)
        if alvo.startswith("#") and (_ABA.search(alvo) or _ABA.search(perto)):
            t = _limpo(a.text_content())
            if t and t not in abas:
                abas.append(t)
    return abas


def _campo_chave(doc) -> str:
    """O campo da chave de acesso: maxlength 44 ou nome com "ChaveAcesso". A busca do site (txtPalavraChave) também
    tem "chave" no nome e vem antes na página, por isso fica só como último recurso."""
    candidatos = [el for el in doc.iter("input") if (el.get("type") or "text").lower() == "text"]
    nomes = [((el.get("id") or "") + " " + (el.get("name") or ""), el) for el in candidatos]
    for teste in (lambda n, el: el.get("maxlength") == "44" or _CHAVE_ACESSO.search(n),
                  lambda n, el: _CHAVE.search(n) and not _BUSCA.search(n)):
        for nome, el in nomes:
            if teste(nome, el):
                return el.get("id") or el.get("name") or ""
    return ""


def _erro(doc) -> str:
    for el in doc.iter("span", "div", "p", "li"):
        marca = (el.get("id") or "") + " " + (el.get("class") or "")
        if _ERRO.search(marca):
            t = _limpo(el.text_content())
            if t:
                return t[:300]
    return ""


def _produtos(doc) -> int:
    for a in doc.iter("a"):
        alvo = a.get("href") or ""
        if not (alvo.startswith("#") and _PRODUTOS.search(a.text_content())):
            continue
        aba = doc.get_element_by_id(alvo[1:], None)
        if aba is not None:
            return len(aba.xpath(".//table[contains(concat(' ', normalize-space(@class), ' '), ' toggle ')]"))
    return 0


def resumir(url: str, html: str) -> ResumoPagina:
    u = urlparse(url)
    r = ResumoPagina(endereco=f"{u.hostname or ''}{u.path}")
    doc = _doc(html or "")
    if doc is None:
        return r
    titulo = doc.find(".//title")
    r.titulo = _limpo(titulo.text_content()) if titulo is not None else ""
    r.captcha = captcha(html)
    r.campo_chave = _campo_chave(doc)
    r.botoes = _botoes(doc)
    r.abas = _abas(doc)
    r.produtos = _produtos(doc) if r.tem_produtos else 0
    links = [_limpo(a.text_content()) for a in doc.iter("a")]
    r.download = next((t for t in r.botoes + links if t and _DOWNLOAD.search(t)), "")
    r.erro = _erro(doc)
    return r


# --- cadeia do servidor -----------------------------------------------------------------------------------------
# O site da Receita não manda a AC intermediária junto com o próprio certificado. Edge e Chrome a buscam sozinhos
# pelo endereço "caIssuers" (AIA) gravado no certificado; o Node do Playwright não, e recusa o site ("unable to get
# local issuer certificate"). Aqui seguimos o mesmo AIA e entregamos as ACs ao Node: a conferência continua ligada.

MAX_NIVEIS = 4


def ler_certificados(dados: bytes) -> list:
    """Certificados de um arquivo de AC em PEM (um ou vários), DER ou PKCS#7 (.p7c/.p7b)."""
    from cryptography import x509
    from cryptography.hazmat.primitives.serialization import pkcs7

    leitores = (x509.load_pem_x509_certificates, lambda d: [x509.load_der_x509_certificate(d)],
                pkcs7.load_der_pkcs7_certificates, pkcs7.load_pem_pkcs7_certificates)
    for ler in leitores:
        try:
            certs = ler(dados)
        except ValueError:
            continue
        if certs:
            return list(certs)
    return []


def endereco_do_emissor(cert) -> str:
    from cryptography import x509
    from cryptography.x509.oid import AuthorityInformationAccessOID

    try:
        aia = cert.extensions.get_extension_for_class(x509.AuthorityInformationAccess).value
    except x509.ExtensionNotFound:
        return ""
    for desc in aia:
        if desc.access_method == AuthorityInformationAccessOID.CA_ISSUERS:
            return desc.access_location.value
    return ""


def _autoassinado(cert) -> bool:
    return cert.issuer == cert.subject


def subir_cadeia(cert, baixar) -> tuple[list, list[str]]:
    """Segue o AIA a partir do certificado do site e devolve as ACs intermediárias, sem a raiz. `baixar(url) -> bytes`.
    As intermediárias não bastam sozinhas: a cadeia ainda precisa fechar numa raiz que já é confiável."""
    achados, avisos = [], []
    atual = cert
    for _ in range(MAX_NIVEIS):
        if _autoassinado(atual):
            break
        url = endereco_do_emissor(atual)
        if not url:
            break
        try:
            certs = ler_certificados(baixar(url))
        except OSError as e:
            avisos.append(f"não consegui baixar {url}: {e}")
            break
        emissor = next((c for c in certs if c.subject == atual.issuer), None)
        if emissor is None:
            avisos.append(f"{url} não trouxe a AC que emitiu {atual.subject.rfc4514_string()}")
            break
        if _autoassinado(emissor):
            break  # raiz só vale se já for confiável (Windows, Node ou ITI); nunca a que veio pelo AIA
        achados.append(emissor)
        atual = emissor
    return achados, avisos


def juntar_pem(destino: Path, arquivos: list[Path], extras: list) -> Path:
    """Um PEM só, sem repetição, com as ACs dos arquivos que existirem e as achadas pelo AIA."""
    from cryptography.hazmat.primitives.serialization import Encoding

    vistos, blocos = set(), []
    certs = [c for a in arquivos if a and Path(a).exists() for c in ler_certificados(Path(a).read_bytes())]
    for c in certs + list(extras):
        pem = c.public_bytes(Encoding.PEM)
        if pem not in vistos:
            vistos.add(pem)
            blocos.append(pem)
    destino.parent.mkdir(parents=True, exist_ok=True)
    destino.write_bytes(b"".join(blocos))
    return destino
