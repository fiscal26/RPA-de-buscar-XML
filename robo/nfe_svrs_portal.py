"""XML autorizado de uma NF-e (55) emitida, pela consulta completa do Portal DF-e da SVRS, com o A1 do emitente.

Por que este caminho: o Ambiente Nacional NÃO entrega ao emitente as notas que ele mesmo emitiu (NT 2014.002,
regra H17, rejeição 641 "NF-e indisponível para o emitente"). A SVRS, autorizadora da NF-e do RN e de outras UFs,
mantém na consulta completa o botão "Download Arquivo da NF-e" para quem apresenta certificado digital
relacionado com a nota (aviso da SVRS de 07/08/2019). Desde 10/2025 as consultas de pessoa jurídica no portal
são feitas com certificado digital (sem reCAPTCHA).

O caminho dentro do portal (endereços, formulários, botões) ainda não foi visto com um certificado real: este
módulo percorre as páginas procurando, nesta ordem, o campo da chave, o botão de download do XML, a consulta
completa e o acesso com certificado. `servidor/testar_xml_nfe_svrs.py` roda o mesmo percurso e mostra cada passo
(endereços, formulários e botões, sem o conteúdo da nota) para ajustar o caminho depois do primeiro teste real.

Só aceita o arquivo se ele for o nfeProc da própria chave, com protocolo de autorização e do mesmo CNPJ emitente.
"""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urljoin, urlparse

log = logging.getLogger("robo_xml")

INICIO = "https://dfe-portal.svrs.rs.gov.br/Nfe/Consulta"
HOSTS_PERMITIDOS = ("svrs.rs.gov.br", "sefazvirtual.rs.gov.br")
MAX_PASSOS = 8

_TXT_DOWNLOAD = re.compile(r"download|baixar\s+(o\s+)?(arquivo|xml)", re.I)
_TXT_COMPLETA = re.compile(r"consulta\s+completa|visualizar\s+completa|completa", re.I)
_TXT_CERTIFICADO = re.compile(r"certificado", re.I)
_CAMPO_CHAVE = re.compile(r"chave", re.I)


class ErroPortalSvrs(Exception):
    pass


@dataclass
class Passo:
    url: str
    status: int
    tipo: str
    acao: str = ""
    formularios: list[dict] = field(default_factory=list)
    botoes: list[str] = field(default_factory=list)

    def resumo(self) -> str:
        """Uma linha por passo, sem o conteúdo da nota (só endereços, nomes de campos e textos de botões)."""
        forms = "; ".join(f"{f['metodo']} {f['acao']} campos={','.join(f['campos'])}" for f in self.formularios) or "nenhum"
        return (f"{self.status} {self.tipo or '?'} {self.url}\n      formulários: {forms}\n"
                f"      botões/links: {', '.join(self.botoes[:15]) or 'nenhum'}\n      próximo passo: {self.acao or '(parou)'}")


@dataclass
class Resultado:
    xml: bytes | None = None
    problema: str = ""
    passos: list[Passo] = field(default_factory=list)


def _texto(el) -> str:
    return re.sub(r"\s+", " ", " ".join(el.itertext()) + " " + (el.get("value") or "") + " " + (el.get("title") or "")).strip()


def _host_ok(url: str) -> bool:
    host = urlparse(url).hostname or ""
    return any(host == h or host.endswith("." + h) for h in HOSTS_PERMITIDOS)


def xml_valido(conteudo: bytes, chave: str) -> str:
    """"" se o arquivo é o nfeProc autorizado da chave e do mesmo emitente; senão, o motivo."""
    from lxml import etree

    try:
        raiz = etree.fromstring(conteudo, parser=etree.XMLParser(resolve_entities=False, no_network=True))
    except etree.XMLSyntaxError:
        return "o arquivo baixado não é um XML"

    def achar(no, nome):
        return next((e for e in no.iter() if isinstance(e.tag, str) and etree.QName(e).localname == nome), None)

    inf = achar(raiz, "infNFe")
    prot = achar(raiz, "infProt")
    if inf is None or prot is None:
        return "o XML baixado não tem a nota e o protocolo de autorização (nfeProc)"
    if (inf.get("Id") or "").removeprefix("NFe") != chave:
        return "o XML baixado é de outra chave"
    cstat = achar(prot, "cStat")
    chprot = achar(prot, "chNFe")
    if chprot is None or chprot.text != chave or cstat is None or cstat.text not in ("100", "150"):
        return "o protocolo do XML baixado não é de autorização desta chave"
    emit = achar(inf, "emit")
    cnpj = achar(emit, "CNPJ") if emit is not None else None
    if cnpj is None or cnpj.text != chave[6:20]:
        return "o XML baixado é de outro emitente"
    return ""


def _eh_xml(r) -> bool:
    tipo = (r.headers.get("Content-Type") or "").lower()
    inicio = r.content[:400].lstrip()
    return "xml" in tipo and b"<html" not in inicio.lower() or inicio.startswith(b"<?xml") or b"<nfeProc" in inicio


def _formularios(doc) -> list[dict]:
    saida = []
    for f in doc.forms:
        saida.append({"metodo": (f.method or "GET").upper(), "acao": f.action or "",
                      "campos": [i.name for i in f.inputs if getattr(i, "name", None)]})
    return saida


def _submeter(sessao, base: str, form, extras: dict, timeout: int):
    valores = dict(form.form_values())
    valores.update(extras)
    destino = urljoin(base, form.action or base)
    if not _host_ok(destino):
        raise ErroPortalSvrs(f"o formulário leva para fora da SVRS ({urlparse(destino).hostname})")
    if (form.method or "GET").upper() == "POST":
        return sessao.post(destino, data=valores, timeout=timeout)
    return sessao.get(destino, params=valores, timeout=timeout)


def baixar_xml(sessao, chave: str, *, inicio: str = INICIO, diagnostico: Path | None = None, timeout: int = 60) -> Resultado:
    """Percorre a consulta do portal até o download do XML. `sessao` é um requests.Session com o A1 (mTLS)."""
    import lxml.html

    res = Resultado()
    usados: set[str] = set()
    try:
        r = sessao.get(inicio, timeout=timeout)
    except Exception as e:  # rede, TLS
        res.problema = f"sem contato com o portal da SVRS: {e}"
        return res
    for n in range(MAX_PASSOS):
        passo = Passo(r.url, r.status_code, (r.headers.get("Content-Type") or "").split(";")[0])
        res.passos.append(passo)
        if diagnostico is not None:
            diagnostico.mkdir(parents=True, exist_ok=True)
            (diagnostico / f"passo{n + 1}.{'xml' if _eh_xml(r) else 'html'}").write_bytes(r.content)
        if not _host_ok(r.url):
            res.problema = f"o portal mandou para {urlparse(r.url).hostname} (login gov.br ou outro site)"
            return res
        if r.status_code >= 400:
            res.problema = f"o portal da SVRS respondeu HTTP {r.status_code}"
            return res
        if _eh_xml(r):
            motivo = xml_valido(r.content, chave)
            if motivo:
                res.problema = motivo
            else:
                res.xml = r.content
            return res
        try:
            html = r.content.decode("utf-8")
        except UnicodeDecodeError:
            html = r.content.decode("latin-1")
        doc = lxml.html.fromstring(re.sub(r"^\s*<\?xml[^>]*>", "", html), base_url=r.url)
        passo.formularios = _formularios(doc)
        clicaveis = doc.xpath("//a[@href] | //button | //input[@type='submit' or @type='button']")
        passo.botoes = [t for t in (_texto(e)[:40] for e in clicaveis) if t]
        try:
            proximo = _proximo(sessao, doc, r.url, chave, clicaveis, usados, timeout, passo)
        except ErroPortalSvrs as e:
            res.problema = str(e)
            return res
        except Exception as e:  # rede no meio do percurso
            res.problema = f"o portal da SVRS parou de responder: {e}"
            return res
        if proximo is None:
            texto = re.sub(r"\s+", " ", doc.text_content())
            erro = re.search(r"(rejei[çc][ãa]o[^.]{0,120}|n[ãa]o (foi )?encontrad[ao][^.]{0,80}|certificado[^.]{0,100})", texto, re.I)
            res.problema = ("o portal da SVRS não mostrou o download do XML"
                            + (f" (a página diz: {erro.group(1).strip()[:140]})" if erro else ""))
            return res
        r = proximo
    res.problema = "o portal da SVRS não chegou ao XML em 8 passos"
    return res


def _proximo(sessao, doc, url, chave, clicaveis, usados, timeout, passo):
    # 1. formulário com o campo da chave (uma vez por formulário)
    for f in doc.forms:
        campos = [i for i in f.inputs if getattr(i, "name", None) and (getattr(i, "type", "text") or "text") in ("text", "search", "tel", "number")]
        alvo = next((i for i in campos if _CAMPO_CHAVE.search(i.name or "") or _CAMPO_CHAVE.search(i.get("id") or "")
                     or _CAMPO_CHAVE.search(i.get("placeholder") or "")), None)
        marca = f"form:{f.action}:{alvo.name if alvo is not None else ''}"
        if alvo is not None and marca not in usados:
            usados.add(marca)
            passo.acao = f"preencher a chave no campo {alvo.name} e enviar"
            return _submeter(sessao, url, f, {alvo.name: chave}, timeout)
    # 2. download do XML, 3. consulta completa, 4. acesso com certificado
    for padrao, descricao in ((_TXT_DOWNLOAD, "download do XML"), (_TXT_COMPLETA, "consulta completa"),
                              (_TXT_CERTIFICADO, "acesso com certificado")):
        for el in clicaveis:
            texto = _texto(el)
            if not padrao.search(texto):
                continue
            marca = f"{descricao}:{texto[:40]}:{el.get('href') or el.get('name') or ''}"
            if marca in usados:
                continue
            usados.add(marca)
            passo.acao = f"{descricao} ({texto[:40]})"
            href = el.get("href")
            if el.tag == "a" and href and not href.lower().startswith("javascript"):
                destino = urljoin(url, href)
                if not _host_ok(destino):
                    raise ErroPortalSvrs(f"o link leva para fora da SVRS ({urlparse(destino).hostname})")
                return sessao.get(destino, timeout=timeout)
            form = next((a for a in el.iterancestors("form")), None)
            if form is None and el.get("form"):
                form = next((f for f in doc.forms if f.get("id") == el.get("form")), None)
            if form is not None:
                extras = {el.get("name"): el.get("value") or ""} if el.get("name") else {}
                return _submeter(sessao, url, form, extras, timeout)
    return None
