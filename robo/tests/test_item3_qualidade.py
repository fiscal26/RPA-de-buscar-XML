"""Oráculos de qualidade do item 3 (subagente B): queda em qualquer consulta, retomada e chuva de falhas chegam ao
mesmo estado da rodada limpa; inconclusiva não vira vago; rodízio. Ficaram de fora, por decisão registrada em
docs/engineering/V1.0.0-PR78-ITEM3-CORRECOES.md: 613/562 sem chave (vira vago e é reconsultado), protocolo da NF-e denegada, e as provas
de ciclo determinístico do rodízio (o rodízio por hash cobre a fila com probabilidade, não por ciclo fixo)."""
import random
import re

import pytest

import nfce
import nfe_emitidas as ne
import test_nfce as tn
import test_nfe_emitidas as tne
from test_nfce import Resposta, SvrsFalsa, _ret

CNPJ = tn.CNPJ
ORG = tn.ORG
FALHAS = ["108", "109", "999", ""]


# ------------------------------------------------------------------ SVRS de mentira com falha roteirizada
class SvrsRoteirizada(SvrsFalsa):
    """`regra(n_consulta, numero, enviada) -> cstat|None`. None = comportamento normal da SvrsFalsa.
    '' = corpo sem cStat (HTML), '613sem' = 613 sem a chave verdadeira entre colchetes, '656' = consumo indevido.
    Notas com "cstat" (ex.: denegada) respondem esse cStat quando a chave consultada é a verdadeira."""

    def __init__(self, notas, regra=None):
        super().__init__(notas)
        self.regra = regra or (lambda *_: None)

    def post(self, url, data, headers, timeout):
        enviada = re.search(r"<chNFe>(\d{44})</chNFe>", data.decode()).group(1)
        numero = int(enviada[25:34])
        cstat = self.regra(len(self.pedidos) + 1, numero, enviada)
        if cstat is not None:
            self.pedidos.append(enviada)
            if cstat == "":
                return Resposta(b"<html><body>Bad gateway</body></html>")
            if cstat == "613sem":
                return Resposta(_ret("613", "Rejeicao: Chave de Acesso difere da existente em BD", enviada))
            return Resposta(_ret(cstat, "Servico Paralisado Momentaneamente", enviada))
        n = self.notas.get(numero)
        if n and n.get("cstat") and n["chave"] == enviada:
            self.pedidos.append(enviada)
            return Resposta(_ret(n["cstat"], "Uso Denegado", enviada, prot=f"9{numero:014d}", receb=n.get("receb", "")))
        return super().post(url, data, headers, timeout)


# ------------------------------------------------------------------ adaptadores NFC-e / NF-e emitidas
class Nfce:
    nome = "nfce"
    denegada = False

    @staticmethod
    def chave(numero, aamm="2611", serie="001"):
        return tn.chave(numero, aamm, serie)

    @staticmethod
    def cliente(svrs, limite=500):
        return tn._cliente(svrs, limite)

    @staticmethod
    def empresa(series, conhecidos=None, situacao=None, **extra):
        e = {"org_id": ORG, "cnpj": CNPJ, "nome": "Loja", "series": series, "conhecidos": conhecidos or {}, "danfe": False,
             "situacao": situacao or []}
        e.update(extra)
        return e

    @staticmethod
    def rodar(svrs, empresa, tmp_path, opcoes, limite=500):
        return nfce.monitorar(Nfce.cliente(svrs, limite), empresa, tmp_path, opcoes)


class Nfe:
    nome = "nfe"
    denegada = True

    @staticmethod
    def chave(numero, aamm="2611", serie="001"):
        return tne.chave(numero, aamm, serie)

    @staticmethod
    def cliente(svrs, limite=500):
        return tne._cliente(svrs, limite)

    @staticmethod
    def empresa(series, conhecidos=None, situacao=None, **extra):
        return tne._empresa(series=series, conhecidos=conhecidos or {}, situacao=situacao or [], **extra)

    @staticmethod
    def rodar(svrs, empresa, tmp_path, opcoes, limite=500):
        return ne.monitorar(Nfe.cliente(svrs, limite), empresa, tmp_path, opcoes)


ADAPT = [pytest.param(Nfce, id="nfce"), pytest.param(Nfe, id="nfe")]


def notas_do_mes(ad, com_denegada=False):
    """Série 001: 2560..2583 sem a 2579 (vaga), 2566 emitida fora de ordem, 2580 cancelada; série 002: 9100..9104 sem a 9102."""
    notas = {}
    for n in range(2560, 2584):
        if n == 2579:
            continue
        nov = n >= 2572 or n == 2566
        notas[n] = {"chave": ad.chave(n, "2611" if nov else "2610"),
                    "receb": f"2026-{'11' if nov else '10'}-{(n % 27) + 1:02d}T10:00:00-03:00"}
    notas[2566]["receb"] = "2026-11-12T13:46:09-03:00"
    notas[2580]["situacao"] = "cancelada"
    if com_denegada:
        notas[2575]["cstat"] = "110"
    for n in (9100, 9101, 9103, 9104):
        notas[n] = {"chave": ad.chave(n, "2611", "002"), "receb": f"2026-11-{n - 9090:02d}T10:00:00-03:00"}
    return notas


def series_iniciais(ad):
    return [{"serie": "001", "chave_referencia": ad.chave(2583)}, {"serie": "002", "chave_referencia": ad.chave(9104, serie="002")}]


# ------------------------------------------------------------------ descobrir(): queda em QUALQUER consulta
def _estado(ref=2583, **kw):
    return nfce.EstadoSerie("001", tn.chave(ref, "2611"), **kw)


def _notas_com_vago_usado():
    notas = tn._novembro()
    notas[2579] = {"chave": tn.chave(2579), "receb": "2026-11-29T09:00:00-03:00"}   # o emissor usou o vago
    notas[2584] = {"chave": tn.chave(2584), "receb": "2026-11-30T09:00:00-03:00"}
    notas[2586] = {"chave": tn.chave(2586), "receb": "2026-11-30T10:00:00-03:00"}   # 2585 fica vago
    return notas


def _estado_anterior():
    conhecidos = {n for n in range(2570, 2584)} - {2579}
    return _estado(maior_numero=2583, menor_consultado=2570, vagos=[2579], conhecidos=set(conhecidos))


def _consultas_da_rodada_limpa():
    svrs = SvrsRoteirizada(_notas_com_vago_usado())
    s = _estado_anterior()
    nfce.descobrir(tn._cliente(svrs), s, historico=20, tolerancia=3)
    return svrs, s


def test_descobrir_a_rodada_limpa_cobre_historico_vago_e_frente():
    """Pré-condição dos testes seguintes: a rodada limpa passa pelas três fases e termina com o vago reaproveitado."""
    svrs, s = _consultas_da_rodada_limpa()
    numeros = [int(c[25:34]) for c in svrs.pedidos]
    assert 2569 in numeros and 2579 in numeros and 2587 in numeros   # histórico, vago, frente
    assert s.reaproveitadas == {2579} and s.vagos == [2585] and s.maior_numero == 2586
    assert len(svrs.pedidos) == TOTAL_CONSULTAS


TOTAL_CONSULTAS = 14   # consultas da rodada limpa acima (conferido no teste anterior)


@pytest.mark.parametrize("cstat", ["108", ""])
@pytest.mark.parametrize("k", range(1, TOTAL_CONSULTAS - 1))  # a queda precisa de 3 consultas seguidas para parar a rodada
def test_queda_na_consulta_k_para_na_hora_nao_marca_nada_e_a_retomada_reproduz_a_rodada_limpa(k, cstat):
    """I1+I2+I3+I4 para QUALQUER ponto da rodada (histórico, reconsulta de vagos, avanço para a frente)."""
    notas = _notas_com_vago_usado()
    _, limpa = _consultas_da_rodada_limpa()
    inicial = _estado_anterior()

    svrs = SvrsRoteirizada(notas, lambda n, *_: cstat if n >= k else None)
    s1 = _estado_anterior()
    with pytest.raises(nfce.Inconclusiva):
        nfce.descobrir(tn._cliente(svrs), s1, historico=20, tolerancia=3)
    assert len(svrs.pedidos) == k + nfce.LIMITE_INCONCLUSIVAS - 1, "a rodada para na 3ª resposta inconclusiva seguida (cota previsível)"
    falhou = int(svrs.pedidos[-1][25:34])
    assert falhou not in s1.conhecidos and falhou not in s1.achadas
    assert falhou in s1.vagos or falhou not in inicial.vagos, "vago antigo sumiu"          # vago antigo é preservado
    assert falhou in inicial.vagos or falhou not in s1.vagos, "número sem resposta virou vago"
    assert s1.maior_numero >= inicial.maior_numero and s1.menor_consultado <= inicial.menor_consultado
    assert s1.conhecidos >= inicial.conhecidos

    s2 = nfce.EstadoSerie("001", s1.referencia, s1.maior_numero, s1.menor_consultado, list(s1.vagos), set(s1.conhecidos))
    nfce.descobrir(tn._cliente(SvrsRoteirizada(notas)), s2, historico=20, tolerancia=3)
    assert s2.para_portal() == limpa.para_portal()
    assert s2.conhecidos == limpa.conhecidos
    assert set(s1.achadas) | set(s2.achadas) == set(limpa.achadas), "nota achada antes da queda foi perdida"
    assert s1.reaproveitadas | s2.reaproveitadas == limpa.reaproveitadas


def test_vago_antigo_com_resposta_inconclusiva_continua_vago_e_nao_vira_achado():
    notas = _notas_com_vago_usado()
    svrs = SvrsRoteirizada(notas, lambda n, numero, e: "109" if numero == 2579 else None)
    s = _estado_anterior()
    nfce.descobrir(tn._cliente(svrs), s, historico=20, tolerancia=3)  # número isolado sem resposta: pulado, a rodada segue
    assert 2579 in s.vagos and 2579 not in s.conhecidos and not s.reaproveitadas


def test_avanco_para_a_frente_com_resposta_inconclusiva_nao_move_o_maior_numero():
    notas = _notas_com_vago_usado()
    svrs = SvrsRoteirizada(notas, lambda n, numero, e: "999" if numero == 2584 else None)
    s = _estado_anterior()
    s.vagos = []
    notas[2579] = {"chave": tn.chave(2579)}
    s.conhecidos.add(2579)
    nfce.descobrir(tn._cliente(svrs), s, historico=20, tolerancia=3)
    assert 2584 not in s.conhecidos and 2584 in s.vagos, "o número sem resposta fica vago pendente (volta na próxima rodada)"
    assert "ultima" not in s.vagos_estado["2584"]




def test_217_continua_sendo_numero_vago_so_no_meio_da_faixa():
    notas = tn._novembro()
    s = nfce.EstadoSerie("001", tn.chave(2581))
    nfce.descobrir(tn._cliente(SvrsRoteirizada(notas)), s, historico=30, tolerancia=5)
    assert s.vagos == [2579]                          # 2584..2588 (numeração que não chegou) e 2551..2559 não são vagos
    assert all(min(s.conhecidos) < v < s.maior_numero for v in s.vagos)


# ------------------------------------------------------------------ monitorar(): retomada entre rodadas (NFC-e e NF-e)
def _carregar(ad, p, estado):
    """Faz o papel do portal: guarda séries, números conhecidos e chaves ainda sem situação para a rodada seguinte."""
    estado["series"] = [{"serie": s["serie"], "chave_referencia": next(x["chave_referencia"] for x in estado["series_ref"]
                                                                       if x["serie"] == s["serie"]),
                         "maior_numero": s["maior_numero"], "menor_consultado": s["menor_consultado"], "vagos": s["vagos"]}
                        for s in p["series"]]
    for n in p["notas"]:
        estado["conhecidos"].setdefault(n["serie"], set()).add(n["numero"])
        if n["situacao_consultada"]:
            estado["pendentes"].pop(n["chave"], None)
            estado["consultadas"][n["chave"]] = n
        else:
            estado["pendentes"][n["chave"]] = True


def _novo_estado(ad):
    return {"series_ref": series_iniciais(ad), "series": series_iniciais(ad), "conhecidos": {}, "pendentes": {}, "consultadas": {}}


def _empresa_do_estado(ad, estado):
    return ad.empresa([dict(s) for s in estado["series"]], {k: sorted(v) for k, v in estado["conhecidos"].items()},
                      [{"chave": c, "pendente": True} for c in estado["pendentes"]])


def _rodar(ad, notas, regra, estado, tmp_path, opcoes=None):
    svrs = SvrsRoteirizada(notas, regra)
    r = ad.rodar(svrs, _empresa_do_estado(ad, estado), tmp_path, opcoes or {"historico": 25, "tolerancia": 3})
    p = r.para_portal()
    _carregar(ad, p, estado)
    return r, p, svrs


def _resumo(consultadas):
    return {c: (n["situacao"], n["protocolo"], n["autorizacao"]) for c, n in consultadas.items()}


def _limpa(ad, notas, tmp_path):
    estado = _novo_estado(ad)
    r, p, svrs = _rodar(ad, notas, None, estado, tmp_path)
    assert p["status"] == "ok" and not estado["pendentes"]
    return estado, p, len(svrs.pedidos)


@pytest.mark.parametrize("ad", ADAPT)
def test_rodada_limpa_de_referencia(ad, tmp_path):
    notas = notas_do_mes(ad, com_denegada=ad.denegada)
    estado, p, n = _limpa(ad, notas, tmp_path)
    por = {x["numero"]: x["situacao"] for x in p["notas"]}
    assert por[2580] == "cancelada" and por[2566] == "autorizada" and set(por) >= set(notas) - {2559}
    assert por.get(2575) == ("denegada" if ad.denegada else "autorizada")
    vagos = {s["serie"]: s["vagos"] for s in p["series"]}
    assert vagos == {"001": [2579], "002": [9102]}


@pytest.mark.parametrize("ad", ADAPT)
@pytest.mark.parametrize("cstat", ["108", ""])
def test_queda_em_qualquer_consulta_da_rodada_e_a_retomada_chega_ao_mesmo_estado(ad, cstat, tmp_path_factory):
    notas = notas_do_mes(ad, com_denegada=ad.denegada)
    limpa, p_limpa, total = _limpa(ad, notas, tmp_path_factory.mktemp("limpa"))
    esperado = _resumo(limpa["consultadas"])
    for k in range(1, total + 1):
        estado = _novo_estado(ad)
        r1, p1, svrs = _rodar(ad, notas, lambda n, *_: cstat if n >= k else None, estado, tmp_path_factory.mktemp("r1"))
        if k > total - nfce.LIMITE_INCONCLUSIVAS + 1:
            continue  # menos de 3 consultas restantes: a rodada acaba sozinha, sem declarar o serviço fora do ar
        assert p1["status"] == "erro" and p1["espera_minutos"] == 61, f"k={k}"
        assert len(svrs.pedidos) == k + nfce.LIMITE_INCONCLUSIVAS - 1, f"k={k}: a rodada seguiu depois de 3 respostas inconclusivas"
        assert all(not n["situacao_consultada"] or n["protocolo"] or n["situacao"] == "denegada" for n in p1["notas"])
        antes = {c: dict(v) for c, v in estado["consultadas"].items()}
        r2, p2, _ = _rodar(ad, notas, None, estado, tmp_path_factory.mktemp("r2"))
        assert p2["status"] == "ok", f"k={k}"
        # I3: mesmas notas consultadas, mesmas séries, nada pendente
        assert _resumo(estado["consultadas"]) == esperado, f"k={k}"
        assert not estado["pendentes"], f"k={k}"
        assert {s["serie"]: s for s in p2["series"]} == {s["serie"]: s for s in p_limpa["series"]}, f"k={k}"
        assert set(antes) <= set(estado["consultadas"])


@pytest.mark.parametrize("ad", ADAPT)
def test_chuva_de_falhas_misturadas_nunca_perde_progresso_e_converge_para_a_rodada_limpa(ad, tmp_path_factory):
    """Várias rodadas seguidas, cada uma caindo num ponto aleatório com 108/109/999/vazio/656; cursores monotônicos."""
    notas = notas_do_mes(ad, com_denegada=ad.denegada)
    limpa, p_limpa, total = _limpa(ad, notas, tmp_path_factory.mktemp("limpa"))
    esperado = _resumo(limpa["consultadas"])
    for semente in range(25):
        rnd = random.Random(semente)
        estado = _novo_estado(ad)
        topo_anterior, base_anterior = {}, {}
        for rodada in range(40):
            if rodada < 8:
                k, cstat = rnd.randint(1, total), rnd.choice(FALHAS + ["656"])
                regra = lambda n, *_, k=k, c=cstat: c if n >= k else None  # noqa: E731
            else:
                regra, k = None, None
            conhecidos_antes = {s: set(v) for s, v in estado["conhecidos"].items()}
            r, p, svrs = _rodar(ad, notas, regra, estado, tmp_path_factory.mktemp("c"))
            if k is not None and cstat != "656" and len(svrs.pedidos) >= k + nfce.LIMITE_INCONCLUSIVAS - 1:
                assert p["status"] == "erro" and p["espera_minutos"] == 61 and len(svrs.pedidos) == k + nfce.LIMITE_INCONCLUSIVAS - 1
            for s in p["series"]:
                assert (s["maior_numero"] or 0) >= topo_anterior.get(s["serie"], 0), "maior_numero recuou"
                assert (s["menor_consultado"] or 10**9) <= base_anterior.get(s["serie"], 10**9), "menor_consultado recuou"
                topo_anterior[s["serie"]], base_anterior[s["serie"]] = s["maior_numero"] or 0, s["menor_consultado"] or 10**9
            for s, v in conhecidos_antes.items():
                assert v <= estado["conhecidos"][s], "número conhecido foi esquecido"
            if p["status"] == "ok" and not estado["pendentes"]:
                break
        assert _resumo(estado["consultadas"]) == esperado, f"semente {semente}"
        assert {s["serie"]: s for s in p["series"]} == {s["serie"]: s for s in p_limpa["series"]}, f"semente {semente}"


@pytest.mark.parametrize("ad", ADAPT)
def test_total_fora_do_ar_gasta_so_tres_consultas_por_rodada(ad, tmp_path):
    svrs = SvrsRoteirizada(notas_do_mes(ad), lambda *_: "108")
    r = ad.rodar(svrs, ad.empresa(series_iniciais(ad)), tmp_path, {"historico": 50})
    assert len(svrs.pedidos) == nfce.LIMITE_INCONCLUSIVAS and r.status == "erro" and r.espera_minutos == 61
    assert not any(n.situacao_consultada for n in r.notas.values()) and all(not s.vagos for s in r.series)


@pytest.mark.parametrize("ad", ADAPT)
def test_limite_da_rodada_continua_ok_com_15_minutos_e_nao_confunde_com_inconclusiva(ad, tmp_path):
    svrs = SvrsRoteirizada(notas_do_mes(ad))
    r = ad.rodar(svrs, ad.empresa(series_iniciais(ad)), tmp_path, {"historico": 50}, limite=4)
    assert len(svrs.pedidos) == 4 and r.status == "ok" and r.espera_minutos == 15


# ------------------------------------------------------------------ situação da chave pedida
@pytest.mark.parametrize("ad", ADAPT)
@pytest.mark.parametrize("cstat", FALHAS)
@pytest.mark.parametrize("pendente", [True, False])
def test_situacao_pedida_com_resposta_inconclusiva_nao_vira_consultada(ad, cstat, pendente, tmp_path):
    notas = notas_do_mes(ad)
    alvo = notas[2575]["chave"]
    svrs = SvrsRoteirizada(notas, lambda n, numero, enviada: cstat if enviada == alvo else None)
    empresa = ad.empresa(series_iniciais(ad), {"001": [2575, 2583], "002": [9104]}, [{"chave": alvo, "pendente": pendente}])
    r = ad.rodar(svrs, empresa, tmp_path, {"historico": 3, "tolerancia": 2})
    assert r.status == "ok", "uma chave isolada sem resposta não derruba a rodada"
    nota = r.notas.get(alvo)
    assert nota is None or (not nota.situacao_consultada and nota.situacao == "pendente" and not nota.protocolo)
    assert any(s.achadas for s in r.series), "a descoberta segue depois da chave sem resposta"


@pytest.mark.parametrize("ad", ADAPT)
def test_situacao_pedida_de_chave_inexistente_217_e_conclusiva(ad, tmp_path):
    chave_fantasma = ad.chave(7777)
    svrs = SvrsRoteirizada({})
    empresa = ad.empresa([], situacao=[{"chave": chave_fantasma, "pendente": True}])
    r = ad.rodar(svrs, empresa, tmp_path, {})
    assert r.status == "ok" and r.notas[chave_fantasma].situacao_consultada








# ------------------------------------------------------------------ 656 misturado
@pytest.mark.parametrize("ad", ADAPT)
def test_656_na_fase_de_situacao_guarda_a_descoberta_e_nao_marca_consultada(ad, tmp_path):
    notas = notas_do_mes(ad)
    verdadeiras = {v["chave"] for v in notas.values()}
    svrs = SvrsRoteirizada(notas, lambda n, numero, enviada: "656" if enviada in verdadeiras else None)
    r = ad.rodar(svrs, ad.empresa(series_iniciais(ad)), tmp_path, {"historico": 5, "tolerancia": 2})
    assert r.status == "erro" and r.espera_minutos == 61 and "656" in r.mensagem
    assert r.series[0].achadas and set(r.series[0].achadas.values()) <= set(r.notas)
    assert not any(n.situacao_consultada for n in r.notas.values())


@pytest.mark.parametrize("ad", ADAPT)
def test_656_antes_de_tudo_numa_chave_pendente_nao_toca_nas_series(ad, tmp_path):
    notas = notas_do_mes(ad)
    alvo = notas[2575]["chave"]
    svrs = SvrsRoteirizada(notas, lambda n, *_: "656")
    empresa = ad.empresa(series_iniciais(ad), situacao=[{"chave": alvo, "pendente": True}])
    r = ad.rodar(svrs, empresa, tmp_path, {})
    assert len(svrs.pedidos) == 1 and r.status == "erro" and r.espera_minutos == 61
    assert all(s.maior_numero is None and s.menor_consultado is None and not s.achadas for s in r.series)


# ------------------------------------------------------------------ rodízio da fila (função)


@pytest.mark.parametrize("cadencia", [2, 3, 4, 6])
@pytest.mark.parametrize(("n", "limite"), [(60, 30), (40, 20), (12, 6)])
def test_rodizio_cobre_a_fila_mesmo_que_as_rodadas_andem_em_degraus_de_15_min_multiplos(cadencia, n, limite):
    """Rodadas a cada 30/45/60/90 min (o robô espera 61 min depois de erro) fazem `passo` saltar `cadencia` por rodada;
    o início da janela (passo*limite % n) não pode ficar preso. Hoje, n=2*limite com cadência par nunca avança."""
    fila = [f"c{i}" for i in range(n)]
    vistos = set()
    for r in range(0, 4 * n):
        vistos |= set(nfce.janela_rodizio(fila, limite, r * cadencia))
    assert vistos == set(fila), f"{len(set(fila) - vistos)} item(ns) nunca tentados com cadência {cadencia}"


@pytest.mark.parametrize(("limite", "persistentes", "chegadas"), [(3, 3, 1), (3, 4, 1), (5, 6, 1), (2, 3, 1), (30, 40, 5)])
def test_rodizio_com_fila_que_cresce_nao_deixa_nota_nova_esperando_para_sempre(limite, persistentes, chegadas):
    """Itens que sempre falham ocupam a janela; chegam `chegadas` itens novos por rodada (no fim da fila, como o portal
    devolve). Um item novo tem de ser tentado em poucas rodadas, e a fila de novos não pode crescer sem limite."""
    fila_persistente = [f"p{i}" for i in range(persistentes)]
    pendentes, chegou, nid, espera_max = [], {}, 0, 0
    for r in range(120):
        novos = [f"n{nid + i}" for i in range(chegadas)]
        nid += chegadas
        chegou.update({x: r for x in novos})
        fila = fila_persistente + pendentes + novos
        janela = set(nfce.janela_rodizio(fila, limite, r))
        pendentes = [x for x in pendentes + novos if x not in janela]                   # tentados com sucesso saem
        espera_max = max([espera_max] + [r - chegou[x] for x in pendentes])
    ciclo = -(-(persistentes + chegadas * 3) // limite)
    assert espera_max <= 3 * ciclo + 3, f"item novo esperou {espera_max} rodadas sem ser tentado; fila de novos: {len(pendentes)}"


# ------------------------------------------------------------------ rodízio ponta a ponta
def _empresa_docs(chaves, **extra):
    return tne._empresa(series=[], documentos=[{"chave": c, "xml": None} for c in chaves], **extra)






def test_nfe_limite_zero_nao_baixa_nada_e_nao_quebra(tmp_path):
    chaves = [Nfe.chave(n) for n in range(100, 103)]
    portal = tne.PortalFalso()
    r = ne.monitorar(Nfe.cliente(SvrsFalsa({})), _empresa_docs(chaves), tmp_path,
                     {"xml_por_rodada": 0, "rodizio": 4, "pdf": False}, portal=portal)
    assert portal.pedidos == [] and r.status == "ok"


def test_nfe_xml_por_rodada_e_o_teto_de_downloads_do_portal(tmp_path):
    chaves = [Nfe.chave(n) for n in range(100, 150)]
    portal = tne.PortalFalso()
    r = ne.monitorar(Nfe.cliente(SvrsFalsa({})), _empresa_docs(chaves), tmp_path,
                     {"xml_por_rodada": 7, "rodizio": 3, "pdf": False}, portal=portal)
    assert len(portal.pedidos) == 7 and r.espera_minutos == 15 and "43 XML na próxima rodada" in r.mensagem






def test_nfe_chave_de_outro_cnpj_na_fila_nao_vai_para_o_portal_como_nota_autorizada(tmp_path):
    """Anterior à PR: `setdefault` cria NotaEmitida(autorizada) ANTES de conferir o CNPJ e o `continue` a deixa no resultado."""
    estranha = tne.chave(5, cnpj="99888777000166")
    portal = tne.PortalFalso()
    r = ne.monitorar(Nfe.cliente(SvrsFalsa({})), _empresa_docs([estranha]), tmp_path, {"pdf": False}, portal=portal)
    assert portal.pedidos == [] and estranha not in r.notas


# ------------------------------------------------------------------ vago achado no histórico e rodada interrompida
@pytest.mark.parametrize("cstat", ["108", "656"])
def test_vago_achado_no_historico_sobrevive_a_queda_antes_de_achar_a_nota_de_baixo(cstat):
    """2579 é vago (217) entre a 2580 e a 2578. Se a rodada cai logo depois de consultar a 2579, `descobrir` recalcula
    os vagos com base=min(conhecidos)=2580: a 2579 fica ABAIXO da base e é descartada, e como menor_consultado já passou dela
    nenhuma rodada seguinte a reconsulta (a nº 2566 do caso real só foi achada porque o vago era reconsultado)."""
    notas = tn._novembro()
    svrs = SvrsRoteirizada(notas, lambda n, numero, e: cstat if numero <= 2578 else None)
    s = nfce.EstadoSerie("001", tn.chave(2583))
    with pytest.raises(nfce.Pausa):
        nfce.descobrir(tn._cliente(svrs), s, historico=30)
    assert 2579 in [int(c[25:34]) for c in svrs.pedidos]
    assert 2579 in s.vagos, f"vago 2579 perdido ao interromper a rodada; s.vagos={s.vagos}"


# ------------------------------------------------------------------ fora da sequência (função unificada)
@pytest.mark.parametrize("ad", ADAPT)
def test_numero_menor_autorizado_depois_de_um_maior_e_marcado_reaproveitado_nas_duas_pontas(ad, tmp_path):
    notas = {2565: {"chave": ad.chave(2565), "receb": "2026-11-10T10:00:00-03:00"},
             2566: {"chave": ad.chave(2566), "receb": "2026-11-12T13:46:09-03:00"},     # emitida depois da 2567
             2567: {"chave": ad.chave(2567), "receb": "2026-11-11T09:00:00-03:00"}}
    empresa = ad.empresa([{"serie": "001", "chave_referencia": ad.chave(2567)}])
    r = ad.rodar(SvrsRoteirizada(notas), empresa, tmp_path, {"historico": 3, "tolerancia": 2})
    marcadas = {n.numero for n in r.notas.values() if n.reaproveitada}
    assert marcadas == {2566}


def test_marcar_fora_da_sequencia_nao_mistura_series_e_ignora_nota_sem_autorizacao():
    mk = lambda n, serie, auth: nfce.NotaNfce(tn.chave(n, serie=serie), autorizacao=auth)  # noqa: E731
    notas = [mk(10, "001", "2026-11-02T10:00:00-03:00"), mk(9, "001", "2026-11-03T10:00:00-03:00"),
             mk(5, "002", "2026-11-04T10:00:00-03:00"), mk(1, "001", "")]
    nfce.marcar_fora_da_sequencia(notas)
    assert [n.reaproveitada for n in notas] == [False, True, False, False]
