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
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path

from armazenamento import (ContextoArmazenamento, abrir_empresa, area_do_contexto, arquivo_validado,
                           criar_subpasta_validada, gravar_json_atomico, pasta_da_competencia, publicar_arquivo)

log = logging.getLogger("robo_xml")

ADN = "https://adn.nfse.gov.br"
PASSAGEIROS = {429, 502, 503, 504}
PASTA_EMITIDAS = "NFS-e Emitidas"
PASTA_RECEBIDAS = "NFS-e Recebidas"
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
    lotes: list[Path] = field(default_factory=list)  # o mês num XML só (envelope ABRASF), emitidas e recebidas


def separar(cache: Cache, cnpj: str, competencia: str):
    """Notas da competência (AAAA-MM) separadas em emitidas e recebidas, sem as canceladas."""
    dono = so_digitos(cnpj)
    canceladas: set[str] = set()
    notas: list[tuple[NotaServico, bytes]] = []
    for _, tipo, xml in cache.xmls():
        if tipo.upper() == "EVENTO":
            chave, codigo = chave_do_evento(xml)
            if chave and codigo in EVENTOS_CANCELAMENTO:
                canceladas.add(chave)
            continue
        nota = ler_nfse(xml)
        if nota is None:
            chave, codigo = chave_do_evento(xml)
            if chave and codigo in EVENTOS_CANCELAMENTO:
                canceladas.add(chave)
            continue
        if nota.competencia == competencia:
            notas.append((nota, xml))
    emitidas, recebidas, n_canc = [], [], 0
    for nota, xml in notas:
        if nota.chave in canceladas:
            n_canc += 1
            continue
        if so_digitos(nota.prestador_doc) == dono:
            emitidas.append((nota, xml))
        elif so_digitos(nota.tomador_doc) == dono:
            recebidas.append((nota, xml))
    ordem = lambda x: (x[0].emissao, x[0].numero.zfill(15))  # noqa: E731
    return sorted(emitidas, key=ordem), sorted(recebidas, key=ordem), n_canc


_DECLARACAO = re.compile(rb"^\s*(?:\xef\xbb\xbf)?\s*<\?xml[^>]*\?>\s*")


def lote_abrasf(xmls: list[bytes], competencia: str, agora: "datetime | None" = None) -> bytes:
    """Junta as NFS-e do padrão nacional num XML só, no envelope ABRASF (EnviarLoteRpsSincronoResposta >
    ListaNfse > CompNfse), do jeito que os sistemas contábeis (Domínio) importam o mês inteiro. Cada nota vai
    como veio do portal, byte a byte: a assinatura digital continua válida."""
    from datetime import datetime
    agora = agora or datetime.now()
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


def eh_mei(cache: Cache, cnpj: str) -> bool:
    """A empresa emitiu alguma NFS-e como MEI (opSimpNac = 2)? Lê só o cache local, sem chamar o portal."""
    dono = so_digitos(cnpj)
    for _, tipo, xml in cache.xmls():
        if tipo.upper() == "EVENTO":
            continue
        nota = ler_nfse(xml)
        if nota is not None and so_digitos(nota.prestador_doc) == dono and nota.simples == "2":
            return True
    return False


def resumo_mei(cache: Cache, cnpj: str, competencia: str) -> dict:
    """Receita de serviços por competência, somente emitidas válidas, em centavos e sem duplicar chaves.

    Usa a separação do importador (inclui eventos de cancelamento). Não usa recebidas, valor líquido
    nem o enquadramento histórico da nota como autorização para cadastrar a empresa no monitoramento.
    """
    from decimal import Decimal, ROUND_HALF_UP
    emitidas, _, _ = separar(cache, cnpj, competencia)
    por_chave = {n.chave: n for n, _ in emitidas}
    total = sum((Decimal(str(n.valor_servico)) for n in por_chave.values()), Decimal('0'))
    return {"competencia": competencia + "-01", "valor": float(total.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)),
            "quantidade": len(por_chave)}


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


def baixar_competencia(cliente: ClienteADN, contexto: ContextoArmazenamento, competencia: str,
                       destino: str | Path, *, pdf: bool = True, com_emitidas: bool = True,
                       com_recebidas: bool = True, relatorio: bool = True, atualizar: bool = True,
                       confirmar_reserva=None) -> ResultadoNfse:
    """Coleta, documentos e faturamento compartilham a trava da identidade consultada."""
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
        emitidas_mes, recebidas_mes, res.canceladas = separar(cache, cnpj, competencia)
        emitidas = emitidas_mes if com_emitidas else []
        recebidas = recebidas_mes if com_recebidas else []
        sem_pdf_no_portal = False  # o portal não entregou o PDF das primeiras notas: não insiste nas outras
        res.pasta = pasta_mes
        for lista, sub in ((emitidas, PASTA_EMITIDAS), (recebidas, PASTA_RECEBIDAS)):
            if not lista:
                continue
            pasta = criar_subpasta_validada(pasta_mes, sub)
            for nota, xml in lista:
                base = nota.chave
                if not _CHAVE_ACESSO.fullmatch(base):
                    raise ErroADN("Chave de acesso inválida na NFS-e.")
                publicar(arquivo_validado(pasta, f"{base}.xml"), lambda temporario: temporario.write_bytes(xml))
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
        res.emitidas = [n for n, _ in emitidas]
        res.recebidas = [n for n, _ in recebidas]
        # todas as notas do mês num XML só, no envelope ABRASF (o que a importação da Domínio lê)
        for lista, sub, selecionada in (
            (emitidas, PASTA_EMITIDAS, com_emitidas),
            (recebidas, PASTA_RECEBIDAS, com_recebidas),
        ):
            # Desmarcar uma direção preserva seu lote; não confirma ausência de notas.
            if not selecionada:
                continue
            arquivo = arquivo_validado(pasta_mes, f"{sub} {competencia[5:7] + competencia[:4]}.xml")
            if lista or arquivo.exists():
                # Um cancelamento pode zerar o mês. O lote publicado precisa refletir o estado atual.
                publicar(arquivo, lambda temporario: temporario.write_bytes(lote_abrasf([xml for _, xml in lista], competencia)))
                res.lotes.append(arquivo)
        arquivo_relatorio = arquivo_validado(pasta_mes, f"Retenções NFS-e {competencia}.xlsx")
        # A planilha mensal consolida as duas direções. A seleção só limita os documentos publicados.
        if relatorio and (emitidas_mes or recebidas_mes or arquivo_relatorio.exists()):
            res.relatorio = arquivo_relatorio
            publicar(res.relatorio, lambda temporario: relatorio_retencoes(
                [nota for nota, _ in emitidas_mes], [nota for nota, _ in recebidas_mes],
                temporario, contexto.nome, competencia))
        res.resumo_mei = resumo_mei(cache, cnpj, competencia)
        res.detectado_mei = eh_mei(cache, cnpj)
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
