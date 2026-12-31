"""Monitor Fiscal: NF-e destinadas à empresa, pelo Ambiente Nacional da NF-e, com o certificado A1 dela.

- NFeDistribuicaoDFe (distNSU): tudo o que é novo para o CNPJ desde o último NSU (notas de qualquer estado em que
  a empresa é a destinatária ou foi autorizada a baixar o XML, e os eventos delas, como o cancelamento);
- para a nota que vem só em resumo, manifesta a "Ciência da Operação" (evento 210210, assinado com o A1) e busca o
  XML completo pela chave (consChNFe);
- salva o XML e o DANFE em PDF em <empresa>/<MMAAAA>/NF-e Recebidas/ (o mês é o da emissão);
- respeita a regra do Ambiente Nacional: sem documento novo (ultNSU = maxNSU) ou "consumo indevido" (656), só
  depois de 1 hora.

Endereços e regras: veja NFE.md.
"""
from __future__ import annotations

import base64
import gzip
import hashlib
import logging
import os
import re
import threading
import time
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from armazenamento import (ArmazenamentoOcupado, ContextoArmazenamento, IdentidadeArmazenamentoInvalida, abrir_empresa,
                           area_do_contexto, arquivo_validado, criar_subpasta_validada, pasta_da_competencia,
                           publicar_arquivo, registrar_versao_anterior)

log = logging.getLogger("robo_xml")

NS = "http://www.portalfiscal.inf.br/nfe"
_DSIG = "http://www.w3.org/2000/09/xmldsig#"
DISTRIBUICAO = {"1": "https://www1.nfe.fazenda.gov.br/NFeDistribuicaoDFe/NFeDistribuicaoDFe.asmx",
                "2": "https://hom1.nfe.fazenda.gov.br/NFeDistribuicaoDFe/NFeDistribuicaoDFe.asmx"}
EVENTO = {"1": "https://www.nfe.fazenda.gov.br/NFeRecepcaoEvento4/NFeRecepcaoEvento4.asmx",
          "2": "https://hom1.nfe.fazenda.gov.br/NFeRecepcaoEvento4/NFeRecepcaoEvento4.asmx"}
_ACAO_DIST = "http://www.portalfiscal.inf.br/nfe/wsdl/NFeDistribuicaoDFe/nfeDistDFeInteresse"
_ACAO_EVENTO = "http://www.portalfiscal.inf.br/nfe/wsdl/NFeRecepcaoEvento4/nfeRecepcaoEvento"
PASTA_RECEBIDAS = "NF-e Recebidas"
CANCELAMENTO = "110111"
CIENCIA = "210210"
TENTATIVAS_ILEGIVEL = 3  # rodadas com o cursor parado antes do documento que não abre; depois segue e registra a lacuna
DIAS_ILEGIVEL = 90  # a SEFAZ guarda o documento por cerca de 90 dias: até lá, uma nova tentativa por dia
DIAS_AVISO_ILEGIVEL = 120  # um mês além do prazo da SEFAZ: o aviso já cumpriu o papel e o registro sai
LACUNAS_POR_RODADA = 5
LIMITE_CONSULTAS_PONTUAIS = 20  # consChNFe e consNSU compartilham a cota por hora
ESPERA_SEFAZ_MINUTOS = 61
XML_FORA_PRAZO = "632"
ORIGEM = "nfe_recebidas"
CONFIRMAR_A_CADA_SEGUNDOS = 30  # antes de cada gravação; antes de cada ciência a confirmação é sempre feita
_FUSO = timezone(timedelta(hours=-3))


class ReservaMonitorPerdida(Exception):
    """A tentativa deixou de valer (venceu, outra execução reservou ou o escritório foi suspenso): nenhum efeito novo."""


class ConfirmacaoIndisponivel(ReservaMonitorPerdida):
    """O portal não respondeu à confirmação (5xx, rede, resposta ilegível). Sem confirmação não há efeito novo: a rodada
    termina sem concluir, e o NSU do banco não avança (o que já foi gravado volta e é idempotente). A causa original
    fica em __cause__ (ex.: ContratoPortalIndisponivel, que para o robô)."""


class ErroSefaz(Exception):
    pass


# ====================================================================== XML
def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _achar(no, nome: str):
    for e in no.iter():
        if _local(e.tag) == nome:
            return e
    return None


def _txt(no, nome: str) -> str:
    e = _achar(no, nome) if no is not None else None
    return (e.text or "").strip() if e is not None and e.text else ""


def _num(no, nome: str):
    try:
        return round(float(_txt(no, nome)), 2)
    except ValueError:
        return None


def _so_digitos(texto: str) -> str:
    return re.sub(r"\D", "", texto or "")


@dataclass
class Documento:
    nsu: int
    esquema: str      # resNFe_v1.01.xsd, procNFe_v4.00.xsd, resEvento_v1.01.xsd, procEventoNFe_v1.00.xsd
    xml: bytes


@dataclass
class Retorno:
    cstat: str = ""
    motivo: str = ""
    ult_nsu: int = 0
    max_nsu: int = 0
    documentos: list[Documento] = field(default_factory=list)
    ilegiveis: int = 0  # docZip que não abriu (base64/gzip inválido): contado, nunca em silêncio
    nsus_ilegiveis: list[int] = field(default_factory=list)  # 0: a resposta não informou o NSU


@dataclass
class Nota:
    chave: str
    numero: str = ""
    serie: str = ""
    emitente_cnpj: str = ""
    emitente_nome: str = ""
    emitente_uf: str = ""
    valor: float | None = None
    emissao: str = ""          # ISO com fuso
    situacao: str = "autorizada"
    completa: bool = False
    manifestada: bool = False
    pdf: bool = False
    xml_consultado: bool = False
    xml_fora_prazo: bool = False

    def para_portal(self) -> dict:
        d = {k: getattr(self, k) for k in ("chave", "numero", "serie", "emitente_cnpj", "emitente_nome", "emitente_uf",
                                           "valor", "situacao", "completa", "manifestada", "pdf")}
        d["emissao"] = self.emissao or None
        if self.xml_consultado:
            d.update(xml_consultado=True, xml_fora_prazo=self.xml_fora_prazo)
        return d


def _uf_da_chave(chave: str) -> str:
    return _UF.get(chave[:2], "")


_UF = {"11": "RO", "12": "AC", "13": "AM", "14": "RR", "15": "PA", "16": "AP", "17": "TO", "21": "MA", "22": "PI",
       "23": "CE", "24": "RN", "25": "PB", "26": "PE", "27": "AL", "28": "SE", "29": "BA", "31": "MG", "32": "ES",
       "33": "RJ", "35": "SP", "41": "PR", "42": "SC", "43": "RS", "50": "MS", "51": "MT", "52": "GO", "53": "DF"}


def ler_retorno(conteudo: bytes) -> Retorno:
    """retDistDFeInt (dentro do envelope SOAP): situação, NSUs e os documentos (base64 + gzip)."""
    import xml.etree.ElementTree as ET
    try:
        raiz = ET.fromstring(conteudo)
    except ET.ParseError as e:
        raise ErroSefaz(f"resposta ilegível do Ambiente Nacional: {e}") from e
    ret = _achar(raiz, "retDistDFeInt")
    if ret is None:
        falha = _txt(raiz, "Text") or _txt(raiz, "faultstring")
        raise ErroSefaz(f"o Ambiente Nacional não respondeu à consulta{': ' + falha if falha else ''}")
    r = Retorno(cstat=_txt(ret, "cStat"), motivo=_txt(ret, "xMotivo"))
    r.ult_nsu = int(_txt(ret, "ultNSU") or 0)
    r.max_nsu = int(_txt(ret, "maxNSU") or 0)
    for doc in ret.iter():
        if _local(doc.tag) != "docZip":
            continue
        try:
            xml = gzip.decompress(base64.b64decode("".join((doc.text or "").split()), validate=True))
        except (ValueError, OSError, EOFError):
            r.ilegiveis += 1
            r.nsus_ilegiveis.append(int(doc.get("NSU") or 0))
            continue
        r.documentos.append(Documento(int(doc.get("NSU") or 0), doc.get("schema") or "", xml))
    return r


def ler_resumo(xml: bytes) -> Nota | None:
    """resNFe: o resumo da nota destinada (antes da manifestação)."""
    import xml.etree.ElementTree as ET
    raiz = ET.fromstring(xml)
    chave = _txt(raiz, "chNFe")
    if len(chave) != 44:
        return None
    sit = _txt(raiz, "cSitNFe")
    return Nota(chave=chave, numero=str(int(chave[25:34])), serie=str(int(chave[22:25])),
                emitente_cnpj=_txt(raiz, "CNPJ") or _txt(raiz, "CPF"), emitente_nome=_txt(raiz, "xNome"),
                emitente_uf=_uf_da_chave(chave), valor=_num(raiz, "vNF"), emissao=_txt(raiz, "dhEmi"),
                situacao={"2": "denegada", "3": "cancelada"}.get(sit, "autorizada"))


def ler_nota(xml: bytes) -> Nota | None:
    """procNFe (ou NFe): a nota completa."""
    import xml.etree.ElementTree as ET
    raiz = ET.fromstring(xml)
    inf = _achar(raiz, "infNFe")
    if inf is None:
        return None
    chave = (inf.get("Id") or "").removeprefix("NFe") or _txt(raiz, "chNFe")
    if len(chave) != 44:
        return None
    ide, emit, total = _achar(inf, "ide"), _achar(inf, "emit"), _achar(inf, "ICMSTot")
    cstat = _txt(_achar(raiz, "protNFe"), "cStat") if _achar(raiz, "protNFe") is not None else ""
    return Nota(chave=chave, numero=_txt(ide, "nNF"), serie=_txt(ide, "serie"),
                emitente_cnpj=(_txt(emit, "CNPJ") or _txt(emit, "CPF")) if emit is not None else "",
                emitente_nome=_txt(emit, "xNome") if emit is not None else "",
                emitente_uf=_txt(_achar(emit, "enderEmit"), "UF") if emit is not None and _achar(emit, "enderEmit") is not None
                else _uf_da_chave(chave),
                valor=_num(total, "vNF") if total is not None else None,
                emissao=_txt(ide, "dhEmi") or _txt(ide, "dEmi"),
                situacao="denegada" if cstat in ("110", "301", "302", "303") else "autorizada", completa=True)


def ler_evento(xml: bytes) -> tuple[str, str]:
    """resEvento / procEventoNFe: (chave, tpEvento)."""
    import xml.etree.ElementTree as ET
    raiz = ET.fromstring(xml)
    return _txt(raiz, "chNFe"), _txt(raiz, "tpEvento")


def sequencia_evento(xml: bytes) -> str:
    """nSeqEvento (1 a 20): duas CC-e da mesma nota não se sobrescrevem."""
    import xml.etree.ElementTree as ET
    seq = _txt(ET.fromstring(xml), "nSeqEvento")
    return seq if re.fullmatch(r"[0-9]{1,2}", seq or "") else "1"


# ====================================================================== assinatura (XMLDSig do evento)
def _c14n(elemento) -> bytes:
    """C14N inclusivo de um elemento como o verificador da SEFAZ calcula. O elemento é copiado para um documento
    próprio (com os namespaces que ele usa) antes de canonicalizar: a libxml2 errava o C14N de um trecho dentro de
    outro documento quando o namespace padrão muda no meio (o evento é da NF-e e a assinatura do XMLDSig) e
    punha xmlns="" em <Transforms>; a SEFAZ calculava outro texto e recusava com 297 (Assinatura difere do calculado)."""
    from lxml import etree
    return etree.tostring(etree.fromstring(etree.tostring(elemento)), method="c14n")


def assinar(evento_xml: bytes, chave_privada, certificado) -> bytes:
    """Assina o infEvento como o manual da NF-e pede: enveloped, C14N, RSA-SHA1, com o certificado em KeyInfo."""
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import padding
    from cryptography.hazmat.primitives.serialization import Encoding
    from lxml import etree

    raiz = etree.fromstring(evento_xml)
    inf = raiz.find(f"{{{NS}}}infEvento")
    if inf is None:
        raise ErroSefaz("evento sem infEvento")
    digest = base64.b64encode(hashlib.sha1(_c14n(inf)).digest()).decode()
    c14n = "http://www.w3.org/TR/2001/REC-xml-c14n-20010315"
    assinatura = etree.SubElement(raiz, f"{{{_DSIG}}}Signature", nsmap={None: _DSIG})
    info = etree.SubElement(assinatura, f"{{{_DSIG}}}SignedInfo")
    etree.SubElement(info, f"{{{_DSIG}}}CanonicalizationMethod", Algorithm=c14n)
    etree.SubElement(info, f"{{{_DSIG}}}SignatureMethod", Algorithm=f"{_DSIG}rsa-sha1")
    ref = etree.SubElement(info, f"{{{_DSIG}}}Reference", URI="#" + inf.get("Id"))
    trans = etree.SubElement(ref, f"{{{_DSIG}}}Transforms")
    etree.SubElement(trans, f"{{{_DSIG}}}Transform", Algorithm=f"{_DSIG}enveloped-signature")
    etree.SubElement(trans, f"{{{_DSIG}}}Transform", Algorithm=c14n)
    etree.SubElement(ref, f"{{{_DSIG}}}DigestMethod", Algorithm=f"{_DSIG}sha1")
    etree.SubElement(ref, f"{{{_DSIG}}}DigestValue").text = digest
    valor = chave_privada.sign(_c14n(info), padding.PKCS1v15(), hashes.SHA1())
    etree.SubElement(assinatura, f"{{{_DSIG}}}SignatureValue").text = base64.b64encode(valor).decode()
    x509 = etree.SubElement(etree.SubElement(etree.SubElement(assinatura, f"{{{_DSIG}}}KeyInfo"), f"{{{_DSIG}}}X509Data"),
                            f"{{{_DSIG}}}X509Certificate")
    x509.text = base64.b64encode(certificado.public_bytes(Encoding.DER)).decode()
    return etree.tostring(raiz)


def evento_ciencia(cnpj: str, chave: str, ambiente: str = "1", agora: datetime | None = None) -> bytes:
    agora = (agora or datetime.now(_FUSO)).astimezone(_FUSO).replace(microsecond=0)
    return (f'<evento xmlns="{NS}" versao="1.00"><infEvento Id="ID{CIENCIA}{chave}01"><cOrgao>91</cOrgao>'
            f"<tpAmb>{ambiente}</tpAmb><CNPJ>{cnpj}</CNPJ><chNFe>{chave}</chNFe><dhEvento>{agora.isoformat()}</dhEvento>"
            f"<tpEvento>{CIENCIA}</tpEvento><nSeqEvento>1</nSeqEvento><verEvento>1.00</verEvento>"
            '<detEvento versao="1.00"><descEvento>Ciencia da Operacao</descEvento></detEvento></infEvento></evento>').encode()


# ====================================================================== cliente (SOAP 1.2 com o A1)
def _envelope(corpo: str) -> bytes:
    return ('<?xml version="1.0" encoding="utf-8"?><soap12:Envelope xmlns:soap12="http://www.w3.org/2003/05/soap-envelope">'
            f"<soap12:Body>{corpo}</soap12:Body></soap12:Envelope>").encode()


class ClienteNfe:
    """Fala com o Ambiente Nacional da NF-e. `sessao` é um requests.Session com o A1 (nfse.sessao_com_certificado)."""

    def __init__(self, sessao, cnpj: str, uf: str = "25", ambiente: str = "1", dormir=time.sleep, assinador=None):
        self.sessao = sessao
        self.cnpj = _so_digitos(cnpj)
        self.uf = uf
        self.ambiente = ambiente
        self.dormir = dormir
        self.assinador = assinador  # função(xml) -> xml assinado (o A1 só vive na memória)

    def _post(self, url: str, acao: str, corpo: str, tentativas: int = 3) -> bytes:
        cab = {"Content-Type": f'application/soap+xml; charset=utf-8; action="{acao}"'}
        for tentativa in range(tentativas):
            try:
                r = self.sessao.post(url, data=_envelope(corpo), headers=cab, timeout=90)
            except Exception as e:  # rede, TLS
                if tentativa == tentativas - 1:
                    raise ErroSefaz(f"sem contato com o Ambiente Nacional da NF-e: {e}") from e
                self.dormir(5 * (tentativa + 1))
                continue
            if (r.status_code >= 500 and tentativa < tentativas - 1
                    and b"retDistDFeInt" not in r.content and b"retEnvEvento" not in r.content):
                self.dormir(5 * (tentativa + 1))
                continue
            if r.status_code == 403:
                raise ErroSefaz("o Ambiente Nacional recusou o certificado (403): confira se o A1 é da empresa ou da matriz")
            return r.content
        raise ErroSefaz("o Ambiente Nacional da NF-e não respondeu")

    def _dist(self, pedido: str, tentativas: int = 3) -> Retorno:
        corpo = (f'<nfeDistDFeInteresse xmlns="http://www.portalfiscal.inf.br/nfe/wsdl/NFeDistribuicaoDFe"><nfeDadosMsg>'
                 f'<distDFeInt xmlns="{NS}" versao="1.01"><tpAmb>{self.ambiente}</tpAmb><cUFAutor>{self.uf}</cUFAutor>'
                 f"{self._interessado()}{pedido}</distDFeInt></nfeDadosMsg></nfeDistDFeInteresse>")
        return ler_retorno(self._post(DISTRIBUICAO[self.ambiente], _ACAO_DIST, corpo, tentativas))

    def _interessado(self) -> str:
        # A Distribuição DF-e aceita o interessado por CPF (11 dígitos) ou CNPJ; o autXML pode trazer um ou outro.
        tag = "CPF" if len(self.cnpj) == 11 else "CNPJ"
        return f"<{tag}>{self.cnpj}</{tag}>"

    def distribuicao(self, ult_nsu: int) -> Retorno:
        return self._dist(f"<distNSU><ultNSU>{ult_nsu:015d}</ultNSU></distNSU>")

    def por_nsu(self, nsu: int) -> Retorno:
        return self._dist(f"<consNSU><NSU>{nsu:015d}</NSU></consNSU>", tentativas=1)

    def por_chave(self, chave: str) -> Retorno:
        # Um timeout pode ocorrer após a SEFAZ receber a consulta e contabilizá-la na cota.
        return self._dist(f"<consChNFe><chNFe>{chave}</chNFe></consChNFe>", tentativas=1)

    def ciencia(self, chaves: list[str]) -> dict[str, str]:
        """Ciência da Operação (até 20 por lote). Devolve chave -> cStat (135/136 registrado, 573 já existia)."""
        import xml.etree.ElementTree as ET
        if self.assinador is None:
            raise ErroSefaz("sem o certificado para assinar a manifestação")
        eventos = "".join(self.assinador(evento_ciencia(self.cnpj, c, self.ambiente)).decode() for c in chaves)
        corpo = (f'<nfeDadosMsg xmlns="http://www.portalfiscal.inf.br/nfe/wsdl/NFeRecepcaoEvento4">'
                 f'<envEvento xmlns="{NS}" versao="1.00"><idLote>{int(time.time())}</idLote>{eventos}</envEvento></nfeDadosMsg>')
        resposta = self._post(EVENTO[self.ambiente], _ACAO_EVENTO, corpo)
        try:
            raiz = ET.fromstring(resposta)
        except ET.ParseError as e:
            raise ErroSefaz("resposta ilegível do serviço de manifestação da SEFAZ") from e
        lote = _achar(raiz, "retEnvEvento")
        if lote is None:
            falha = _txt(raiz, "Text") or _txt(raiz, "faultstring") or "resposta sem retorno"
            raise ErroSefaz(f"manifestação não aceita: {falha}")
        saida = {}
        self.motivos_ciencia = {}
        for ret in lote.iter():
            if _local(ret.tag) == "retEvento":
                saida[_txt(ret, "chNFe")] = _txt(ret, "cStat")
                self.motivos_ciencia[_txt(ret, "chNFe")] = _txt(ret, "xMotivo")
        if not saida:
            detalhe = f"{_txt(lote, 'cStat')} {_txt(lote, 'xMotivo')}".strip()
            raise ErroSefaz(f"manifestação não aceita: {detalhe or 'resposta sem retorno'}")
        return saida


def assinador_do_pfx(pfx: bytes, senha: str):
    """Função que assina o evento com o A1 (a chave fica só na memória, dentro da função)."""
    from cryptography.hazmat.primitives.serialization import pkcs12
    chave, cert, _ = pkcs12.load_key_and_certificates(pfx, senha.encode() if senha else None)
    if chave is None or cert is None:
        raise ErroSefaz("o arquivo .pfx não tem a chave do certificado")
    return lambda xml: assinar(xml, chave, cert)


# ====================================================================== confiança (ICP-Brasil)
ICP_BRASIL = "http://acraiz.icpbrasil.gov.br/credenciadas/CertificadosAC-ICP-Brasil/ACcompactado.zip"


def cadeia_icp_brasil(pasta: Path, dias: int = 30, baixar=None) -> Path | None:
    """Os servidores da SEFAZ usam certificados da ICP-Brasil, que não vêm no sistema: baixa o pacote oficial do
    ITI (as ACs credenciadas) e guarda em <pasta>/icp-brasil.pem, renovando a cada `dias`. None se não conseguir."""
    import io
    import zipfile

    from cryptography import x509
    from cryptography.hazmat.primitives.serialization import Encoding

    arquivo = Path(pasta) / "icp-brasil.pem"
    if arquivo.exists() and time.time() - arquivo.stat().st_mtime < dias * 86400:
        return arquivo
    try:
        if baixar is None:
            import requests
            conteudo = requests.get(ICP_BRASIL, timeout=60).content
        else:
            conteudo = baixar(ICP_BRASIL)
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
        if not pems:
            raise ValueError("pacote sem certificados")
        arquivo.parent.mkdir(parents=True, exist_ok=True)
        arquivo.write_bytes(b"".join(pems))
        return arquivo
    except Exception as e:
        log.warning("Cadeia ICP-Brasil não baixada (%s); a conexão com a SEFAZ pode ser recusada.", e)
        return arquivo if arquivo.exists() else None


MAX_NIVEIS_AIA = 4


def ler_certificados(dados: bytes) -> list:
    """Certificados de um arquivo PEM (um ou vários), DER ou PKCS#7 (.p7c, como o AIA da ICP-Brasil costuma entregar)."""
    from cryptography import x509
    from cryptography.hazmat.primitives.serialization import pkcs7

    if b"-----BEGIN CERTIFICATE-----" in dados:
        return x509.load_pem_x509_certificates(dados)
    try:
        return [x509.load_der_x509_certificate(dados)]
    except ValueError:
        return pkcs7.load_der_pkcs7_certificates(dados)


def _baixar_ac(url: str, limite: int = 256 * 1024) -> bytes:
    """Baixa o certificado da AC. O endereço vem de um certificado não verificado: não segue redirecionamento,
    recusa destino interno (IP privado, loopback, link-local) e limita o tamanho."""
    import ipaddress
    import socket
    from urllib.parse import urlparse
    host = urlparse(url).hostname or ""
    for info in socket.getaddrinfo(host, None):
        ip = ipaddress.ip_address(info[4][0])
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast:
            raise ValueError(f"destino interno recusado: {host}")
    with requests.get(url, timeout=30, allow_redirects=False, stream=True) as r:
        r.raise_for_status()
        dados = r.raw.read(limite + 1, decode_content=True)
    if len(dados) > limite:
        raise ValueError("certificado da AC grande demais")
    return dados


def _endereco_do_emissor(cert) -> str:
    """URL http(s) da AC que emitiu `cert`, do campo AIA (caIssuers). Vazio se não houver."""
    from cryptography import x509
    from cryptography.x509.oid import AuthorityInformationAccessOID, ExtensionOID

    try:
        ext = cert.extensions.get_extension_for_oid(ExtensionOID.AUTHORITY_INFORMATION_ACCESS).value
    except x509.ExtensionNotFound:
        return ""
    for d in ext:
        if d.access_method == AuthorityInformationAccessOID.CA_ISSUERS and isinstance(d.access_location, x509.UniformResourceIdentifier) \
                and d.access_location.value.startswith(("http://", "https://")):
            return d.access_location.value
    return ""


def subir_cadeia(cert, baixar) -> tuple[list, list[str]]:
    """Segue o AIA a partir do certificado do site e devolve as ACs intermediárias, sem a raiz (que só vale se já for
    confiável). `baixar(url) -> bytes`. As intermediárias não bastam sozinhas: a cadeia ainda precisa fechar numa raiz."""
    achados, avisos, atual = [], [], cert
    for _ in range(MAX_NIVEIS_AIA):
        if atual.issuer == atual.subject:
            break
        url = _endereco_do_emissor(atual)
        if not url:
            break
        try:
            certs = ler_certificados(baixar(url))
        except (OSError, ValueError) as e:
            avisos.append(f"não consegui baixar {url}: {e}")
            break
        emissor = next((c for c in certs if c.subject == atual.issuer), None)
        if emissor is None:
            avisos.append(f"{url} não trouxe a AC que emitiu {atual.subject.rfc4514_string()}")
            break
        if emissor.issuer == emissor.subject:
            break
        achados.append(emissor)
        atual = emissor
    return achados, avisos


def _conferir_no_servidor(host: str, arquivo: Path, porta: int = 443) -> bool:
    """Handshake com a verificação LIGADA (e sem aceitar AC intermediária como âncora): a cadeia precisa fechar numa raiz."""
    import socket
    import ssl

    ctx = ssl.create_default_context()
    ctx.verify_flags &= ~getattr(ssl, "VERIFY_X509_PARTIAL_CHAIN", 0)
    ctx.load_verify_locations(cafile=str(arquivo))
    try:
        with socket.create_connection((host, porta), timeout=30) as bruto, ctx.wrap_socket(bruto, server_hostname=host):
            return True
    except (ssl.SSLError, OSError):
        return False


def cadeia_do_site(host: str, pasta: Path, icp: Path | None, dias: int = 30, baixar=None, ler_cert=None, conferir=None) -> Path | None:
    """O Ambiente Nacional da NF-e (como o Portal Nacional da Receita) não manda a AC intermediária e o Python não a busca
    pelo AIA, como o navegador faz: dá "unable to get local issuer certificate" (Erro 9). Lê o certificado público do site,
    segue o AIA, e só guarda as intermediárias (nunca raiz baixada) depois de conferir, com a verificação ligada, que a
    cadeia fecha numa raiz já confiável. Guarda em <pasta>/aia-<host>.pem por `dias`. None se não conseguir."""
    from cryptography.hazmat.primitives.serialization import Encoding

    arquivo = Path(pasta) / f"aia-{host}.pem"
    if arquivo.exists() and time.time() - arquivo.stat().st_mtime < dias * 86400:
        return arquivo
    try:
        if ler_cert is None:
            import ssl
            ler_cert = lambda h: ssl.get_server_certificate((h, 443), timeout=30).encode()  # noqa: E731 (só lê o certificado público)
        if baixar is None:
            import requests
            baixar = _baixar_ac
        folha = ler_certificados(ler_cert(host))[0]
        extras, avisos = subir_cadeia(folha, baixar)
        for aviso in avisos:
            log.warning("Cadeia de %s: %s", host, aviso)
        if not extras:
            return None
        arquivo.parent.mkdir(parents=True, exist_ok=True)
        candidato = arquivo.with_name(f"{arquivo.stem}.{os.getpid()}.{threading.get_ident()}.tmp")  # único: monitores em paralelo
        base = Path(icp).read_bytes() if icp and Path(icp).exists() else b""
        candidato.write_bytes(base + b"".join(c.public_bytes(Encoding.PEM) for c in extras))
        if not (conferir or _conferir_no_servidor)(host, candidato):
            candidato.unlink(missing_ok=True)
            log.warning("Cadeia de %s: a cadeia achada pelo AIA não fechou numa raiz confiável; não foi usada.", host)
            return None
        candidato.write_bytes(b"".join(c.public_bytes(Encoding.PEM) for c in extras))  # só as intermediárias
        os.replace(candidato, arquivo)  # troca atômica: ninguém lê um arquivo pela metade
        return arquivo
    except Exception as e:
        log.warning("Cadeia de %s não completada pelo AIA (%s).", host, e)
        return arquivo if arquivo.exists() else None


# ====================================================================== arquivos
def danfe(xml: bytes) -> bytes | None:
    """DANFE em PDF a partir do XML (a SEFAZ não entrega o PDF). None se a biblioteca não estiver instalada."""
    import pdf_fiscal
    return pdf_fiscal.gerar(xml, "55", rodape=pdf_fiscal.RODAPE_MONITOR)


def _competencia(nota: Nota) -> str:
    return (nota.emissao or datetime.now(_FUSO).isoformat())[:7]


def _pasta_recebidas(empresa: Path, competencia: str, *subpastas: str) -> Path:
    return criar_subpasta_validada(pasta_da_competencia(empresa, competencia), PASTA_RECEBIDAS, *subpastas)


def salvar_nota(destino, contexto: ContextoArmazenamento, nota: Nota, xml: bytes, pdf: bool = True) -> Path:
    """Grava o XML na pasta do escritório (identidade org_id + CNPJ, R26). O DANFE é derivado: refeito quando o XML
    vigente muda (PO-78-22); se não puder ser refeito, o PDF superado sai da pasta para não contradizer o XML."""
    with abrir_empresa(destino, contexto) as empresa:
        pasta = _pasta_recebidas(empresa, _competencia(nota))
        arquivo = arquivo_validado(pasta, f"{nota.chave}.xml")
        mudou = not arquivo.is_file() or arquivo.read_bytes() != xml
        arq_pdf = arquivo_validado(pasta, f"{nota.chave}.pdf")
        if mudou:
            # K-04 (kit da PO, 21/12): o PDF superado sai ANTES do XML novo. Se a troca do PDF falhar no meio, a rodada
            # seguinte acha o XML já vigente e o PDF ausente, e refaz; nunca fica o DANFE antigo ao lado do XML novo.
            registrar_versao_anterior(arq_pdf)
            arq_pdf.unlink(missing_ok=True)
            publicar_arquivo(arquivo, lambda tmp: tmp.write_bytes(xml))
        if pdf:
            if mudou or not arq_pdf.exists():
                try:
                    conteudo = danfe(xml)
                except Exception as e:  # biblioteca de PDF: o XML já está gravado
                    log.warning("   DANFE da NF-e final %s não gerado: %s", nota.chave[-8:], e)
                    conteudo = None
                if conteudo:
                    publicar_arquivo(arq_pdf, lambda tmp: tmp.write_bytes(conteudo))
                elif mudou:
                    arq_pdf.unlink(missing_ok=True)
            nota.pdf = arq_pdf.exists()
    return arquivo


def salvar_evento(destino, contexto: ContextoArmazenamento, chave: str, tipo: str, xml: bytes, emissao: str = ""):
    nota = Nota(chave=chave, emissao=emissao or f"20{chave[2:4]}-{chave[4:6]}-01")
    with abrir_empresa(destino, contexto) as empresa:
        pasta = _pasta_recebidas(empresa, _competencia(nota), "Eventos")
        arquivo = arquivo_validado(pasta, f"{chave}-{tipo}-{sequencia_evento(xml)}.xml")
        publicar_arquivo(arquivo, lambda tmp: tmp.write_bytes(xml))


def preservar_para_conferencia(destino, contexto: ContextoArmazenamento, doc: "Documento") -> Path:
    """Erro determinístico (identidade, caminho, competência): o original fica na VPS, fora do Drive, e o NSU avança.
    Segurar o NSU repetiria a mesma falha para sempre e travaria o monitor (C-01b R26-1)."""
    area = area_do_contexto(destino, "_diagnostico", contexto.tipo_contexto, contexto.contexto_id, contexto.contexto_id)
    pasta = criar_subpasta_validada(area, ORIGEM, f"cnpj_{contexto.documento}")
    arquivo = arquivo_validado(pasta, f"nsu_{int(doc.nsu)}.xml")
    publicar_arquivo(arquivo, lambda tmp: tmp.write_bytes(doc.xml))
    return arquivo


# ====================================================================== monitoramento de uma empresa
# retornos da Ciência da Operação que deixam o XML completo liberado: 135/136 registrado, 573 já registrado antes,
# 655 a empresa já tinha feito a manifestação final (confirmação) por outro sistema
CIENCIA_ACEITA = ("135", "136", "573", "655")


@dataclass
class ResultadoMonitor:
    notas: dict[str, Nota] = field(default_factory=dict)
    ult_nsu: int = 0
    max_nsu: int = 0
    novas_completas: int = 0
    resumos: int = 0
    canceladas: int = 0
    manifestadas: int = 0
    espera_minutos: int = 0
    aviso: str = ""
    parcial: bool = False
    buscas: list[dict] = field(default_factory=list)  # as notas pedidas pela chave que não vieram
    lacunas: dict[str, dict] | None = None  # NSU que não abriu -> {"desde", "ultima", "tentativas"}; None: portal sem o registro

    def nota(self, chave: str) -> Nota:
        return self.notas.setdefault(chave, Nota(chave=chave))


def _confirmador(confirmar_reserva, relogio=time.monotonic):
    """Confirma a reserva (contrato da Spec 01): sempre antes de evento fiscal; antes de gravação, no máximo a cada
    CONFIRMAR_A_CADA_SEGUNDOS. Recusa vira ReservaMonitorPerdida e encerra a rodada sem novos efeitos."""
    ultima = [None]

    def confirmar(*, forcar: bool = False):
        if confirmar_reserva is None:
            return
        agora = relogio()
        if forcar or ultima[0] is None or agora - ultima[0] >= CONFIRMAR_A_CADA_SEGUNDOS:
            try:
                ok = confirmar_reserva()
            except ReservaMonitorPerdida:
                raise
            except Exception as erro:  # nunca cair no "documento estranho" de _guardar_documento (B9-01)
                raise ConfirmacaoIndisponivel(str(erro)) from erro
            if not ok:
                raise ReservaMonitorPerdida
            ultima[0] = agora
    return confirmar


def monitorar(cliente: ClienteNfe, ult_nsu: int, destino, contexto: ContextoArmazenamento, ciencia: bool = True,
              pendentes: list[dict] | None = None, pdf: bool = True, max_consultas: int = 60,
              max_por_chave: int = LIMITE_CONSULTAS_PONTUAIS, confirmar_reserva=None,
              lacunas: dict | None = None, hoje: date | None = None, buscas: list[dict] | None = None) -> ResultadoMonitor:
    """Uma rodada do Monitor Fiscal para uma empresa: baixa tudo o que é novo desde ult_nsu, manifesta a ciência
    nas notas que vieram só em resumo e busca o XML completo delas (as que ficaram para depois chegam na próxima).
    Os arquivos vão para a pasta do escritório (contexto org_id + CNPJ). confirmar_reserva() -> bool é chamado antes
    de cada ciência e antes das gravações; se recusar, ReservaMonitorPerdida sai daqui sem novos efeitos."""
    if contexto.origem != ORIGEM or contexto.documento != cliente.cnpj:
        raise IdentidadeArmazenamentoInvalida("Contexto de armazenamento incompatível com as NF-e recebidas deste CNPJ.")
    confirmar = _confirmador(confirmar_reserva)
    res = ResultadoMonitor(ult_nsu=ult_nsu, lacunas=None if lacunas is None else {k: dict(v) for k, v in lacunas.items()})
    hoje = hoje or datetime.now(_FUSO).date()
    resumos: dict[str, Nota] = {}
    aviso_nsu = ""
    pendentes = pendentes or []
    for _ in range(max_consultas):
        try:
            r = cliente.distribuicao(res.ult_nsu)
        except ErroSefaz as e:
            if res.ult_nsu == ult_nsu and not res.notas:
                raise  # nada avançou nesta rodada: o erro vale para a rodada inteira
            # uma página falhou depois de outras já gravadas: o avanço delas não se perde (senão a rodada seguinte
            # repete a mesma consulta e pode cair no consumo indevido, 656)
            res.aviso += f"{'. ' if res.aviso else ''}leitura parou no NSU {res.ult_nsu}: {e}"
            res.espera_minutos = ESPERA_SEFAZ_MINUTOS
            break
        if r.cstat == "656":
            _avisar_bloqueio(res, r)
            if not res.ult_nsu and r.ult_nsu > 0:
                # A NT permite usar o último NSU informado na rejeição quando o cliente ainda não conhece o cursor.
                res.ult_nsu, res.max_nsu = r.ult_nsu, max(r.ult_nsu, r.max_nsu)
                res.aviso += f". Próxima consulta a partir do NSU {r.ult_nsu} informado pela SEFAZ"
            elif r.ult_nsu > res.ult_nsu:
                res.aviso += (f". NSU local {res.ult_nsu}, NSU da SEFAZ {r.ult_nsu}. "
                              "Confira se outro sistema consulta o mesmo CNPJ")
            res.resumos = _contar_resumos(res, pendentes)
            return res
        if r.cstat not in ("137", "138"):
            erro = f"{r.cstat} {r.motivo}".strip() or "resposta sem situação"
            if res.ult_nsu == ult_nsu and not res.notas:
                raise ErroSefaz(erro)
            res.aviso += f"{'. ' if res.aviso else ''}leitura parou no NSU {res.ult_nsu}: {erro}"
            res.espera_minutos = ESPERA_SEFAZ_MINUTOS
            break
        res.max_nsu = max(res.max_nsu, r.max_nsu)
        segurar = _registrar_ilegiveis(res, r, hoje)
        # o NSU só avança até o último documento que foi gravado: a nota que não gravou volta na próxima rodada
        ultimo_ok = res.ult_nsu
        falhou = None
        for doc in sorted(r.documentos, key=lambda d: d.nsu):
            if not _guardar_documento(doc, res, resumos, destino, contexto, pdf, confirmar):
                falhou = doc
                break
            ultimo_ok = max(ultimo_ok, doc.nsu)
            if res.lacunas:
                res.lacunas.pop(str(doc.nsu), None)
        # Os válidos já foram guardados por chave. O cursor para logo antes do documento que não abriu, para ele voltar
        # na próxima rodada, mas só nas primeiras tentativas: depois a lacuna fica registrada e o monitor segue.
        if segurar is not None:
            res.parcial = True
            res.aviso += (f"{'. ' if res.aviso else ''}{r.ilegiveis} documento(s) ilegível(is) do Ambiente Nacional. "
                          "O robô consulta de novo na próxima rodada")
            res.ult_nsu = max(res.ult_nsu, min(segurar - 1, ultimo_ok if falhou is not None else segurar - 1))
            res.espera_minutos = ESPERA_SEFAZ_MINUTOS
            break
        if falhou is not None:
            res.parcial = True
            res.ult_nsu = ultimo_ok
            res.aviso += (f"{'. ' if res.aviso else ''}o documento do NSU {falhou.nsu} não pôde ser gravado; "
                          "a próxima consulta recomeça nele")
            res.espera_minutos = res.espera_minutos or ESPERA_SEFAZ_MINUTOS
            break
        res.ult_nsu = max(res.ult_nsu, r.ult_nsu)
        if r.cstat == "137" and not res.ult_nsu and not res.notas:
            aviso_nsu = ("O Ambiente Nacional ainda não retornou documentos para este CNPJ (137). "
                         "No primeiro acesso, a distribuição começa a gerar NSU a partir da consulta")
        if r.cstat == "137" or res.ult_nsu >= res.max_nsu:
            break
    pontuais = _reler_lacunas(cliente, res, resumos, destino, contexto, pdf, confirmar, hoje)
    pontuais += _procurar_pedidas(cliente, buscas or [], pontuais, res, resumos, destino, contexto, pdf, confirmar)
    # notas que só vieram em resumo (nesta rodada ou antes): ciência e XML completo pela chave
    a_manifestar = [c for c, n in resumos.items() if n.situacao == "autorizada"]
    ja_manifestadas = dict.fromkeys(p["chave"] for p in pendentes if p.get("manifestada"))
    a_manifestar += [p["chave"] for p in pendentes if not p.get("manifestada") and p["chave"] not in res.notas]
    a_manifestar = list(dict.fromkeys(c for c in a_manifestar if c not in ja_manifestadas))
    buscar_xml = list(ja_manifestadas)
    recusadas: dict[str, str] = {}
    if not ciencia and a_manifestar:
        res.aviso += (f"{'. ' if res.aviso else ''}ciência automática desligada: {len(a_manifestar)} nota(s) ficam só no resumo "
                     "(ligue a ciência no histórico da empresa para baixar o XML)")
    if ciencia and a_manifestar:
        for i in range(0, len(a_manifestar), 20):
            lote = a_manifestar[i:i + 20]
            confirmar(forcar=True)  # evento fiscal: nunca com reserva perdida ou escritório suspenso
            try:
                retorno = cliente.ciencia(lote)
            except ErroSefaz as e:
                res.parcial = True
                res.aviso += f"{'. ' if res.aviso else ''}ciência da operação não registrada: {e}"
                break
            motivos = getattr(cliente, "motivos_ciencia", {}) or {}
            for chave, cstat in retorno.items():
                if cstat in CIENCIA_ACEITA:
                    res.nota(chave).manifestada = True
                    res.manifestadas += 1
                    buscar_xml.append(chave)
                else:  # a SEFAZ recusou: o motivo vai para a mensagem do Monitor (antes ficava em silêncio)
                    recusadas[chave] = f"{cstat} {motivos.get(chave, '')}".strip()
        if recusadas:
            exemplo = next(iter(recusadas.values()))
            res.parcial = True
            res.aviso += f"{'. ' if res.aviso else ''}ciência recusada pela SEFAZ em {len(recusadas)} nota(s): {exemplo}"
        if res.manifestadas:
            cliente.dormir(3)  # o XML completo fica disponível logo depois da ciência
    por_chave = [c for c in dict.fromkeys(buscar_xml)
                 if c not in res.notas or (not res.notas[c].completa and res.notas[c].situacao == "autorizada")]
    limite = max(0, min(max_por_chave, LIMITE_CONSULTAS_PONTUAIS - pontuais))
    tentativas_xml: dict[str, str] = {}
    for chave in por_chave[:limite]:
        tentativas_xml[chave] = ""
        try:
            r = cliente.por_chave(chave)
        except ErroSefaz as e:
            res.aviso = res.aviso or f"XML completo fica para a próxima consulta: {e}"
            res.espera_minutos = ESPERA_SEFAZ_MINUTOS
            break
        tentativas_xml[chave] = r.cstat
        if r.cstat == "656":
            _avisar_bloqueio(res, r)
            break
        if r.cstat not in ("137", "138"):
            aviso = f"consulta do XML pela chave recusada pela SEFAZ: {r.cstat} {r.motivo}".strip()
            res.aviso = res.aviso or aviso
            log.warning("   %s (NF-e final %s)", aviso, chave[-8:])
            continue
        for doc in r.documentos:
            if not _guardar_documento(doc, res, resumos, destino, contexto, pdf, confirmar):
                # gravação falhou (transitório): a chave continua pendente e volta na próxima rodada
                res.aviso = res.aviso or "XML completo pela chave não gravado; fica para a próxima consulta"
                res.espera_minutos = res.espera_minutos or ESPERA_SEFAZ_MINUTOS
    for chave, cstat in tentativas_xml.items():
        nota = res.nota(chave)
        nota.xml_consultado = True
        nota.xml_fora_prazo = cstat == XML_FORA_PRAZO
    if limite and len(por_chave) > limite:
        res.espera_minutos = ESPERA_SEFAZ_MINUTOS
    res.resumos = _contar_resumos(res, pendentes)
    # ciência registrada agora e o XML ainda não liberado: a SEFAZ costuma soltar em minutos; tenta de novo em 1 hora
    # (só depois de uma ciência nova, para não ficar consultando de hora em hora uma nota que não sai)
    if res.manifestadas and not res.espera_minutos:
        if any(n.manifestada and not n.completa and not n.xml_fora_prazo for n in res.notas.values()):
            res.espera_minutos = ESPERA_SEFAZ_MINUTOS
    res.aviso = res.aviso or aviso_nsu
    return res


def _registrar_ilegiveis(res: ResultadoMonitor, r: Retorno, hoje: date) -> int | None:
    """Conta a tentativa de cada documento da página que não abriu. Devolve o primeiro NSU que ainda segura o cursor
    (None: nenhum). Sem o NSU na resposta, ou sem onde registrar, a página inteira volta na próxima rodada."""
    if not r.ilegiveis:
        return None
    log.warning("   %s documento(s) do Ambiente Nacional vieram ilegíveis (NSU %s)", r.ilegiveis, r.nsus_ilegiveis)
    if res.lacunas is None or not all(r.nsus_ilegiveis):
        return 0
    segurar = []
    for nsu in r.nsus_ilegiveis:
        lacuna = res.lacunas.setdefault(str(nsu), {"desde": hoje.isoformat(), "tentativas": 0})
        lacuna["tentativas"] += 1
        lacuna["ultima"] = hoje.isoformat()
        if lacuna["tentativas"] < TENTATIVAS_ILEGIVEL:
            segurar.append(nsu)
    return min(segurar, default=None)


def _reler_lacunas(cliente: ClienteNfe, res: ResultadoMonitor, resumos, destino, contexto, pdf, confirmar, hoje: date) -> int:
    """Documentos que ficaram para trás sem abrir: uma consulta por dia, pelo NSU, enquanto a SEFAZ os guarda. Devolve
    quantas consultas fez (a cota por hora é a mesma da consulta pela chave)."""
    atras = {int(n): v for n, v in (res.lacunas or {}).items() if int(n) <= res.ult_nsu}
    if not atras:
        return 0
    feitas = 0
    for n in [n for n, v in atras.items() if (hoje - date.fromisoformat(v["desde"])).days > DIAS_AVISO_ILEGIVEL]:
        log.warning("   NSU %s nunca abriu; o registro sai depois de %s dias", n, DIAS_AVISO_ILEGIVEL)
        del res.lacunas[str(n)], atras[n]
    no_prazo = {n for n, v in atras.items() if (hoje - date.fromisoformat(v["desde"])).days <= DIAS_ILEGIVEL}
    vencidas = sorted((n for n in no_prazo if atras[n]["ultima"] < hoje.isoformat()), key=lambda n: (atras[n]["ultima"], n))
    for nsu in ([] if res.espera_minutos else vencidas[:LACUNAS_POR_RODADA]):
        feitas += 1
        try:
            r = cliente.por_nsu(nsu)
        except ErroSefaz as e:
            log.warning("   NSU %s não relido: %s", nsu, e)
            break
        if r.cstat == "656":
            _avisar_bloqueio(res, r)
            feitas = LIMITE_CONSULTAS_PONTUAIS  # a SEFAZ pediu para esperar: nenhuma outra consulta nesta rodada
            break
        atras[nsu]["ultima"] = hoje.isoformat()
        atras[nsu]["tentativas"] += 1
        docs = [d for d in r.documentos if d.nsu == nsu]
        if docs and all(_guardar_documento(d, res, resumos, destino, contexto, pdf, confirmar) for d in docs):
            del res.lacunas[str(nsu)], atras[nsu]
    if atras:
        res.parcial = res.parcial or bool(no_prazo & atras.keys())
        lista = ", ".join(map(str, sorted(atras)[:5])) + (" e outros" if len(atras) > 5 else "")
        res.aviso += (f"{'. ' if res.aviso else ''}{len(atras)} documento(s) ilegível(is) da SEFAZ (NSU {lista}). "
                      + ("O robô tenta de novo uma vez por dia" if no_prazo & atras.keys()
                         else "O prazo da SEFAZ para baixar acabou; confira com o fornecedor"))
    return feitas


# o que cada resposta da SEFAZ diz da nota pedida pela chave; as outras são recusa
BUSCA_PELA_CHAVE = {"137": "nao_existe", "217": "nao_existe", XML_FORA_PRAZO: "prazo", "640": "sem_acesso", "653": "cancelada", "654": "denegada",
                     "138": "ilegivel"}  # o documento veio, mas não abriu ou não pôde ser guardado
BUSCAS_POR_RODADA = 10


def _procurar_pedidas(cliente: ClienteNfe, buscas: list[dict], feitas: int, res: ResultadoMonitor, resumos, destino, contexto, pdf, confirmar) -> int:
    """As notas que o escritório mandou procurar pela chave (PO-78-47). Só entra no acervo a que veio em documento: a recusada não vira
    nota. Devolve quantas consultas fez, porque a cota por hora é a mesma das outras consultas pela chave."""
    consultas = 0
    limite = 0 if res.espera_minutos else max(0, min(BUSCAS_POR_RODADA, LIMITE_CONSULTAS_PONTUAIS - feitas))
    if len(buscas) > limite:
        res.espera_minutos = res.espera_minutos or ESPERA_SEFAZ_MINUTOS  # as que não couberam vão na próxima hora
    for b in buscas[:limite]:
        chave = b["chave"]
        if chave in res.notas:
            continue  # chegou pela distribuição nesta mesma rodada
        consultas += 1
        try:
            r = cliente.por_chave(chave)
        except ErroSefaz as e:
            _avisar(res, f"nota pedida pela chave não consultada: {e}")
            res.espera_minutos = ESPERA_SEFAZ_MINUTOS
            break
        if r.cstat == "656":
            _avisar_bloqueio(res, r)
            return LIMITE_CONSULTAS_PONTUAIS  # nenhuma outra consulta nesta rodada
        if not all([_guardar_documento(doc, res, resumos, destino, contexto, pdf, confirmar) for doc in r.documentos]):
            _avisar(res, "nota pedida pela chave não gravada; fica para a próxima consulta")  # disco ou pasta em uso
            res.espera_minutos = ESPERA_SEFAZ_MINUTOS
            continue  # a que nunca grava volta sempre na frente: não pode prender as outras
        if chave not in res.notas:
            sem_resposta = r.cstat in ("", "108", "109", "999")
            res.buscas.append({"id": b["id"], "desfecho": "inconclusiva" if sem_resposta else BUSCA_PELA_CHAVE.get(r.cstat, "recusada"),
                               "motivo": f"{r.cstat} {r.motivo}".strip()})
    return consultas


def _avisar_bloqueio(res: ResultadoMonitor, retorno: Retorno) -> None:
    res.espera_minutos = ESPERA_SEFAZ_MINUTOS
    detalhe = f"656 {retorno.motivo}".strip()
    res.aviso += f"{'. ' if res.aviso else ''}o Ambiente Nacional pediu para esperar 1 hora ({detalhe})"


def _contar_resumos(res: ResultadoMonitor, pendentes: list[dict]) -> int:
    sem_xml = {c for c, n in res.notas.items() if not n.completa and not n.xml_fora_prazo and n.situacao == "autorizada"}
    return len(sem_xml | {p["chave"] for p in pendentes if p["chave"] not in res.notas})


def _avisar(res: ResultadoMonitor, texto: str) -> None:
    res.aviso += f"{'. ' if res.aviso else ''}{texto}"


def _guardar_documento(doc: Documento, res: ResultadoMonitor, resumos: dict, destino, contexto: ContextoArmazenamento,
                       pdf: bool, confirmar=lambda **_: None) -> bool:
    """Devolve False só quando a GRAVAÇÃO falhou por causa transitória (disco, pasta em uso): aí o NSU não avança e o
    documento é pedido de novo. Erro determinístico de armazenamento (identidade, caminho, competência) preserva o
    original fora do Drive e avisa, sem travar o NSU para sempre. Documento que não se lê é pulado com aviso no log.
    ReservaMonitorPerdida nunca é engolida."""
    esquema = doc.esquema.lower()
    try:
        if esquema.startswith("resnfe"):
            nota = ler_resumo(doc.xml)
            if nota:
                atual = res.notas.get(nota.chave)
                if atual is None or not atual.completa:
                    nota.manifestada = bool(atual and atual.manifestada)
                    res.notas[nota.chave] = nota
                    resumos[nota.chave] = nota
        elif esquema.startswith("procnfe") or esquema.startswith("nfe"):
            nota = ler_nota(doc.xml)
            if nota:
                anterior = res.notas.get(nota.chave)
                if anterior is not None:
                    nota.manifestada = anterior.manifestada
                    if anterior.situacao == "cancelada":
                        nota.situacao = "cancelada"
                confirmar()
                salvar_nota(destino, contexto, nota, doc.xml, pdf)
                res.notas[nota.chave] = nota
                resumos.pop(nota.chave, None)
                res.novas_completas += 1
        elif esquema.startswith("resevento") or esquema.startswith("proceventonfe"):
            chave, tipo = ler_evento(doc.xml)
            if len(chave) == 44 and tipo == CANCELAMENTO:
                res.nota(chave).situacao = "cancelada"
                res.canceladas += 1
                resumos.pop(chave, None)
            if len(chave) == 44 and esquema.startswith("proceventonfe"):
                confirmar()
                salvar_evento(destino, contexto, chave, tipo, doc.xml,
                              res.notas[chave].emissao if chave in res.notas else "")
    except ReservaMonitorPerdida:
        raise
    except (ArmazenamentoOcupado, OSError) as e:
        log.warning("   documento NSU %s não gravado: %s", doc.nsu, e)
        return False
    except IdentidadeArmazenamentoInvalida as e:
        try:
            preservar_para_conferencia(destino, contexto, doc)
        except (ArmazenamentoOcupado, OSError, IdentidadeArmazenamentoInvalida) as e2:
            log.warning("   documento NSU %s não preservado para conferência: %s", doc.nsu, e2)
            return False
        log.warning("   documento NSU %s fora da pasta da empresa (%s); original preservado para conferência", doc.nsu, e)
        # C10-P3(c): a recusa pode vir do tamanho do caminho, de uma competência duplicada ou de um link simbólico
        _avisar(res, f"documento do NSU {doc.nsu} não pôde ser gravado na pasta da empresa e ficou preservado para "
                     "conferência da LotiVisse")
    except Exception as e:  # um documento estranho não para o resto
        log.warning("   documento NSU %s (%s) ignorado: %s", doc.nsu, doc.esquema, e)
    return True
