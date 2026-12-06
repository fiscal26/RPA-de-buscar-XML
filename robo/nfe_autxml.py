"""NF-e emitidas pelos clientes que chegam ao escritório pelo autXML.

Quando o emissor da empresa põe o CNPJ do escritório no grupo autXML da nota, o Ambiente Nacional entrega o XML
completo (procNFe, já autorizado) ao escritório pela Distribuição DF-e, com o A1 do escritório (NT 2014.002). É o
mesmo serviço do Monitor Fiscal; aqui separamos, entre o que chega para o CNPJ do escritório, as notas EMITIDAS por
empresas clientes. Vale só para notas emitidas depois que o cliente configurou o autXML.

Funções puras (separar, autorizados) e uma rodada de consultas que respeita as regras do Ambiente Nacional
(137 = nada novo, 656 = esperar 1 hora), com o cliente SOAP de nfe.py.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import nfe

MAX_CONSULTAS = 50  # 50 documentos por consulta: cobre a fila de ~90 dias de um escritório


@dataclass
class NotaAutxml:
    chave: str
    emitente: str
    nsu: int
    xml: bytes


@dataclass
class Separacao:
    por_cliente: dict[str, list[NotaAutxml]] = field(default_factory=dict)
    de_outras_empresas: dict[str, int] = field(default_factory=dict)


@dataclass
class Rodada:
    ult_nsu: int = 0
    max_nsu: int = 0
    documentos: list = field(default_factory=list)
    espera_minutos: int = 0
    aviso: str = ""


def _raiz(xml: bytes):
    import xml.etree.ElementTree as ET

    try:
        return ET.fromstring(xml)
    except ET.ParseError:
        return None


def autorizados(xml: bytes) -> set[str]:
    """CNPJ/CPF do grupo autXML da nota."""
    raiz = _raiz(xml)
    if raiz is None:
        return set()
    saida = set()
    for el in raiz.iter():
        if nfe._local(el.tag) != "autXML":
            continue
        for filho in el:
            if nfe._local(filho.tag) in ("CNPJ", "CPF") and (filho.text or "").strip():
                saida.add(nfe._so_digitos(filho.text))
    return saida


OID_RESPONSAVEL = "2.16.76.1.3.4"  # ICP-Brasil: nascimento (8) + CPF do responsável (11) + NIS + RG + órgão


def cpf_do_responsavel(cert) -> str:
    """CPF do responsável gravado num e-CNPJ da ICP-Brasil (vazio se não houver)."""
    from cryptography import x509

    try:
        san = cert.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
    except x509.ExtensionNotFound:
        return ""
    for nome in san.get_values_for_type(x509.OtherName):
        if nome.type_id.dotted_string != OID_RESPONSAVEL:
            continue
        valor = nome.value
        # DER: tag + tamanho (curto) + conteúdo; ICP-Brasil usa OCTET STRING, PrintableString ou UTF8String
        texto = valor[2:].decode("latin-1") if len(valor) > 2 and valor[1] < 0x80 else ""
        cpf = nfe._so_digitos(texto[8:19])
        return cpf if len(cpf) == 11 and cpf.strip("0") else ""
    return ""


def separar(documentos, cnpj_escritorio: str, clientes: set[str]) -> Separacao:
    """Das notas completas que chegaram ao escritório, as emitidas por clientes com o escritório no autXML."""
    escritorio = nfe._so_digitos(cnpj_escritorio)
    s = Separacao()
    vistas: set[str] = set()
    for doc in documentos:
        esquema = doc.esquema.lower()
        if not (esquema.startswith("procnfe") or esquema.startswith("nfe")):
            continue
        nota = nfe.ler_nota(doc.xml)
        if nota is None or nota.chave in vistas or nota.emitente_cnpj == escritorio:
            continue
        if escritorio not in autorizados(doc.xml):
            continue
        vistas.add(nota.chave)
        if nota.emitente_cnpj in clientes:
            s.por_cliente.setdefault(nota.emitente_cnpj, []).append(
                NotaAutxml(nota.chave, nota.emitente_cnpj, doc.nsu, doc.xml))
        else:
            s.de_outras_empresas[nota.emitente_cnpj] = s.de_outras_empresas.get(nota.emitente_cnpj, 0) + 1
    return s


def rodada(cliente, ult_nsu: int, max_consultas: int = MAX_CONSULTAS) -> Rodada:
    """Lê a Distribuição DF-e do escritório a partir de ult_nsu. `cliente.distribuicao(nsu) -> nfe.Retorno`."""
    r = Rodada(ult_nsu=ult_nsu, max_nsu=ult_nsu)
    for _ in range(max_consultas):
        ret = cliente.distribuicao(r.ult_nsu)
        if ret.cstat == "656":
            r.espera_minutos = nfe.ESPERA_SEFAZ_MINUTOS
            r.aviso = f"o Ambiente Nacional pediu para esperar 1 hora (656 {ret.motivo})".strip()
            return r
        if ret.cstat not in ("137", "138"):
            raise nfe.ErroSefaz(f"{ret.cstat} {ret.motivo}".strip() or "resposta sem situação")
        r.documentos.extend(ret.documentos)
        avancou = ret.ult_nsu > r.ult_nsu
        r.ult_nsu = max(r.ult_nsu, ret.ult_nsu)
        r.max_nsu = max(r.max_nsu, ret.max_nsu, r.ult_nsu)
        # 137 só encerra quando a fila acabou: no meio dela vem quando os documentos já expiraram
        if r.ult_nsu >= r.max_nsu or not avancou:
            break
    return r
