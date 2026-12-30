"""Monitor Fiscal · NF-e (55) emitidas: as notas de saída que a empresa emite, com o certificado A1 dela.

Mesmo princípio do Monitor NFC-e (nfce.py): nenhum serviço lista as NF-e que um CNPJ emitiu, e o Ambiente
Nacional não entrega ao emitente as próprias notas (NT 2014.002, regra H17 / rejeição 641). O robô:

- descobre as notas de cada série pela numeração, na consulta de protocolo da SVRS NF-e (autorizadora do RN), com
  a chave montada com cNF inventado: 613/562 devolve a chave verdadeira; 217 = número sem nota; 656 = parar 61 min.
  A lógica de série (histórico, vagos, tolerância) é a mesma do NFC-e (`nfce.descobrir`);
- consulta a situação e o protocolo (100/150 autorizada, 101/151/155 cancelada, 110/301/302/303 denegada);
- baixa o XML autorizado pela chave na API do Meu Danfe (meudanfe.py), quando a API Key está na configuração;
  sem ela, tenta a consulta completa do Portal DF-e da SVRS com o mesmo A1 (nfe_svrs_portal.py). O DANFE é gerado
  a partir do XML (pdf_fiscal);
- salva em <MMAAAA>/NF-e Emitidas/: `<chave>.xml` e `<chave>.pdf`.

Veja NFE_EMITIDAS.md.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

import nfce
from armazenamento import (
    ContextoArmazenamento, abrir_empresa, arquivo_validado, criar_subpasta_validada,
    pasta_da_competencia, publicar_arquivo,
)
from nfce import (AUTORIZADA, CANCELADA, EstadoSerie, ErroNfce, Pausa, ReservaNfcePerdida, confirmar_fim, descobrir_series, exigir_conclusiva,
                  janela_rodizio)

log = logging.getLogger("robo_xml")

SVRS_NFE = {"1": "https://nfe.svrs.rs.gov.br/ws/NfeConsulta/NfeConsulta4.asmx",
            "2": "https://nfe-homologacao.svrs.rs.gov.br/ws/NfeConsulta/NfeConsulta4.asmx"}
# UF (código da chave) cuja NF-e é autorizada pela SVRS e cujo caminho já foi preparado. Hoje: RN.
UFS_ATENDIDAS = {"24": "RN"}
PASTA_EMITIDAS = "NF-e Emitidas"
DENEGADA = {"110", "301", "302", "303"}
ORIGEM = "nfe_emitidas"
_FUSO = timezone(timedelta(hours=-3))


class ClienteSvrsNfe(nfce.ClienteSvrs):
    """Consulta de protocolo da NF-e (55) na SVRS, com o A1 da empresa."""
    ENDERECOS = SVRS_NFE
    SERVICO = "a SVRS (NF-e)"


@dataclass
class NotaEmitida:
    chave: str
    situacao: str = "pendente"
    protocolo: str = ""
    autorizacao: str = ""
    emissao: str = ""
    valor: float | None = None
    destinatario_doc: str = ""
    destinatario_nome: str = ""
    natureza: str = ""
    xml: str | None = None
    danfe: bool = False
    arquivos: bool = False         # XML (e DANFE) salvos na pasta da empresa
    documentos: bool = False       # os campos do XML vieram nesta rodada
    reaproveitada: bool = False
    situacao_consultada: bool = False
    problema_xml: str = ""

    @property
    def numero(self) -> int:
        return int(self.chave[25:34])

    @property
    def serie(self) -> str:
        return self.chave[22:25]

    def para_portal(self) -> dict:
        d = {"chave": self.chave, "serie": self.serie, "numero": self.numero, "situacao": self.situacao,
             "protocolo": self.protocolo, "autorizacao": self.autorizacao or None, "emissao": self.emissao or None,
             "reaproveitada": self.reaproveitada, "situacao_consultada": self.situacao_consultada,
             "documentos": self.documentos, "arquivos": self.arquivos, "problema_xml": self.problema_xml[:300]}
        if self.documentos:
            d.update(valor=self.valor, destinatario_doc=self.destinatario_doc, destinatario_nome=self.destinatario_nome,
                     natureza=self.natureza, xml=self.xml, danfe=self.danfe)
        return d


def dados_do_xml(xml: bytes) -> dict:
    """Emissão, valor, destinatário e natureza da operação do nfeProc."""
    import xml.etree.ElementTree as ET

    from nfe import _achar, _num, _txt
    raiz = ET.fromstring(xml)
    inf = _achar(raiz, "infNFe")
    ide, dest, total = _achar(inf, "ide"), _achar(inf, "dest"), _achar(inf, "ICMSTot")
    prot = _achar(raiz, "infProt")
    return {
        "emissao": _txt(ide, "dhEmi") or _txt(ide, "dEmi"),
        "natureza": _txt(ide, "natOp")[:120],
        "valor": _num(total, "vNF") if total is not None else None,
        "destinatario_doc": (_txt(dest, "CNPJ") or _txt(dest, "CPF") or _txt(dest, "idEstrangeiro")) if dest is not None else "",
        "destinatario_nome": (_txt(dest, "xNome") if dest is not None else "")[:120],
        "protocolo": _txt(prot, "nProt") if prot is not None else "",
        "autorizacao": _txt(prot, "dhRecbto") if prot is not None else "",
    }


def guardar_documentos(nota: NotaEmitida, xml: bytes, destino, contexto: ContextoArmazenamento, *,
                       pdf: bool = True, confirmar_reserva=None) -> None:
    """Lê o XML autorizado, salva XML e DANFE em <MMAAAA>/NF-e Emitidas/ e completa a nota."""
    d = dados_do_xml(xml)
    nota.emissao = d["emissao"] or nota.emissao
    nota.valor = d["valor"]
    nota.destinatario_doc, nota.destinatario_nome, nota.natureza = d["destinatario_doc"], d["destinatario_nome"], d["natureza"]
    nota.protocolo = nota.protocolo or d["protocolo"]
    nota.autorizacao = nota.autorizacao or d["autorizacao"]
    if nota.situacao == "pendente":
        nota.situacao = "autorizada"
    conteudo_pdf = None
    if pdf:
        try:
            import pdf_fiscal
            conteudo_pdf = pdf_fiscal.gerar(xml, "55", rodape=pdf_fiscal.RODAPE_MONITOR)
        except Exception as e:  # biblioteca ausente ou XML inesperado: fica só o XML
            log.warning("   DANFE da NF-e nº %d não gerado: %s", nota.numero, e)
    mes = (nota.emissao or datetime.now(_FUSO).isoformat())[:7]
    if confirmar_reserva is not None:
        confirmar_reserva()
    with abrir_empresa(destino, contexto) as empresa:
        pasta = criar_subpasta_validada(pasta_da_competencia(empresa, mes), PASTA_EMITIDAS)
        publicar_arquivo(arquivo_validado(pasta, f"{nota.chave}.xml"), lambda tmp: tmp.write_bytes(xml))
        if conteudo_pdf:
            publicar_arquivo(arquivo_validado(pasta, f"{nota.chave}.pdf"), lambda tmp: tmp.write_bytes(conteudo_pdf))
    nota.xml = xml.decode("utf-8", "replace")
    nota.danfe = bool(conteudo_pdf)
    nota.arquivos = nota.documentos = True
    nota.problema_xml = ""


@dataclass
class ResultadoEmitidas:
    notas: dict[str, NotaEmitida] = field(default_factory=dict)
    series: list[EstadoSerie] = field(default_factory=list)
    status: str = "ok"
    mensagem: str = ""
    espera_minutos: int = 0
    reconsultado: bool = False
    buscas: list[dict] = field(default_factory=list)  # as que não acharam a nota

    def para_portal(self) -> dict:
        return {"series": [s.para_portal() for s in self.series], "notas": [n.para_portal() for n in self.notas.values()],
                "buscas": self.buscas, "status": self.status, "mensagem": self.mensagem[:500], "espera_minutos": self.espera_minutos,
                "reconsultado": self.reconsultado}


def monitorar(cliente: ClienteSvrsNfe, empresa: dict, destino, opcoes: dict, portal=None, *,
              confirmar_reserva=None) -> ResultadoEmitidas:
    """Uma rodada da empresa. `portal(chave) -> nfe_svrs_portal.Resultado` baixa o XML (None = não baixar)."""
    res = ResultadoEmitidas()
    conhecidos = empresa.get("conhecidos") or {}
    for s in empresa.get("series") or []:
        res.series.append(EstadoSerie(s["serie"], s["chave_referencia"], s.get("maior_numero"), s.get("menor_consultado"),
                                      list(s.get("vagos") or []), set(int(n) for n in conhecidos.get(s["serie"], [])),
                                      mes_anterior=s.get("mes_anterior"), vagos_estado=dict(s.get("vagos_estado") or {})))
    partes: list[str] = []
    cliente.referencia = res.series[0].referencia if res.series else ""
    pedidas = {d["chave"]: d.get("pendente", False) for d in (empresa.get("situacao") or [])}
    cliente.conhecidas = [*(s.referencia for s in res.series), *reversed(pedidas)]

    def consultar_situacao(chave, *, pendente):
        r = cliente.situacao(chave)
        if r.cstat in AUTORIZADA | CANCELADA | DENEGADA:
            nota = res.notas.setdefault(chave, NotaEmitida(chave))
            nota.situacao = ("cancelada" if r.cstat in CANCELADA else "denegada" if r.cstat in DENEGADA else "autorizada")
            nota.protocolo, nota.autorizacao = r.protocolo, r.recebimento
            nota.situacao_consultada = True
            cliente.inconclusivas = 0
        else:
            if exigir_conclusiva(r, f"a situação da chave {chave}", cliente):
                return  # inconclusiva isolada: a chave continua pendente e volta na próxima rodada
            if r.cstat not in nfce.SEM_NOTA:
                log.warning("   NF-e %s: a SVRS respondeu %s %s", chave, r.cstat, r.motivo[:80])
            # a autorizada também conta como conferida: sem isso volta sempre na frente da fila. O banco não rebaixa a situação
            res.notas.setdefault(chave, NotaEmitida(chave, situacao="pendente" if pendente else "autorizada")).situacao_consultada = True

    procuradas: list[str] = []
    try:
        for chave in nfce.procurar_pedidas(cliente, res.series, empresa.get("buscas") or [], res.buscas, int(opcoes.get("tolerancia", 5))):
            procuradas.append(chave)
            res.notas.setdefault(chave, NotaEmitida(chave))
            consultar_situacao(chave, pendente=True)
        for chave, pendente in pedidas.items():
            if pendente:
                consultar_situacao(chave, pendente=True)
        try:
            descobrir_series(cliente, res.series, int(opcoes.get("historico", 100)), int(opcoes.get("tolerancia", 5)))
        finally:
            for s in res.series:
                for numero, chave in s.achadas.items():
                    res.notas.setdefault(chave, NotaEmitida(chave)).reaproveitada |= numero in s.reaproveitadas
        for chave in dict.fromkeys([c for s in res.series for c in s.achadas.values()] + list(pedidas)):
            if not pedidas.get(chave) and chave not in procuradas:
                consultar_situacao(chave, pendente=chave in res.notas)
        confirmar_fim(cliente)
        if empresa.get("reconsultar"):
            res.reconsultado = len(pedidas) < nfce.LISTA_DO_BANCO  # lista cheia: o banco pode ter mais
            res.espera_minutos = 0 if res.reconsultado else 15
    except Pausa as e:
        partes.append(f"parou: {e}")
        if e.esperar:
            res.status, res.espera_minutos = "erro", 61
        else:
            res.espera_minutos = 15
    except ErroNfce as e:
        partes.append(str(e))
        res.status, res.espera_minutos = "erro", 61
    res.buscas = nfce.sem_as_da_queda(res)
    nfce.marcar_fora_da_sequencia(list(res.notas.values()), res.series)
    partes.insert(0, f"{len({c for s in res.series for c in s.achadas.values()} | set(procuradas))} NF-e nova(s)")

    # XML: primeiro os que o portal já tem (enviados pelo escritório) e falta salvar; depois baixar do portal da SVRS
    if res.status == "ok":
        contexto = ContextoArmazenamento("portal", empresa["org_id"], ORIGEM, "cnpj", empresa["cnpj"],
                                         empresa.get("nome") or "", empresa.get("codigo") or "", empresa.get("org_nome") or "")
        esperam = {d["chave"]: d.get("xml") for d in (empresa.get("documentos") or [])}
        # cancelada nesta rodada: não se paga o XML dela, mas o que o escritório enviou é guardado
        pendentes = {c: x for c, x in esperam.items() if x or c not in res.notas or res.notas[c].situacao == "autorizada"}
        limite = int(opcoes.get("xml_por_rodada", 30))
        cheia = len(esperam) >= nfce.FILA_DO_BANCO  # o banco pode ter mais
        # a nota só reconsultada fica de fora: se o XML dela falta, o banco já a pôs em `documentos`. Cada XML é pago
        for chave, n in res.notas.items():
            if n.situacao == "autorizada" and chave not in pendentes and pedidas.get(chave, True):
                pendentes[chave] = None
        feitos, problemas, fila = 0, [], list(pendentes.items())
        baixar = bool(empresa.get("baixar_xml", True)) and portal is not None
        for chave, xml_texto in janela_rodizio(fila, limite, opcoes.get("rodizio")):
            if chave[6:20] != empresa["cnpj"]:
                continue  # chave de outro CNPJ na fila: não vira nota da empresa
            nota = res.notas.setdefault(chave, NotaEmitida(chave, situacao="autorizada"))
            try:
                if xml_texto:
                    conteudo = xml_texto.encode("utf-8")
                elif baixar:
                    r = portal(chave)
                    if not r.xml:
                        nota.problema_xml = r.problema
                        problemas.append(f"nº {nota.numero}: {r.problema}")
                        continue
                    conteudo = r.xml
                else:
                    continue
                guardar_documentos(nota, conteudo, destino, contexto, pdf=bool(opcoes.get("pdf", True)),
                                   confirmar_reserva=confirmar_reserva)
                feitos += 1
            except ReservaNfcePerdida:
                raise
            except Exception as e:  # rede, arquivo inesperado: fica para a próxima rodada
                nota.problema_xml = str(e)[:300]
                problemas.append(f"nº {nota.numero}: {e}")
                if getattr(e, "interromper", False):  # API Key, créditos: as outras notas dariam o mesmo erro
                    break
        if feitos:
            partes.append(f"{feitos} XML salvo(s)")
        if problemas:
            partes.append(f"{len(problemas)} sem XML ({problemas[0]})")
        elif not baixar and any(not x for _, x in fila):
            partes.append("download do XML desligado")
        restantes = max(0, len(fila) - limite)
        if restantes and baixar:
            partes.append(f"{restantes} XML na próxima rodada")
        if restantes and baixar or feitos and cheia:
            res.espera_minutos = res.espera_minutos or 15
    vagos = sum(len(s.vagos) for s in res.series)
    if vagos:
        partes.append(f"{vagos} número(s) vago(s)")
    res.mensagem = ", ".join(partes)
    return res
