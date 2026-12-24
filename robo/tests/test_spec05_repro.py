"""SPEC 05 (motor fiscal e monitores) - regressões do diagnóstico do papel B (R41, R42, R44, R46, R49).

Cada teste usa o oráculo da spec 05 (aceite 05-A..05-H). Um teste que falha aqui é o impeditivo reproduzido no HEAD;
um teste que passa prova que o comportamento já está correto. Dados fictícios, sem rede.
A parte conjunta SQL + Python (R43, R45, R46, R47, R49 na tela) está em web/tests/spec05-repro-db.test.cjs.
"""
import re
from datetime import date

import pytest

import nfce
import nfe
import nfe_emitidas as ne
from nfe_exemplo import contexto_recebidas, chave as chave_recebida, doczip, proc_nfe, ret_dist
from test_nfce import ORG, Resposta, _ret, chave
from test_nfse import _pfx, chaves  # noqa: F401 (fixture)


# ---------------------------------------------------------------- SVRS de mentira com várias séries
class SvrsSeries:
    """Notas por (série, número); 613 com a chave verdadeira, 217 sem nota, `cstat_fixo` para números escolhidos."""

    def __init__(self, notas: dict[tuple[str, int], str], receb="2026-11-18T15:55:12-03:00"):
        self.notas = notas
        self.receb = receb
        self.pedidos: list[str] = []
        self.forcado: dict[tuple[str, int], str] = {}

    def post(self, url, data, headers, timeout):
        enviada = re.search(r"<chNFe>(\d{44})</chNFe>", data.decode()).group(1)
        self.pedidos.append(enviada)
        alvo = (enviada[22:25], int(enviada[25:34]))
        if alvo in self.forcado:
            return Resposta(_ret(self.forcado[alvo], "Erro nao catalogado", enviada))
        verdadeira = self.notas.get(alvo)
        if not verdadeira:
            return Resposta(_ret("217", "Rejeicao: NF-e nao consta na base de dados da SEFAZ", enviada))
        if verdadeira == enviada:
            return Resposta(_ret("100", "Autorizado o uso da NF-e", enviada, prot=f"2242604{alvo[1]:08d}", receb=self.receb))
        return Resposta(_ret("613", "Rejeicao: Chave de Acesso difere da existente em BD "
                                    f"[{verdadeira}]", enviada))

    def numeros(self, serie: str, desde: int = 0) -> set[int]:
        return {int(c[25:34]) for c in self.pedidos[desde:] if c[22:25] == serie}


def _cliente(svrs, limite):
    return nfce.ClienteSvrs(svrs, intervalo=0, limite=limite, dormir=lambda s: None)


# ================================================================ R41 / 05-A
def test_r41_series_330_e_400_cota_150_varias_rodadas_e_reinicio_cobrem_a_competencia_inteira(tmp_path):
    """05-A: séries 001 (330 notas) e 002 (400 notas), todas de 11/2026, referência no topo de cada série, cota de 150
    consultas por rodada e histórico padrão (300). Cada rodada recomeça só do que o portal guardou (reinício).
    Oráculo: os números pesquisados chegam ao começo da competência (nº 1) e todas as notas do mês são conhecidas."""
    totais = {"001": 330, "002": 400}
    notas = {(s, n): chave(n, "2611", s) for s, total in totais.items() for n in range(1, total + 1)}
    svrs = SvrsSeries(notas)
    # o que o portal guarda entre rodadas (xml_nfce_series + xml_nfce_notas)
    series = {s: {"serie": s, "chave_referencia": chave(total, "2611", s), "maior_numero": None, "menor_consultado": None,
                  "vagos": [], "vagos_estado": {}, "mes_anterior": False} for s, total in totais.items()}
    conhecidos: dict[str, set[int]] = {s: set() for s in totais}
    pendentes: dict[str, bool] = {}
    menores: list[dict] = []
    for _rodada in range(20):
        empresa = {"org_id": ORG, "cnpj": "11222333000181", "danfe": False,
                   "series": [dict(v) for v in series.values()],
                   "conhecidos": {s: sorted(v) for s, v in conhecidos.items()},
                   "situacao": [{"chave": c, "pendente": True} for c, p in pendentes.items() if p]}
        r = nfce.monitorar(_cliente(svrs, 150), empresa, tmp_path, {})  # opções do config: historico 300 (padrão)
        assert r.status == "ok", r.mensagem
        for s in r.series:
            p = s.para_portal()
            g = series[s.serie]
            g["maior_numero"] = max(filter(None, [g["maior_numero"], p["maior_numero"]]), default=None)
            if p["menor_consultado"] is not None:
                g["menor_consultado"] = min(filter(None, [g["menor_consultado"], p["menor_consultado"]]))
            g["vagos"], g["vagos_estado"] = p["vagos"], p["vagos_estado"]
        for n in r.notas.values():
            conhecidos[n.serie].add(n.numero)
            pendentes[n.chave] = not n.situacao_consultada and pendentes.get(n.chave, True)
        menores.append({s: series[s]["menor_consultado"] for s in totais})
    falhas = []
    for s, total in totais.items():
        faltando = sorted(set(range(1, total)) - svrs.numeros(s))
        if faltando:
            falhas.append(f"série {s} ({total} notas): {len(faltando)} números nunca pesquisados ({faltando[0]}..{faltando[-1]}); "
                          f"menor_consultado por rodada: {[m[s] for m in menores]}")
        if conhecidos[s] != set(range(1, total + 1)):
            falhas.append(f"série {s}: {total - len(conhecidos[s])} notas da competência não encontradas")
    assert not falhas, "; ".join(falhas)


# ================================================================ R42 / 05-B
@pytest.mark.parametrize("dias_com_999", [[27], [27, 28, 29, 30]], ids=["999-so-em-27-11", "999-de-27-a-30-11"])
def test_r42_999_isolado_no_fim_do_mes_nao_vira_vago_encerrado(dias_com_999):
    """05-B: série com notas 1..30 (a nº 10 existe; a nº 20 nunca existiu). Em 27/11 a SVRS devolve 999 só para a nº 10
    (isolado: os vizinhos respondem). Em 01/12 a origem está normal. Oráculo: a nº 10 é pendência técnica recuperável
    (consultada e achada em 01/12, nunca 'encerrado'); a nº 20 (217 conclusivo) segue PO-78-17 e encerra após 30/11."""
    notas = {("001", n): chave(n, "2611") for n in range(1, 31) if n != 20}
    svrs = SvrsSeries(notas)
    s = nfce.EstadoSerie("001", chave(30, "2611"))
    svrs.forcado[("001", 10)] = "999"
    for dia in dias_com_999:
        nfce.descobrir(_cliente(svrs, 500), s, historico=300, tolerancia=3, hoje=date(2026, 11, dia))
    assert 10 in s.vagos and 10 not in s.conhecidos, "pré-condição: 999 deixou a nº 10 sem resposta"
    assert 20 in s.vagos
    del svrs.forcado[("001", 10)]                     # 01/12: origem normal
    inicio = len(svrs.pedidos)
    nfce.descobrir(_cliente(svrs, 500), s, historico=300, tolerancia=3, hoje=date(2026, 12, 1))
    consultados = svrs.numeros("001", inicio)
    # controle (PO-78-17): vago real, com resposta conclusiva, encerra no prazo e não é mais consultado
    assert 20 not in consultados and s.vagos_estado.get("20", {}).get("encerrado") is True
    # impeditivo: a nº 10 nunca teve resposta conclusiva -> não pode encerrar
    assert not s.vagos_estado.get("10", {}).get("encerrado"), \
        f"nº 10 (só 999, sem resposta fiscal) virou vago ENCERRADO: {s.vagos_estado.get('10')}"
    assert 10 in consultados, "nº 10 não foi reconsultada depois da virada do mês"
    assert 10 in s.conhecidos and 10 not in s.vagos, "nota existente ficou perdida como vago"


# ================================================================ R44 / 05-D
class AmbienteNsu:
    """Ambiente Nacional de mentira: distribuição por ultNSU, consNSU (NSU único), consChNFe e evento de ciência."""

    def __init__(self, docs: dict[int, tuple[str, bytes | None]], max_nsu: int, ciencia_ilegivel: bool = False):
        self.docs = docs                    # NSU -> (schema, xml); xml None = docZip ilegível
        self.max_nsu = max_nsu
        self.ciencia_ilegivel = ciencia_ilegivel
        self.pedidos: list[str] = []

    def _lote(self, nsus: list[int], ult: int) -> bytes:
        bons = [doczip(n, self.docs[n][0], self.docs[n][1]) for n in nsus if self.docs[n][1] is not None]
        base = ret_dist("138" if nsus else "137", ult, self.max_nsu, bons)
        ruins = "".join(f'<docZip NSU="{n}" schema="{self.docs[n][0]}">@@@</docZip>' for n in nsus if self.docs[n][1] is None)
        if ruins:
            base = base.replace(b"</retDistDFeInt>", f"<loteDistDFeInt>{ruins}</loteDistDFeInt></retDistDFeInt>".encode())
        return base

    def post(self, url, data, headers, timeout):
        corpo = data.decode()
        if "RecepcaoEvento" in url:
            self.pedidos.append("ciencia")
            if self.ciencia_ilegivel:  # Erro 9: a cadeia do serviço de eventos não fecha
                raise OSError("[SSL: CERTIFICATE_VERIFY_FAILED] unable to get local issuer certificate")
            rets = "".join(f"<retEvento versao=\"1.00\"><infEvento><cStat>135</cStat><chNFe>{c}</chNFe></infEvento></retEvento>"
                           for c in re.findall(r"<chNFe>(\d{44})</chNFe>", corpo))
            return Resposta(f'<s:Envelope xmlns:s="http://www.w3.org/2003/05/soap-envelope"><s:Body><retEnvEvento '
                            f'xmlns="{nfe.NS}"><cStat>128</cStat>{rets}</retEnvEvento></s:Body></s:Envelope>'.encode())
        m = re.search(r"<chNFe>(\d{44})</chNFe>", corpo)
        if m:
            self.pedidos.append(f"chave:{m.group(1)}")
            return Resposta(ret_dist("137", 0, 0))
        m = re.search(r"<NSU>(\d+)</NSU>", corpo)
        if m:  # consNSU
            n = int(m.group(1))
            self.pedidos.append(f"nsu:{n}")
            return Resposta(self._lote([n] if n in self.docs else [], n))
        ult = int(re.search(r"<ultNSU>(\d+)</ultNSU>", corpo).group(1))
        self.pedidos.append(f"dist:{ult}")
        nsus = sorted(n for n in self.docs if n > ult)[:50]
        return Resposta(self._lote(nsus, max(nsus) if nsus else ult))


def _cliente_nfe(amb, pfx):
    return nfe.ClienteNfe(amb, "11222333000181", dormir=lambda s: None, assinador=nfe.assinador_do_pfx(pfx, "1234"))


@pytest.fixture
def pfx_dest():
    return _pfx("PADARIA CENTRAL LTDA:11222333000181")


def _xmls(pasta, ch):
    return [p for p in pasta.rglob("*.xml") if ch in p.name]


@pytest.mark.parametrize("queda", ["antes_de_gravar_o_cursor", "depois_de_gravar_o_cursor"])
def test_r44_nsu_ilegivel_seguido_de_valido_e_recuperado_sem_duplicar(tmp_path, pfx_dest, queda):
    """05-D: cursor no NSU 1; o lote traz o NSU 2 ilegível e o NSU 3 válido. Na rodada seguinte o NSU 2 já vem legível.
    'antes': a rodada 1 cai antes de o portal gravar o cursor (o portal continua em 1).
    'depois': o portal gravou o cursor que a rodada 1 devolveu.
    Oráculo: o NSU 2 é recuperado na rodada seguinte; a nota do NSU 3 não é duplicada."""
    docs = {2: ("procNFe_v4.00.xsd", None), 3: ("procNFe_v4.00.xsd", proc_nfe(3))}
    amb = AmbienteNsu(docs, max_nsu=3)
    r1 = nfe.monitorar(_cliente_nfe(amb, pfx_dest), 1, tmp_path, contexto_recebidas(org=ORG))
    assert chave_recebida(3) in r1.notas and chave_recebida(2) not in r1.notas
    cursor = 1 if queda == "antes_de_gravar_o_cursor" else r1.ult_nsu
    docs[2] = ("procNFe_v4.00.xsd", proc_nfe(2))           # o NSU 2 agora vem legível
    r2 = nfe.monitorar(_cliente_nfe(amb, pfx_dest), cursor, tmp_path, contexto_recebidas(org=ORG))
    recuperada = chave_recebida(2) in r1.notas or chave_recebida(2) in r2.notas
    assert recuperada, (f"NSU 2 perdido: rodada 1 devolveu cursor {r1.ult_nsu} (aviso: {r1.aviso!r}); "
                        f"rodada 2 partiu de {cursor}; pedidos: {amb.pedidos}")
    assert len(_xmls(tmp_path, chave_recebida(3))) == 1, "nota do NSU 3 duplicada"
    assert len(_xmls(tmp_path, chave_recebida(2))) == 1


def test_r44_aviso_de_lacuna_e_de_ciencia_sao_preservados_juntos(tmp_path, pfx_dest):
    """05-D: na mesma rodada há NSU ilegível (lacuna) e falha da ciência (Erro 9 no serviço de eventos).
    Oráculo: os dois avisos aparecem; um não substitui o outro."""
    docs = {2: ("procNFe_v4.00.xsd", None), 3: ("procNFe_v4.00.xsd", proc_nfe(3))}
    amb = AmbienteNsu(docs, max_nsu=3, ciencia_ilegivel=True)
    r = nfe.monitorar(_cliente_nfe(amb, pfx_dest), 1, tmp_path, contexto_recebidas(org=ORG),
                      pendentes=[{"chave": chave_recebida(5), "manifestada": False}])
    assert "ciencia" in amb.pedidos, "pré-condição: a ciência foi tentada"
    assert "ilegível" in r.aviso, f"aviso da lacuna (NSU ilegível) sumiu: {r.aviso!r}"
    assert "ciência" in r.aviso, f"aviso da ciência sumiu: {r.aviso!r}"


# ================================================================ R46 / 05-F (parte Python)
EMISSAO = "2026-11-30T23:45:00-03:00"
AUTORIZACAO = "2026-12-01T00:30:00-03:00"


def test_r46_nfce_reconsulta_de_situacao_nao_manda_emissao_derivada_da_autorizacao(tmp_path):
    """05-F (65): nota já gravada com emissão 30/11 23h45 (chave 11/2026) volta só para reconsulta de situação; a SVRS
    responde 100 com autorização 01/12 00h30. Oráculo: o robô não informa ao portal uma emissão nova sem evidência
    fiscal (o PDF/XML não foi lido nesta rodada)."""
    ch = chave(7, "2611")
    svrs = SvrsSeries({("001", 7): ch}, receb=AUTORIZACAO)
    empresa = {"org_id": ORG, "cnpj": "11222333000181", "danfe": False, "series": [], "reconsultar": True,
               "situacao": [{"chave": ch, "pendente": False}]}
    r = nfce.monitorar(_cliente(svrs, 500), empresa, tmp_path, {})
    enviada = next(n for n in r.para_portal()["notas"] if n["chave"] == ch)
    assert enviada["situacao"] == "autorizada" and enviada["autorizacao"] == AUTORIZACAO
    assert enviada["emissao"] in (None, EMISSAO), f"emissão trocada pela autorização: {enviada['emissao']}"


def test_r46_nfe_emitidas_reconsulta_de_situacao_nao_manda_emissao_derivada_da_autorizacao(tmp_path):
    """05-F (55): o mesmo caso no monitor de NF-e emitidas (sem baixar XML de novo)."""
    corpo = f"2426111122233300018155001{7:09d}1{(7 * 7919) % 99_999_999:08d}"
    ch = corpo + nfce.dv(corpo)
    svrs = SvrsSeries({("001", 7): ch}, receb=AUTORIZACAO)
    empresa = {"id": "x", "org_id": ORG, "nome": "Empresa", "cnpj": "11222333000181", "codigo": "7", "baixar_xml": False,
               "series": [], "conhecidos": {}, "documentos": [], "reconsultar": True,
               "situacao": [{"chave": ch, "pendente": False}]}
    r = ne.monitorar(ne.ClienteSvrsNfe(svrs, intervalo=0, limite=500, dormir=lambda s: None), empresa, tmp_path, {})
    enviada = next(n for n in r.para_portal()["notas"] if n["chave"] == ch)
    assert enviada["situacao"] == "autorizada"
    assert enviada["emissao"] in (None, EMISSAO), f"emissão trocada pela autorização: {enviada['emissao']}"


# ================================================================ R49 / 05-H (parte Python)
def test_r49_falha_da_ciencia_erro_9_nao_volta_como_status_ok(tmp_path, chaves, pfx_dest):  # noqa: F811
    """05-H/T13: a distribuição funciona, mas a ciência falha (Erro 9: o serviço de eventos devolve resposta ilegível) e
    há resumos esperando o XML. Oráculo: a degradação chega ao portal como estado distinto de 'ok' (que a tela mostra
    como 'Em dia'); só a mensagem não basta."""
    import cripto
    import robo_xml
    privada, publica = chaves
    amb = AmbienteNsu({1: ("procNFe_v4.00.xsd", proc_nfe(1))}, max_nsu=1, ciencia_ilegivel=True)
    m = {"org_id": ORG, "id": "m1", "cnpj": "11222333000181", "nome": "Padaria", "codigo": "15", "ciencia": True, "ultimo_nsu": 0,
         "org_nome": "Escritório", "pendentes": [{"chave": chave_recebida(5), "manifestada": False}],
         "pfx_cifrado": cripto.cifrar_arquivo(pfx_dest, publica), "senha_cifrada": cripto.cifrar("1234", publica)}
    cfg = {"pastas": {"destino": str(tmp_path), "por_escritorio": True}, "monitor_nfe": {"uf_autor": "25"}}
    r = robo_xml.executar_monitor(cfg, m, privada, sessao_falsa=amb)
    assert "ciência" in r["mensagem"], f"pré-condição: falha da ciência registrada na mensagem: {r}"
    assert r["status"] != "ok", f"ciência falhou e o monitor volta como 'ok' (tela: Em dia): {r['status']!r} / {r['mensagem']!r}"
