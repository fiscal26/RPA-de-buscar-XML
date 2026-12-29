"""NFS-e do Portal Nacional pela API oficial (ADN), com o certificado A1 (e-CNPJ) da empresa.

- busca os documentos da empresa por NSU (emitidas, recebidas e eventos), sem captcha;
- guarda cada XML num cache local por CNPJ (a próxima busca continua do último NSU);
- separa as notas da competência em <empresa>/<MMAAAA>/NFS-e Emitidas e NFS-e Recebidas, e o mês num XML só (lote ABRASF);
- monta o relatório de retenções (ISS, IRRF, PIS, COFINS, CSLL, INSS), por nota e em totais.

Endereços e regras do portal: veja NFSE.md.
"""
from __future__ import annotations

import base64
import gzip
import json
import logging
import re
import ssl
import tempfile
import time
import xml.etree.ElementTree as ET
from collections.abc import Callable
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path, PurePosixPath

import entrega_nfse
from armazenamento import (ContextoArmazenamento, IdentidadeArmazenamentoInvalida, abrir_empresa, area_do_contexto, arquivo_validado,
                           criar_subpasta_validada, gravar_json_atomico, pasta_da_competencia, publicar_arquivo)

log = logging.getLogger("robo_xml")

ADN = "https://adn.nfse.gov.br"
PASSAGEIROS = {429, 502, 503, 504}
PASTA_EMITIDAS = "NFS-e Emitidas"
PASTA_RECEBIDAS = "NFS-e Recebidas"
PLANILHA = "Retenções NFS-e"
AVISO_DO_MES = "Aviso do Sistema.txt"
AVISO_NA_PASTA_NOVA = "Aviso do Sistema - NFS-e.txt"  # ali a pasta do mês é a mesma do ATF, que tem o aviso dele
_BRASILIA = timezone(timedelta(hours=-3))  # o servidor pode estar em UTC
_CHAVE_ACESSO = re.compile(r"[0-9]{50}")
# Formato TSDec15V2 do esquema nacional para vServ.
_VALOR_SERVICO = re.compile(r"(?:0|[1-9][0-9]{0,14})(?:\.[0-9]{2})?")


class ErroADN(Exception):
    pass


def so_digitos(texto) -> str:
    return re.sub(r"\D", "", str(texto or ""))


# ====================================================================== certificado
@contextmanager
def contexto_tls(pfx: bytes, senha: str):
    """SSLContext com o certificado A1. A chave vai para um arquivo temporário já CIFRADA
    (senha aleatória que só existe na memória) e o arquivo some ao terminar."""
    import secrets

    from cryptography.hazmat.primitives.serialization import (BestAvailableEncryption, Encoding, PrivateFormat,
                                                              pkcs12)

    try:
        chave, cert, cadeia = pkcs12.load_key_and_certificates(pfx, senha.encode() if senha else None)
    except ValueError as e:
        raise ErroADN("Não consegui abrir o certificado: confira a senha do arquivo .pfx.") from e
    if chave is None or cert is None:
        raise ErroADN("O arquivo .pfx não tem a chave do certificado (precisa ser um A1 completo).")
    temporaria = secrets.token_urlsafe(24)
    with tempfile.TemporaryDirectory(prefix="lv_cert_") as pasta:
        arq_cert = Path(pasta) / "cert.pem"
        arq_chave = Path(pasta) / "chave.pem"
        arq_cert.write_bytes(cert.public_bytes(Encoding.PEM)
                             + b"".join(c.public_bytes(Encoding.PEM) for c in (cadeia or [])))
        arq_chave.write_bytes(chave.private_bytes(Encoding.PEM, PrivateFormat.PKCS8,
                                                  BestAvailableEncryption(temporaria.encode())))
        ctx = ssl.create_default_context()
        ctx.load_cert_chain(str(arq_cert), str(arq_chave), password=temporaria)
        yield ctx


def dados_do_certificado(pfx: bytes, senha: str) -> dict:
    """CNPJ (e-CNPJ) ou CPF (e-CPF do contador), nome e validade. O documento fica no fim do nome:
    "EMPRESA LTDA:12345678000199" ou "FULANO DE TAL:12345678909"."""
    from cryptography.hazmat.primitives.serialization import pkcs12
    from cryptography.x509.oid import NameOID

    try:
        _, cert, _ = pkcs12.load_key_and_certificates(pfx, senha.encode() if senha else None)
    except ValueError as e:
        raise ErroADN("Não consegui abrir o certificado: confira a senha do arquivo .pfx.") from e
    cn = cert.subject.get_attributes_for_oid(NameOID.COMMON_NAME)
    nome = cn[0].value if cn else ""
    cnpj = ""
    if ":" in nome:
        nome, _, resto = nome.rpartition(":")
        cnpj = so_digitos(resto)
    try:
        validade = cert.not_valid_after_utc
    except AttributeError:  # cryptography antiga
        validade = cert.not_valid_after
    return {"nome": nome.strip(), "cnpj": cnpj if len(cnpj) == 14 else "", "cpf": cnpj if len(cnpj) == 11 else "",
            "validade": validade}


def sessao_com_certificado(ctx: ssl.SSLContext):
    import requests
    from requests.adapters import HTTPAdapter

    class _Adaptador(HTTPAdapter):
        def init_poolmanager(self, *a, **kw):
            kw["ssl_context"] = ctx
            return super().init_poolmanager(*a, **kw)

    s = requests.Session()
    s.mount("https://", _Adaptador())
    s.headers["Accept"] = "application/json"
    return s


# ====================================================================== API (ADN)
def motivo_do_erro(resposta) -> str:
    """O ADN responde {"Erros":[{"Codigo":"E…","Descricao":"…"}]}."""
    try:
        dados = resposta.json()
    except Exception:
        texto = (getattr(resposta, "text", "") or "").strip()
        return "" if texto.startswith("<") else texto[:300]
    if not isinstance(dados, dict):
        return ""
    erros = dados.get("Erros") or dados.get("erros") or []
    partes = [": ".join(x for x in (e.get("Codigo") or "", e.get("Descricao") or e.get("Mensagem") or "")
                        if isinstance(x, str) and x) for e in erros if isinstance(e, dict)]
    return "; ".join(p for p in partes if p)


class ClienteADN:
    """Distribuição de DF-e: GET /contribuintes/DFe/<NSU>?lote=true devolve os documentos com NSU maior."""

    def __init__(self, sessao, cnpj_consulta: str = "", base: str = ADN, intervalo: float = 0.7,
                 dormir=time.sleep):
        self.sessao = sessao
        self.cnpj_consulta = so_digitos(cnpj_consulta)
        self.base = base.rstrip("/")
        self.intervalo = intervalo
        self.dormir = dormir
        self._ultima = 0.0

    def _get(self, url: str, **kw):
        espera = self.intervalo - (time.monotonic() - self._ultima)
        if espera > 0:
            self.dormir(espera)
        try:
            return self.sessao.get(url, timeout=60, **kw)
        finally:
            self._ultima = time.monotonic()

    def lote(self, nsu: int) -> dict:
        url = f"{self.base}/contribuintes/DFe/{nsu}"
        params = {"lote": "true"}
        if self.cnpj_consulta:
            params["cnpjConsulta"] = self.cnpj_consulta
        for tentativa in range(5):
            try:
                r = self._get(url, params=params)
            except Exception as e:
                if tentativa == 4:
                    raise ErroADN(f"Portal Nacional fora do ar ({e}). Tente mais tarde.") from e
                self.dormir(2 * (tentativa + 1))
                continue
            if r.status_code in PASSAGEIROS:
                if r.status_code == 429:
                    self.intervalo = min(5.0, self.intervalo * 1.5)
                try:
                    espera = float(r.headers.get("Retry-After", ""))
                except ValueError:
                    espera = 2 * 2 ** tentativa
                self.dormir(min(espera, 30))
                continue
            if r.status_code == 404:  # sem documento depois do NSU o ADN pode responder 404 com o status
                try:
                    dados = r.json()
                except ValueError:
                    dados = {}
                if isinstance(dados, dict) and dados.get("StatusProcessamento") == "NENHUM_DOCUMENTO_LOCALIZADO":
                    return dados
            if r.status_code >= 400:
                motivo = motivo_do_erro(r)
                if "E2214" in motivo:
                    raise ErroADN("O Portal Nacional recusou a cadeia do certificado (E2214). Costuma ser "
                                  "instabilidade do próprio portal: tente de novo mais tarde.")
                if r.status_code in (401, 403):
                    raise ErroADN(f"O Portal Nacional não aceitou o certificado ({r.status_code}"
                                  f"{': ' + motivo if motivo else ''}). Confira se é o e-CNPJ da empresa e se está válido.")
                raise ErroADN(f"Portal Nacional respondeu {r.status_code}{': ' + motivo if motivo else ''}")
            try:
                return r.json()
            except ValueError as e:
                raise ErroADN("O Portal Nacional devolveu uma resposta que não é JSON.") from e
        raise ErroADN("O Portal Nacional está limitando as consultas (429). Tente em alguns minutos.")

    def documentos(self, desde: int = 0, limite_lotes: int = 2000):
        """Gera (nsu, tipo_documento, chave, xml) a partir do NSU informado, até não haver mais."""
        nsu = desde
        for _ in range(limite_lotes):
            dados = self.lote(nsu)
            itens = dados.get("LoteDFe") or []
            if dados.get("StatusProcessamento") == "NENHUM_DOCUMENTO_LOCALIZADO" or not itens:
                return
            maior = nsu
            for d in itens:
                try:
                    n = int(d.get("NSU"))
                except (TypeError, ValueError):
                    continue
                maior = max(maior, n)
                xml = abrir_xml(d.get("ArquivoXml"))
                yield n, d.get("TipoDocumento") or "", d.get("ChaveAcesso") or "", xml
            if maior <= nsu:  # não avançou: evita ficar parado no mesmo lote
                return
            nsu = maior

    def danfse(self, chave: str) -> bytes | None:
        """PDF oficial da nota (DANFSe). Devolve None quando o portal não entrega um PDF."""
        try:
            r = self._get(f"{self.base}/danfse/{chave}", headers={"Accept": "application/pdf"})
        except Exception:
            return None
        if r.status_code == 200 and r.content[:5] == b"%PDF-":
            return r.content
        return None


def abrir_xml(conteudo: str | None) -> bytes:
    """ArquivoXml vem compactado (gzip) e em base64."""
    if not conteudo:
        return b""
    bruto = base64.b64decode(conteudo)
    return gzip.decompress(bruto) if bruto[:2] == b"\x1f\x8b" else bruto


# ====================================================================== cache por CNPJ
class Cache:
    """Um XML por NSU e um índice no diretório do contexto e CNPJ consultados."""

    def __init__(self, pasta: Path):
        self.pasta = pasta
        arquivo = self._arquivo("indice.json")
        try:
            self.indice = json.loads(arquivo.read_text(encoding="utf-8"))
        except FileNotFoundError:
            self.indice = {"ultimo_nsu": 0, "documentos": {}}
        except (OSError, ValueError) as erro:
            raise ErroADN("Índice do cache por contexto ilegível. Confira a pasta do cache.") from erro
        if (not isinstance(self.indice, dict) or type(self.indice.get("ultimo_nsu")) is not int
                or not isinstance(self.indice.get("documentos"), dict)):
            raise ErroADN("Índice do cache por contexto inválido.")

        documentos = self.indice["documentos"]
        if self.indice["ultimo_nsu"] < 0 or any(
            not re.fullmatch(r"[0-9]+", nsu) or not isinstance(info, dict)
            or not isinstance(info.get("tipo"), str) or not isinstance(info.get("chave"), str)
            or type(info.get("xml")) is not bool or int(nsu) > self.indice["ultimo_nsu"]
            for nsu, info in documentos.items()
        ):
            raise ErroADN("Documentos inválidos no índice do cache por contexto.")

    def _arquivo(self, nome: str) -> Path:
        return arquivo_validado(self.pasta, nome)

    @property
    def ultimo_nsu(self) -> int:
        return int(self.indice.get("ultimo_nsu") or 0)

    def guardar(self, nsu: int, tipo: str, chave: str, xml: bytes):
        self.pasta.mkdir(parents=True, exist_ok=True)
        if xml or tipo.upper() in ("NFSE", "EVENTO"):
            self._validar_xml(tipo, xml)
            caminho = self._arquivo(f"{nsu}.xml")
            publicar_arquivo(caminho, lambda temporario: temporario.write_bytes(xml))
        self.indice["documentos"][str(nsu)] = {"tipo": tipo, "chave": chave, "xml": bool(xml)}
        self.indice["ultimo_nsu"] = max(self.ultimo_nsu, nsu)

    def salvar(self):
        self.pasta.mkdir(parents=True, exist_ok=True)
        gravar_json_atomico(self._arquivo("indice.json"), self.indice)

    @staticmethod
    def _validar_xml(tipo: str, dados: bytes):
        tipo = tipo.upper()
        if tipo == "NFSE":
            nota = ler_nfse(dados)
            if (nota is None or not _CHAVE_ACESSO.fullmatch(nota.chave)
                    or not re.fullmatch(r"[0-9]{4}-(0[1-9]|1[0-2])", nota.competencia)):
                raise ErroADN("Documento ausente ou inválido no cache NFS-e.")
        elif tipo == "EVENTO":
            chave, codigo = chave_do_evento(dados)
            if not codigo or not _CHAVE_ACESSO.fullmatch(chave):
                raise ErroADN("O evento da NFS-e não tem XML válido com chave e código.")
        else:
            try:
                ET.fromstring(dados)
            except ET.ParseError as erro:
                raise ErroADN("XML ilegível no cache por contexto. Confira os arquivos.") from erro

    def xml(self, nsu: int) -> bytes:
        return self._arquivo(f"{nsu}.xml").read_bytes()

    def xmls(self):
        for nsu, info in sorted(self.indice["documentos"].items(), key=lambda x: int(x[0])):
            arq = self._arquivo(f"{nsu}.xml")
            if info.get("xml") and not arq.is_file():
                raise ErroADN("O índice aponta para um XML ausente. Confira a pasta do cache.")
            if info.get("xml"):
                dados = arq.read_bytes()
                self._validar_xml(info["tipo"], dados)
                yield int(nsu), info["tipo"], dados
            elif info["tipo"].upper() in ("NFSE", "EVENTO"):
                raise ErroADN("O índice aponta para uma nota ou evento sem XML. Confira a pasta do cache.")


def atualizar_cache(cliente: ClienteADN, cache: Cache, *, confirmar_reserva=None) -> int:
    """Busca o que for novo desde o último NSU guardado. Devolve quantos documentos chegaram."""
    novos = 0
    try:
        for nsu, tipo, chave, xml in cliente.documentos(cache.ultimo_nsu):
            if confirmar_reserva is not None:
                confirmar_reserva()
            cache.guardar(nsu, tipo, chave, xml)
            novos += 1
            if novos % 200 == 0:
                cache.salvar()
                log.info("  NFS-e: %d documento(s) recebidos do Portal Nacional...", novos)
    finally:
        if confirmar_reserva is not None:
            confirmar_reserva(forcar=True)
        cache.salvar()
    return novos


# ====================================================================== leitura do XML
def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _achar(raiz, *caminho):
    """Primeiro elemento que segue o caminho de nomes (sem se importar com o namespace)."""
    atuais = [raiz]
    for nome in caminho:
        prox = []
        for a in atuais:
            prox.extend(e for e in a.iter() if e is not a and _local(e.tag) == nome)
        if not prox:
            return None
        atuais = prox
    return atuais[0]


def _txt(raiz, *caminho) -> str:
    e = _achar(raiz, *caminho)
    return (e.text or "").strip() if e is not None and e.text else ""


def _num(raiz, *caminho) -> float:
    try:
        return float(_txt(raiz, *caminho) or 0)
    except ValueError:
        return 0.0


# tpRetPisCofins (leiaute com CSLL): 0 nenhum, 1 PIS/COFINS, 2 nenhum, 3 PIS/COFINS/CSLL, 4 PIS/COFINS,
# 5 PIS, 6 COFINS, 7 COFINS/CSLL, 8 CSLL, 9 PIS/CSLL
_RET_PIS = {"1", "3", "4", "5", "9"}
_RET_COFINS = {"1", "3", "4", "6", "7"}


@dataclass
class NotaServico:
    chave: str = ""
    numero: str = ""
    emissao: str = ""          # AAAA-MM-DD
    competencia: str = ""      # AAAA-MM
    simples: str = ""          # opSimpNac do prestador: 1 não optante, 2 MEI, 3 ME/EPP
    situacao: str = ""         # código cStat
    prestador_doc: str = ""
    prestador_nome: str = ""
    tomador_doc: str = ""
    tomador_nome: str = ""
    servico_codigo: str = ""
    servico_descricao: str = ""
    municipio_incidencia: str = ""
    valor_servico: float = 0.0
    aliquota_iss: float = 0.0
    valor_iss: float = 0.0
    iss_retido: bool = False
    ret_iss: float = 0.0
    ret_irrf: float = 0.0
    ret_pis: float = 0.0
    ret_cofins: float = 0.0
    ret_csll: float = 0.0
    ret_inss: float = 0.0
    total_retido: float = 0.0
    valor_liquido: float = 0.0
    avisos: list[str] = field(default_factory=list)

    @property
    def retencoes_federais(self) -> float:
        return round(self.ret_irrf + self.ret_pis + self.ret_cofins + self.ret_csll + self.ret_inss, 2)


def ler_nfse(dados: bytes) -> NotaServico | None:
    """Lê a NFS-e do leiaute nacional. Devolve None se o XML não for uma nota (ex.: evento)."""
    try:
        raiz = ET.fromstring(dados)
    except ET.ParseError:
        return None
    inf = raiz if _local(raiz.tag) == "infNFSe" else _achar(raiz, "infNFSe")
    if inf is None:
        return None
    n = NotaServico()
    n.chave = (inf.get("Id") or "").removeprefix("NFS")
    n.numero = _txt(inf, "nNFSe")
    n.situacao = _txt(inf, "cStat")
    n.municipio_incidencia = _txt(inf, "xLocIncid")
    dps = _achar(inf, "infDPS")
    if dps is None:
        return None
    n.emissao = _txt(dps, "dhEmi")[:10]
    n.competencia = _txt(dps, "dCompet")[:7]
    prest, toma = _achar(dps, "prest"), _achar(dps, "toma")
    emit = _achar(inf, "emit")
    if prest is not None:
        n.prestador_doc = _txt(prest, "CNPJ") or _txt(prest, "CPF")
        n.simples = _txt(prest, "opSimpNac")
    n.prestador_nome = (_txt(emit, "xNome") if emit is not None else "") or (_txt(prest, "xNome") if prest is not None else "")
    if not n.prestador_doc and emit is not None:
        n.prestador_doc = _txt(emit, "CNPJ") or _txt(emit, "CPF")
    if toma is not None:
        n.tomador_doc = _txt(toma, "CNPJ") or _txt(toma, "CPF") or _txt(toma, "NIF")
        n.tomador_nome = _txt(toma, "xNome")
    n.servico_codigo = _txt(dps, "cTribNac")
    n.servico_descricao = _txt(dps, "xDescServ")
    valor_servico = _txt(dps, "vServPrest", "vServ")
    if not _VALOR_SERVICO.fullmatch(valor_servico):
        return None
    n.valor_servico = float(valor_servico)

    trib_mun = _achar(dps, "tribMun")
    tp_ret_iss = _txt(trib_mun, "tpRetISSQN") if trib_mun is not None else ""
    valores_nota = _achar(inf, "valores")  # valores calculados pelo portal (infNFSe/valores)
    n.valor_iss = _num(valores_nota, "vISSQN") if valores_nota is not None else 0.0
    n.aliquota_iss = (_num(valores_nota, "pAliqAplic") if valores_nota is not None else 0.0) or \
        (_num(trib_mun, "pAliq") if trib_mun is not None else 0.0)
    n.iss_retido = tp_ret_iss in ("2", "3")
    n.ret_iss = n.valor_iss if n.iss_retido else 0.0

    trib_fed = _achar(dps, "tribFed")
    if trib_fed is not None:
        n.ret_irrf = _num(trib_fed, "vRetIRRF")
        n.ret_csll = _num(trib_fed, "vRetCSLL")
        n.ret_inss = _num(trib_fed, "vRetCP")
        pc = _achar(trib_fed, "piscofins")
        if pc is not None:
            tipo = _txt(pc, "tpRetPisCofins")
            n.ret_pis = _num(pc, "vPis") if tipo in _RET_PIS else 0.0
            n.ret_cofins = _num(pc, "vCofins") if tipo in _RET_COFINS else 0.0

    calculado = round(n.ret_iss + n.retencoes_federais, 2)
    informado = _num(valores_nota, "vTotalRet") if valores_nota is not None else 0.0
    n.total_retido = informado or calculado
    if informado and abs(informado - calculado) > 0.01:
        n.avisos.append(f"total retido informado na nota ({informado:.2f}) difere da soma das retenções ({calculado:.2f})")
    n.valor_liquido = (_num(valores_nota, "vLiq") if valores_nota is not None else 0.0) or \
        round(n.valor_servico - n.total_retido, 2)
    return n


def chave_do_evento(dados: bytes) -> tuple[str, str]:
    """(chave da nota, código do evento) de um XML de evento; ("", "") se não for evento."""
    try:
        raiz = ET.fromstring(dados)
    except ET.ParseError:
        return "", ""
    ped = _achar(raiz, "infPedReg")
    if ped is None:
        return "", ""
    codigo = next((_local(e.tag) for e in ped if re.fullmatch(r"e\d{6}", _local(e.tag))), "")
    return _txt(ped, "chNFSe"), codigo


# tiposEventos_v1.01.xsd: cancelamento, por substituição, deferido em análise fiscal e por ofício. Não entram a solicitação de
# análise (e101103) nem o indeferimento (e105105): nos dois a nota continua valendo.
EVENTOS_CANCELAMENTO = {"e101101", "e105102", "e105104", "e305101"}


# ====================================================================== competência e pastas
@dataclass
class ResultadoNfse:
    emitidas: list[NotaServico] = field(default_factory=list)
    recebidas: list[NotaServico] = field(default_factory=list)
    canceladas: int = 0
    pdfs: int = 0
    pdfs_faltando: int = 0
    pdfs_gerados: int = 0      # DANFSe gerados pelo robô a partir do XML (o portal não entregou)
    pasta: Path | None = None
    relatorio: Path | None = None
    novos_documentos: int = 0
    resumo_mei: dict = field(default_factory=dict)
    detectado_mei: bool = False
    refeitos: dict[str, dict] = field(default_factory=dict)  # meses já entregues que mudaram (PO-78-39 e 40)
    nao_refeitos: list[str] = field(default_factory=list)    # mudaram, mas o robô não pôde refazer: só a LotiVisse resolve
    receitas: list[dict] = field(default_factory=list)       # faturamento que mudou nos meses registrados no banco
    lotes: list[Path] = field(default_factory=list)  # o mês num XML só (envelope ABRASF), emitidas e recebidas
    entregas: dict[str, Path] = field(default_factory=dict)  # com a pasta nova: AAAA-MM -> lista do que o mês entrega


class Acervo:
    """Tudo o que o Portal Nacional já entregou do CNPJ, lido uma vez: cada chave conta uma vez, mesmo repetida em dois NSU."""

    def __init__(self, cache: Cache, cnpj: str):
        self.cache, self.dono = cache, so_digitos(cnpj)
        self.notas: dict[str, tuple[NotaServico, int]] = {}
        self.canceladas: dict[str, str] = {}  # chave -> chave da nota que ficou no lugar, quando houve substituição
        for nsu, tipo, xml in cache.xmls():
            nota = None if tipo.upper() == "EVENTO" else ler_nfse(xml)
            if nota is not None:
                self.notas[nota.chave] = (nota, nsu)
                continue
            chave, codigo = chave_do_evento(xml)
            if chave and codigo in EVENTOS_CANCELAMENTO:
                self.canceladas[chave] = _txt(ET.fromstring(xml), "infPedReg", "chSubstituta") or self.canceladas.get(chave, "")

    def do_mes(self, competencia: str) -> tuple[list[NotaServico], list[NotaServico], int]:
        """Notas válidas emitidas e recebidas na competência (AAAA-MM) e quantas canceladas ficaram de fora."""
        emitidas, recebidas, canceladas = [], [], 0
        for nota, _ in self.notas.values():
            if nota.competencia != competencia:
                continue
            if nota.chave in self.canceladas:
                canceladas += 1
            elif so_digitos(nota.prestador_doc) == self.dono:
                emitidas.append(nota)
            elif so_digitos(nota.tomador_doc) == self.dono:
                recebidas.append(nota)
        ordem = lambda n: (n.emissao, n.numero.zfill(15))  # noqa: E731
        return sorted(emitidas, key=ordem), sorted(recebidas, key=ordem), canceladas

    def xml(self, nota: NotaServico) -> bytes:
        return self.cache.xml(self.notas[nota.chave][1])

    def emitiu_como_mei(self) -> bool:
        """A empresa emitiu alguma NFS-e como MEI (opSimpNac = 2)?"""
        return any(so_digitos(n.prestador_doc) == self.dono and n.simples == "2" for n, _ in self.notas.values())

    def receita(self, competencia: str) -> dict:
        """Receita de serviços da competência: só emitidas válidas, pelo valor do serviço. Não usa recebidas nem valor líquido, e
        não autoriza cadastrar a empresa no monitoramento."""
        emitidas, _, _ = self.do_mes(competencia)
        total = sum((Decimal(str(n.valor_servico)) for n in emitidas), Decimal("0"))
        return {"competencia": competencia + "-01", "valor": float(total.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)),
                "quantidade": len(emitidas)}


_DECLARACAO = re.compile(rb"^\s*(?:\xef\xbb\xbf)?\s*<\?xml[^>]*\?>\s*")


def lote_abrasf(xmls: list[bytes], competencia: str, agora: datetime | None = None) -> bytes:
    """Junta as NFS-e do padrão nacional num XML só, no envelope ABRASF (EnviarLoteRpsSincronoResposta >
    ListaNfse > CompNfse), do jeito que os sistemas contábeis (Domínio) importam o mês inteiro. Cada nota vai
    como veio do portal, byte a byte: a assinatura digital continua válida."""
    agora = agora or datetime.now(_BRASILIA)
    lote = competencia[:4] + competencia[5:7]
    partes = [b"<?xml version='1.0' encoding='UTF-8'?>\n",
              b'<EnviarLoteRpsSincronoResposta xmlns="http://www.abrasf.org.br/nfse.xsd">\n',
              f"  <NumeroLote>{lote}</NumeroLote>\n".encode(),
              f"  <DataRecebimento>{agora:%Y-%m-%d %H:%M:%S}</DataRecebimento>\n".encode(),
              f"  <Protocolo>COMP{lote}</Protocolo>\n".encode(),
              b"  <ListaNfse>\n"]
    for xml in xmls:
        partes += [b"    <CompNfse>\n\n", _DECLARACAO.sub(b"", xml).strip(), b"\n    </CompNfse>\n"]
    partes += [b"  </ListaNfse>\n", b"</EnviarLoteRpsSincronoResposta>\n"]
    return b"".join(partes)


@dataclass
class Historico:
    """O que o banco já sabe da empresa. Vem pronto do portal; sem ele, vale só o que está na pasta."""
    receitas: dict[str, tuple[float, int]] = field(default_factory=dict)   # AAAA-MM -> (valor, quantidade) registrados
    sem_notas: dict[str, dict[str, datetime]] = field(default_factory=dict)  # AAAA-MM -> serviço pedido que saiu vazio e quando


SERVICO_DO_ARQUIVO = {PASTA_EMITIDAS: "nfse_emitidas", PASTA_RECEBIDAS: "nfse_recebidas", PLANILHA: "nfse_retencoes"}


def servicos_do_arquivo(nome: str) -> set[str]:
    """Os serviços que um pedido precisa ter para querer este arquivo do mês."""
    topo = PurePosixPath(nome).parts[0]
    servico = next((s for pasta, s in SERVICO_DO_ARQUIVO.items() if topo.startswith(pasta)), None)
    return {s for s in (servico, "nfse_pdf" if nome.endswith(".pdf") else None) if s}


def _notas_do_lote(lote: bytes) -> list[bytes]:
    return [n.strip() for n in re.findall(rb"<CompNfse>(.*?)</CompNfse>", lote, re.DOTALL)]


def _linha_da_planilha(nota: NotaServico) -> tuple:
    return nota.chave, nota.valor_servico, nota.total_retido, nota.valor_liquido


def _notas_da_planilha(arquivo: Path) -> list[tuple]:
    from openpyxl import load_workbook
    nomes = [c for c, _ in COLUNAS]
    colunas = [nomes.index(c) for c in ("Chave de acesso", "Valor do serviço", "Total retido", "Valor líquido")]
    wb = load_workbook(arquivo, read_only=True)
    try:
        notas = []
        for aba in ("Emitidas", "Recebidas"):
            linhas = wb[aba].iter_rows(values_only=True)
            if next(linhas)[colunas[0]] != "Chave de acesso":
                raise ValueError("colunas de outra versão")
            notas += [tuple(linha[c] for c in colunas) for linha in linhas if linha[colunas[0]]]
        return notas
    finally:
        wb.close()


def resumo_mei(cache: Cache, cnpj: str, competencia: str) -> dict:
    return Acervo(cache, cnpj).receita(competencia)


def meses_sem_busca(competencia: str, consultados=()) -> list[str]:
    """Meses anteriores sem registro no banco. Zero consultado é dado, pasta local não é."""
    ano, mes = int(competencia[:4]), int(competencia[5:7])
    feitos = {str(m)[:7] for m in consultados}
    return [f"{ano}-{m:02d}" for m in range(1, mes) if f"{ano}-{m:02d}" not in feitos]


def danfse_do_xml(xml: bytes) -> bytes | None:
    """DANFSe (modelo nacional) gerado a partir do XML da nota, quando o Portal Nacional não entrega o PDF."""
    try:
        from brazilfiscalreport.danfse import Danfse
    except ImportError:
        return None
    try:
        pdf = Danfse(xml=xml.decode("utf-8", errors="replace")).output()
    except Exception as e:  # nota com algum campo que a biblioteca não conhece: fica só o XML
        log.warning("   DANFSe não gerado a partir do XML: %s", e)
        return None
    return bytes(pdf) if pdf else None


# ====================================================================== mês já entregue que mudou (PO-78-39 e PO-78-40)
@dataclass
class _Derivado:
    """Lote ou planilha: refeito só quando muda a lista de notas."""
    nome: str
    arquivo: Path
    notas: list[NotaServico]
    antes: set[str]
    corrigidas: set[str]  # a mesma nota, com outro conteúdo
    mudou: bool
    escrever: Callable[[Path], object]
    sumiu: bool = False  # do servidor, depois de entregue, e as notas não são mais as mesmas

    @property
    def chaves(self) -> set[str]:
        return {n.chave for n in self.notas}


def _derivados(acervo: Acervo, pasta: Path, competencia: str, empresa: str) -> list[_Derivado]:
    """A planilha vem antes: enquanto o lote está velho, o próximo pedido percebe a diferença. Do arquivo que sumiu do servidor e está
    na pasta do escritório, vale a lista da entrega."""
    emitidas, recebidas, _ = acervo.do_mes(competencia)
    todas = [*emitidas, *recebidas]
    planilha = arquivo_validado(pasta, f"{PLANILHA} {competencia}.xlsx")
    corrigidas = lambda antes, agora: {c for c in antes.keys() & agora.keys() if antes[c] != agora[c]}  # noqa: E731
    atuais = [_linha_da_planilha(n) for n in todas]
    try:
        linhas = _notas_da_planilha(planilha) if planilha.exists() else []
        antes = {str(linha[0]) for linha in linhas}
    except Exception as erro:  # planilha de outra versão ou ilegível: é refeita, mas não diz quais notas mudaram
        log.warning("Planilha %s não lida e refeita: %s", planilha.name, erro)
        linhas, antes = None, {n.chave for n in todas}
    lista = [_Derivado(PLANILHA, planilha, todas, antes, corrigidas({c[0]: c for c in linhas or ()}, {c[0]: c for c in atuais}), linhas is None or sorted(linhas, key=str) != sorted(atuais, key=str),
                       lambda destino: relatorio_retencoes(emitidas, recebidas, destino, empresa, competencia))]
    for sub, notas in ((PASTA_EMITIDAS, emitidas), (PASTA_RECEBIDAS, recebidas)):
        arquivo = arquivo_validado(pasta, f"{sub} {competencia[5:7] + competencia[:4]}.xml")
        xmls = [_DECLARACAO.sub(b"", acervo.xml(n)).strip() for n in notas]
        no_lote = _notas_do_lote(arquivo.read_bytes()) if arquivo.exists() else []
        por_chave = {c.decode(): xml for xml in no_lote for c in re.findall(rb'<(?:\w+:)?infNFSe[^>]*\bId=["\']NFS([0-9]{50})', xml)}
        lista.append(_Derivado(sub, arquivo, notas, set(por_chave), corrigidas(por_chave, {n.chave: x for n, x in zip(notas, xmls)}), sorted(no_lote) != sorted(xmls),
                               lambda destino, xmls=xmls: destino.write_bytes(lote_abrasf(xmls, competencia))))
    entregues = entrega_nfse.anterior(pasta) if any(not d.arquivo.exists() for d in lista) and pasta.is_dir() else {}
    for d in lista:
        if not d.arquivo.exists() and "notas" in entregues.get(d.arquivo.name, {}):
            d.antes = set(entregues[d.arquivo.name]["notas"])
            d.sumiu = d.mudou = d.antes != d.chaves
    return lista


def _mes(competencia: str) -> str:
    return f"{competencia[5:7]}/{competencia[:4]}"


def _linhas_do_aviso(acervo: Acervo, competencia: str, mudancas: list[_Derivado]) -> list[str]:
    linhas = [f"Arquivos refeitos: {', '.join(d.arquivo.name for d in mudancas)}."]
    mudaram = set().union(*(d.antes ^ d.chaves for d in mudancas))
    validas = set().union(*(d.chaves for d in mudancas))
    corrigidas = set().union(*(d.corrigidas for d in mudancas)) - mudaram
    notas = [acervo.notas[c][0] for c in mudaram | corrigidas]
    for nota in sorted(notas, key=lambda n: (n.emissao, n.numero.zfill(15))):
        sub = PASTA_EMITIDAS if so_digitos(nota.prestador_doc) == acervo.dono else PASTA_RECEBIDAS
        if nota.chave in corrigidas:
            linhas.append(f"{sub}: a nota {nota.numero} teve dados atualizados. Chave {nota.chave}")
            continue
        if nota.chave in validas:
            linhas.append(f"{sub}: entrou a nota {nota.numero}. Chave {nota.chave}")
            continue
        motivo = "cancelada" if nota.chave in acervo.canceladas else "que não pertence mais a este mês"
        if chave := acervo.canceladas.get(nota.chave):
            motivo = "substituída por outra nota"
            if chave in acervo.notas:
                nova = acervo.notas[chave][0]
                motivo = f"substituída pela nota {nova.numero} de {_mes(nova.competencia)}"
                if nova.competencia != competencia:
                    motivo += f" (se ainda não recebeu, peça {_mes(nova.competencia)})"
        linhas.append(f"{sub}: saiu a nota {nota.numero}, {motivo}. Chave {nota.chave}")
    if not notas:
        linhas.append("Nenhuma nota entrou, saiu ou teve dados atualizados. Os arquivos foram refeitos com as mesmas notas.")
    linhas += [f"O lote {d.arquivo.name} ficou sem nenhuma nota. Não importe este arquivo."
               for d in mudancas if d.nome != PLANILHA and not d.notas]
    return linhas


_MUDOU = (
    "O conteúdo deste mês mudou depois da entrega. Cada registro abaixo diz quais arquivos o robô refaz e quais notas mudaram.\n"
    "Se você já importou este mês, confira essas notas no seu sistema contábil.\n"
    "Este aviso pode chegar antes dos arquivos. Antes de importar, confira se eles já estão de acordo com o último registro.\n\n")
_NA_PASTA_DE_HOJE = _MUDOU + (
    "O XML e o PDF separados de uma nota que saiu podem continuar na pasta. Não importe esses arquivos.\n"
    "Se faltarem o XML e o PDF separados de uma nota que entrou, peça o mês de novo.\n"
    "Se alguém alterou o lote ou a planilha no Drive, o robô não troca o arquivo. Nesse caso, fale com a LotiVisse.")
_NA_PASTA_NOVA = _MUDOU + (
    f"O XML separado da nota cancelada fica na pasta Consulta NFS-e, em {entrega_nfse.CANCELADAS}. Não importe esse arquivo.\n"
    "Se faltarem o XML e o PDF separados de uma nota que entrou, peça o mês de novo.\n"
    "Se alguém alterou o lote ou a planilha nesta pasta, o robô mantém o arquivo alterado e põe o novo ao lado, com o mesmo nome.\n"
    "Nesse caso, importe só o mais recente.")
_PASTA_ANTIGA = (
    "Este mês já tinha sido entregue na pasta antiga da NFS-e. A pasta antiga não é mais atualizada.\n"
    "Use só os arquivos desta pasta.")


def _anterior(pasta: Path, competencia: str, nome: str) -> tuple[Path, str]:
    arquivo = arquivo_validado(pasta, nome)
    return arquivo, (arquivo.read_text(encoding="utf-8-sig").rstrip() if arquivo.exists()
                     else f"Aviso do Sistema: NFS-e de {_mes(competencia)}")


def _avisar_no_mes(pasta: Path, competencia: str, linhas: list[str], publicar, repetido: bool, entrega: bool):
    """Aviso que se acumula. `repetido`: a mudança anterior ainda não foi aceita pelo portal, e o mesmo registro, escrito antes de
    uma queda, entra uma vez."""
    arquivo, texto = _anterior(pasta, competencia, AVISO_NA_PASTA_NOVA if entrega else AVISO_DO_MES)
    if repetido and set(linhas[1:]) <= set(texto.rpartition("\n\nEm ")[2].splitlines()):  # depois da queda pode faltar só um dos arquivos
        return
    explicacao = _NA_PASTA_NOVA if entrega else _NA_PASTA_DE_HOJE
    if explicacao not in texto:
        texto += f"\n\n{explicacao}"
    texto += f"\n\nEm {datetime.now(_BRASILIA):%d/%m/%Y, às %H:%M}\n" + "\n".join(linhas) + "\n"
    publicar(arquivo, lambda temporario: temporario.write_text(texto, encoding="utf-8"))


def _comecar_entrega(cache: Cache, pasta: Path, competencia: str, publicar) -> dict:
    """Antes de o mês mudar. Se ele já estava na pasta antiga, o aviso diz que ela parou. Devolve a situação do mês."""
    nomes = [f"{sub} {competencia[5:7] + competencia[:4]}.xml" for sub in (PASTA_EMITIDAS, PASTA_RECEBIDAS)]
    # só quem nunca teve situação: depois de uma queda, os arquivos do pedido novo já estão aqui
    antiga = not entrega_nfse.lista_do_mes(pasta).exists() and any((pasta / n).exists() for n in (*nomes, f"{PLANILHA} {competencia}.xlsx"))
    mes = entrega_nfse.mexer(cache, competencia, antiga=antiga)
    if not mes["antiga"]:
        return mes
    arquivo, texto = _anterior(pasta, competencia, AVISO_NA_PASTA_NOVA)
    if _PASTA_ANTIGA not in texto:
        publicar(arquivo, lambda temporario: temporario.write_text(f"{texto}\n\n{_PASTA_ANTIGA}\n", encoding="utf-8"))
    return mes


def _aprontar_mes(acervo: Acervo, pasta: Path, competencia: str, publicar, empresa: str = "", *, repor: bool = False):
    """Fecha a lista do mês. `repor`: o que a lista anterior tinha não está mais no servidor, e o que foi para a pasta do escritório
    pode ser mais velho: o lote e a planilha são feitos de novo."""
    antes = entrega_nfse.anterior(pasta)
    derivados = _derivados(acervo, pasta, competencia, empresa)
    for d in derivados:
        if repor and not d.arquivo.exists() and antes.get(d.arquivo.name, {}).get("lugar") == entrega_nfse.MES:
            publicar(d.arquivo, d.escrever)
    lugares = _lugares(acervo, pasta, competencia)
    for nome, a in antes.items():  # a cancelada sai da pasta das válidas mesmo sem a cópia do servidor (PO-78-41)
        sub, _, arq = nome.partition("/")
        chave, _, extensao = arq.partition(".")
        if nome in lugares or chave not in acervo.canceladas or a.get("subpasta") == entrega_nfse.CANCELADAS:
            continue
        if extensao == "xml":
            publicar(arquivo_validado(criar_subpasta_validada(pasta, sub), arq), lambda tmp: tmp.write_bytes(acervo.xml(acervo.notas[chave][0])))
            lugares[nome] = (entrega_nfse.CONSULTA, entrega_nfse.CANCELADAS)
        else:
            lugares[nome] = (entrega_nfse.SAI, "cancelada")
    entrega_nfse.aprontar(acervo.cache, competencia, pasta, lugares, {d.arquivo.name: sorted(d.chaves) for d in derivados})


def _lugares(acervo: Acervo, pasta: Path, competencia: str) -> dict[str, tuple[str, str]]:
    """O lugar de cada arquivo do mês na pasta nova (PO-78-34 e 41). O lote sem notas e o PDF da cancelada saem de lá."""
    emitidas, recebidas, _ = acervo.do_mes(competencia)
    lugares = {}
    for sub, notas in ((PASTA_EMITIDAS, emitidas), (PASTA_RECEBIDAS, recebidas)):
        lote = f"{sub} {competencia[5:7] + competencia[:4]}.xml"
        if (pasta / lote).exists():
            lugares[lote] = (entrega_nfse.MES, "") if notas else (entrega_nfse.SAI, "sem_notas")
        for arq in sorted((pasta / sub).iterdir()) if (pasta / sub).is_dir() else ():
            if not _CHAVE_ACESSO.fullmatch(arq.stem) or arq.suffix not in (".xml", ".pdf"):
                continue
            lugar = (entrega_nfse.CONSULTA, sub)
            if arq.stem in acervo.canceladas:
                lugar = (entrega_nfse.CONSULTA, entrega_nfse.CANCELADAS) if arq.suffix == ".xml" else (entrega_nfse.SAI, "cancelada")
            lugares[f"{sub}/{arq.name}"] = lugar
    if (pasta / f"{PLANILHA} {competencia}.xlsx").exists():
        lugares[f"{PLANILHA} {competencia}.xlsx"] = (entrega_nfse.MES, "Documentos")
    if (pasta / AVISO_NA_PASTA_NOVA).exists():
        lugares[AVISO_NA_PASTA_NOVA] = (entrega_nfse.MES, "")
    return lugares


def _refazer_entregues(acervo: Acervo, empresa: Path, nome: str, pedida: str, historico: Historico, publicar, confirmar_reserva,
                       comecar: Callable[[Path, str], object] | None = None) -> tuple[list[str], list[str]]:
    """Compara o que já foi entregue com o acervo inteiro, e não com o que chegou agora: se o robô cair depois de avançar o NSU, o
    próximo pedido ainda percebe. Só refaz o que existe na pasta ou o que foi pedido e saiu sem notas. Devolve os meses refeitos e os
    que mudaram e não puderam ser refeitos. `comecar`: com a pasta nova, chamado antes de cada mês mudar."""
    indice, feitos, nao_refeitos = acervo.cache.indice, [], []
    meses = {f"{m[2]}-{m[1]}" if m[1] else m[3] for p in empresa.iterdir()
             if (m := re.fullmatch(r"(0[1-9]|1[0-2])([0-9]{4})|([0-9]{4}-(?:0[1-9]|1[0-2]))", p.name)) and p.is_dir()}
    meses |= historico.sem_notas.keys() & {n.competencia for n, _ in acervo.notas.values()}
    for competencia in sorted(meses):
        vazios = historico.sem_notas.get(competencia, {})
        try:
            pasta = pasta_da_competencia(empresa, competencia)
            mudancas = [d for d in _derivados(acervo, pasta, competencia, nome)
                        if d.mudou and (d.arquivo.exists() or d.sumiu or SERVICO_DO_ARQUIVO[d.nome] in vazios)]
        except IdentidadeArmazenamentoInvalida as erro:
            log.warning("NFS-e de %s não conferida: %s", _mes(competencia), erro)
            nao_refeitos.append(competencia)
            continue
        if not mudancas:
            continue
        sairam = set().union(*(d.antes - d.chaves for d in mudancas))
        entraram = set().union(*(d.chaves - d.antes for d in mudancas))
        if perdidas := sairam - acervo.notas.keys():
            log.warning("NFS-e de %s não refeita: %d nota(s) do que já foi entregue não está no acervo.", _mes(competencia), len(perdidas))
            nao_refeitos.append(competencia)
            continue
        com_mes_aberto = competencia == pedida and not sairam and all(
                d.chaves - d.antes and not d.corrigidas and
                (datetime.fromtimestamp(d.arquivo.stat().st_mtime, _BRASILIA) if d.arquivo.exists() else vazios[SERVICO_DO_ARQUIVO[d.nome]].astimezone(_BRASILIA))
                .strftime("%Y-%m") <= competencia for d in mudancas)
        if confirmar_reserva is not None:
            confirmar_reserva(forcar=True)
        recebido = True
        if comecar is not None:
            mes = comecar(pasta, competencia)
            recebido = mes["na_pasta"] or mes["antiga"] or bool(vazios)
            entrega_nfse.refazer(acervo.cache, competencia, {d.arquivo.name for d in mudancas if not d.arquivo.exists()})
        # pedido de novo depois de uma entrega feita com o mês aberto: nota nova é o esperado. E o que só esteve em pedido cancelado
        # ninguém recebeu: não há o que avisar
        if recebido and not com_mes_aberto:
            anterior = indice.setdefault("refeitos", {}).get(competencia)
            pendente = anterior or {"sairam": [], "entraram": []}
            indice["refeitos"][competencia] = {"sairam": sorted({*pendente["sairam"], *sairam} - entraram),
                                               "entraram": sorted({*pendente["entraram"], *entraram} - sairam)}
            acervo.cache.salvar()
            _avisar_no_mes(pasta, competencia, _linhas_do_aviso(acervo, competencia, mudancas), publicar, anterior is not None, comecar is not None)
        for derivado in mudancas:
            publicar(derivado.arquivo, derivado.escrever)
        feitos.append(competencia)
        log.info("   NFS-e de %s refeita: %d nota(s) saíram e %d entraram.", _mes(competencia), len(sairam), len(entraram))
    return feitos, nao_refeitos


def confirmar_aceito(destino: str | Path, contexto: ContextoArmazenamento, refeitos: dict):
    """O portal gravou o resultado: os meses refeitos já foram avisados."""
    with abrir_empresa(destino, contexto):
        cache = Cache(area_do_contexto(destino, "_cache", contexto.tipo_contexto, contexto.contexto_id, contexto.documento))
        cache.indice["refeitos"] = {m: v for m, v in cache.indice.get("refeitos", {}).items() if refeitos.get(m) != v}
        cache.salvar()


def meses_prontos(destino: str | Path, contexto: ContextoArmazenamento, competencia: str,
                  historico: Historico | None = None) -> tuple[dict[str, Path], dict]:
    """Depois de uma coleta interrompida: as listas do que já pode ir para a pasta nova e os meses refeitos ainda não avisados."""
    with abrir_empresa(destino, contexto) as empresa:
        cache = Cache(area_do_contexto(destino, "_cache", contexto.tipo_contexto, contexto.contexto_id, contexto.documento))
        meses = sorted(entrega_nfse.a_entregar(cache, {competencia}, (historico or Historico()).sem_notas.keys()))
        return ({m: entrega_nfse.lista_do_mes(pasta_da_competencia(empresa, m)) for m in meses},
                {m: v for m, v in cache.indice.get("refeitos", {}).items() if m in meses})


def baixar_competencia(cliente: ClienteADN, contexto: ContextoArmazenamento, competencia: str,
                       destino: str | Path, *, pdf: bool = True, com_emitidas: bool = True,
                       com_recebidas: bool = True, relatorio: bool = True, atualizar: bool = True,
                       historico: Historico | None = None, confirmar_reserva=None, entrega: str | None = None) -> ResultadoNfse:
    """Coleta, documentos e faturamento compartilham a trava da identidade consultada. `entrega`: o número do pedido, quando o
    escritório recebe a NFS-e pela pasta nova; cada mês que mudar fica devendo a entrega."""
    if (contexto.origem, contexto.tipo_documento) != ("nfse_nacional", "cnpj"):
        raise ErroADN("A NFS-e exige o contexto do CNPJ consultado.")

    def publicar(caminho, escrever):
        def escrever_validado(temporario):
            escrever(temporario)
            if confirmar_reserva is not None:
                confirmar_reserva()

        publicar_arquivo(caminho, escrever_validado)

    with abrir_empresa(destino, contexto) as empresa:
        if confirmar_reserva is not None:
            confirmar_reserva(forcar=True)
        pasta_mes = pasta_da_competencia(empresa, competencia)
        raiz_cache = area_do_contexto(destino, "_cache", contexto.tipo_contexto, contexto.contexto_id, contexto.documento)
        cache = Cache(raiz_cache)
        cnpj = contexto.documento
        res = ResultadoNfse()
        if atualizar:
            # Confere o cache antes de consultar ou avançar o índice, lendo um XML por vez.
            for _ in cache.xmls():
                pass
            res.novos_documentos = atualizar_cache(cliente, cache, confirmar_reserva=confirmar_reserva)
        acervo = Acervo(cache, cnpj)
        historico = historico or Historico()
        if entrega == "":
            entrega_nfse.pela_antiga(cache)
        comecar = (lambda pasta, mes: _comecar_entrega(cache, pasta, mes, publicar)) if entrega else None
        if atualizar:
            feitos, res.nao_refeitos = _refazer_entregues(acervo, empresa, contexto.nome, competencia, historico, publicar,
                                                          confirmar_reserva, comecar)
            if entrega:  # e os meses que uma queda deixou pela metade, mesmo com o lote já certo
                # e o que mudou antes de a pasta nova ser ligada, sem que o portal tivesse aceitado o aviso
                sem_situacao = cache.indice.get("refeitos", {}).keys() - cache.indice.get("entregas", {}).keys()
                for mes in sorted({*feitos, *sem_situacao, *entrega_nfse.na_situacao(cache, "mexendo")} - {*res.nao_refeitos, competencia}):
                    _aprontar_mes(acervo, pasta_da_competencia(empresa, mes), mes, publicar, contexto.nome)
                # e o que ainda não foi levado e não está mais no servidor como a lista diz: sem isto, o pedido que o leva não termina
                for mes in sorted(entrega_nfse.na_situacao(cache, "pronta") - set(res.nao_refeitos)):
                    if not entrega_nfse.confere(pasta := pasta_da_competencia(empresa, mes)):
                        _aprontar_mes(acervo, pasta, mes, publicar, contexto.nome, repor=True)
        derivados = _derivados(acervo, pasta_mes, competencia, contexto.nome)
        # em qualquer arquivo do mês, e não só nos pedidos: nada é gravado, e o faturamento não encolhe
        if perdidas := set().union(*(d.antes for d in derivados)) - acervo.notas.keys():
            if not atualizar:  # mês anterior do MEI, que ninguém pediu: o resto segue
                res.nao_refeitos = [competencia]
                return res
            raise ErroADN(f"O Portal Nacional não devolveu {len(perdidas)} nota(s) que o escritório já tinha recebido de "
                          f"{_mes(competencia)}. Os arquivos entregues foram mantidos. Fale com a LotiVisse.")
        if comecar is not None:
            comecar(pasta_mes, competencia)
            entrega_nfse.colher(cache, competencia, entrega, {*_lugares(acervo, pasta_mes, competencia), AVISO_NA_PASTA_NOVA})
        emitidas_mes, recebidas_mes, res.canceladas = acervo.do_mes(competencia)
        emitidas = emitidas_mes if com_emitidas else []
        recebidas = recebidas_mes if com_recebidas else []
        sem_pdf_no_portal = False  # o portal não entregou o PDF das primeiras notas: não insiste nas outras
        res.pasta = pasta_mes
        for lista, sub in ((emitidas, PASTA_EMITIDAS), (recebidas, PASTA_RECEBIDAS)):
            if not lista:
                continue
            pasta = criar_subpasta_validada(pasta_mes, sub)
            for nota in lista:
                base, xml = nota.chave, acervo.xml(nota)
                if not _CHAVE_ACESSO.fullmatch(base):
                    raise ErroADN("Chave de acesso inválida na NFS-e.")
                arq_xml = arquivo_validado(pasta, f"{base}.xml")
                if not arq_xml.exists() or arq_xml.read_bytes() != xml:
                    publicar(arq_xml, lambda temporario: temporario.write_bytes(xml))
                if pdf:
                    arq_pdf = arquivo_validado(pasta, f"{base}.pdf")
                    if arq_pdf.exists():
                        res.pdfs += 1
                        continue
                    conteudo = None if sem_pdf_no_portal else cliente.danfse(nota.chave)
                    if not conteudo:  # o portal não entregou: gera o DANFSe a partir do XML, no modelo oficial
                        sem_pdf_no_portal = sem_pdf_no_portal or res.pdfs_gerados >= 3 and res.pdfs == res.pdfs_gerados
                        conteudo = danfse_do_xml(xml)
                        if conteudo:
                            res.pdfs_gerados += 1
                    if conteudo:
                        publicar(arq_pdf, lambda temporario: temporario.write_bytes(conteudo))
                        res.pdfs += 1
                    else:
                        res.pdfs_faltando += 1
        res.emitidas, res.recebidas = emitidas, recebidas
        # Todas as notas do mês num XML só, no envelope ABRASF (o que a importação da Domínio lê), e a planilha, que consolida as
        # duas direções. Desmarcar um serviço preserva o arquivo dele; não confirma ausência de notas.
        pedidos = {PASTA_EMITIDAS: com_emitidas, PASTA_RECEBIDAS: com_recebidas, PLANILHA: relatorio}
        for derivado in derivados:
            existe = derivado.arquivo.exists()
            if not pedidos[derivado.nome] or not (derivado.notas or existe):
                continue
            if derivado.mudou or not existe:
                publicar(derivado.arquivo, derivado.escrever)
            if derivado.nome == PLANILHA:
                res.relatorio = derivado.arquivo
            else:
                res.lotes.append(derivado.arquivo)
        if entrega:
            _aprontar_mes(acervo, pasta_mes, competencia, publicar, contexto.nome)
            res.entregas = {m: entrega_nfse.lista_do_mes(pasta_da_competencia(empresa, m))
                            for m in sorted(entrega_nfse.a_entregar(cache, {competencia}, historico.sem_notas.keys()))}
        res.resumo_mei = acervo.receita(competencia)
        res.detectado_mei = acervo.emitiu_como_mei()
        atuais = (acervo.receita(m) for m in sorted(historico.receitas.keys() - set(res.nao_refeitos)))
        res.receitas = [r for r in atuais if historico.receitas[r["competencia"][:7]] != (r["valor"], r["quantidade"])]
        res.refeitos = {m: dict(v) for m, v in sorted(cache.indice.get("refeitos", {}).items()) if not entrega or m in res.entregas}
        return res


# ====================================================================== relatório
COLUNAS = [
    ("Número", 10), ("Emissão", 11), ("Competência", 11), ("CNPJ/CPF", 19), ("Nome", 34),
    ("Código do serviço", 12), ("Valor do serviço", 15), ("Alíquota ISS", 10), ("Valor do ISS", 13),
    ("ISS retido?", 10), ("ISS retido", 13), ("IRRF", 12), ("PIS", 12), ("COFINS", 12), ("CSLL", 12),
    ("INSS", 12), ("Total retido", 14), ("Valor líquido", 15), ("Chave de acesso", 52), ("Observação", 30),
]
_MOEDA = '#,##0.00'


def _documento(doc: str) -> str:
    d = so_digitos(doc)
    if len(d) == 14:
        return f"{d[:2]}.{d[2:5]}.{d[5:8]}/{d[8:12]}-{d[12:]}"
    if len(d) == 11:
        return f"{d[:3]}.{d[3:6]}.{d[6:9]}-{d[9:]}"
    return doc


def relatorio_retencoes(emitidas: list[NotaServico], recebidas: list[NotaServico], arquivo: Path,
                        empresa: str = "", competencia: str = "") -> Path:
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    negrito = Font(bold=True)
    cabecalho = PatternFill("solid", fgColor="DDE7F0")
    wb = Workbook()
    resumo = wb.active
    resumo.title = "Resumo"

    def aba(titulo: str, notas: list[NotaServico], outro: str):
        ws = wb.create_sheet(titulo)
        nomes = [c for c, _ in COLUNAS]
        nomes[3], nomes[4] = f"CNPJ/CPF do {outro}", f"Nome do {outro}"
        ws.append(nomes)
        for c in ws[1]:
            c.font, c.fill = negrito, cabecalho
            c.alignment = Alignment(wrap_text=True, vertical="center")
        for n in notas:
            doc, nome = (n.tomador_doc, n.tomador_nome) if outro == "tomador" else (n.prestador_doc, n.prestador_nome)
            ws.append([n.numero, n.emissao, n.competencia, _documento(doc), nome, n.servico_codigo, n.valor_servico,
                       n.aliquota_iss / 100 if n.aliquota_iss else None, n.valor_iss, "Sim" if n.iss_retido else "Não",
                       n.ret_iss, n.ret_irrf, n.ret_pis, n.ret_cofins, n.ret_csll, n.ret_inss, n.total_retido,
                       n.valor_liquido, n.chave, "; ".join(n.avisos)])
        fim = ws.max_row
        ws.append(["TOTAL", None, None, None, f"{len(notas)} nota(s)"])
        for i in (7, 9, 11, 12, 13, 14, 15, 16, 17, 18):
            letra = get_column_letter(i)
            ws.cell(row=fim + 1, column=i, value=f"=SUM({letra}2:{letra}{fim})" if fim >= 2 else 0)
        for c in ws[fim + 1]:
            c.font = negrito
        for linha in ws.iter_rows(min_row=2):
            for i in (6, 8, 10, 11, 12, 13, 14, 15, 16, 17):
                linha[i].number_format = _MOEDA
            linha[7].number_format = "0.00%"
        for i, (_, largura) in enumerate(COLUNAS, start=1):
            ws.column_dimensions[get_column_letter(i)].width = largura
        ws.freeze_panes = "A2"
        ws.auto_filter.ref = f"A1:{get_column_letter(len(COLUNAS))}{max(fim, 1)}"

    aba("Emitidas", emitidas, "tomador")
    aba("Recebidas", recebidas, "prestador")

    def soma(notas, campo):
        return round(sum(getattr(n, campo) for n in notas), 2)

    resumo.append([f"Retenções de NFS-e — {empresa}".strip(" —")])
    resumo.append([f"Competência {competencia[5:]}/{competencia[:4]}" if len(competencia) == 7 else competencia])
    resumo.append([])
    resumo.append(["", "Emitidas (retido pelos seus clientes)", "Recebidas (retido por você dos prestadores)"])
    linhas = [("Quantidade de notas", None), ("Valor dos serviços", "valor_servico"), ("ISS retido", "ret_iss"),
              ("IRRF", "ret_irrf"), ("PIS", "ret_pis"), ("COFINS", "ret_cofins"), ("CSLL", "ret_csll"),
              ("INSS", "ret_inss"), ("Total retido", "total_retido"), ("Valor líquido", "valor_liquido")]
    for rotulo, campo in linhas:
        if campo is None:
            resumo.append([rotulo, len(emitidas), len(recebidas)])
        else:
            resumo.append([rotulo, soma(emitidas, campo), soma(recebidas, campo)])
            for c in resumo[resumo.max_row][1:]:
                c.number_format = _MOEDA
    resumo.append([])
    resumo.append(["Emitidas: valores retidos pelos tomadores — a empresa abate no que tem a pagar "
                   "(ISS no município; IRRF, PIS, COFINS e CSLL na apuração federal; INSS na contribuição previdenciária)."])
    resumo.append(["Recebidas: valores que a empresa reteve dos prestadores — ela é responsável pelo recolhimento "
                   "(ISS ao município; IRRF e PIS/COFINS/CSLL por DARF; INSS por DCTFWeb) e pela declaração na EFD-Reinf."])
    resumo["A1"].font = Font(bold=True, size=13)
    for c in resumo[4]:
        c.font, c.fill = negrito, cabecalho
    resumo[f"A{4 + len(linhas)}"].font = negrito
    resumo.column_dimensions["A"].width = 24
    resumo.column_dimensions["B"].width = 36
    resumo.column_dimensions["C"].width = 42
    arquivo.parent.mkdir(parents=True, exist_ok=True)
    wb.save(arquivo)
    return arquivo
