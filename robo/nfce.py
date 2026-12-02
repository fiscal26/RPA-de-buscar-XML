"""Monitor Fiscal · NFC-e (65): os cupons de venda emitidos pela empresa, com o certificado A1 dela.

Nenhum serviço da SEFAZ lista as NFC-e de um CNPJ. O robô descobre as notas pela numeração de cada série:

- consulta de protocolo (NFeConsultaProtocolo 4.00 da SVRS) com uma chave montada com o código numérico (cNF)
  inventado: a SVRS responde 613 (ou 562) e devolve a chave verdadeira entre colchetes; 217 = o número não existe.
  O mês e o tipo de emissão da chave não importam: a nota é achada pela série e pelo número;
- índice por série (no banco): número achado não é procurado de novo; número vago (sem nota no meio da sequência)
  é conferido de novo em toda rodada, porque o emissor pode usá-lo depois (caso real: a nº 2566 foi emitida no
  meio da 2577 e da 2578); na primeira vez, `historico` números para trás da referência; para a frente, do maior
  número conhecido até `tolerancia` números seguidos sem nota;
- situação e protocolo de cada nota nova (100/150 autorizada, 101/151/155 cancelada) e das que o cliente pediu;
- documentos (opcional, com captcha): PDF "Imprimir DANFE NFC-e" da consulta por chave da SEFAZ-RN, DANFC-e de
  bobina e XML de importação (nfce_rn_consulta.py e nfce_xml_importacao.py), salvos em <MMAAAA>/NFC-e Emitidas/.

Cuidados com a SVRS: uma consulta a cada `intervalo` segundos, no máximo `limite_consultas` por rodada e parada
imediata na rejeição 656 (consumo indevido) ou em HTTP 403/429/503; o banco guarda o progresso e a rodada
seguinte continua de onde parou. Endereços e regras: veja NFCE.md.
"""
from __future__ import annotations

import logging
import random
import re
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path

from arquivos import pasta_competencia, pasta_empresa

log = logging.getLogger("robo_xml")

# Consulta de protocolo da NFC-e na SVRS (autoriza a NFC-e do RN e de outras UFs)
SVRS = {"1": "https://nfce.svrs.rs.gov.br/ws/NfeConsulta/NfeConsulta4.asmx",
        "2": "https://nfce-homologacao.svrs.rs.gov.br/ws/NfeConsulta/NfeConsulta4.asmx"}
_ACAO = "http://www.portalfiscal.inf.br/nfe/wsdl/NFeConsultaProtocolo4/nfeConsultaNF"
UFS_ATENDIDAS = {"24": "RN"}  # descoberta pela SVRS e documentos pela consulta pública já testados
PASTA_EMITIDAS = "NFC-e Emitidas"
AUTORIZADA = {"100", "150"}
CANCELADA = {"101", "151", "155"}
_FUSO = timezone(timedelta(hours=-3))


class ErroNfce(Exception):
    pass


class Pausa(ErroNfce):
    """A SVRS pediu para parar (656) ou recusou a conexão; ou a rodada chegou ao limite de consultas."""

    def __init__(self, motivo: str, esperar: bool = True):
        super().__init__(motivo)
        self.esperar = esperar


# ====================================================================== chave
def dv(chave43: str) -> str:
    soma, peso = 0, 2
    for d in reversed(chave43):
        soma += int(d) * peso
        peso = 2 if peso == 9 else peso + 1
    resto = soma % 11
    return "0" if resto < 2 else str(11 - resto)


def chave_valida(chave: str) -> bool:
    return bool(re.fullmatch(r"\d{44}", chave or "")) and dv(chave[:43]) == chave[43]


def montar(base: str, serie: str, numero: int, cnf: int | None = None) -> str:
    """Chave com a mesma UF, mês, CNPJ, modelo e tipo de emissão de `base`, outra série/número e cNF inventado."""
    cnf = cnf if cnf is not None else random.randint(1, 99_999_999)
    if f"{cnf:08d}" == base[35:43]:
        cnf = (cnf % 99_999_998) + 1
    corpo = f"{base[:22]}{serie}{numero:09d}{base[34]}{cnf:08d}"
    return corpo + dv(corpo)


# ====================================================================== SVRS
@dataclass
class Resposta:
    cstat: str
    motivo: str
    chave: str = ""          # chave verdadeira devolvida (613/562) ou a consultada quando autorizada/cancelada
    protocolo: str = ""
    recebimento: str = ""    # dhRecbto do protocolo (autorização)


class ClienteSvrs:
    """Consulta de protocolo da NFC-e com o A1 da empresa. `sessao` é um requests.Session com o certificado."""

    def __init__(self, sessao, ambiente: str = "1", intervalo: float = 2.0, limite: int = 150, dormir=time.sleep):
        self.sessao = sessao
        self.ambiente = ambiente
        self.intervalo = intervalo
        self.limite = limite
        self.dormir = dormir
        self.consultas = 0

    def consultar(self, chave: str) -> Resposta:
        if self.consultas >= self.limite:
            raise Pausa(f"limite de {self.limite} consultas desta rodada", esperar=False)
        if self.consultas:
            self.dormir(self.intervalo)
        self.consultas += 1
        corpo = ('<?xml version="1.0" encoding="utf-8"?>'
                 '<soap12:Envelope xmlns:soap12="http://www.w3.org/2003/05/soap-envelope"><soap12:Body>'
                 '<nfeDadosMsg xmlns="http://www.portalfiscal.inf.br/nfe/wsdl/NFeConsultaProtocolo4">'
                 '<consSitNFe xmlns="http://www.portalfiscal.inf.br/nfe" versao="4.00">'
                 f"<tpAmb>{self.ambiente}</tpAmb><xServ>CONSULTAR</xServ><chNFe>{chave}</chNFe>"
                 "</consSitNFe></nfeDadosMsg></soap12:Body></soap12:Envelope>")
        cab = {"Content-Type": f'application/soap+xml; charset=utf-8; action="{_ACAO}"'}
        try:
            r = self.sessao.post(SVRS[self.ambiente], data=corpo.encode(), headers=cab, timeout=60)
        except Exception as e:  # rede, TLS
            raise ErroNfce(f"sem contato com a SVRS: {e}") from e
        if r.status_code in (403, 429, 503):
            raise Pausa(f"a SVRS recusou a consulta (HTTP {r.status_code})")
        return ler_resposta(r.content, chave)

    def achar(self, base: str, serie: str, numero: int) -> Resposta:
        """Procura o número na série: a chave verdadeira vem na rejeição 613/562 (ou é a própria, por acaso)."""
        return self.consultar(montar(base, serie, numero))

    def situacao(self, chave: str) -> Resposta:
        return self.consultar(chave)


def ler_resposta(conteudo: bytes, enviada: str) -> Resposta:
    texto = conteudo.decode("utf-8", "replace")
    cstat = re.findall(r"<cStat>(\d+)</cStat>", texto)
    motivo = re.search(r"<xMotivo>(.*?)</xMotivo>", texto, re.S)
    principal = cstat[0] if cstat else ""
    if principal == "656":
        raise Pausa("a SVRS respondeu 656 (consumo indevido): nova consulta em 1 hora")
    r = Resposta(principal, (motivo.group(1).strip() if motivo else "")[:200])
    if principal in AUTORIZADA | CANCELADA:
        r.chave = enviada
        prot = re.search(r"<nProt>(\d+)</nProt>", texto)
        receb = re.findall(r"<dhRecbto>([^<]+)</dhRecbto>", texto)
        r.protocolo = prot.group(1) if prot else ""
        r.recebimento = receb[-1] if len(receb) > 1 else (receb[0] if receb else "")
    else:
        devolvida = [c for c in re.findall(r"(?<!\d)(\d{44})(?!\d)", texto) if c != enviada]
        if devolvida and chave_valida(devolvida[0]) and devolvida[0][6:34] == enviada[6:34]:
            r.chave = devolvida[0]  # mesmo CNPJ, modelo, série e número
    return r


# ====================================================================== descoberta por série
@dataclass
class EstadoSerie:
    serie: str
    referencia: str
    maior_numero: int | None = None
    menor_consultado: int | None = None
    vagos: list[int] = field(default_factory=list)
    conhecidos: set[int] = field(default_factory=set)
    achadas: dict[int, str] = field(default_factory=dict)        # número -> chave, nesta rodada
    reaproveitadas: set[int] = field(default_factory=set)

    def para_portal(self) -> dict:
        return {"serie": self.serie, "maior_numero": self.maior_numero, "menor_consultado": self.menor_consultado,
                "vagos": sorted(set(self.vagos))}


def descobrir(cliente: ClienteSvrs, s: EstadoSerie, historico: int = 300, tolerancia: int = 5) -> None:
    """Atualiza `s` com as notas novas da série. Uma Pausa no meio deixa `s` com o progresso até ali."""
    ref = int(s.referencia[25:34])
    consultados: set[int] = set()
    vagos = set(s.vagos)
    antigos = set(s.vagos)

    def provar(numero: int) -> bool:
        r = cliente.achar(s.referencia, s.serie, numero)
        consultados.add(numero)
        if r.chave:
            s.achadas[numero] = r.chave
            s.conhecidos.add(numero)
            vagos.discard(numero)
            if numero in antigos:
                s.reaproveitadas.add(numero)  # o emissor usou um número que estava vago
            return True
        if r.cstat not in ("217", ""):
            log.info("   NFC-e série %s nº %d: resposta %s %s", s.serie, numero, r.cstat, r.motivo[:80])
        vagos.add(numero)
        return False

    try:
        if ref not in s.conhecidos:
            s.achadas[ref] = s.referencia
            s.conhecidos.add(ref)
        # 1. histórico para trás (só o que ainda não foi olhado)
        menor = s.menor_consultado or ref
        ate = max(1, ref - historico)
        for numero in range(menor - 1, ate - 1, -1):
            if numero not in s.conhecidos:
                provar(numero)
            s.menor_consultado = numero
        # 2. números vagos conferidos de novo
        for numero in sorted(antigos):
            if numero not in consultados and numero not in s.conhecidos:
                provar(numero)
        # 3. para a frente, do maior número conhecido
        numero = max(s.conhecidos | {s.maior_numero or 0}) + 1
        seguidos = 0
        while seguidos < tolerancia:
            seguidos = 0 if provar(numero) else seguidos + 1
            numero += 1
    finally:
        topo = max(s.conhecidos) if s.conhecidos else None
        s.maior_numero = max(filter(None, [s.maior_numero, topo]), default=None)
        base = min(s.conhecidos) if s.conhecidos else 0
        # vago é só o número sem nota no meio da faixa conhecida (depois do último é a numeração que ainda não chegou)
        s.vagos = sorted(n for n in vagos if base < n < (s.maior_numero or 0))


# ====================================================================== resultado
@dataclass
class NotaNfce:
    chave: str
    situacao: str = "autorizada"
    protocolo: str = ""
    autorizacao: str = ""
    emissao: str = ""
    valor: float | None = None
    consumidor_doc: str = ""
    consumidor_nome: str = ""
    pdf_sefaz: bool = False
    danfce: bool = False
    xml_importacao: str | None = None
    conferencia: str = ""
    documentos: bool = False
    reaproveitada: bool = False
    situacao_consultada: bool = False

    @property
    def numero(self) -> int:
        return int(self.chave[25:34])

    @property
    def serie(self) -> str:
        return self.chave[22:25]

    def para_portal(self) -> dict:
        d = {"chave": self.chave, "serie": self.serie, "numero": self.numero, "situacao": self.situacao,
             "protocolo": self.protocolo, "autorizacao": self.autorizacao or None, "emissao": self.emissao or None,
             "valor": self.valor, "consumidor_doc": self.consumidor_doc, "consumidor_nome": self.consumidor_nome,
             "pdf_sefaz": self.pdf_sefaz, "danfce": self.danfce, "reaproveitada": self.reaproveitada,
             "situacao_consultada": self.situacao_consultada, "documentos": self.documentos}
        if self.documentos:
            d.update(xml_importacao=self.xml_importacao, conferencia=self.conferencia)
        return d


def _data_iso(texto: str) -> str:
    """'12/11/2026 13:46:08' -> ISO com o fuso de Brasília; ISO passa como está."""
    if re.match(r"\d{4}-\d{2}-\d{2}T", texto or ""):
        return texto
    m = re.search(r"(\d{2})/(\d{2})/(\d{4})\s+(\d{2}):(\d{2}):?(\d{2})?", texto or "")
    if not m:
        return ""
    d, mes, a, h, mi, s = m.groups()
    return f"{a}-{mes}-{d}T{h}:{mi}:{s or '00'}-03:00"


def emissao_pela_chave(chave: str, autorizacao: str) -> str:
    """Sem o PDF, a emissão é a data da autorização (o mês está também na chave)."""
    return autorizacao or f"20{chave[2:4]}-{chave[4:6]}-01T12:00:00-03:00"


def pasta_da_nota(destino, nome: str, cnpj: str, codigo: str, emissao: str) -> Path:
    mes = (emissao or datetime.now(_FUSO).isoformat())[:7]
    return pasta_empresa(destino, nome, cnpj, codigo) / pasta_competencia(mes) / PASTA_EMITIDAS


def marcar_fora_da_sequencia(notas: list[NotaNfce]) -> None:
    """Número menor autorizado depois de um maior, na mesma série, nesta rodada: emitido fora da sequência."""
    por_serie: dict[str, list[NotaNfce]] = {}
    for n in notas:
        if n.autorizacao:
            por_serie.setdefault(n.serie, []).append(n)
    for lista in por_serie.values():
        lista.sort(key=lambda n: n.autorizacao)
        maior = 0
        for n in lista:
            if n.numero < maior:
                n.reaproveitada = True
            maior = max(maior, n.numero)


# ====================================================================== documentos (consulta pública)
def baixar_documentos(nota: NotaNfce, captcha, destino, empresa: dict, modelo: dict | None, sessao_web=None) -> str:
    """PDF da SEFAZ, DANFC-e de bobina e XML de importação de uma nota. Devolve o problema ("" = tudo certo)."""
    import nfce_rn_consulta as rn
    import nfce_xml_importacao as xi

    _, pdf, como = rn.abrir_por_chave(nota.chave, captcha, sessao=sessao_web, avisar=lambda t: log.info(t.strip()))
    if not pdf:
        return f"DANFE da nº {nota.numero} não baixado: {como}"
    dados = rn.ler_pdf(pdf)
    if dados.get("chave") != nota.chave:
        return f"o PDF da nº {nota.numero} veio com outra chave"
    nota.emissao = _data_iso(dados.get("emissao", "")) or nota.emissao
    nota.valor = dados.get("valor_nota") if dados.get("valor_nota") is not None else nota.valor
    dest = dados.get("destinatario") or {}
    nota.consumidor_doc = re.sub(r"\D", "", dest.get("cpf_cnpj") or "")
    nota.consumidor_nome = (dest.get("nome") or "")[:120]
    pasta = pasta_da_nota(destino, empresa["nome"], empresa["cnpj"], empresa.get("codigo") or "", nota.emissao)
    pasta.mkdir(parents=True, exist_ok=True)
    (pasta / f"{nota.chave}_sefaz.pdf").write_bytes(pdf)
    nota.pdf_sefaz = True
    try:
        (pasta / f"{nota.chave}_bobina.pdf").write_bytes(rn.danfce_bobina(dados))
        nota.danfce = True
    except Exception as e:  # biblioteca de PDF ausente ou dado inesperado: fica o PDF da SEFAZ
        log.warning("   DANFC-e da nº %d não montado: %s", nota.numero, e)
    nota.documentos = True
    nota.conferencia = "; ".join(dados.get("conferencia") or [])[:500]
    if modelo:
        xml, avisos = xi.montar_xml(dados, modelo)
        nota.xml_importacao = xml.decode("utf-8")
        if not nota.conferencia:
            (pasta / f"{nota.chave}-nfce.xml").write_bytes(xml)
        if avisos:
            log.info("   XML de importação da nº %d: %s", nota.numero, "; ".join(avisos))
    return ""


# ====================================================================== uma empresa
@dataclass
class ResultadoNfce:
    notas: dict[str, NotaNfce] = field(default_factory=dict)
    series: list[EstadoSerie] = field(default_factory=list)
    status: str = "ok"
    mensagem: str = ""
    espera_minutos: int = 0
    reconsultado: bool = False

    def para_portal(self) -> dict:
        return {"series": [s.para_portal() for s in self.series], "notas": [n.para_portal() for n in self.notas.values()],
                "status": self.status, "mensagem": self.mensagem[:500], "espera_minutos": self.espera_minutos,
                "reconsultado": self.reconsultado}


def monitorar(cliente: ClienteSvrs, empresa: dict, destino, opcoes: dict, captcha=None, sessao_web=None) -> ResultadoNfce:
    """Uma rodada da empresa: descoberta por série, situação e documentos. Nunca perde o que já achou: uma pausa
    da SVRS encerra a rodada com o progresso e marca a próxima consulta para depois da espera."""
    import nfce_xml_importacao as xi

    res = ResultadoNfce()
    conhecidos = empresa.get("conhecidos") or {}
    for s in empresa.get("series") or []:
        res.series.append(EstadoSerie(s["serie"], s["chave_referencia"], s.get("maior_numero"), s.get("menor_consultado"),
                                      list(s.get("vagos") or []), set(int(n) for n in conhecidos.get(s["serie"], []))))
    partes: list[str] = []
    try:
        for s in res.series:
            descobrir(cliente, s, int(opcoes.get("historico", 300)), int(opcoes.get("tolerancia", 5)))
        novas = [(numero, chave) for s in res.series for numero, chave in s.achadas.items()]
        for _, chave in novas:
            res.notas[chave] = NotaNfce(chave)
        # situação: as novas e as que o banco pediu (reconsulta do cliente ou notas recentes)
        pedidas = [d["chave"] for d in (empresa.get("situacao") or []) if d.get("chave") not in res.notas]
        for chave in [c for _, c in novas] + pedidas:
            r = cliente.situacao(chave)
            nota = res.notas.setdefault(chave, NotaNfce(chave))
            if r.cstat in AUTORIZADA | CANCELADA:
                nota.situacao = "cancelada" if r.cstat in CANCELADA else "autorizada"
                nota.protocolo, nota.autorizacao = r.protocolo, r.recebimento
                nota.emissao = nota.emissao or emissao_pela_chave(chave, r.recebimento)
                nota.situacao_consultada = True
        res.reconsultado = bool(empresa.get("reconsultar"))
        marcar_fora_da_sequencia(list(res.notas.values()))
        for s in res.series:
            for numero in s.reaproveitadas:
                if s.achadas.get(numero) in res.notas:
                    res.notas[s.achadas[numero]].reaproveitada = True
    except Pausa as e:
        partes.append(f"parou: {e}")
        if e.esperar:
            res.status, res.espera_minutos = "erro", 61
        else:
            res.espera_minutos = 15  # limite da rodada: continua logo
    partes.insert(0, f"{sum(len(s.achadas) for s in res.series)} NFC-e nova(s)")

    # documentos: as novas autorizadas e as que esperam (PDF ainda não baixado ou leitura pedida)
    if empresa.get("danfe", True):
        if not captcha:
            partes.append("DANFE não baixado: falta a chave do 2Captcha no config.json do robô")
        else:
            modelo = None
            if empresa.get("xml_referencia"):
                try:
                    modelo = xi.modelo_emitente(empresa["xml_referencia"].encode("utf-8"))
                except Exception as e:
                    partes.append(f"XML de referência inválido ({e}); o XML de importação não foi montado")
            fila = [c for c, n in res.notas.items() if n.situacao == "autorizada"]
            fila += [d["chave"] for d in (empresa.get("documentos") or []) if d["chave"] not in fila]
            feitas, problemas = 0, []
            for chave in fila[: int(opcoes.get("documentos_por_rodada", 30))]:
                nota = res.notas.setdefault(chave, NotaNfce(chave))
                try:
                    problema = baixar_documentos(nota, captcha, destino, empresa, modelo, sessao_web)
                except Exception as e:  # rede, 2Captcha: fica para a próxima rodada
                    problema = f"nº {nota.numero}: {e}"
                if problema:
                    problemas.append(problema)
                else:
                    feitas += 1
            if feitas:
                partes.append(f"{feitas} DANFE(s) baixado(s)")
            if problemas:
                partes.append(f"{len(problemas)} sem DANFE ({problemas[0]})")
            restantes = len(fila) - min(len(fila), int(opcoes.get("documentos_por_rodada", 30)))
            if restantes:
                partes.append(f"{restantes} DANFE(s) na próxima rodada")
                res.espera_minutos = res.espera_minutos or 15
    vagos = sum(len(s.vagos) for s in res.series)
    if vagos:
        partes.append(f"{vagos} número(s) vago(s)")
    res.mensagem = ", ".join(partes)
    return res
