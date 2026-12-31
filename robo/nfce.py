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

import hashlib
import logging
import random
import re
import time
from collections.abc import Collection
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone

from armazenamento import (
    ContextoArmazenamento, abrir_empresa, arquivo_validado, criar_subpasta_validada,
    pasta_da_competencia, publicar_arquivo,
)

log = logging.getLogger("robo_xml")

# Consulta de protocolo da NFC-e na SVRS (autoriza a NFC-e do RN e de outras UFs)
SVRS = {"1": "https://nfce.svrs.rs.gov.br/ws/NfeConsulta/NfeConsulta4.asmx",
        "2": "https://nfce-homologacao.svrs.rs.gov.br/ws/NfeConsulta/NfeConsulta4.asmx"}
_ACAO = "http://www.portalfiscal.inf.br/nfe/wsdl/NFeConsultaProtocolo4/nfeConsultaNF"
UFS_ATENDIDAS = {"24": "RN"}  # descoberta pela SVRS e documentos pela consulta pública já testados
PASTA_EMITIDAS = "NFC-e Emitidas"
FILA_DO_BANCO = 30  # quantos documentos o banco oferece por rodada
LISTA_DO_BANCO = 500  # quantas notas o banco pede para conferir por rodada
AUTORIZADA = {"100", "150"}
CANCELADA = {"101", "151", "155"}
EXISTE_COM_OUTRA_CHAVE = {"613", "562"}
SEM_NOTA = {"217", *EXISTE_COM_OUTRA_CHAVE}  # 217: não consta; 613/562: existe com outra chave (sem a chave legível, o número fica vago e é reconsultado)
TRANSITORIAS = {"", "108", "109", "999"}  # vazia/ilegível (5xx, HTML, SOAP fault), serviço paralisado, 999 "erro não catalogado": falha do serviço, não da chave
RECUSA_DA_CHAVE = {"236", "526", "731"}  # dígito verificador; chave antiga: é daquela chave, com certeza
_FUSO = timezone(timedelta(hours=-3))


class ErroNfce(Exception):
    pass


class ReservaNfcePerdida(RuntimeError):
    """A tentativa perdeu a autorização para publicar."""


class Pausa(ErroNfce):
    """A SVRS pediu para parar (656) ou recusou a conexão; ou a rodada chegou ao limite de consultas."""

    def __init__(self, motivo: str, esperar: bool = True):
        super().__init__(motivo)
        self.esperar = esperar


class Inconclusiva(Pausa):
    """A SVRS não respondeu a pergunta (serviço paralisado, resposta vazia ou inesperada). Nada é marcado e o cursor não
    avança: a rodada para e a mesma consulta é refeita na próxima, em vez de dar o número por vago ou a nota por vista."""

    def __init__(self, motivo: str):
        super().__init__(motivo, esperar=True)


VAZIOS_ENTRE_REFERENCIAS = 2000  # números seguidos sem nota, abaixo de uma referência nova, antes de desistir do intervalo
SALTO_MINIMO = 100  # mais números seguidos sem nota do que isto é salto da numeração (PO-78-37); até aqui pode ser contingência
LIMITE_INCONCLUSIVAS = 3  # respostas inconclusivas SEGUIDAS (de números ou chaves diferentes) = serviço fora do ar


def servico_responde(cliente) -> bool:
    """Repete a última consulta que a SVRS respondeu nesta rodada; sem nenhuma, usa a nota de referência, que é conhecida.
    Qualquer resposta que não seja falha do serviço serve."""
    return cliente.situacao(cliente.ultima_respondida or cliente.referencia).cstat not in TRANSITORIAS


def resposta_boa(r) -> bool:
    """Diz algo sobre uma nota: a situação dela, a chave verdadeira ou que ela não consta."""
    return bool(r.chave) or r.cstat in SEM_NOTA


def _recusa_geral(cliente, cstat: str) -> bool:
    """A recusa de código desconhecido vem também para chaves que a SVRS sabe responder? Uma que já respondeu nesta rodada decide sozinha; sem
    nenhuma, até três notas conhecidas da empresa, porque a de referência pode ser antiga ou recusada pelo mesmo motivo."""
    recusas = cliente.recusas_seguidas | {cstat: cliente.recusas_seguidas.get(cstat, 0) + 1}
    provas = [cliente.ultima_boa] if cliente.ultima_boa else list(dict.fromkeys(filter(None, (cliente.referencia, *cliente.conhecidas))))[:3]
    geral = False
    if recusas[cstat] & (recusas[cstat] + 1) == 0:  # na 1ª, 3ª, 7ª, 15ª... em seguida: a SVRS limita quantas vezes a mesma chave é consultada
        geral = bool(provas) and not any(resposta_boa(p) or p.cstat in RECUSA_DA_CHAVE for p in map(cliente.situacao, provas))
    cliente.recusas_seguidas = recusas  # a resposta da prova não encerra a sequência
    return geral


def exigir_conclusiva(r, o_que: str, cliente) -> bool:
    """True quando a resposta é inconclusiva e a consulta deve ser PULADA; zera a contagem quando a SVRS responde de verdade.
    Só falha TRANSITÓRIA do serviço (vazio, 108, 109, 999) conta. Uma rejeição fixa da chave (DV, chave antiga) é resposta da SEFAZ
    sobre aquela chave; a que vem também para uma chave boa é do serviço, e para a rodada (`Inconclusiva`). Um número ou uma chave isolada que a SVRS nunca responde é pulado, para não travar
    a empresa; `LIMITE_INCONCLUSIVAS` seguidas indicam serviço fora do ar e param a rodada (`Inconclusiva`)."""
    if r.chave or r.cstat not in TRANSITORIAS:
        if not resposta_boa(r) and r.cstat not in RECUSA_DA_CHAVE and _recusa_geral(cliente, r.cstat):  # como o 286, do certificado
            log.warning("   a SVRS respondeu cStat %s %s a %s", r.cstat, r.motivo[:80], o_que)
            raise Inconclusiva(f"a SVRS recusou as consultas ({(r.motivo or '').strip(' .')[:80] or 'sem motivo'}); a consulta recomeça deste ponto")
        cliente.inconclusivas = 0
        return False
    cliente.inconclusivas = cliente.inconclusivas + 1
    if cliente.inconclusivas == LIMITE_INCONCLUSIVAS - 1 and cliente.referencia:
        # a última consulta antes de parar é uma que a SVRS sabe responder: se vem resposta, o problema é só destes números, que
        # ficam registrados; se não, é o serviço. A cota até parar continua a mesma
        cliente.inconclusivas = 0 if servico_responde(cliente) else LIMITE_INCONCLUSIVAS
    if cliente.inconclusivas >= LIMITE_INCONCLUSIVAS:
        # a mensagem vai para a tela: só o nome da resposta, sem o código (o código fica no log)
        log.warning("   a SVRS respondeu cStat %s %s a %s", r.cstat or "vazio", r.motivo[:80], o_que)
        nome = (r.motivo or "").strip(" .")[:80] or "sem resposta"
        raise Inconclusiva(f"a SVRS não respondeu {o_que} em {LIMITE_INCONCLUSIVAS} consultas seguidas ({nome}); "
                           "nada foi dado como inexistente e a consulta recomeça deste ponto")
    return True


def confirmar_fim(cliente) -> None:
    """A rodada acabou com a SVRS em silêncio: antes de dar por concluída, confere se o serviço está no ar. Se não está, a
    rodada termina como falha e volta em uma hora, em vez de esperar o dia seguinte."""
    if cliente.inconclusivas and cliente.referencia and not servico_responde(cliente):
        raise Inconclusiva("a SVRS parou de responder no fim da consulta; a consulta recomeça deste ponto")


def janela_rodizio(fila: list, limite: int, passo: int | None = None) -> list:
    """Os `limite` itens da fila desta rodada. Cada rodada sorteia, de forma estável para a rodada, um subconjunto diferente
    (ordem por hash do item com o número da rodada): um item que falha não prende os demais, não depende de a fila crescer
    ou encolher entre rodadas nem de a rodada pular números. `passo` fixa a rodada (testes); o padrão vem do relógio."""
    if limite <= 0 or not fila:
        return []
    if len(fila) <= limite:
        return list(fila)
    rodada = int(time.time() // 900) if passo is None else passo
    ordem = sorted(range(len(fila)), key=lambda i: hashlib.sha256(f"{rodada}:{fila[i]!r}".encode()).digest())
    return [fila[i] for i in ordem[:limite]]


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

    ENDERECOS = SVRS  # NF-e (55) usa os endereços da SVRS NF-e (nfe_emitidas.SVRS_NFE)
    SERVICO = "a SVRS"

    def __init__(self, sessao, ambiente: str = "1", intervalo: float = 2.0, limite: int = 150, dormir=time.sleep):
        self.sessao = sessao
        self.ambiente = ambiente
        self.intervalo = intervalo
        self.limite = limite
        self.dormir = dormir
        self.consultas = 0
        self.inconclusivas = 0  # respostas inconclusivas seguidas (ver exigir_conclusiva)
        self.referencia = ""  # nota conhecida da empresa, para saber se o serviço está no ar (ver servico_responde)
        self.ultima_respondida = ""
        self.ultima_boa = ""  # a última chave com `resposta_boa`
        self.conhecidas: Collection[str] = ()  # outras notas da empresa, para a prova de _recusa_geral
        self.recusas_seguidas: dict[str, int] = {}  # quantas vezes cada código veio sem uma `resposta_boa` no meio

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
            r = self.sessao.post(self.ENDERECOS[self.ambiente], data=corpo.encode(), headers=cab, timeout=60)
        except Exception as e:  # rede, TLS
            raise ErroNfce(f"sem contato com {self.SERVICO}: {e}") from e
        if r.status_code in (403, 429, 503):
            raise Pausa(f"{self.SERVICO} recusou a consulta (HTTP {r.status_code})")
        resposta = ler_resposta(r.content, chave)
        if resposta.chave or resposta.cstat not in TRANSITORIAS:
            self.ultima_respondida = chave
        if resposta_boa(resposta):
            self.ultima_boa, self.recusas_seguidas = chave, {}
        return resposta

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
    vagos_estado: dict = field(default_factory=dict)  # "número" -> {"visto", "ultima", "encerrado"} (datas AAAA-MM-DD, Fortaleza)

    mes_anterior: bool | None = None
    consultados: set[int] = field(default_factory=set)  # nesta rodada

    def para_portal(self) -> dict:
        return {"serie": self.serie, "maior_numero": self.maior_numero, "menor_consultado": self.menor_consultado,
                "vagos": sorted(set(self.vagos)), "vagos_estado": self.vagos_estado}


def hoje_fortaleza() -> date:
    return datetime.now(_FUSO).date()


def prazo_do_vago(visto: date) -> date:
    """Última data em que o número vago é reconsultado (PO-78-17): o fim da competência em que foi visto. Visto nos dias
    29, 30 ou 31, a última consulta é no dia 2 do mês seguinte, mesmo que não seja dia útil."""
    primeiro_do_proximo = (visto.replace(day=1) + timedelta(days=32)).replace(day=1)
    ultimo_dia = primeiro_do_proximo - timedelta(days=1)
    return primeiro_do_proximo + timedelta(days=1) if visto.day >= 29 or visto == ultimo_dia else ultimo_dia


def prazo_sem_resposta(visto: date) -> date:
    """Número que a SEFAZ nunca respondeu (999 e afins): a última consulta é no dia 2 do mês seguinte (PO-78-17). Depois
    fica 'sem resposta', à vista no portal; nunca é dado como inutilizado."""
    return (visto.replace(day=1) + timedelta(days=32)).replace(day=2)


def historico_terminou(s: EstadoSerie, historico: int) -> bool:
    """A busca para trás acabou: chegou ao nº 1, achou nota do mês anterior ou passou por `historico` números seguidos
    sem nenhuma nota (a numeração da série começa ali). Banco antigo, que não informa o mês: só a janela inicial."""
    ref = int(s.referencia[25:34])
    menor = s.menor_consultado or ref
    if menor <= 1:
        return True
    if menor > max(1, ref - historico):
        return False
    return s.mes_anterior is not False or min(s.conhecidos | {ref}) - menor >= historico


def _data(texto) -> date | None:
    try:
        return date.fromisoformat(str(texto))
    except (TypeError, ValueError):
        return None


def marcar_saltos(s: EstadoSerie, hoje: date) -> None:
    """PO-78-37: número pulado em um salto da numeração é consultado uma vez só; o portal avisa e o cliente confirma que
    está ciente. Sem resposta da SEFAZ, ou ainda não consultado, não conta como consultado; e o número que a SEFAZ diz
    existir, sem informar a chave, continua na reconsulta diária. Se aparecer uma nota no meio e o trecho deixar de ser um
    salto, os números voltam à reconsulta diária. Abaixo da menor nota ainda não há salto: a busca para trás não terminou."""
    menor = min(s.conhecidos, default=0)
    trecho: list[int] = []
    for n in [*sorted(s.vagos), None]:
        if trecho and n != trecho[-1] + 1:
            for v in trecho:
                e = s.vagos_estado[str(v)]
                if len(trecho) <= SALTO_MINIMO:
                    if e.pop("salto", None):
                        e["visto"] = hoje.isoformat()
                elif trecho[0] > menor and e.get("ultima") and not (e.get("inconclusiva") or e.get("novo") or e.get("existe")):
                    s.vagos_estado[str(v)] = {"salto": True}
            trecho = []
        if n is not None:
            trecho.append(n)


def vagos_a_reconsultar(s: EstadoSerie, hoje: date) -> list[int]:
    """Vagos pendentes: uma reconsulta por dia, só até o prazo (número de um salto não é reconsultado). Vago sem registro (anterior a esta regra) começa hoje."""
    saida = []
    for n in sorted(set(s.vagos)):
        e = s.vagos_estado.get(str(n)) or {}
        visto = _data(e.get("visto")) or hoje
        ultima = _data(e.get("ultima"))
        if e.get("salto"):
            continue
        if e.get("novo"):  # ainda sem a primeira consulta: o prazo é o da reconsulta
            saida.append(n)
            continue
        if e.get("inconclusiva"):
            if hoje <= prazo_sem_resposta(visto):
                saida.append(n)
            continue
        if e.get("encerrado") or hoje > prazo_do_vago(visto):
            continue
        if ultima is None or ultima < hoje:
            saida.append(n)
    return saida


def competencia_mais_antiga(hoje: date) -> str:
    """AAMM da competência mais antiga que a busca alcança: a atual e as duas anteriores (PO-78-19)."""
    meses = hoje.year * 12 + hoje.month - 1 - 2
    return f"{meses // 12 % 100:02d}{meses % 12 + 1:02d}"


def reabrir_vizinhos(s: EstadoSerie, numero: int, tolerancia: int, hoje: date) -> None:
    """Nota achada dentro de um salto: as vizinhas podem ter chegado depois da consulta única delas. O registro fica para a
    rodada seguinte, se esta for interrompida."""
    for n in range(numero - tolerancia, numero + tolerancia + 1):
        if s.vagos_estado.get(str(n), {}).get("salto"):
            s.vagos_estado[str(n)] = {"visto": hoje.isoformat(), "novo": True}


def intervalo_abaixo_da_referencia(s: EstadoSerie, minimo: int) -> list[int]:
    """Números entre a referência e a nota conhecida mais antiga que nunca foram olhados (não são nota nem vago): sobram
    quando a referência é trocada depois de um salto da numeração. Devolve o próximo intervalo, de cima para baixo, com no
    máximo VAZIOS_ENTRE_REFERENCIAS números. Desiste depois de tantos números seguidos sem nota (o portal mostra o que
    sobrou como não procurado) ou numa nota anterior ao teto de competências ("antiga"). Lacuna de até `minimo` números é ignorada."""
    if not s.conhecidos:
        return []
    piso, vagos = min(s.conhecidos), set(s.vagos)
    nota = n = int(s.referencia[25:34])
    achado: list[int] = []
    while n > piso and nota - n <= VAZIOS_ENTRE_REFERENCIAS and len(achado) < VAZIOS_ENTRE_REFERENCIAS:
        n -= 1
        if n not in s.conhecidos and n not in vagos:
            achado.append(n)
            continue
        if len(achado) > minimo:
            break
        achado = []
        if s.vagos_estado.get(str(n), {}).get("antiga"):
            return []
        if n in s.conhecidos:
            nota = n
        elif s.vagos_estado.get(str(n), {}).get("novo"):
            return []  # o intervalo anterior ainda está sendo procurado
    return achado if len(achado) > minimo else []


def descobrir(cliente: ClienteSvrs, s: EstadoSerie, historico: int = 300, tolerancia: int = 5, hoje: date | None = None,
              *, etapas: tuple[str, ...] = ("novas", "vagos", "ampliar")) -> None:
    """Atualiza `s` com as notas novas da série. Uma Pausa no meio deixa `s` com o progresso até ali.
    Etapas: "novas" (janela inicial e numeração nova), "vagos" (reconsultas) e "ampliar" (mais uma janela para trás)."""
    ref = int(s.referencia[25:34])
    hoje = hoje or hoje_fortaleza()
    if "novas" in etapas:
        s.consultados = set()
    consultados = s.consultados
    estado = s.vagos_estado
    vagos = set(s.vagos)
    antigos = set(s.vagos)

    def registrar_intervalo(minimo: int) -> bool:
        """Entra como vagos por consultar, que já têm cota, prazo e registro entre rodadas; sem nota, são números pulados."""
        s.vagos = sorted(vagos)
        entre = intervalo_abaixo_da_referencia(s, minimo)
        n = ref
        if ref_nova:  # nota informada dentro de um salto: os números dele abaixo dela são consultados de novo
            while n - 1 in vagos:  # sem parar no que não teve resposta
                n -= 1
            entre = [*entre, *(v for v in range(n, ref) if estado.get(str(v), {}).get("salto"))]
        vagos.update(entre)
        s.vagos = sorted(vagos)
        for n in entre:
            estado[str(n)] = {"visto": hoje.isoformat(), "novo": True}
        return bool(entre)

    provisorios: list[tuple[int, bool, dict | None]] = []  # números pulados por resposta inconclusiva (desfeitos se o serviço caiu)
    menor_seguro: list[int | None] = []

    def desfazer_provisorios():
        for n, era_vago, antes in reversed(provisorios):
            if not era_vago:
                vagos.discard(n)
            if antes is None:
                estado.pop(str(n), None)
            else:
                estado[str(n)] = antes
        if menor_seguro:
            s.menor_consultado = menor_seguro[0]
        provisorios.clear()

    def provar(numero: int) -> bool:
        r = cliente.achar(s.referencia, s.serie, numero)
        consultados.add(numero)
        if r.chave:
            cliente.inconclusivas = 0
            provisorios.clear()
            menor_seguro.clear()
            s.achadas[numero] = r.chave
            s.conhecidos.add(numero)
            vagos.discard(numero)
            reabrir_vizinhos(s, numero, tolerancia, hoje)
            nunca_consultado = (estado.pop(str(numero), None) or {}).get("novo")
            if nunca_consultado and r.chave[2:6] < competencia_mais_antiga(hoje):
                estado[str(numero)] = {"antiga": True}  # daqui para baixo a busca do intervalo não continua
                vagos.difference_update([n for n in vagos if n < numero and estado.get(str(n), {}).get("novo")])
            if numero in antigos and not nunca_consultado:
                s.reaproveitadas.add(numero)  # o emissor usou um número que estava vago
            return True
        try:
            inconclusiva = exigir_conclusiva(r, f"se o número {numero} da série {s.serie} existe", cliente)
        except Inconclusiva:
            desfazer_provisorios()
            raise
        if inconclusiva:
            if not provisorios:
                menor_seguro[:] = [s.menor_consultado]
            provisorios.append((numero, numero in vagos, dict(estado[str(numero)]) if str(numero) in estado else None))
        if not cliente.inconclusivas:  # a SVRS respondeu (este número ou a referência): o que foi pulado está confirmado
            provisorios.clear()
            menor_seguro.clear()
        if r.cstat != "217":
            log.info("   NFC-e série %s nº %d: resposta %s %s", s.serie, numero, r.cstat, r.motivo[:80])
        vagos.add(numero)
        e = estado.setdefault(str(numero), {"visto": hoje.isoformat()})
        e.pop("novo", None)
        if e.pop("salto", None):
            e["visto"] = hoje.isoformat()
        if inconclusiva:
            e["inconclusiva"] = True
            e.pop("encerrado", None)
        else:
            e.pop("inconclusiva", None)
            e.pop("existe", None)
            if r.cstat in EXISTE_COM_OUTRA_CHAVE:  # e a chave não veio na resposta
                e["existe"] = True
            e["ultima"] = hoje.isoformat()  # resposta de verdade: só volta amanhã. Inconclusiva: volta já na próxima rodada
        return False

    try:
        ref_nova = ref not in s.conhecidos or ref in vagos  # "em vagos": o portal já gravou a nota do XML enviado
        if "novas" in etapas:
            # antes de qualquer consulta: uma pausa não pode apagar o aviso de que a referência é nova
            registrar_intervalo(0 if ref_nova or ref > (s.maior_numero or ref) else tolerancia)
        if ref_nova:
            s.achadas[ref] = s.referencia
            s.conhecidos.add(ref)
            vagos.discard(ref)
            estado.pop(str(ref), None)
            reabrir_vizinhos(s, ref, tolerancia, hoje)

        def para_tras(inicio: int, fim: int):
            for numero in range(inicio, fim - 1, -1):
                if numero not in s.conhecidos:
                    provar(numero)
                s.menor_consultado = numero
                if numero in s.achadas and s.achadas[numero][2:6] < s.referencia[2:6]:
                    s.mes_anterior = True

        if "novas" in etapas:
            menor = s.menor_consultado or ref
            if ref < menor or (ref_nova and ref < (s.maior_numero or 0)):
                # referência informada abaixo de um salto: a busca recomeça nela, sem percorrer o salto
                numero, seguidos, seguinte = ref + 1, 0, min((n for n in s.conhecidos if n > ref), default=0)
                while seguidos < tolerancia and numero < seguinte:
                    seguidos = 0 if provar(numero) else seguidos + 1
                    numero += 1
                s.menor_consultado = menor = min(menor, ref)
            # 1. histórico para trás (só o que ainda não foi olhado)
            para_tras(menor - 1, max(1, ref - historico))
            # 2. para a frente, do maior número conhecido (as notas novas vêm antes de qualquer reconsulta, para a cota
            #    de consultas da rodada não acabar em número vago)
            numero = max(s.conhecidos | {s.maior_numero or 0}) + 1
            seguidos = 0
            while seguidos < tolerancia:
                seguidos = 0 if provar(numero) else seguidos + 1
                numero += 1
        if "vagos" in etapas:
            # 3. números vagos pendentes de reconsulta (uma vez por dia, até o prazo). Os que a SEFAZ nunca respondeu vão
            #    no fim e em rodízio, menos do que o bastante para parecer serviço fora do ar
            mudos_da_rodada: list[int] | None = None
            def ha_novos() -> bool:  # vizinhas de uma nota achada agora dentro de um salto
                return any(e.get("novo") and int(n) in vagos and int(n) not in consultados | s.conhecidos for n, e in estado.items())
            while mudos_da_rodada is None or registrar_intervalo(tolerancia) or ha_novos():
                s.vagos = sorted(vagos)
                fila = [n for n in vagos_a_reconsultar(s, hoje) if n not in consultados and n not in s.conhecidos]
                mudos = [n for n in fila if estado.get(str(n), {}).get("inconclusiva")]
                if mudos_da_rodada is None:
                    mudos_da_rodada = janela_rodizio(mudos, LIMITE_INCONCLUSIVAS - 1)
                novos = [n for n in reversed(fila) if estado.get(str(n), {}).get("novo")]  # de cima para baixo
                for numero in [n for n in fila if n not in set(mudos) | set(novos)] + novos:
                    if numero in vagos:
                        provar(numero)
            for numero in mudos_da_rodada:
                provar(numero)
        # 4. quem limita o trabalho da rodada é a cota do cliente (Pausa), não o tamanho da competência
        while "ampliar" in etapas and not historico_terminou(s, historico):
            menor = s.menor_consultado or ref
            para_tras(menor - 1, max(1, menor - historico))
    finally:
        topo = max(s.conhecidos) if s.conhecidos else None
        s.maior_numero = max(filter(None, [s.maior_numero, topo]), default=None)
        base = min(s.conhecidos) if s.conhecidos else 0
        # Vago é só o número sem nota no meio da faixa conhecida (depois do último é a numeração que ainda não chegou;
        # antes da nota mais antiga é numeração anterior à série). Enquanto o histórico não terminou, a nota de baixo
        # ainda pode aparecer: o número abaixo da menor nota achada até agora fica guardado, senão uma pausa o perderia.
        historico_completo = historico_terminou(s, historico)
        s.vagos = sorted(n for n in vagos - s.conhecidos  # a nota do XML enviado já está gravada
                         if (not historico_completo or n > base or estado.get(str(n), {}).get("inconclusiva"))
                         and n < (s.maior_numero or 0))
        for chave_n in list(estado):
            if int(chave_n) not in s.vagos and not estado[chave_n].get("antiga"):
                del estado[chave_n]
        for n in s.vagos:
            e = estado.setdefault(str(n), {"visto": hoje.isoformat()})
            visto = _data(e.get("visto")) or hoje
            if not (e.get("inconclusiva") or e.get("novo") or e.get("salto")) and hoje > prazo_do_vago(visto):
                e["encerrado"] = True
        marcar_saltos(s, hoje)


def descobrir_series(cliente: ClienteSvrs, series: list[EstadoSerie], historico: int, tolerancia: int) -> None:
    """Primeiro as notas novas de todas as séries; depois as reconsultas; por último a busca para trás, começando pela
    série menos adiantada (uma série com muitos números não gasta sozinha a cota das outras). Na primeira busca da empresa, "novas" já
    percorre os números anteriores à nota de referência, série por série: uma série pequena pode levar algumas rodadas para aparecer."""
    for etapa in ("novas", "vagos", "ampliar"):
        ordem = series if etapa != "ampliar" else sorted(
            series, key=lambda s: int(s.referencia[25:34]) - (s.menor_consultado or 0))
        for s in ordem:
            descobrir(cliente, s, historico, tolerancia, etapas=(etapa,))


def procurar_pedidas(cliente: ClienteSvrs, series: list[EstadoSerie], buscas: list[dict], respostas: list[dict], tolerancia: int = 5):
    """As notas que o escritório mandou procurar pelo número (PO-78-47). Devolve, uma a uma, as chaves achadas; o que não achou vai para
    `respostas`. A nota fora da faixa já percorrida da série não entra em `s`: ela não diz onde a numeração começa nem onde termina."""
    por_serie = {s.serie: s for s in series}
    for b in buscas:
        serie, numero = b["serie"], int(b["numero"])
        s = por_serie.get(serie)
        r = cliente.achar((s or series[0]).referencia, serie, numero)
        inconclusiva = exigir_conclusiva(r, f"se o número {numero} da série {serie} existe", cliente)
        if r.chave:
            if s and s.maior_numero and (s.menor_consultado or int(s.referencia[25:34])) <= numero <= s.maior_numero:
                s.achadas[numero] = r.chave
                s.conhecidos.add(numero)
                if numero in s.vagos and not s.vagos_estado.get(str(numero), {}).get("novo"):
                    s.reaproveitadas.add(numero)
                s.vagos = [n for n in s.vagos if n != numero]
                s.vagos_estado.pop(str(numero), None)
                reabrir_vizinhos(s, numero, tolerancia, hoje_fortaleza())
            yield r.chave
        elif inconclusiva:
            respostas.append({"id": b["id"], "desfecho": "inconclusiva", "motivo": f"{r.cstat} {r.motivo}".strip()})
        else:
            desfecho = "sem_chave" if r.cstat in EXISTE_COM_OUTRA_CHAVE else "nao_existe" if r.cstat in SEM_NOTA else "recusada"
            respostas.append({"id": b["id"], "desfecho": desfecho, "motivo": f"{r.cstat} {r.motivo}".strip()})


def encerrar_reconsulta(res, pedidas: dict[str, bool], sem_resposta: set[str], partes: list[str]) -> None:
    """O pedido "Reconsultar" só termina quando a SEFAZ respondeu sobre todas as notas. As que ficaram sem resposta voltam na
    próxima consulta da empresa, e o banco encerra o pedido na terceira vez, como na busca de nota."""
    if len(pedidas) >= LISTA_DO_BANCO:  # lista cheia: o banco pode ter mais
        res.espera_minutos = 15
        return
    faltam = sum(not pendente and chave in sem_resposta for chave, pendente in pedidas.items())
    res.reconsultado, res.espera_minutos = not faltam, 0
    if faltam:
        partes.append(f"reconsulta: a SEFAZ não respondeu sobre {faltam} nota(s), que continuam com a situação anterior")


def sem_as_da_queda(res) -> list[dict]:
    """O serviço caiu nesta rodada: a busca sem resposta não gasta tentativa."""
    return [b for b in res.buscas if res.status != "erro" or b["desfecho"] != "inconclusiva"]


# ====================================================================== resultado
@dataclass
class NotaNfce:
    chave: str
    situacao: str = "pendente"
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


def marcar_fora_da_sequencia(notas: list[NotaNfce], series: list[EstadoSerie] = ()) -> None:
    """Número menor autorizado depois de um maior, na mesma série, nesta rodada: emitido fora da sequência. A nota procurada pelo número
    que está fora da faixa da série não serve de comparação."""
    conhecidos = {s.serie: s.conhecidos for s in series}
    por_serie: dict[str, list[NotaNfce]] = {}
    for n in notas:
        if n.autorizacao and n.numero in conhecidos.get(n.serie, (n.numero,)):
            por_serie.setdefault(n.serie, []).append(n)
    for lista in por_serie.values():
        lista.sort(key=lambda n: (n.autorizacao, n.numero))
        maior = 0
        for n in lista:
            if n.numero < maior:
                n.reaproveitada = True
            maior = max(maior, n.numero)


# ====================================================================== documentos (consulta pública)
def baixar_documentos(nota: NotaNfce, captcha, destino, contexto: ContextoArmazenamento, modelo: dict | None,
                       sessao_web=None, *, confirmar_reserva=None) -> str:
    """PDF da SEFAZ, DANFC-e de bobina e XML de importação de uma nota. Devolve o problema ("" = tudo certo)."""
    import nfce_rn_consulta as rn
    import nfce_xml_importacao as xi

    if nota.chave[6:20] != contexto.documento:
        return f"A NFC-e nº {nota.numero} pertence a outro CNPJ"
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
    bobina = None
    try:
        bobina = rn.danfce_bobina(dados)
    except Exception as e:  # biblioteca de PDF ausente ou dado inesperado: fica o PDF da SEFAZ
        log.warning("   DANFC-e da nº %d não montado: %s", nota.numero, e)
    conferencia = "; ".join(dados.get("conferencia") or [])[:500]
    xml = None
    if modelo:
        xml, avisos = xi.montar_xml(dados, modelo)
        if avisos:
            log.info("   XML de importação da nº %d: %s", nota.numero, "; ".join(avisos))
    mes = nota.emissao[:7] or f"20{nota.chave[2:4]}-{nota.chave[4:6]}"
    if confirmar_reserva is not None:
        confirmar_reserva()
    with abrir_empresa(destino, contexto) as empresa:
        pasta = criar_subpasta_validada(pasta_da_competencia(empresa, mes), PASTA_EMITIDAS)
        publicar_arquivo(arquivo_validado(pasta, f"{nota.chave}_sefaz.pdf"), lambda tmp: tmp.write_bytes(pdf))
        if bobina:
            publicar_arquivo(arquivo_validado(pasta, f"{nota.chave}_bobina.pdf"), lambda tmp: tmp.write_bytes(bobina))
        if xml and not conferencia:
            publicar_arquivo(arquivo_validado(pasta, f"{nota.chave}-nfce.xml"), lambda tmp: tmp.write_bytes(xml))
    nota.pdf_sefaz = True
    nota.danfce = bool(bobina)
    nota.documentos = True
    nota.conferencia = conferencia
    nota.xml_importacao = xml.decode("utf-8") if xml else None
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
    buscas: list[dict] = field(default_factory=list)  # as que não acharam a nota

    def para_portal(self) -> dict:
        return {"series": [s.para_portal() for s in self.series], "notas": [n.para_portal() for n in self.notas.values()],
                "buscas": self.buscas,
                "status": self.status, "mensagem": self.mensagem[:500], "espera_minutos": self.espera_minutos,
                "reconsultado": self.reconsultado}


def monitorar(cliente: ClienteSvrs, empresa: dict, destino, opcoes: dict, captcha=None, sessao_web=None, *,
              confirmar_reserva=None) -> ResultadoNfce:
    """Uma rodada da empresa: descoberta por série, situação e documentos. Nunca perde o que já achou: uma pausa
    da SVRS encerra a rodada com o progresso e marca a próxima consulta para depois da espera."""
    import nfce_xml_importacao as xi

    res = ResultadoNfce()
    conhecidos = empresa.get("conhecidos") or {}
    for s in empresa.get("series") or []:
        res.series.append(EstadoSerie(s["serie"], s["chave_referencia"], s.get("maior_numero"), s.get("menor_consultado"),
                                      list(s.get("vagos") or []), set(int(n) for n in conhecidos.get(s["serie"], [])),
                                      mes_anterior=s.get("mes_anterior"), vagos_estado=dict(s.get("vagos_estado") or {})))
    partes: list[str] = []
    cliente.referencia = res.series[0].referencia if res.series else ""
    pedidas = {d["chave"]: d.get("pendente", False) for d in (empresa.get("situacao") or [])}
    cliente.conhecidas = [*(s.referencia for s in res.series), *reversed(pedidas)]  # a que está sendo consultada é das primeiras

    def consultar_situacao(chave, *, pendente):
        r = cliente.situacao(chave)
        if r.cstat in AUTORIZADA | CANCELADA:
            nota = res.notas.setdefault(chave, NotaNfce(chave))
            nota.situacao = "cancelada" if r.cstat in CANCELADA else "autorizada"
            nota.protocolo, nota.autorizacao = r.protocolo, r.recebimento
            nota.situacao_consultada = True
            cliente.inconclusivas = 0
        else:
            if exigir_conclusiva(r, f"a situação da chave {chave}", cliente):
                sem_resposta.add(chave)
                return  # inconclusiva isolada: a chave continua pendente e volta na próxima rodada
            if r.cstat not in SEM_NOTA:
                log.warning("   NFC-e %s: a SVRS respondeu %s %s", chave, r.cstat, r.motivo[:80])
            # a autorizada também conta como conferida: sem isso volta sempre na frente da fila. O banco não rebaixa a situação
            res.notas.setdefault(chave, NotaNfce(chave, situacao="pendente" if pendente else "autorizada")).situacao_consultada = True

    procuradas: list[str] = []
    sem_resposta: set[str] = set()
    try:
        for chave in procurar_pedidas(cliente, res.series, empresa.get("buscas") or [], res.buscas, int(opcoes.get("tolerancia", 5))):
            procuradas.append(chave)
            res.notas.setdefault(chave, NotaNfce(chave))
            consultar_situacao(chave, pendente=True)
        # Finaliza primeiro as descobertas que ficaram pendentes antes de consumir a cota com novas buscas.
        for chave, pendente in pedidas.items():
            if pendente:
                consultar_situacao(chave, pendente=True)
        try:
            descobrir_series(cliente, res.series, int(opcoes.get("historico", 300)), int(opcoes.get("tolerancia", 5)))
        finally:
            # O cursor da série e cada chave descoberta seguem juntos, mesmo sem protocolo consultado.
            for s in res.series:
                for numero, chave in s.achadas.items():
                    res.notas.setdefault(chave, NotaNfce(chave)).reaproveitada |= numero in s.reaproveitadas
        for chave in dict.fromkeys([c for s in res.series for c in s.achadas.values()] + list(pedidas)):
            if not pedidas.get(chave) and chave not in procuradas:
                consultar_situacao(chave, pendente=chave in res.notas)
        confirmar_fim(cliente)
        if empresa.get("reconsultar"):
            encerrar_reconsulta(res, pedidas, sem_resposta, partes)
    except Pausa as e:
        partes.append(f"parou: {e}")
        if e.esperar:
            res.status, res.espera_minutos = "erro", 61
        else:
            res.espera_minutos = 15  # limite da rodada: continua logo
    except ErroNfce as e:
        partes.append(str(e))
        res.status, res.espera_minutos = "erro", 61
    res.buscas = sem_as_da_queda(res)
    marcar_fora_da_sequencia(list(res.notas.values()), res.series)
    partes.insert(0, f"{len({c for s in res.series for c in s.achadas.values()} | set(procuradas))} NFC-e nova(s)")

    # documentos: as novas autorizadas e as que esperam (PDF ainda não baixado ou leitura pedida)
    if empresa.get("danfe", True) and res.status == "ok":
        modelo, invalido = None, ""
        if empresa.get("xml_referencia"):
            try:
                modelo = xi.modelo_emitente(empresa["xml_referencia"].encode("utf-8"))
                if modelo["cnpj"] != empresa["cnpj"]:
                    raise ValueError("é de outro CNPJ")
            except Exception as e:
                log.warning("   XML de referência inválido: %s", e)
                invalido = "DANFE não baixado: XML de referência inválido. Envie outro em Adicionar empresa, com o mesmo CNPJ"
        if not captcha:
            partes.append("DANFE não baixado: falta a chave do 2Captcha no config.json do robô")
        elif invalido:  # sem o XML montado, o banco ofereceria as mesmas notas de novo, e cada leitura custa um captcha
            partes.append(invalido)
        else:
            # a nota só reconsultada fica de fora: se o documento dela falta, o banco já a pôs em `documentos`. Cada PDF custa um captcha
            esperam = [d["chave"] for d in (empresa.get("documentos") or [])]
            fila = {c: None for c, n in res.notas.items() if n.situacao == "autorizada" and pedidas.get(c, True)}
            fila.update((c, None) for c in esperam if c not in res.notas or res.notas[c].situacao == "autorizada")
            feitas, problemas = 0, []
            limite = int(opcoes.get("documentos_por_rodada", 30))
            for chave in janela_rodizio(list(fila), limite, opcoes.get("rodizio")):
                nota = res.notas.setdefault(chave, NotaNfce(chave, situacao="autorizada"))
                try:
                    contexto = ContextoArmazenamento("portal", empresa["org_id"], "nfce_monitor", "cnpj",
                                                     empresa["cnpj"], empresa.get("nome") or "",
                                                     empresa.get("codigo") or "", empresa.get("org_nome") or "")
                    problema = baixar_documentos(nota, captcha, destino, contexto, modelo, sessao_web,
                                                 confirmar_reserva=confirmar_reserva)
                except ReservaNfcePerdida:
                    raise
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
            restantes = max(0, len(fila) - limite)
            if restantes:
                partes.append(f"{restantes} DANFE(s) na próxima rodada")
            if restantes or feitas and len(esperam) >= FILA_DO_BANCO:  # o banco pode ter mais
                res.espera_minutos = res.espera_minutos or 15
    vagos = sum(len(s.vagos) for s in res.series)
    if vagos:
        partes.append(f"{vagos} número(s) vago(s)")
    res.mensagem = ", ".join(partes)
    return res
