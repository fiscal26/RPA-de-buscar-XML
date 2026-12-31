"""Distribuição e publicação dos documentos fiscais do ATF por empresa e tipo.

O chamador fornece a pasta validada e mantém a trava da identidade durante a escrita.
ZIPs mistos são separados pelo conteúdo; totais e PDFs usam apenas notas do alvo.
O ZIP do ATF fica solto na pasta da competência (<MMAAAA>/NF-e Saida 2026-11.zip); ao lado,
a pasta <tipo> - R$ <total>/ guarda os PDFs das notas.
A resolução anterior de pasta/competência continua somente para o Monitor Fiscal,
que será integrado em sua própria etapa.
"""
from __future__ import annotations

import io
import hashlib
from contextlib import nullcontext
import json
import logging
import lzma
import re
import shutil
import unicodedata
import zipfile
import zlib
from datetime import date, datetime, timedelta, timezone
from dataclasses import dataclass, field
from collections.abc import Callable, Iterable, Sequence
from pathlib import Path

import drive_pdfs
from armazenamento import (ArmazenamentoOcupado, IdentidadeArmazenamentoInvalida, arquivo_validado, criar_subpasta_validada,
                           pasta_da_competencia, publicar_arquivo, registrar_versao_anterior,
                           renomear_subpasta_validada,
                           subpasta_existente_validada)
from xml.etree import ElementTree as ET

log = logging.getLogger("robo_xml")

# os mesmos nomes das colunas da planilha modelo
TIPOS = {
    "nfe_saida": "NF-e Saida",
    "nfe_entrada": "NF-e Entrada",
    "nfce": "NFC-e",
    "cte_rem": "CT-e Remetente",
    "cte_dest": "CT-e Destinatario",
    "faturas": "Faturas",
    "extrato": "Extrato de Pagamentos",
    "omissao": "Omissão e Inadimplência",
    "certidao": "Certidão de Débitos",
    "cartao": "Conferência Cartão de Crédito",
    "mei": "Dossiê MEI",
}
# Limite anual de receita bruta do MEI (LC 123/2006, art. 18-A, § 1º)
LIMITE_MEI = 81_000.00
# coluna da planilha que vira mais de uma consulta (CT-e: a empresa como remetente e como destinatária)
SUBTIPOS = {"cte": ("cte_rem", "cte_dest")}


def expandir_tipos(tipos: list[str]) -> list[str]:
    return [sub for t in tipos for sub in SUBTIPOS.get(t, (t,))]


PASTA_BAIXADOS = "Arquivos baixados"
# Nome da pasta da competência: "MMAAAA" (102026, o caminho que a importação automática da Domínio lê) ou "AAAA-MM"
FORMATO_COMPETENCIA = "MMAAAA"
# PDF das notas gerado do XML ("pastas" > "pdf_das_notas"). NF-e: DANFEs reunidos em PDFs de até 50 notas, em
# <tipo>/PDF/<tipo> - parte 1 de N.pdf; CT-e: um DACTE por nota, em <tipo>/PDF/<chave>.pdf; NFC-e do ATF: sem PDF.
GERAR_PDF = True
PASTA_PDF = "PDF"
NOTAS_POR_PDF = 50
_FUSO = timezone(timedelta(hours=-3))  # Brasília
AVISO_DO_SISTEMA = "aviso do sistema.txt"
CONJUNTO_PDF = "conjunto.json"  # a lista de notas do último conjunto de PDFs: é ela que diz o que chegou depois
INDIVIDUAIS_PDF = "individuais.json"  # os PDFs avulsos (CT-e) que o robô gravou, com o hash de cada um
PROXIMO_PDF = "conjunto.proximo.json"  # registro do conjunto que está sendo posto no lugar do atual
PASTA_ESTADO = "_diagnostico"  # registros e rascunhos do robô dentro da pasta do tipo; o envio ao Drive não os leva
_RASCUNHO, _ANTERIOR = "novo", "antigo"  # _diagnostico/novo/PDF e _diagnostico/antigo/PDF: a pasta de PDFs só é trocada inteira, já verificada
MAX_REFEITOS = 10  # quantos "PDF refeito" o aviso do sistema lembra
_PDF_AVULSO = re.compile(r"(\d{44})\.pdf")
AVISO_LOTIVISSE = "O robô registrou a ocorrência para a LotiVisse; se ela se repetir, fale com a LotiVisse."
PASTA_CONFERIR_XML = "Conferir XML"
AVISO_CONFERENCIA_XML = "Aviso do Sistema.txt"
ONDE_CONFERIR = f"Abra {AVISO_CONFERENCIA_XML} na raiz da empresa e confira os XMLs antes de importar."
ONDE_CONFERIR_NO_PORTAL = "Veja as versões em Empresas, Pastas no Drive. A LotiVisse confere qual vale."
ONDE_VER_PDF = f"Veja o {AVISO_DO_SISTEMA} na pasta do tipo."
# Na entrega pela pasta (Spec 03) o aviso fica em outro lugar: orientação da entrega antiga -> a da nova
ORIENTACAO_NA_PASTA_NOVA = {ONDE_CONFERIR: ONDE_CONFERIR_NO_PORTAL, ONDE_VER_PDF: "Veja o Aviso do Sistema.txt na pasta da competência."}


def pasta_competencia(competencia: str) -> str:
    """Nome da pasta do mês a partir de "AAAA-MM" (ou de uma data "AAAA-MM-DD"): 102026 ou 2026-10."""
    ano, mes = competencia[:4], competencia[5:7]
    return f"{mes}{ano}" if FORMATO_COMPETENCIA == "MMAAAA" else f"{ano}-{mes}"
_MAX_ARQUIVOS_ZIP = 50_000
_MAX_TAMANHO_XML = 20 * 1024 * 1024


@dataclass
class InfoXml:
    chave: str = ""
    modelo: str = ""          # 55 = NF-e, 65 = NFC-e, 57 = CT-e
    cnpj_emit: str = ""
    cnpj_dest: str = ""
    ie_emit: str = ""
    ie_dest: str = ""
    cnpj_rem: str = ""         # CT-e: remetente
    ie_rem: str = ""
    emissao: str = ""          # aaaa-mm-dd
    evento: bool = False       # cancelamento, carta de correção etc.
    tipo_evento: str = ""      # 110111 = cancelamento
    retorno_evento: str | None = None  # cStat da resposta fiscal, quando incluída
    valor: float = 0.0         # vNF (valor total da nota)
    situacao: str = ""         # cStat da autorização (100 = autorizada)
    partes: list = field(default_factory=list)  # CT-e: (CNPJ, IE) de remetente, destinatário, tomador...


def extrair(dados: bytes, nome: str = "", *, incompletos: list | None = None) -> list[tuple[str, bytes]]:
    """Devolve (nome, conteúdo) de cada XML, abrindo ZIP (inclusive ZIP dentro de ZIP) e GZIP."""
    if dados[:2] == b"\x1f\x8b":
        import gzip
        try:
            return extrair(gzip.decompress(dados), Path(nome).stem, incompletos=incompletos)
        except Exception:
            if incompletos is not None:
                incompletos.append(True)
            return []
    if dados[:4] == b"PK\x03\x04":
        saida: list[tuple[str, bytes]] = []
        with zipfile.ZipFile(io.BytesIO(dados)) as z:
            for i, item in enumerate(z.infolist()):
                if i >= _MAX_ARQUIVOS_ZIP:
                    if incompletos is not None:
                        incompletos.append(True)
                    break
                if item.is_dir():
                    continue
                if item.file_size > _MAX_TAMANHO_XML * 5:
                    if incompletos is not None:
                        incompletos.append(True)
                    continue
                conteudo = z.read(item)
                saida.extend(extrair(conteudo, item.filename, incompletos=incompletos))
        return saida
    if _parece_xml(dados):
        return [(Path(nome).name or "documento.xml", dados)]
    if incompletos is not None:
        incompletos.append(True)
    return []


def _parece_xml(dados: bytes) -> bool:
    inicio = dados[:200].lstrip(b"\xef\xbb\xbf \r\n\t")
    return inicio.startswith(b"<")


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def ler_xml(dados: bytes) -> InfoXml | None:
    """Lê os dados que importam de uma NF-e/NFC-e (nfeProc, NFe) ou evento (procEventoNFe)."""
    if len(dados) > _MAX_TAMANHO_XML:
        return None
    try:
        raiz = ET.fromstring(dados)
    except ET.ParseError:
        return None
    info = InfoXml()
    nomes = {_local(e.tag): e for e in raiz.iter()}  # primeira ocorrência basta para estes campos
    raiz_nome = _local(raiz.tag)

    if "infCte" in nomes:  # CT-e (cteProc): o valor é o vTPrest. Vem antes da NF-e porque o CT-e
        # lista as NF-e transportadas em <infDoc><infNFe>, e isso não pode fazer ele ser lido como NF-e
        inf = nomes["infCte"]
        info.chave = re.sub(r"\D", "", inf.get("Id", ""))
        ide = _filho(inf, "ide")
        info.modelo = _texto(ide, "mod") or "57"
        info.emissao = (_texto(ide, "dhEmi") or _texto(ide, "dEmi"))[:10]
        emit, dest = _filho(inf, "emit"), _filho(inf, "dest")
        info.cnpj_emit = _texto(emit, "CNPJ") or _texto(emit, "CPF")
        info.cnpj_dest = _texto(dest, "CNPJ") or _texto(dest, "CPF")
        info.ie_emit = re.sub(r"\D", "", _texto(emit, "IE"))
        info.ie_dest = re.sub(r"\D", "", _texto(dest, "IE"))
        rem = _filho(inf, "rem")
        info.cnpj_rem = (_texto(rem, "CNPJ") or _texto(rem, "CPF")) if rem is not None else ""
        info.ie_rem = re.sub(r"\D", "", _texto(rem, "IE")) if rem is not None else ""
        for papel in ("rem", "dest", "exped", "receb"):
            e = _filho(inf, papel)
            if e is not None:
                info.partes.append((_texto(e, "CNPJ") or _texto(e, "CPF"), re.sub(r"\D", "", _texto(e, "IE"))))
        toma4 = _filho(ide, "toma4")
        if toma4 is not None:
            info.partes.append((_texto(toma4, "CNPJ") or _texto(toma4, "CPF"), re.sub(r"\D", "", _texto(toma4, "IE"))))
        try:
            info.valor = float(_texto(_filho(inf, "vPrest"), "vTPrest") or 0)
        except ValueError:
            info.valor = 0.0
        prot = nomes.get("infProt")
        info.situacao = _texto(prot, "cStat") if prot is not None else ""
    elif "infNFe" in nomes:
        inf = nomes["infNFe"]
        info.chave = re.sub(r"\D", "", inf.get("Id", ""))
        ide = _filho(inf, "ide")
        info.modelo = _texto(ide, "mod")
        info.emissao = (_texto(ide, "dhEmi") or _texto(ide, "dEmi"))[:10]
        emit, dest = _filho(inf, "emit"), _filho(inf, "dest")
        info.cnpj_emit = _texto(emit, "CNPJ") or _texto(emit, "CPF")
        info.cnpj_dest = _texto(dest, "CNPJ") or _texto(dest, "CPF")
        info.ie_emit = re.sub(r"\D", "", _texto(emit, "IE"))
        info.ie_dest = re.sub(r"\D", "", _texto(dest, "IE"))
        try:
            info.valor = float(_texto(_filho(_filho(inf, "total"), "ICMSTot"), "vNF") or 0)
        except ValueError:
            info.valor = 0.0
        prot = nomes.get("infProt")
        info.situacao = _texto(prot, "cStat") if prot is not None else ""
    elif "infEvento" in nomes or raiz_nome in ("procEventoNFe", "procEventoCTe", "evento", "eventoCTe"):
        inf = _filho(nomes.get("evento"), "infEvento") if raiz_nome == "procEventoNFe" else nomes.get("infEvento")
        info.evento = True
        info.chave = _texto(inf, "chNFe") or _texto(inf, "chCTe")
        info.tipo_evento = _texto(inf, "tpEvento")
        if raiz_nome == "procEventoNFe" and "retEvento" in nomes:
            retorno = _filho(nomes["retEvento"], "infEvento")
            if _texto(retorno, "chNFe") == info.chave and _texto(retorno, "tpEvento") == info.tipo_evento:
                info.retorno_evento = _texto(retorno, "cStat")
                info.cnpj_dest = _texto(retorno, "CNPJDest") or _texto(retorno, "CPFDest")
            else:
                info.retorno_evento = ""
        info.cnpj_emit = _texto(inf, "CNPJ") or _texto(inf, "CPF")
        info.emissao = _texto(inf, "dhEvento")[:10]
        info.modelo = info.chave[20:22] if len(info.chave) == 44 else ""
    else:
        return None
    if not re.fullmatch(r"\d{44}", info.chave or ""):
        return None
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", info.emissao):
        # sem data legível: usa ano e mês da própria chave (posições 3 a 6 = AAMM)
        info.emissao = f"20{info.chave[2:4]}-{info.chave[4:6]}-01"
    return info


def _filho(elem, nome):
    if elem is None:
        return None
    for e in elem:
        if _local(e.tag) == nome:
            return e
    return None


def _texto(elem, nome) -> str:
    e = _filho(elem, nome)
    return (e.text or "").strip() if e is not None and e.text else ""


def nome_de_pasta(texto: str) -> str:
    texto = unicodedata.normalize("NFKC", texto).strip()
    texto = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', " ", texto)  # caracteres proibidos no Windows
    return re.sub(r"\s+", " ", texto).strip(" .")[:60] or "Empresa"


def destino_do_escritorio(destino: str | Path, escritorio: str, por_escritorio: bool) -> str:
    """Com uma pasta por escritório (robô na VPS): <destino>/<Escritório>. Sem: o próprio destino."""
    if not por_escritorio or not (escritorio or "").strip():
        return str(destino)
    return str(Path(destino) / nome_de_pasta(escritorio))


def pasta_empresa(destino: str | Path, nome: str, ie: str, codigo: str = "") -> Path:
    """<destino>/Arquivos baixados/<ID>-<Nome> (ex.: "5-joao"); sem ID, só o nome."""
    base = Path(destino) / PASTA_BAIXADOS
    return base / nome_de_pasta(f"{codigo}-{nome}" if codigo else nome)


def _mesmo_ie(a: str, b: str) -> bool:
    return bool(a) and bool(b) and a.lstrip("0") == b.lstrip("0")


# ---------------------------------------------------------------------- distribuição por conteúdo
# O ATF entrega os XML como anexos em "Minhas Mensagens", todas com o mesmo assunto e sem ordem
# garantida. Por isso cada XML é encaminhado pelo que está DENTRO dele (IE/CNPJ de emitente e
# destinatário, modelo 55/65), e não pela mensagem de onde veio.

@dataclass
class Alvo:
    """Empresa consultada nesta rodada e os XML que ela pediu."""
    ie: str
    cnpj: str
    tipos: list[str]


def _destinos(info: InfoXml, alvos: list[Alvo]) -> list[tuple[str, str]]:
    emit_chave = info.chave[6:20]
    saida: list[tuple[str, str]] = []
    for a in alvos:
        emitente = _mesmo_ie(info.ie_emit, a.ie) or (bool(a.cnpj) and a.cnpj in (info.cnpj_emit, emit_chave))
        if info.modelo == "57":  # CT-e: a empresa como remetente e/ou como destinatária
            if "cte_rem" in a.tipos and (_mesmo_ie(info.ie_rem, a.ie) or (bool(a.cnpj) and info.cnpj_rem == a.cnpj)):
                saida.append((a.ie, "cte_rem"))
            if "cte_dest" in a.tipos and (_mesmo_ie(info.ie_dest, a.ie) or (bool(a.cnpj) and info.cnpj_dest == a.cnpj)):
                saida.append((a.ie, "cte_dest"))
            continue
        if info.modelo == "65":
            if "nfce" in a.tipos and emitente:
                saida.append((a.ie, "nfce"))
            continue
        if "nfe_saida" in a.tipos and emitente:
            saida.append((a.ie, "nfe_saida"))
        if "nfe_entrada" in a.tipos and (_mesmo_ie(info.ie_dest, a.ie) or (bool(a.cnpj) and info.cnpj_dest == a.cnpj)):
            saida.append((a.ie, "nfe_entrada"))
    return saida


def _evento_de_entrada(info: InfoXml, alvos: list[Alvo]) -> list[tuple[str, str]]:
    """Evento sem a nota, em arquivo que já se sabe ser de uma empresa só: não sendo ela a emitente, é de nota que ela recebeu.
    A chave só traz o emitente. O destinatário, quando a resposta da SEFAZ o informa, tem de ser ela. Sem o CNPJ, não há como saber."""
    if len(alvos) != 1 or info.modelo != "55" or "nfe_entrada" not in alvos[0].tipos:
        return []
    alvo = alvos[0]
    if not alvo.cnpj or info.chave[6:20] == alvo.cnpj or info.cnpj_dest not in ("", alvo.cnpj):
        return []
    return [(alvo.ie, "nfe_entrada")]


def distribuir(arquivos: list[tuple[str, bytes]], alvos: list[Alvo], da_empresa: bool = False):
    """Separa os XML recebidos por (IE, tipo). Uma nota entre duas empresas da rodada vai para as
    duas (saída de uma, entrada da outra). Eventos seguem a nota da mesma chave. Devolve
    ({(ie, tipo): [(nome, dados)]}, sobras): sobras são XML de nenhuma empresa da rodada.
    `da_empresa`: os arquivos são a resposta de uma consulta da empresa, ou o acervo dela. O evento de nota recebida que chega
    antes da nota fica com ela: perdido, a nota cancelada entraria depois como válida."""
    por_destino: dict[tuple[str, str], list[tuple[str, bytes]]] = {}
    sobras: list[tuple[str, bytes]] = []
    destinos_da_chave: dict[str, list[tuple[str, str]]] = {}
    eventos = []
    for nome, dados in arquivos:
        info = ler_xml(dados)
        if not info:
            continue
        if info.evento:
            eventos.append((nome, dados, info))
            continue
        destinos = _destinos(info, alvos)
        da_chave = destinos_da_chave.setdefault(info.chave, [])
        da_chave.extend(d for d in destinos if d not in da_chave)
        for d in destinos:
            por_destino.setdefault(d, []).append((nome, dados))
        if not destinos:
            sobras.append((nome, dados))
    for nome, dados, info in eventos:
        destinos = destinos_da_chave.get(info.chave)
        if destinos is None and info.modelo == "57":
            destinos = []  # evento de CT-e sem o CT-e: o CNPJ da chave é o da transportadora
        elif destinos is None:  # nota não veio nesta rodada: pelo CNPJ do emitente na chave
            destinos = [(a.ie, "nfce" if info.modelo == "65" else "nfe_saida") for a in alvos
                        if a.cnpj and a.cnpj == info.chave[6:20]
                        and ("nfce" if info.modelo == "65" else "nfe_saida") in a.tipos]
            destinos = destinos or (_evento_de_entrada(info, alvos) if da_empresa else [])
        for d in destinos:
            por_destino.setdefault(d, []).append((nome, dados))
        if not destinos:
            sobras.append((nome, dados))
    return por_destino, sobras


def salvar_nao_identificados(arquivos: list[tuple[str, bytes]], pasta: Path) -> list[Path]:
    """Guarda os anexos como vieram na área de conferência da execução."""
    salvos = []
    for nome, dados in arquivos:
        base = Path(nome_de_pasta(Path(nome).name) or "arquivo")
        nome_seguro = f"{base.stem[:20]}_{hashlib.sha256(dados).hexdigest()[:24]}{extensao(dados)}"
        arquivo = arquivo_validado(pasta, nome_seguro)
        if not arquivo.exists():
            publicar_arquivo(arquivo, lambda temporario: temporario.write_bytes(dados))
        salvos.append(arquivo)
    return salvos


def tipo_de_arquivo(dados: bytes) -> str:
    if dados[:4] == b"PK\x03\x04":
        return "ZIP"
    if dados[:2] == b"\x1f\x8b":
        return "GZIP"
    inicio = dados[:300].lstrip(b"\xef\xbb\xbf \r\n\t").lower()
    if inicio.startswith(b"<?xml") or inicio.startswith(b"<nfeproc") or inicio.startswith(b"<nfe"):
        return "XML"
    if inicio.startswith(b"<!doctype html") or inicio.startswith(b"<html"):
        return "HTML"
    if dados[:4] == b"%PDF":
        return "PDF"
    return "outro"


# ---------------------------------------------------------------------- arquivos como vieram do ATF
# O ZIP baixado é guardado do jeito que chegou (sem descompactar). O conteúdo só é lido para saber
# de qual empresa e tipo ele é, contar as notas e somar o valor que aparece no nome da pasta.


def _conteudo_fiscal(dados: bytes) -> str:
    elementos = {_local(e.tag): e for e in ET.fromstring(dados).iter()}
    corpo = elementos["infCte"] if "infCte" in elementos else elementos["infNFe"]
    # Protocolo, assinatura, prefixos e formatação podem mudar sem mudar a nota.
    return ET.canonicalize(ET.tostring(corpo, encoding="unicode"), strip_text=True, rewrite_prefixes=True)


_EVENTOS_CANCELAMENTO = ("110111", "110112")
_RETORNOS_CANCELAMENTO = ("135", "155")


def _apurar_notas(xmls: list[tuple[str, bytes]], legado: Iterable[tuple[InfoXml, bytes]] = (),
                  canceladas: set[str] | None = None):
    """`canceladas`, se dado, recebe as chaves com evento de cancelamento (a nota cancelada não entra em `notas`)."""
    por_chave: dict[str, dict[bytes, InfoXml]] = {}
    canceladas = canceladas if canceladas is not None else set()
    for _, dados in xmls:
        info = ler_xml(dados)
        if not info:
            continue
        if info.evento:
            if (info.tipo_evento in _EVENTOS_CANCELAMENTO
                    and (info.retorno_evento is None or info.retorno_evento in _RETORNOS_CANCELAMENTO)):
                canceladas.add(info.chave)
        else:
            por_chave.setdefault(info.chave, {})[dados] = info
    outras_versoes: dict[str, dict[bytes, InfoXml]] = {}
    if por_chave:
        for info, dados in legado:
            if info.chave in por_chave:
                outras_versoes.setdefault(info.chave, {})[dados] = info
    notas: list[tuple[InfoXml, bytes]] = []
    divergencias: dict[str, dict[bytes, InfoXml]] = {}
    for chave, versoes in por_chave.items():
        comparadas = versoes | outras_versoes.get(chave, {})
        if len(comparadas) > 1 and len({_conteudo_fiscal(dados) for dados in comparadas}) > 1:
            divergencias[chave] = comparadas
        elif chave not in canceladas:
            autorizadas = [(info, dados) for dados, info in versoes.items() if info.situacao in ("100", "150")]
            sem_protocolo = [(info, dados) for dados, info in versoes.items() if not info.situacao]
            if opcoes := autorizadas or sem_protocolo:
                notas.append(opcoes[0])
    return notas, divergencias


def _total_conciliado(notas: list[tuple[InfoXml, bytes]]) -> tuple[int, float]:
    return len(notas), round(sum(info.valor for info, _ in notas), 2)


def valor_total(xmls: list[tuple[str, bytes]]) -> tuple[int, float]:
    """Conta e soma as notas sem divergência que podem integrar o total."""
    notas, _ = _apurar_notas(xmls)
    return _total_conciliado(notas)


def reais(valor: float) -> str:
    return "R$ " + f"{valor:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


def _pastas_do_tipo(pasta_mes: Path, nome_tipo: str):
    if pasta_mes.is_dir():
        for d in sorted(pasta_mes.iterdir()):
            if d.is_dir() and (d.name == nome_tipo or d.name.startswith(nome_tipo + " - R$")):
                yield d


def _pasta_do_tipo(pasta_mes: Path, nome_tipo: str) -> Path:
    """A pasta do tipo pode já existir com o valor no nome ("NF-e Saida - R$ 1.234,56")."""
    return next(_pastas_do_tipo(pasta_mes, nome_tipo), pasta_mes / nome_tipo)


_EXT_ORIGINAIS = (".zip", ".xml", ".gz")


def _padrao_original(nome_tipo: str, competencia: str) -> re.Pattern[str]:
    return re.compile(re.escape(f"{nome_tipo} {competencia}") + r"( \(\d+\))?\.(zip|xml|gz)", re.IGNORECASE)


def _originais_do_tipo(pasta_mes: Path, nome_tipo: str, competencia: str) -> list[Path]:
    """Os arquivos baixados do ATF (ZIP/XML/GZ) deste tipo, guardados soltos na pasta da competência:
    "NF-e Saida 2026-11.zip", "NF-e Saida 2026-11 (2).zip"..."""
    padrao = _padrao_original(nome_tipo, competencia)
    return [a for a in _arquivos_salvos(pasta_mes) if padrao.fullmatch(a.name)]


def _versoes_legadas(pasta_mes: Path, nome_tipo: str, alvo: Alvo, tipo: str, competencia: str):
    # Legado só confronta chaves do acervo corrente. Arquivos deslocados por
    # versões antigas do migrador podem estar na raiz do mês sem o nome padrão.
    padroes = [_padrao_original(nome, competencia) for nome in TIPOS.values()]
    candidatos = [anexo for anexo in _arquivos_salvos(pasta_mes) if anexo.suffix.lower() in _EXT_ORIGINAIS
                  and not any(p.fullmatch(anexo.name) for p in padroes)]
    for entrada in _pastas_do_tipo(pasta_mes, nome_tipo):
        pasta = subpasta_existente_validada(pasta_mes, entrada.name)
        candidatos.extend(a for a in _arquivos_salvos(pasta) if a.suffix.lower() in _EXT_ORIGINAIS)
    for anexo in candidatos:
        lidos, _ = inspecionar_anexo(anexo.read_bytes(), anexo.name)
        for _, dados in lidos:
            info = ler_xml(dados)
            if (info and not info.evento and info.emissao[:7] == competencia
                    and (alvo.ie, tipo) in _destinos(info, [alvo])):
                yield info, dados


def _mover_antigos(pasta_tipo: Path, pasta_mes: Path, simular: bool = False,
                   antes_de_mexer=None, *, padrao_original: re.Pattern[str] | None = None,
                   validar_origem=None) -> list[tuple[Path, Path | None]]:
    """Versões anteriores guardavam o ZIP dentro da pasta do tipo ("NF-e Saida - R$ .../"). Leva esses
    arquivos para a pasta da competência, com o mesmo nome (se já existir um igual lá, fica um só).
    Devolve [(de onde, para onde)]; "para onde" None = cópia repetida, apagada. simular=True só lista.
    antes_de_mexer(de, para, igual_a) é chamado antes de cada mudança no disco (igual_a = o arquivo que fica,
    quando a cópia é repetida); se ele falhar, nada daquele arquivo é mexido."""
    movidos: list[tuple[Path, Path | None]] = []
    if not pasta_tipo.is_dir() or pasta_tipo.is_symlink():
        return movidos

    def sha(arq: Path) -> str:
        return hashlib.sha1(arq.read_bytes()).hexdigest()

    def elegivel(a: Path) -> bool:
        return bool(padrao_original.fullmatch(a.name)) if padrao_original else a.suffix.lower() in _EXT_ORIGINAIS

    vistos = {sha(a): a for a in _arquivos_salvos(pasta_mes) if elegivel(a)}
    planejados: set[Path] = set()
    for a in _arquivos_salvos(pasta_tipo):
        if not elegivel(a) or (validar_origem is not None and not validar_origem(a)):
            continue
        assinatura = sha(a)
        igual_a = vistos.get(assinatura)
        if igual_a is not None:  # já existe igual na pasta da competência: fica um só
            alvo = None
        else:
            alvo, n = arquivo_validado(pasta_mes, a.name), 1
            base = re.sub(r" \(\d+\)$", "", a.stem) if padrao_original else a.stem
            while alvo.exists() or alvo in planejados:
                n += 1
                alvo = arquivo_validado(pasta_mes, f"{base} ({n}){a.suffix}")
            vistos[assinatura] = alvo
        movidos.append((a, alvo))
        if alvo is not None:
            planejados.add(alvo)
        if simular:
            continue
        if antes_de_mexer is not None:
            antes_de_mexer(a, alvo, igual_a)
        if alvo is None:
            a.unlink()
        else:
            a.rename(alvo)
    return movidos


def _legado_atribuido(anexo: Path, alvo: Alvo, tipo: str, competencia: str) -> bool:
    xmls, incompleto = inspecionar_anexo(anexo.read_bytes(), anexo.name)
    if incompleto and not xmls:
        return True  # migra o original ilegível para manter o aviso da competência

    chaves_atribuidas = set()
    eventos = []
    for _, dados in xmls:
        info = ler_xml(dados)
        if not info:
            return False
        if info.evento:
            eventos.append(info)
            continue
        if info.emissao[:7] != competencia or (alvo.ie, tipo) not in _destinos(info, [alvo]):
            return False
        chaves_atribuidas.add((info.modelo, info.chave))

    # O evento pode ser posterior à competência e não traz o destinatário da nota de entrada.
    return bool(chaves_atribuidas) and all(
        evento.chave and (evento.modelo, evento.chave) in chaves_atribuidas
        for evento in eventos
    )


def _destacar_versao(pasta: Path, rotulo: str, extensao: str, dados: bytes) -> Path:
    numero = 1
    while True:
        arquivo = arquivo_validado(pasta, f"{rotulo} {numero}{extensao}")
        if not arquivo.exists():
            publicar_arquivo(arquivo, lambda temporario: temporario.write_bytes(dados))
            if arquivo.read_bytes() != dados:
                raise OSError("A cópia para conferência não pôde ser confirmada.")
            return arquivo
        if arquivo.read_bytes() == dados:
            return arquivo
        numero += 1


def _partes_de_nfe(pasta: Path, nome_tipo: str) -> list[Path]:
    if not pasta.is_dir():
        return []
    padrao = re.compile(rf"{re.escape(nome_tipo)} - parte \d+ de \d+\.pdf")
    return [arquivo_validado(pasta, a.name) for a in sorted(pasta.iterdir()) if padrao.fullmatch(a.name)]


def _partes_conferidas(partes: list[Path], registro: dict | None) -> bool:
    assinaturas = registro.get("partes_sha256") if registro else None
    return (isinstance(assinaturas, dict) and bool(partes) and assinaturas.keys() == {a.name for a in partes}
            and all(assinaturas[a.name] == hashlib.sha256(a.read_bytes()).hexdigest() for a in partes))


def _isolar_partes_de_nfe(pasta_pdf: Path, nome_tipo: str, chaves: set[str], conferencia: Path) -> list[Path]:
    partes = _partes_de_nfe(pasta_pdf, nome_tipo)
    if not partes:
        return []
    registro = _ler_registro(pasta_pdf)
    if registro and not chaves.intersection(registro["chaves"]) and _partes_conferidas(partes, registro):
        return []  # conjunto refeito neste fluxo e ainda igual ao que foi publicado
    # Partes ilegíveis ou comprovadamente danificadas não vão para a pasta do escritório.
    danificadas = set(_conferir_conjunto(pasta_pdf, nome_tipo, registro).danificadas) if registro else set()
    levar = [p for p in partes if p.name not in danificadas and _paginas(p.read_bytes())]
    for parte in levar:
        _destacar_versao(conferencia, "Lote", ".pdf", parte.read_bytes())
    aviso_tipo = arquivo_validado(pasta_pdf.parent, AVISO_DO_SISTEMA)
    if levar and aviso_tipo.exists():
        _destacar_versao(conferencia, "Aviso", ".txt", aviso_tipo.read_bytes())
    # Só retirar as partes ativas depois de preservar todas as partes válidas. A pasta
    # pode ser legada e nunca chegar ao gerador que limpa o conjunto atual.
    for parte in partes:
        parte.unlink()
    return [parte for parte in partes if parte not in levar]


def _registrar_divergencias(
    empresa: Path, pasta_mes: Path, nome_tipo: str, competencia: str,
    divergencias: dict[str, dict[bytes, InfoXml]],
) -> tuple[dict, dict[str, dict[str, str]]]:
    blocos = []
    assinaturas = hashlib.sha256()
    provas = {}
    copias_destacadas = True
    pdfs_retirados = []
    chaves = set(divergencias)
    try:
        # Primeiro registra o bloqueio no estado interno da competência. Uma
        # falha no aviso ou nas cópias nunca libera uma versão na próxima apuração.
        if not chaves.issubset(_chaves_em_conferencia(pasta_mes, nome_tipo)):
            _gravar_registro(pasta_mes, f"conferencia-xml - {nome_tipo}.json", {"chaves": sorted(chaves)})
    except (IdentidadeArmazenamentoInvalida, OSError):
        log.exception("Falha ao gravar o registro da conferência de XML em %s", pasta_mes)
    pastas_do_tipo = list(_pastas_do_tipo(pasta_mes, nome_tipo))
    for pasta_tipo in pastas_do_tipo:  # uma troca de pasta interrompida é desfeita antes de procurar o que isolar
        try:
            _recuperar_troca(pasta_tipo / PASTA_PDF)
        except (IdentidadeArmazenamentoInvalida, OSError):
            copias_destacadas = False
    for chave, versoes in sorted(divergencias.items()):
        pastas = (PASTA_CONFERIR_XML, pasta_mes.name, chave)
        caminho = "/".join(pastas)
        blocos.append(f"\nCompetência {competencia} · {nome_tipo} · chave {chave}\n"
                      f"Compare as versões em {caminho}.\n")
        assinaturas.update(chave.encode("ascii"))
        for resumo in sorted(hashlib.sha256(xml).digest() for xml in versoes):
            assinaturas.update(resumo)
        try:
            pasta = criar_subpasta_validada(empresa, *pastas)
            copias = {}
            for xml in versoes:
                copia = _destacar_versao(pasta, "Versão", ".xml", xml)
                copias[copia.relative_to(empresa).as_posix()] = hashlib.md5(xml, usedforsecurity=False).hexdigest()
            if len({_conteudo_fiscal(dados) for dados in versoes}) < 2:
                copias_destacadas = False
            else:
                provas[chave] = copias
        except (IdentidadeArmazenamentoInvalida, OSError):
            copias_destacadas = False
        try:
            for pasta_tipo in pastas_do_tipo:
                try:
                    pasta_pdf = subpasta_existente_validada(pasta_mes, pasta_tipo.name, PASTA_PDF)
                except FileNotFoundError:
                    continue
                pdf = arquivo_validado(pasta_pdf, f"{chave}.pdf")
                if pdf.exists():
                    dados = pdf.read_bytes()
                    if _paginas(dados):
                        pasta = criar_subpasta_validada(empresa, *pastas)
                        _destacar_versao(pasta, "PDF", ".pdf", dados)
                        pdf.unlink()
                    else:
                        pdf.unlink()
                        pdfs_retirados.append(pdf)
        except (IdentidadeArmazenamentoInvalida, OSError):
            copias_destacadas = False

    if nome_tipo in (TIPOS["nfe_saida"], TIPOS["nfe_entrada"]) and drive_pdfs.AGRUPADO_NFE_ATF:
        try:
            pasta = criar_subpasta_validada(empresa, PASTA_CONFERIR_XML, pasta_mes.name, min(divergencias))
            for pasta_tipo in pastas_do_tipo:
                try:
                    pasta_pdf = subpasta_existente_validada(pasta_mes, pasta_tipo.name, PASTA_PDF)
                except FileNotFoundError:
                    continue
                pdfs_retirados += _isolar_partes_de_nfe(pasta_pdf, nome_tipo, set(divergencias), pasta)
        except (IdentidadeArmazenamentoInvalida, OSError):
            copias_destacadas = False

    prefixo_pdf = f"PDF danificado retirado · {competencia} · {nome_tipo} · "
    for pdf in pdfs_retirados:
        log.warning("PDF danificado retirado da pasta ativa: %s", pdf)
        blocos.append(f"\n{prefixo_pdf}{pdf.relative_to(empresa).as_posix()}\n"
                      "Confira o PDF ativo antes de importar. Se faltar um documento, fale com a LotiVisse.\n")

    aviso_gravado = True
    total_retirados = len(pdfs_retirados)
    try:
        aviso = arquivo_validado(empresa, AVISO_CONFERENCIA_XML)
        anterior = aviso.read_text(encoding="utf-8-sig") if aviso.exists() else ""
        cabecalho = ("Aviso do Sistema — XMLs divergentes\n\n"
                     "O ATF trouxe versões diferentes da mesma chave fiscal. As chaves abaixo ficaram fora do subtotal "
                     "e da geração de PDFs desta apuração. Os anexos originais foram preservados.\n\n"
                     "Antes de importar os lotes afetados, confira a chave, os dados e o valor na fonte fiscal. "
                     "Compare as versões destacadas e valide qual documento deve ser usado. PDFs anteriores, inclusive de lotes, "
                     "podem estar nas pastas de conferência. "
                     "Se não localizar as cópias para conferência ou tiver dúvida, fale com a LotiVisse.\n")
        novos = "".join(bloco for bloco in blocos if bloco not in anterior)
        conteudo = anterior
        if novos:
            conteudo = anterior.rstrip() + "\n\n" if anterior else ""
            if cabecalho.rstrip() not in anterior:
                conteudo += cabecalho
            conteudo += novos
            publicar_arquivo(aviso, lambda temporario: temporario.write_text(conteudo, encoding="utf-8"))
        total_retirados = sum(linha.startswith(prefixo_pdf) for linha in conteudo.splitlines())
    except (IdentidadeArmazenamentoInvalida, OSError, UnicodeError):
        aviso_gravado = False

    return ({"quantidade": len(divergencias), "assinatura": assinaturas.hexdigest(),
             "aviso_gravado": aviso_gravado, "copias_destacadas": copias_destacadas,
             "pdfs_danificados_retirados": total_retirados}, provas)


def _chaves_em_conferencia(pasta_mes: Path, nome_tipo: str) -> set[str]:
    try:
        estado = subpasta_existente_validada(pasta_mes, PASTA_ESTADO)
        arquivo = arquivo_validado(estado, f"conferencia-xml - {nome_tipo}.json")
        registro = json.loads(arquivo.read_text(encoding="utf-8"))
        chaves = registro.get("chaves") if isinstance(registro, dict) else None
    except (FileNotFoundError, UnicodeError, json.JSONDecodeError):
        return set()
    return {c for c in chaves if isinstance(c, str) and re.fullmatch(r"[0-9]{44}", c)} if isinstance(chaves, list) else set()


def _provas_cancelamento(pasta_mes: Path, nome_tipo: str, competencia: str,
                         canceladas: set[str]) -> dict[str, tuple[str, str]]:
    eventos = {}
    for anexo in _originais_do_tipo(pasta_mes, nome_tipo, competencia):
        dados = anexo.read_bytes()
        xmls, incompleto = inspecionar_anexo(dados, anexo.name)
        if incompleto:
            continue
        for _, xml in xmls:
            info = ler_xml(xml)
            if (info and info.evento and info.modelo == "55" and info.tipo_evento in _EVENTOS_CANCELAMENTO
                    and info.retorno_evento in _RETORNOS_CANCELAMENTO
                    and info.chave in canceladas and info.chave not in eventos):
                eventos[info.chave] = (anexo.name, hashlib.md5(dados, usedforsecurity=False).hexdigest())
    return eventos


def chaves_destacadas(empresa: Path, pasta_mes: Path, nome_tipo: str, competencia: str) -> set[str]:
    """As notas em conferência, pelo registro interno e pelo aviso: um vale quando a gravação do outro falhou."""
    try:
        aviso = arquivo_validado(empresa, AVISO_CONFERENCIA_XML).read_text(encoding="utf-8-sig")
    except (OSError, UnicodeError):
        aviso = ""
    linha = re.escape(f"Competência {competencia} · {nome_tipo} · chave ")
    return _chaves_em_conferencia(pasta_mes, nome_tipo) | set(re.findall(rf"^{linha}([0-9]{{44}})$", aviso, re.MULTILINE))


def _versoes_ja_destacadas(empresa: Path, pasta_mes: Path, nome_tipo: str, competencia: str):
    """Mantém chaves confirmadas em conferência mesmo após falha na gravação das cópias."""
    pendencias = {chave: {} for chave in sorted(chaves_destacadas(empresa, pasta_mes, nome_tipo, competencia))}
    for chave, versoes in pendencias.items():
        try:
            pasta = subpasta_existente_validada(empresa, PASTA_CONFERIR_XML, pasta_mes.name, chave)
        except FileNotFoundError:
            continue
        for arquivo in _arquivos_salvos(pasta):
            if not re.fullmatch(r"Versão [0-9]+\.xml", arquivo.name):
                continue
            dados = arquivo.read_bytes()
            info = ler_xml(dados)
            if info and not info.evento and info.chave == chave:
                versoes[dados] = info
    return pendencias


def salvar_originais(brutos: list[tuple[str, bytes]], pasta_validada: Path, alvo: Alvo, tipo: str,
                     competencia: str, *, versoes_a_conferir: Sequence[tuple[str, bytes]] = (),
                     periodo: tuple[date, date] | None = None, trava_publicacao=None,
                     ja_decididas: Callable[[dict], dict] = lambda divergencias: {}) -> dict | None:
    """Guarda os anexos atribuídos à empresa como vieram (ZIP continua ZIP) soltos na pasta da competência
    ("<MMAAAA>/NF-e Saida 2026-11.zip") e mantém ao lado a pasta "<tipo> - R$ total" com os PDFs.
    Os totais são calculados pelo conteúdo, só com as notas do alvo. Um original ilegível (ZIP truncado, por
    exemplo) não é apagado nem conta no total: sai em "ilegiveis", e a competência não fica conciliada.
    Respostas incompatíveis e cópias de conferência servem só como prova de divergência. Sem anexos novos,
    retorna resultado apenas se já houver conflito nesta empresa, neste serviço e nesta competência.
    `ja_decididas`: das divergências, as notas em que a LotiVisse já disse qual versão vale, com ela."""
    nome_tipo = TIPOS.get(tipo, tipo)
    if not brutos and not versoes_a_conferir and not any(
        (pasta_validada / nome).exists() for nome in (competencia, pasta_competencia(competencia))
    ):
        return None
    pasta_mes = pasta_da_competencia(pasta_validada, competencia)
    if brutos:
        _mover_antigos(_pasta_do_tipo(pasta_mes, nome_tipo), pasta_mes,
                       padrao_original=_padrao_original(nome_tipo, competencia),
                       validar_origem=lambda a: _legado_atribuido(a, alvo, tipo, competencia))
    existentes = {hashlib.sha1(a.read_bytes()).hexdigest(): a for a in _originais_do_tipo(pasta_mes, nome_tipo, competencia)}
    novos = repetidos = 0
    guardados = []  # onde está cada arquivo deste pedido, novo ou repetido
    for _, dados in brutos:
        assinatura = hashlib.sha1(dados).hexdigest()
        if assinatura in existentes:
            repetidos += 1
            guardados.append(str(existentes[assinatura]))
            continue
        ext = ".zip" if dados[:4] == b"PK\x03\x04" else ".gz" if dados[:2] == b"\x1f\x8b" else ".xml"
        base = f"{nome_tipo} {competencia}"
        arquivo, n = pasta_mes / f"{base}{ext}", 1
        while arquivo.exists():
            n += 1
            arquivo = pasta_mes / f"{base} ({n}){ext}"
        arquivo = arquivo_validado(pasta_mes, arquivo.name)
        publicar_arquivo(arquivo, lambda temporario: temporario.write_bytes(dados))
        existentes[assinatura] = arquivo
        guardados.append(str(arquivo))
        novos += 1
    todos, ilegiveis = [], []
    notas_do_pedido, eventos_de = set(), {}
    for a in _originais_do_tipo(pasta_mes, nome_tipo, competencia):
        lidos, incompleto = inspecionar_anexo(a.read_bytes(), a.name)
        if incompleto and not lidos:  # ZIP/GZ truncado ou danificado: fica onde está, para conferência
            ilegiveis.append(a.name)
            continue
        todos.extend(lidos)
        infos = [info for _, xml in lidos if (info := ler_xml(xml))]
        if str(a) in guardados:
            notas_do_pedido.update(info.chave for info in infos if not info.evento)
        else:
            eventos_de[str(a)] = {info.chave for info in infos if info.evento}
    # o evento que chegou antes, sozinho, segue com a nota: a pasta da entrega nova só recebe os arquivos do pedido
    guardados += [a for a, chaves in eventos_de.items() if chaves & notas_do_pedido]
    todos = distribuir(todos, [alvo], da_empresa=True)[0].get((alvo.ie, tipo), [])
    if periodo:
        inicio, fim = (dia.isoformat() for dia in periodo)
        # Um arquivo já deslocado pelo migrador antigo pode ter nome canônico
        # e conter notas de outro período. O original fica intacto.
        todos = [(nome, dados) for nome, dados in todos if (info := ler_xml(dados))
                 and (info.evento or not info.emissao or inicio <= info.emissao <= fim)]
    pendencias = _versoes_ja_destacadas(pasta_validada, pasta_mes, nome_tipo, competencia)
    suspeitos = []
    for nome, dados in versoes_a_conferir:
        lidos, _ = inspecionar_anexo(dados, nome)
        suspeitos.extend(lidos)
    suspeitos = distribuir(suspeitos, [alvo])[0].get((alvo.ie, tipo), []) if suspeitos else []
    canceladas: set[str] = set()
    legado = _versoes_legadas(pasta_mes, nome_tipo, alvo, tipo, competencia)
    # As respostas conflitantes confirmam chaves em conferência. Suas outras notas
    # só entram na apuração se também constarem do acervo atribuído da empresa.
    _, conflitos_de_resposta = _apurar_notas(suspeitos)
    for chave, grupo in conflitos_de_resposta.items():
        pendencias.setdefault(chave, {}).update(grupo)
    conciliadas, divergencias = _apurar_notas(todos, legado, canceladas)
    for info, dados in conciliadas:
        if info.chave in pendencias:
            pendencias[info.chave][dados] = info
    for chave, grupo in pendencias.items():
        divergencias.setdefault(chave, {}).update(grupo)
    decididas = ja_decididas(divergencias) if divergencias else {}
    conciliadas = [(info, dados) for info, dados in conciliadas if info.chave not in divergencias]
    conciliadas += [(info, dados) for chave, (info, dados) in decididas.items()
                    if chave not in canceladas and (info.situacao in ("100", "150") or not info.situacao)]
    divergencias = {chave: grupo for chave, grupo in divergencias.items() if chave not in decididas}
    if not brutos and not divergencias and not decididas:
        return None
    notas, valor = _total_conciliado(conciliadas)
    pasta_atual = _pasta_do_tipo(pasta_mes, nome_tipo)
    plano_drive = None
    if GERAR_PDF and drive_pdfs.AGRUPADO_NFE_ATF and nome_tipo in drive_pdfs.ARQUIVOS:
        pastas_anteriores = list(_pastas_do_tipo(pasta_mes, nome_tipo)) if divergencias else [pasta_atual]
        for anterior in pastas_anteriores:
            pasta_pdf = anterior / PASTA_PDF
            registro = _ler_registro(pasta_pdf) if pasta_pdf.is_dir() else None
            plano = drive_pdfs.preparar(pasta_pdf, nome_tipo, (registro or {}).get("partes_sha256", {}),
                                        (registro or {}).get("chaves", []))
            plano_drive = plano or plano_drive
    conferencia, provas_divergencia = (
        _registrar_divergencias(pasta_validada, pasta_mes, nome_tipo, competencia, divergencias)
        if divergencias else (None, {})
    )
    importaveis = {info.chave: hashlib.sha256(dados).hexdigest()
                   for info, dados in conciliadas if info.situacao in ("100", "150") and not ilegiveis
                   and (info.chave not in decididas or any(dados == xml for _, xml in todos))}  # a escolhida pode só estar em Conferir XML
    if conferencia:
        conferencia["a_conferir"] = sorted(divergencias)
        conferencia["importaveis"] = importaveis
    novo_nome = f"{nome_tipo} - {reais(valor)}" if notas and not divergencias else nome_tipo
    pasta, pdfs = pasta_atual, 0
    relatorio = {"sem_pdf": [], "refeitos": [], "retirados": []}  # o que falta em PDF, o que o robô refez e o que só retirou
    try:
        pasta = criar_subpasta_validada(pasta_mes, pasta_atual.name)
        # 01-D (C4): antes do renome e sob a trava da publicação no Drive (a mesma do timer e da entrega por tarefa),
        # para o PDF superado nunca aparecer no caminho novo nem ser listado pela cópia no meio da troca.
        superadas, duvidosas = _partes_superadas(pasta, nome_tipo, conciliadas)
        with (trava_publicacao or nullcontext)() if superadas else nullcontext():
            _guardar_agrupado_superado(pasta, superadas, duvidosas)
            if pasta.name != novo_nome:
                pasta = renomear_subpasta_validada(pasta, novo_nome)
        if GERAR_PDF and (conferencia is None or conferencia["copias_destacadas"]):
            pdfs = gerar_pdfs(conciliadas, pasta / PASTA_PDF, nome_tipo, conflito=bool(divergencias), relatorio=relatorio,
                              canceladas=canceladas)
            if drive_pdfs.AGRUPADO_NFE_ATF and (conferencia or plano_drive):
                chaves_pdf = {i.chave for i, _ in conciliadas if i.modelo == "55" and i.situacao in ("100", "150")}
                if chaves_pdf:
                    pasta_pdf = pasta / PASTA_PDF
                    registro = _ler_registro(pasta_pdf)
                    incompleto = (
                        not registro or set(registro["chaves"]) != chaves_pdf or bool(registro["sem_pdf"])
                        or not _partes_conferidas(_partes_de_nfe(pasta_pdf, nome_tipo), registro)
                    )
                    if conferencia:
                        conferencia["pdf_incompleto"] = incompleto
                    if plano_drive and not incompleto:
                        if registro.get("xml_sha256") == _assinaturas_xml_nfe(conciliadas) and not ilegiveis:
                            origens = _provas_cancelamento(pasta_mes, nome_tipo, competencia, canceladas) if canceladas else {}
                            hashes = registro["partes_sha256"]
                            partes_drive = drive_pdfs._assinaturas(pasta_pdf, hashes)
                            if len(partes_drive) == len(hashes):
                                drive_pdfs.confirmar(plano_drive, nome_tipo, partes_drive, chaves_ativas=chaves_pdf,
                                                     cancelamentos=origens, divergencias=provas_divergencia)
                elif plano_drive and not ilegiveis and (not conferencia or conferencia["aviso_gravado"]):
                    provas = _provas_cancelamento(pasta_mes, nome_tipo, competencia, canceladas)
                    drive_pdfs.confirmar(plano_drive, nome_tipo, {}, chaves_ativas=set(),
                                         cancelamentos=provas, divergencias=provas_divergencia)
    except (IdentidadeArmazenamentoInvalida, OSError):
        if not conferencia:
            raise
        # Os XMLs já estão preservados. Mesmo que o novo PDF falhe, transmitir a pendência ao portal.
        conferencia["pdf_incompleto"] = True
    except ArmazenamentoOcupado:
        raise  # B9-03: trava da publicação ocupada é transitória; o tipo não conclui com a pasta pelo total antigo
    except Exception:  # biblioteca de PDF: os XML já estão gravados, o resultado do tipo não pode se perder
        log.exception("Falha ao gerar os PDFs de %s", nome_tipo)
        relatorio["sem_pdf"] = [i.chave for i, _ in conciliadas if i.modelo in _MODELOS_COM_PDF() and i.situacao in ("100", "150")]
        if conferencia:
            conferencia["pdf_incompleto"] = True
    if conferencia and relatorio["sem_pdf"]:
        conferencia["pdf_incompleto"] = True
    return {"novos": novos, "repetidos": repetidos, "notas": notas, "valor": valor, "pasta": str(pasta),
            "guardados": guardados, "pasta_zip": str(pasta_mes), "pdfs": pdfs, "ilegiveis": ilegiveis, "conferencia_xml": conferencia,
            "importaveis": importaveis, "a_conferir": [str(pasta_validada / c) for copias in provas_divergencia.values() for c in copias],
            "pdfs_cte_entrega": [f"{info.chave}.pdf" for info, _ in conciliadas
                                 if GERAR_PDF and info.modelo == "57" and info.situacao in ("100", "150")],
            "pdf_pendente": relatorio["sem_pdf"], "pdf_refeitos": relatorio["refeitos"],
            "pdf_retirados": relatorio["retirados"]}


def _MODELOS_COM_PDF() -> tuple[str, ...]:
    """CT-e (57) sempre tem DACTE; NF-e (55) só com o DANFE agrupado ligado (PO-78-23)."""
    return ("55", "57") if drive_pdfs.AGRUPADO_NFE_ATF else ("57",)


AVISO_AGRUPADO_FORA = (
    "AVISO DO SISTEMA\n\n"
    "O DANFE agrupado das NF-e não é gerado nesta versão. O PDF anterior desta pasta não incluía as notas que chegaram "
    "depois nem os cancelamentos posteriores, por isso saiu da pasta ativa no computador da LotiVisse. Nada foi apagado "
    "no Drive: se uma cópia antiga estiver lá, confira pelos XMLs desta pasta, que são a referência.\n")
AVISO_AGRUPADO_MANTIDO = (
    "O DANFE agrupado das NF-e não é gerado nesta versão. O PDF desta pasta é de uma execução anterior e pode não "
    "incluir as notas que chegaram depois nem os cancelamentos posteriores. Ele foi mantido porque o robô não "
    "conseguiu confirmar que foi gerado por ele. Confira pelos XMLs desta pasta, que são a referência.\n")


def _partes_superadas(pasta_tipo: Path, nome_tipo: str, notas) -> tuple[list[Path], list[Path]]:
    """01-D (C4). Com o agrupado desligado: (superadas, duvidosas). Superadas são partes do DANFE agrupado antigo que
    não correspondem mais ao conjunto atual (chaves ou XML diferentes) e que o robô prova ter gerado (hash no
    registro): estas saem da pasta ativa. Duvidosas têm o nome das partes do agrupado, mas sem essa prova (registro
    ausente, ilegível ou sem hash) e sem prova de que ainda valem: ficam onde estão, com aviso (B9-04). Só lê."""
    if drive_pdfs.AGRUPADO_NFE_ATF or nome_tipo not in (TIPOS["nfe_saida"], TIPOS["nfe_entrada"]):
        return [], []
    pasta_pdf = pasta_tipo / PASTA_PDF
    if not pasta_pdf.is_dir():
        return [], []
    partes = _partes_de_nfe(pasta_pdf, nome_tipo)
    registro = _ler_registro(pasta_pdf)
    if not registro:
        return [], partes
    atuais = _assinaturas_xml_nfe(notas)
    if set(registro["chaves"]) == set(atuais) and registro.get("xml_sha256") == atuais:
        return [], []  # o PDF antigo ainda corresponde exatamente aos XMLs: continua válido
    hashes = registro.get("partes_sha256") or {}
    superadas = [parte for parte in partes if hashes.get(parte.name) == hashlib.sha256(parte.read_bytes()).hexdigest()]
    return superadas, [parte for parte in partes if parte not in superadas]


def _tirar_da_entrega(pasta_tipo: Path, partes: list[Path]) -> list[Path]:
    """Leva as partes do DANFE agrupado para <tipo>/_diagnostico, que não vai ao Drive. Nada é apagado."""
    guardadas = []
    for parte in partes:
        destino = criar_subpasta_validada(pasta_tipo, "_diagnostico", "danfe-agrupado-superado")
        alvo, n = destino / parte.name, 1
        while alvo.exists():
            n += 1
            alvo = destino / f"{parte.stem} ({n}){parte.suffix}"
        parte.replace(arquivo_validado(destino, alvo.name))
        guardadas.append(alvo)
    return guardadas


def _guardar_agrupado_superado(pasta_tipo: Path, partes: list[Path], duvidosas: list[Path] = ()) -> list[Path]:
    """01-D (C4). Leva as partes superadas para <tipo>/_diagnostico, que não vai ao Drive, e avisa o escritório;
    as duvidosas ficam e também recebem aviso. Nada é retirado no Drive."""
    guardadas = _tirar_da_entrega(pasta_tipo, partes)
    if guardadas or duvidosas:
        texto = AVISO_AGRUPADO_FORA if guardadas else "AVISO DO SISTEMA\n\n"
        if duvidosas:
            texto += ("\n" if guardadas else "") + AVISO_AGRUPADO_MANTIDO
        aviso = arquivo_validado(pasta_tipo, AVISO_DO_SISTEMA)
        if not aviso.exists() or (_aviso_e_do_robo(aviso) and aviso.read_text(encoding="utf-8-sig") != texto):
            publicar_arquivo(aviso, lambda tmp: tmp.write_text(texto, encoding="utf-8"))
        if guardadas:
            log.warning("DANFE agrupado superado guardado fora da pasta ativa (%d parte(s)) em %s", len(guardadas),
                        pasta_tipo)
        if duvidosas:
            log.warning("DANFE agrupado antigo sem prova de autoria mantido com aviso (%d parte(s)) em %s",
                        len(duvidosas), pasta_tipo)
    return guardadas


def _numero(chave: str) -> str:
    return f"série {chave[22:25].lstrip('0') or '0'} nº {chave[25:34].lstrip('0') or '0'}"


def gerar_pdfs(notas: list[tuple[InfoXml, bytes]], pasta: Path, nome_tipo: str, *, conflito: bool = False,
               relatorio: dict | None = None, canceladas: set[str] = frozenset()) -> int:
    """PDFs das notas do ATF. NF-e: DANFEs reunidos em partes de até 50 notas. CT-e: um DACTE por nota. NFC-e: sem PDF.
    `relatorio` recebe "sem_pdf" (chaves que o escritório não encontra em PDF), "refeitos" (danificados que voltaram) e
    "retirados" (danificados que saíram e ainda não puderam ser refeitos)."""
    relatorio = relatorio if relatorio is not None else {}
    relatorio.setdefault("sem_pdf", [])
    relatorio.setdefault("refeitos", [])
    relatorio.setdefault("retirados", [])
    autorizadas = [(info, dados) for info, dados in notas if info.situacao in ("100", "150")]
    novos = 0
    if nome_tipo in (TIPOS["cte_rem"], TIPOS["cte_dest"]):
        novos += _pdfs_individuais([(i, d) for i, d in autorizadas if i.modelo == "57"], pasta, relatorio)
    if nome_tipo in (TIPOS["nfe_saida"], TIPOS["nfe_entrada"]) and drive_pdfs.AGRUPADO_NFE_ATF:
        nfes = sorted(((i, d) for i, d in autorizadas if i.modelo == "55"),
                      key=lambda x: (x[0].emissao, x[0].chave[22:34], x[0].chave))
        novos += _conjunto_de_nfe(nfes, pasta, nome_tipo, conflito=conflito, relatorio=relatorio,
                                  outras_chaves={i.chave for i, _ in notas if i.modelo == "55"} | set(canceladas))
    return novos


def _registro_valido(m) -> bool:
    return (isinstance(m, dict) and all(isinstance(m.get(k), list) for k in ("chaves", "sem_pdf", "depois"))
            and all(isinstance(c, str) for c in m["chaves"] + m["sem_pdf"])
            and all(isinstance(d, dict) and isinstance(d.get("chave"), str) and isinstance(d.get("em"), str)
                    for d in m["depois"])
            and isinstance(m.get("partes_sha256", {}), dict)
            and all(isinstance(k, str) and isinstance(v, str) for k, v in m.get("partes_sha256", {}).items())
            and isinstance(m.get("xml_sha256", {}), dict)
            and all(isinstance(k, str) and isinstance(v, str) for k, v in m.get("xml_sha256", {}).items())
            and isinstance(m.get("refeitos", []), list)
            and all(isinstance(r, dict) and all(isinstance(r.get(k), str) for k in ("arquivo", "em", "motivo"))
                    for r in m.get("refeitos", [])))


def _ler_conjunto(caminho: Path) -> dict | None:
    """O registro do último conjunto de PDFs, ou None se faltar ou não for confiável (formato inesperado)."""
    try:
        m = json.loads(caminho.read_text(encoding="utf-8"))
        ok = _registro_valido(m)
    except (OSError, ValueError):
        return None
    if ok:
        m.setdefault("refeitos", [])  # registros anteriores não tinham
    return m if ok else None


def _depois_do_aviso(aviso: Path) -> list[dict]:
    """Sem o registro do conjunto, o que o aviso já diz é o único histórico das notas tardias: não se perde."""
    try:
        texto = aviso.read_text(encoding="utf-8-sig")
    except OSError:
        return []
    achadas = re.findall(r"^Chegou em (.+?) - NF-e .+? - chave (\d{44})$", texto, re.MULTILINE)
    return [{"chave": c, "em": em} for c, em in {c: em for em, c in achadas}.items()]  # uma linha por nota


# --------------------------------------------------------------------------------------------- estado do robô
# O que o robô guarda para saber o que já entregou (registros, rascunhos) fica em <tipo>/_diagnostico/, pasta que o
# envio ao Drive não leva. Os PDFs entregues ficam em <tipo>/PDF/ e a pasta só é trocada inteira, já verificada.
def _hash(dados: bytes) -> str:
    return hashlib.sha256(dados).hexdigest()


def _estado(pasta_tipo: Path, criar: bool = False) -> Path | None:
    try:
        if criar:
            return criar_subpasta_validada(pasta_tipo.parent, pasta_tipo.name, PASTA_ESTADO)
        return subpasta_existente_validada(pasta_tipo.parent, pasta_tipo.name, PASTA_ESTADO)
    except FileNotFoundError:
        return None


def _limpar_temporarios(*pastas: Path | None) -> None:
    """Temporários '.v2-*' de uma execução que caiu no meio da gravação. A trava da empresa garante um único escritor."""
    for pasta in pastas:
        if pasta is not None and pasta.is_dir():
            for entrada in pasta.iterdir():
                if entrada.name.startswith(".v2-") and entrada.is_file():
                    entrada.unlink(missing_ok=True)


def _recuperar_troca(pasta: Path) -> None:
    """Termina ou descarta o que uma execução interrompida deixou: rascunho de PDFs, pasta anterior e temporários."""
    tipo = pasta.parent
    estado = _estado(tipo)
    _limpar_temporarios(tipo, pasta, estado)
    if estado is None:
        return
    antiga, rascunho = estado / _ANTERIOR, estado / _RASCUNHO
    if (antiga / PASTA_PDF).is_dir() and not pasta.exists():
        (antiga / PASTA_PDF).rename(pasta)  # a queda foi entre as duas trocas: devolve o conjunto que o escritório já tinha
    for sobra in (antiga, rascunho):
        if sobra.is_dir():
            shutil.rmtree(sobra, ignore_errors=True)


def _proximo_vigente(pasta_pdf: Path, proximo: dict) -> bool:
    """O conjunto da pasta é o do registro "proximo": a troca da pasta aconteceu e só faltou gravar o registro."""
    hashes = proximo.get("partes_sha256") or {}
    try:
        return bool(hashes) and all(_hash(arquivo_validado(pasta_pdf, nome).read_bytes()) == h for nome, h in hashes.items())
    except OSError:
        return False


def _ler_registro(pasta_pdf: Path, nome: str = CONJUNTO_PDF) -> dict | None:
    """O registro do robô sobre os PDFs desta pasta (em _diagnostico/; as versões anteriores o guardavam em PDF/).
    Se a execução caiu depois de trocar a pasta e antes de gravar o registro, vale o registro do conjunto novo."""
    estado = _estado(pasta_pdf.parent)
    if estado is not None and nome == CONJUNTO_PDF:
        proximo = _ler_conjunto(arquivo_validado(estado, PROXIMO_PDF))
        if proximo is not None and _proximo_vigente(pasta_pdf, proximo):
            return proximo
    for caminho in ((arquivo_validado(estado, nome) if estado else None), arquivo_validado(pasta_pdf, nome)):
        if caminho is not None and (lido := _ler_conjunto(caminho)) is not None:
            return lido
    return None


def _resolver_proximo(pasta: Path) -> None:
    """Fecha o que uma queda deixou entre a troca da pasta e o registro: se a pasta já é a do conjunto novo, o registro
    proposto passa a valer; senão (a troca não aconteceu) ele é descartado."""
    estado = _estado(pasta.parent)
    if estado is None:
        return
    arquivo = arquivo_validado(estado, PROXIMO_PDF)
    if not arquivo.exists():
        return
    proximo = _ler_conjunto(arquivo)
    if proximo is not None and _proximo_vigente(pasta, proximo):
        _gravar_registro(pasta.parent, CONJUNTO_PDF, proximo)
    arquivo.unlink(missing_ok=True)


def _aviso_confere(aviso: Path, registro: dict) -> bool:
    """O aviso do sistema da pasta diz o que o registro diz (notas tardias, PDFs refeitos, notas sem PDF)."""
    sem_pdf = registro["sem_pdf"]
    incluidas = [d for d in registro["depois"] if d["chave"] not in sem_pdf]
    if not (incluidas or registro["refeitos"] or sem_pdf):
        return True  # nada a dizer; um aviso que sobrou não impede o atalho
    try:
        return aviso.read_text(encoding="utf-8-sig") == _texto_do_aviso(incluidas, registro["refeitos"], sem_pdf)
    except (OSError, UnicodeError):
        return False


def _migrar_registro(pasta: Path, nome_tipo: str, registro: dict) -> dict:
    """Registro de versão anterior (em PDF/) vai para _diagnostico/, fora da entrega, e ganha os hashes das partes que
    conferem; assim a conferência das próximas rodadas não precisa reler o texto dos PDFs."""
    legado = arquivo_validado(pasta, CONJUNTO_PDF)
    sem_hash = not registro.get("partes_sha256")
    if not legado.exists() and not sem_hash:
        return registro
    if sem_hash:
        conferidas = _conferir_conjunto(pasta, nome_tipo, registro).validas
        if conferidas:
            registro = registro | {"partes_sha256": {n: _hash(arquivo_validado(pasta, n).read_bytes()) for n in conferidas}}
    if legado.exists() and _ler_conjunto(legado) is not None:  # só apaga o que é, sem dúvida, o registro do robô
        _gravar_registro(pasta.parent, CONJUNTO_PDF, registro)
        legado.unlink()
    elif sem_hash and registro.get("partes_sha256"):
        _gravar_registro(pasta.parent, CONJUNTO_PDF, registro)
    return registro


def _gravar_registro(pasta_tipo: Path, nome: str, dados: dict) -> None:
    arquivo = arquivo_validado(_estado(pasta_tipo, criar=True), nome)
    publicar_arquivo(arquivo, lambda t: t.write_text(json.dumps(dados, ensure_ascii=False), encoding="utf-8"))


def _paginas(dados: bytes) -> int:
    from pypdf import PdfReader
    try:
        return len(PdfReader(io.BytesIO(dados)).pages)
    except Exception:  # pypdf levanta tipos variados diante de PDF truncado ou ilegível
        return 0


RETIRADO = "o arquivo estava danificado e foi retirado; não foi possível refazê-lo"  # o motivo distingue, no registro, do refeito
_CHAVE_IMPRESSA = re.compile(r"(?<!\d)(?=(\d{4}(?:\s?\d{4}){10})(?!\d))")  # em grupos de quatro ou corrida, mesmo com outro número logo antes


def _chaves_no_texto(dados: bytes) -> tuple[str, set[str]] | None:
    """O texto do PDF sem espaços e as chaves de acesso impressas nele. None: o PDF não abre."""
    from pypdf import PdfReader
    try:
        paginas = [p.extract_text() or "" for p in PdfReader(io.BytesIO(dados)).pages]
    except Exception:
        return None
    texto = "\n".join(paginas)
    return (re.sub(r"\s+", "", texto), {re.sub(r"\s", "", c) for c in _CHAVE_IMPRESSA.findall(texto)}) if paginas else None


def _citadas(xmls: list[bytes]) -> str:
    """O texto dos XML sem separadores: a chave de outra nota que ele cita (devolução, complemento) também sai impressa no PDF."""
    textos = []
    for dados in xmls:
        try:
            textos.append(" ".join(ET.fromstring(dados).itertext()))
        except ET.ParseError:
            pass
    return re.sub(r"[\s.\-/]", "", "\n".join(textos))


def _so_estas(impressas: set[str], chaves: list[str], xmls: list[bytes], fora: set[str]) -> bool:
    """Nenhuma chave impressa do mesmo modelo é de nota que saiu (`fora`), nem de outra que os XML de `chaves` não citem."""
    modelos = {c[20:22] for c in chaves}
    outras = {c for c in impressas if c[20:22] in modelos} - set(chaves)
    texto = _citadas(xmls) if outras else ""
    return not outras & fora and all(c in texto for c in outras)


def _confere_chaves(dados: bytes, chaves: list[str], xmls: list[bytes] = (), fora: set[str] = frozenset()) -> bool:
    """O PDF abre, cita todas as chaves de acesso esperadas (o DANFE e o DACTE trazem a chave impressa) e não traz nota a mais,
    que pode ser cancelada. Quem não confere é refeito a partir dos XML."""
    lido = _chaves_no_texto(dados)
    return lido is not None and all(c in lido[0] for c in chaves) and _so_estas(lido[1], chaves, xmls, fora)


def _padrao_parte(nome_tipo: str):
    return re.compile(rf"{re.escape(nome_tipo)} - parte \d+ de \d+\.pdf")


def _nomes_das_partes(nome_tipo: str, pdfs: int) -> list[str]:
    total = -(-pdfs // NOTAS_POR_PDF)
    return [f"{nome_tipo} - parte {n} de {total}.pdf" for n in range(1, total + 1)]


@dataclass
class _Conferencia:
    validas: list[str] = field(default_factory=list)
    ausentes: list[str] = field(default_factory=list)
    danificadas: list[str] = field(default_factory=list)
    outras: list[str] = field(default_factory=list)  # partes de outro "de N": sobra de um conjunto anterior
    cobertas: set[str] = field(default_factory=set)  # chaves das partes válidas

    @property
    def integro(self) -> bool:
        return not (self.ausentes or self.danificadas or self.outras)


def _conferir_conjunto(pasta: Path, nome_tipo: str, registro: dict, xmls: list[bytes] = (),
                       fora: set[str] = frozenset()) -> _Conferencia:
    """Confere as partes da pasta com o registro: pelo hash gravado e, sem hash (registro antigo), pelas chaves no texto."""
    sem_pdf = set(registro["sem_pdf"])
    cobertas = [c for c in registro["chaves"] if c not in sem_pdf]
    nomes = _nomes_das_partes(nome_tipo, len(cobertas))
    hashes = registro.get("partes_sha256") or {}
    r = _Conferencia()
    for n, nome in enumerate(nomes):
        esperadas = cobertas[n * NOTAS_POR_PDF:(n + 1) * NOTAS_POR_PDF]
        try:
            dados = arquivo_validado(pasta, nome).read_bytes()
        except FileNotFoundError:
            r.ausentes.append(nome)
            continue
        except OSError:
            r.danificadas.append(nome)
            continue
        if (_hash(dados) == hashes[nome]) if nome in hashes else _confere_chaves(dados, esperadas, xmls, fora):
            r.validas.append(nome)
            r.cobertas.update(esperadas)
        else:
            r.danificadas.append(nome)
    r.outras = [p.name for p in _partes_de_nfe(pasta, nome_tipo) if p.name not in nomes]
    return r


def _apagar_avulsos(pasta: Path, conhecidas: set[str], manter: set[str]) -> None:
    """PDFs avulsos de NF-e das versões anteriores: o conjunto os substitui (fica o de nota que não entrou nele).
    Só os de notas que o robô conhece: um PDF com nome de chave que o escritório guardou aqui não é tocado."""
    if pasta.is_dir():
        for p in sorted(pasta.iterdir()):
            achou = _PDF_AVULSO.fullmatch(p.name)
            if achou and achou.group(1) in conhecidas and achou.group(1) not in manter and p.is_file():
                arquivo_validado(pasta, p.name).unlink()


def _trocar_pasta(pasta: Path, rascunho: Path, nome_tipo: str, conhecidas: set[str], manter_avulsos: set[str]) -> None:
    """Põe o rascunho no lugar da pasta de PDFs numa troca só: a pasta entregue nunca mistura dois conjuntos."""
    if pasta.is_dir():
        for entrada in sorted(pasta.iterdir()):
            nome = entrada.name
            achou = _PDF_AVULSO.fullmatch(nome)
            if (_padrao_parte(nome_tipo).fullmatch(nome) or nome.startswith(".v2-")
                    or (achou and achou.group(1) in conhecidas and achou.group(1) not in manter_avulsos)):
                continue  # do robô e substituído por este conjunto
            if entrada.is_dir():  # o que não é do robô passa para a pasta nova
                shutil.copytree(subpasta_existente_validada(pasta.parent, pasta.name, nome), rascunho / nome)
            else:
                shutil.copy2(arquivo_validado(pasta, nome), rascunho / nome)
        antiga = criar_subpasta_validada(pasta.parent.parent, pasta.parent.name, PASTA_ESTADO, _ANTERIOR) / PASTA_PDF
        pasta.rename(antiga)
        try:
            rascunho.rename(pasta)
        except BaseException:
            antiga.rename(pasta)  # a pasta anterior volta ao lugar
            shutil.rmtree(antiga.parent, ignore_errors=True)
            raise
        shutil.rmtree(antiga.parent, ignore_errors=True)  # se não sair agora, a próxima execução remove
    else:
        rascunho.rename(pasta)
    shutil.rmtree(rascunho.parent, ignore_errors=True)  # a pasta "novo", já vazia


def _texto_do_aviso(incluidas: list[dict], refeitos: list[dict], falhas: list[str]) -> str:
    linhas = ["AVISO DO SISTEMA", ""]
    if incluidas:
        linhas += ["Estas notas chegaram depois do primeiro conjunto de PDFs desta pasta. Os PDFs foram refeitos e já as incluem.", ""]
        linhas += [f"Chegou em {d['em']} - NF-e {_numero(d['chave'])} - chave {d['chave']}" for d in incluidas]
        linhas.append("")
    linhas += _linhas_dos_danificados(refeitos)
    if falhas:
        linhas += ["Não foi possível gerar o PDF destas notas; o XML original está no arquivo ZIP desta competência.", ""]
        linhas += [f"NF-e {_numero(c)} - chave {c}" for c in falhas]
    return "\n".join(linhas) + "\n"


def _aviso_e_do_robo(aviso: Path) -> bool:
    try:
        return aviso.read_text(encoding="utf-8-sig").startswith("AVISO DO SISTEMA")
    except (OSError, UnicodeError):
        return False


def _gravar_aviso(aviso: Path, incluidas: list[dict], refeitos: list[dict], falhas: list[str], *, limpar: bool) -> None:
    if incluidas or refeitos or falhas:
        texto = _texto_do_aviso(incluidas, refeitos, falhas)
        publicar_arquivo(aviso, lambda t: t.write_text(texto, encoding="utf-8-sig"))
    elif limpar:
        aviso.unlink(missing_ok=True)


def _relatar_danificados(relatorio: dict, novos: list[dict]) -> None:
    for r in novos:
        relatorio["retirados" if r["motivo"] == RETIRADO else "refeitos"].append(f"{r['arquivo']}: {r['motivo']}")


def _refeito(arquivo: str, motivo: str, em: str) -> dict:
    log.warning("PDF %s (%s): %s — %s", "retirado" if motivo == RETIRADO else "refeito", em, arquivo, motivo)
    return {"arquivo": arquivo, "em": em, "motivo": motivo}


def _linhas_dos_danificados(registrados: list[dict]) -> list[str]:
    """Só o PDF que voltou para a pasta é anunciado como refeito."""
    linhas = []
    refeitos, retirados = ([r for r in registrados if (r["motivo"] == RETIRADO) == saiu] for saiu in (False, True))
    if refeitos:
        linhas += ["Estes PDFs desta pasta estavam danificados ou diferentes do esperado e foram refeitos a partir dos XML. "
                   "Se você abriu algum deles antes da data indicada, abra-o de novo. " + AVISO_LOTIVISSE, ""]
        linhas += [f"Refeito em {r['em']} - {r['arquivo']} - {r['motivo']}" for r in refeitos] + [""]
    if retirados:
        linhas += ["Estes PDFs estavam danificados e saíram desta pasta. Ainda não foi possível refazê-los; o robô tenta de novo na "
                   "próxima execução.", ""]
        linhas += [f"Retirado em {r['em']} - {r['arquivo']}" for r in retirados] + [""]
    return linhas


def _retirar_conjunto(pasta: Path, nome_tipo: str, aviso: Path, conhecidas: set[str]) -> None:
    """Nenhuma nota ativa: o PDF reunido e os avulsos do robô saem da entrega, com ou sem registro."""
    for parte in _partes_de_nfe(pasta, nome_tipo):
        arquivo_validado(pasta, parte.name).unlink()
    _apagar_avulsos(pasta, conhecidas, set())
    estado = _estado(pasta.parent)
    if estado is not None:
        arquivo_validado(estado, CONJUNTO_PDF).unlink(missing_ok=True)
        arquivo_validado(estado, PROXIMO_PDF).unlink(missing_ok=True)
    legado = arquivo_validado(pasta, CONJUNTO_PDF)
    if _ler_conjunto(legado) is not None:  # versões anteriores; com outro conteúdo, o arquivo é do escritório
        legado.unlink()
    if _aviso_e_do_robo(aviso):
        aviso.unlink(missing_ok=True)


def _assinaturas_xml_nfe(notas) -> dict[str, str]:
    return {info.chave: _hash(dados) for info, dados in notas if info.modelo == "55" and info.situacao in ("100", "150")}


def _conjunto_de_nfe(nfes: list[tuple[InfoXml, bytes]], pasta: Path, nome_tipo: str, *, conflito: bool = False,
                     relatorio: dict | None = None, outras_chaves: set[str] = frozenset()) -> int:
    import pdf_fiscal
    from pypdf import PdfReader, PdfWriter

    relatorio = relatorio if relatorio is not None else {"sem_pdf": [], "refeitos": [], "retirados": []}
    tipo = pasta.parent
    chaves = [i.chave for i, _ in nfes]
    hashes_xml = _assinaturas_xml_nfe(nfes)
    aviso = arquivo_validado(tipo, AVISO_DO_SISTEMA)
    agora = datetime.now(_FUSO).strftime("%d/%m/%Y %H:%M")
    _recuperar_troca(pasta)
    _resolver_proximo(pasta)
    anterior = _ler_registro(pasta)  # None: sem histórico confiável (não se apaga o aviso que existir)
    if anterior:
        anterior = _migrar_registro(pasta, nome_tipo, anterior)
    xmls = [d for _, d in nfes]
    fora = set(outras_chaves) - set(chaves)  # canceladas ou em conferência
    antes = _conferir_conjunto(pasta, nome_tipo, anterior, xmls, fora) if anterior else None
    # notas cujo PDF avulso antigo é do robô (as do conjunto, as do registro e as do lote que saíram, como as canceladas)
    conhecidas = set(chaves) | set(anterior["chaves"] if anterior else ()) | set(outras_chaves)
    desatualizado = bool(antes is not None and antes.cobertas - set(chaves))  # a cópia anterior traz nota que saiu
    if anterior and anterior.get("xml_sha256"):
        desatualizado |= any(c in hashes_xml and hashes_xml[c] != h for c, h in anterior["xml_sha256"].items())

    if not chaves:  # todas as notas do conjunto foram canceladas: o PDF reunido não vale mais
        _retirar_conjunto(pasta, nome_tipo, aviso, conhecidas)
        relatorio["sem_pdf"] = []
        return 0
    refeitos = list(anterior["refeitos"]) if anterior else []
    novos_refeitos, sem_registro_ilegiveis, sem_prova, com_prova = [], [], [], set()
    if antes is not None:
        novos_refeitos = [_refeito(n, "o arquivo não confere com o que o robô gravou", agora) for n in antes.danificadas]
    else:  # sem registro: a parte vale se abrir e só trouxer notas que ainda valem
        for parte in _partes_de_nfe(pasta, nome_tipo):
            lido = _chaves_no_texto(arquivo_validado(pasta, parte.name).read_bytes())
            impressas = {c for c in lido[1] if c[20:22] == "55"} if lido else set()
            if lido is None:
                sem_registro_ilegiveis.append(parte.name)
                novos_refeitos.append(_refeito(parte.name, "o arquivo não abre", agora))
            elif impressas & set(chaves) and _so_estas(impressas, chaves, xmls, fora):
                com_prova |= impressas & set(chaves)
            else:
                sem_prova.append(parte)
        desatualizado = bool(sem_prova)
    if (anterior and antes.integro and anterior["chaves"] == chaves and anterior.get("xml_sha256") == hashes_xml and not anterior["sem_pdf"]
            and _aviso_confere(aviso, anterior)):
        _apagar_avulsos(pasta, conhecidas, set())
        relatorio["sem_pdf"] = []
        return 0  # nada novo: o conjunto que está na pasta continua valendo

    pdfs, sem_pdf = [], []
    for info, dados in nfes:
        leitor = None
        try:
            pdf = pdf_fiscal.gerar(dados, "55")
            leitor = PdfReader(io.BytesIO(pdf)) if pdf else None
            if leitor is not None and not leitor.pages:
                leitor = None
            if leitor is not None:
                PdfWriter().append(leitor)  # PDF que a própria biblioteca não consegue reunir não entra no conjunto
        except Exception:
            leitor = None
        (pdfs if leitor is not None else sem_pdf).append((info.chave, leitor))
    falhas = [c for c, _ in sem_pdf]
    historico = anterior["depois"] if anterior else _depois_do_aviso(aviso)
    existentes = set(chaves)
    depois = [d for d in historico if d["chave"] in existentes]  # cancelada sai
    if not pdfs or (conflito and falhas and not desatualizado):  # nada é publicado: o danificado só sai
        novos_refeitos = [r | {"motivo": RETIRADO} for r in novos_refeitos]
    else:  # o que tinha saído volta agora
        novos_refeitos += [_refeito(r["arquivo"], "o arquivo estava danificado", agora) for r in refeitos if r["motivo"] == RETIRADO]
        refeitos = [r for r in refeitos if r["motivo"] != RETIRADO]
    todos_refeitos = (refeitos + novos_refeitos)[-MAX_REFEITOS:]
    _relatar_danificados(relatorio, novos_refeitos)

    if not pdfs:  # biblioteca ausente ou nenhum XML desenhável: a cópia válida fica; o resto sai da entrega e é avisado
        cobertas = antes.cobertas if antes is not None else com_prova
        retirar = (antes.danificadas + antes.outras) if antes is not None else sem_registro_ilegiveis
        if antes is not None and desatualizado:  # a cópia válida ainda traz nota cancelada: o conjunto inteiro sai, e todas as notas são avisadas
            retirar, cobertas = retirar + antes.validas, set()
        for nome in retirar:
            arquivo_validado(pasta, nome).unlink(missing_ok=True)  # PDF danificado ou de nota que saiu não fica na entrega
        _tirar_da_entrega(tipo, sem_prova)
        _apagar_avulsos(pasta, conhecidas, {c for c in chaves if c not in cobertas})
        falhas = [c for c in chaves if c not in cobertas]
        incluidas = [d for d in depois if d["chave"] not in falhas]
        _gravar_aviso(aviso, incluidas, todos_refeitos, falhas, limpar=False)
        if novos_refeitos and anterior:
            _gravar_registro(tipo, CONJUNTO_PDF, anterior | {"refeitos": todos_refeitos})
        relatorio["sem_pdf"] = falhas
        return 0
    if conflito and falhas and not desatualizado:  # com nota cancelada no conjunto anterior, mantê-lo não é opção
        for nome in (antes.danificadas + antes.outras) if antes is not None else sem_registro_ilegiveis:
            arquivo_validado(pasta, nome).unlink(missing_ok=True)  # o conjunto não é substituído, mas o danificado sai
        relatorio["sem_pdf"] = falhas
        return 0  # não substituir o conjunto por outro incompleto durante a conferência de XML
    if (anterior and antes.integro and anterior["chaves"] == chaves and anterior.get("xml_sha256") == hashes_xml
            and sorted(anterior["sem_pdf"]) == sorted(falhas)
            and _aviso_confere(aviso, anterior)):
        relatorio["sem_pdf"] = falhas
        return 0  # a nova tentativa deu o mesmo resultado

    nomes = _nomes_das_partes(nome_tipo, len(pdfs))
    rascunho = criar_subpasta_validada(tipo.parent, tipo.name, PASTA_ESTADO, _RASCUNHO, PASTA_PDF)
    hashes = {}
    try:
        for nome, parte in zip(nomes, [pdfs[i:i + NOTAS_POR_PDF] for i in range(0, len(pdfs), NOTAS_POR_PDF)]):
            def escrever(temporario, parte=parte):
                junto = PdfWriter()
                for _, leitor in parte:
                    junto.append(leitor)
                with open(temporario, "wb") as f:
                    junto.write(f)
            destino = arquivo_validado(rascunho, nome)
            publicar_arquivo(destino, escrever)
            dados = destino.read_bytes()
            if _paginas(dados) != sum(len(l.pages) for _, l in parte):
                raise OSError(f"O PDF reunido {nome} não pôde ser conferido.")
            hashes[nome] = _hash(dados)
        if anterior and anterior["chaves"]:  # já havia um conjunto: o que não estava nele chegou depois
            ja_havia = set(anterior["chaves"])
            depois += [{"chave": c, "em": agora} for c in chaves if c not in ja_havia]
        novo = {"chaves": chaves, "sem_pdf": falhas, "depois": depois, "partes_sha256": hashes,
                "refeitos": todos_refeitos, "xml_sha256": hashes_xml}
        _gravar_registro(tipo, PROXIMO_PDF, novo)  # se a execução cair logo depois da troca, a próxima reconhece o conjunto novo
        _trocar_pasta(pasta, rascunho, nome_tipo, conhecidas, set(falhas))
    except BaseException:
        shutil.rmtree(rascunho.parent, ignore_errors=True)
        raise
    # o aviso é gravado antes do registro: se a execução cair entre os dois, a próxima refaz o aviso
    incluidas = [d for d in depois if d["chave"] not in falhas]
    _gravar_aviso(aviso, incluidas, todos_refeitos, falhas, limpar=anterior is not None)
    _gravar_registro(tipo, CONJUNTO_PDF, novo)
    arquivo_validado(_estado(tipo), PROXIMO_PDF).unlink(missing_ok=True)
    relatorio["sem_pdf"] = falhas
    return len(nomes)


def _ler_individuais(pasta_tipo: Path) -> dict:
    estado = _estado(pasta_tipo)
    try:
        m = json.loads(arquivo_validado(estado, INDIVIDUAIS_PDF).read_text(encoding="utf-8")) if estado else None
        if (isinstance(m, dict) and isinstance(m.get("sha256"), dict) and isinstance(m.get("refeitos"), list)
                and all(isinstance(k, str) and isinstance(v, str) for k, v in m["sha256"].items())
                and all(isinstance(r, dict) and all(isinstance(r.get(k), str) for k in ("arquivo", "em", "motivo"))
                        for r in m["refeitos"])):
            return m
    except (OSError, ValueError):
        pass
    return {"sha256": {}, "refeitos": []}


def _pdfs_individuais(ctes: list[tuple[InfoXml, bytes]], pasta: Path, relatorio: dict) -> int:
    """Um DACTE por CT-e. O que já está na pasta só vale se for o que o robô gravou (ou, em versões antigas, se abrir e citar a chave)."""
    import pdf_fiscal

    tipo = pasta.parent
    _limpar_temporarios(tipo, pasta, _estado(tipo))
    registro = _ler_individuais(tipo)
    hashes, refeitos = dict(registro["sha256"]), list(registro["refeitos"])
    agora = datetime.now(_FUSO).strftime("%d/%m/%Y %H:%M")
    novos, sem_pdf, novos_refeitos = 0, [], []
    for info, dados in ctes:
        arquivo = arquivo_validado(pasta, f"{info.chave}.pdf")
        danificado = False
        retirado = any(r["arquivo"] == arquivo.name and r["motivo"] == RETIRADO for r in refeitos)  # numa execução anterior
        if arquivo.exists():
            atual = arquivo.read_bytes()
            if (_hash(atual) == hashes[info.chave]) if info.chave in hashes else _confere_chaves(atual, [info.chave], [dados]):
                continue
            danificado = True
        try:
            pdf = pdf_fiscal.gerar(dados, "57")
        except Exception:
            pdf = None
        if pdf and _paginas(pdf):
            pasta = criar_subpasta_validada(pasta.parent, pasta.name)
            publicar_arquivo(arquivo, lambda temporario: temporario.write_bytes(pdf))
            hashes[info.chave] = _hash(pdf)
            novos += 1
            if danificado or retirado:
                novos_refeitos.append(_refeito(arquivo.name, "o arquivo estava danificado ou era de outra nota", agora))
        else:
            sem_pdf.append(info.chave)
            if danificado:
                registrar_versao_anterior(arquivo)
                arquivo.unlink()  # arquivo danificado não fica na entrega
                novos_refeitos.append(_refeito(arquivo.name, RETIRADO, agora))
    faltam = {f"{c}.pdf" for c in sem_pdf}  # o que voltou, ou é de nota que saiu, deixa de constar como retirado
    todos_refeitos = ([r for r in refeitos if r["motivo"] != RETIRADO or r["arquivo"] in faltam] + novos_refeitos)[-MAX_REFEITOS:]
    aviso = arquivo_validado(tipo, AVISO_DO_SISTEMA)
    if hashes != registro["sha256"] or todos_refeitos != refeitos:
        _gravar_registro(tipo, INDIVIDUAIS_PDF, {"sha256": hashes, "refeitos": todos_refeitos})
    falhas = [{"arquivo": f"{c}.pdf", "em": agora, "motivo": "não foi possível gerar o PDF"} for c in sem_pdf]
    if todos_refeitos or sem_pdf:
        linhas = ["AVISO DO SISTEMA", "", *_linhas_dos_danificados(todos_refeitos)]
        if falhas:
            linhas += ["Não foi possível gerar o PDF destes CT-e; o XML original está no arquivo ZIP desta competência.", ""]
            linhas += [f"chave {c}" for c in sem_pdf]
        texto = "\n".join(linhas) + "\n"
        publicar_arquivo(aviso, lambda t: t.write_text(texto, encoding="utf-8-sig"))
    elif _aviso_e_do_robo(aviso):
        registrar_versao_anterior(aviso)
        aviso.unlink(missing_ok=True)
    relatorio["sem_pdf"] += sem_pdf
    _relatar_danificados(relatorio, novos_refeitos)
    return novos


def extensao(dados: bytes) -> str:
    if dados[:4] == b"PK\x03\x04":
        return ".zip"
    if dados[:1024].lstrip()[:5] == b"%PDF-":
        return ".pdf"
    if dados[:2] == b"\x1f\x8b":
        return ".gz"
    if dados[:4] == b"\x89PNG":
        return ".png"
    return {"XML": ".xml", "HTML": ".html"}.get(tipo_de_arquivo(dados), ".bin")


def salvar_documentos(brutos: list[tuple[str, bytes]], pasta_validada: Path, tipo: str, competencia: str) -> dict:
    """Guarda o documento como veio e reconhece arquivos repetidos pelo conteúdo."""
    nome_tipo = TIPOS.get(tipo, tipo)
    pasta = criar_subpasta_validada(pasta_da_competencia(pasta_validada, competencia), nome_tipo)
    existentes = {hashlib.sha1(a.read_bytes()).hexdigest(): a for a in _arquivos_salvos(pasta)}
    novos = repetidos = 0
    guardados = []
    for _, dados in brutos:
        assinatura = hashlib.sha1(dados).hexdigest()
        if assinatura in existentes:
            repetidos += 1
            guardados.append(str(existentes[assinatura]))
            continue
        ext = extensao(dados)
        base = f"{nome_tipo} {competencia}"
        arquivo, n = pasta / f"{base}{ext}", 1
        while arquivo.exists():
            n += 1
            arquivo = pasta / f"{base} ({n}){ext}"
        arquivo = arquivo_validado(pasta, arquivo.name)
        publicar_arquivo(arquivo, lambda temporario: temporario.write_bytes(dados))
        existentes[assinatura] = arquivo
        guardados.append(str(arquivo))
        novos += 1
    return {"novos": novos, "repetidos": repetidos, "guardados": guardados, "pasta": str(pasta) if pasta.is_dir() else ""}


def limite_mei(ano: int, inicio_atividade: str | None) -> float:
    """R$ 81.000,00 no ano; no ano em que a empresa começou, R$ 6.750,00 por mês de atividade, contando o
    mês de início (LC 123/2006, art. 18-A, §§ 1º e 2º)."""
    if inicio_atividade and int(inicio_atividade[:4]) == ano:
        return round(LIMITE_MEI / 12 * (12 - int(inicio_atividade[5:7]) + 1), 2)
    return LIMITE_MEI


def inspecionar_anexo(dados: bytes, nome: str) -> tuple[list[tuple[str, bytes]], bool]:
    incompletos = []
    try:
        return extrair(dados, nome, incompletos=incompletos), bool(incompletos)
    except (zipfile.BadZipFile, RuntimeError, EOFError, OSError, zlib.error, lzma.LZMAError):
        return [], True


def distribuir_por_empresa(brutos: list[tuple[str, bytes]], alvos: list[Alvo]):
    """Separa XMLs de ZIPs mistos e conserva o original na área de conferência. Os arquivos são a resposta de uma consulta de `alvos`."""
    por_destino, sem_empresa, conferir = {}, [], []
    # Eventos em anexos separados ainda seguem a nota da mesma chave.
    todos = []
    grupos = []
    for nome, dados in brutos:
        xmls, incompleto = inspecionar_anexo(dados, nome)
        if xmls:
            inicio = len(todos)
            todos.extend((str(i), xml) for i, (_, xml) in enumerate(xmls, inicio))
            grupos.append((nome, dados, xmls, inicio, incompleto))
        else:
            conferir.append((nome, dados))
    por_xml, _ = distribuir(todos, alvos, da_empresa=True)
    destinos_por_indice = {}
    for destino, itens in por_xml.items():
        for indice, _ in itens:
            destinos_por_indice.setdefault(int(indice), []).append(destino)
    for nome, dados, xmls, inicio, incompleto in grupos:
        por_grupo = {}
        for i, xml in enumerate(xmls, inicio):
            for destino in destinos_por_indice.get(i, ()):
                por_grupo.setdefault(destino, []).append(xml)
        if not por_grupo:
            sem_empresa.append((nome, dados))
            continue
        completo = False
        for destino, itens in por_grupo.items():
            todos_do_destino = not incompleto and len(itens) == len(xmls)
            completo |= todos_do_destino
            por_destino.setdefault(destino, []).extend([(nome, dados)] if todos_do_destino else itens)
        if not completo:
            conferir.append((nome, dados))
    return por_destino, sem_empresa, conferir


def _arquivos_salvos(pasta: Path):
    for entrada in sorted(pasta.iterdir()):
        if entrada.is_file() or entrada.is_symlink():
            yield arquivo_validado(pasta, entrada.name)


def meses_pendentes_mei(inicio, feitos, refazer_ano: bool = False) -> list:
    import calendar
    from datetime import date

    saida = []
    for mes in range(1, inicio.month):
        if refazer_ano or f"{inicio.year}-{mes:02d}" not in feitos:
            saida.append((date(inicio.year, mes, 1), date(inicio.year, mes, calendar.monthrange(inicio.year, mes)[1])))
    return saida


def montar_planilha_mei(historico: dict, competencia: str):
    """Gera a planilha e o resumo a partir dos meses que já foram guardados."""
    ano = competencia[:4]
    empresa = historico["empresa"]
    meses = historico["meses"]
    dados = meses[competencia]
    limite = empresa["limite_ano"]

    from openpyxl import Workbook
    from openpyxl.styles import Font

    def negrito(ws):
        for c in ws[1]:
            c.font = Font(bold=True)

    wb = Workbook()
    ws = wb.active
    ws.title = f"Faturamento {ano}"
    ws.append(["Mês", "Movimento",
               "Notas: saídas", "Notas: qtd. saídas", "Notas: entradas", "Notas: qtd. entradas",
               "Notas: saídas acumuladas", f"Notas: % do limite ({reais(limite)})",
               "Cartão: vendas", "Cartão: qtd.", "Cartão: acumulado", f"Cartão: % do limite ({reais(limite)})",
               "Consultado em"])
    notas_acum = cartao_acum = 0.0
    for mes in sorted(meses):
        m = meses[mes]
        cartao = m.get("cartao") or {}
        notas_acum += m.get("saidas") or 0.0
        cartao_acum += cartao.get("valor") or 0.0
        ws.append([mes, "sem movimento" if m.get("sem_movimento") else "com movimento",
                   m.get("saidas"), m.get("qtd_saidas"), m.get("entradas"), m.get("qtd_entradas"),
                   round(notas_acum, 2), round(notas_acum / limite, 4),
                   cartao.get("valor"), cartao.get("qtd"), round(cartao_acum, 2), round(cartao_acum / limite, 4),
                   m.get("consultado_em")])
    negrito(ws)
    for linha in ws.iter_rows(min_row=2):
        for i in (2, 4, 6, 8, 10):
            linha[i].number_format = '#,##0.00'
        for i in (7, 11):
            linha[i].number_format = "0.00%"
    for col, w in zip("ABCDEFGHIJKLM", (10, 16, 15, 12, 15, 13, 18, 22, 15, 11, 17, 22, 20)):
        ws.column_dimensions[col].width = w

    docs = wb.create_sheet("Por documento")
    docs.append(["Mês", "Tipo de documento", "Qtd. entradas", "Entradas", "Qtd. saídas", "Saídas"])
    for mes in sorted(meses):
        for i in meses[mes].get("itens", []):
            docs.append([mes, i.get("tipo"), i.get("qtd_entradas"), i.get("entradas"), i.get("qtd_saidas"), i.get("saidas")])
        c = meses[mes].get("cartao")
        if c:
            docs.append([mes, "Cartão (à parte)", None, None, c.get("qtd"), c.get("valor")])
    negrito(docs)
    docs.column_dimensions["B"].width = 22

    bruto = wb.create_sheet("Tabela do ATF")
    for mes in sorted(meses):
        for celulas in meses[mes].get("linhas", []):
            bruto.append([mes] + list(celulas))
    return wb, {"saidas": dados.get("saidas"), "entradas": dados.get("entradas"),
            "cartao": (dados.get("cartao") or {}).get("valor"), "sem_movimento": dados.get("sem_movimento"),
            "limite": limite, "meses": sorted(meses),
            "notas_acumulado": round(notas_acum, 2), "notas_percentual": round(notas_acum / limite * 100, 1),
            "cartao_acumulado": round(cartao_acum, 2), "cartao_percentual": round(cartao_acum / limite * 100, 1),
            # o ano inteiro (sem a tabela bruta) para o painel de Monitoramento MEI
            "inicio_atividade": empresa.get("inicio_atividade"),
            "historico": meses_mei_para_painel(meses)}


def meses_mei_para_painel(meses: dict) -> dict:
    return {mes: {k: v for k, v in m.items() if k != "linhas"} for mes, m in sorted(meses.items())}
