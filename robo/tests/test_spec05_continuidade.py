"""SPEC 05: o monitor não para em um documento que não abre, e a busca para trás tem fim. Dados fictícios, sem rede."""
from datetime import date, timedelta

import pytest

import nfce
import nfe
import robo_xml
from nfe_exemplo import chave as chave_recebida, contexto_recebidas, proc_nfe
from test_nfce import ORG, chave
from test_spec05_repro import AmbienteNsu, SvrsSeries, _cliente, _cliente_nfe, _xmls, pfx_dest  # noqa: F401

ESQUEMA = "procNFe_v4.00.xsd"
DIA = date(2026, 11, 20)


def _docs(total, ruins=()):
    return {n: (ESQUEMA, None if n in ruins else proc_nfe(n)) for n in range(1, total + 1)}


def _rodada(amb, pfx, pasta, cursor, lacunas, hoje=DIA):
    return nfe.monitorar(_cliente_nfe(amb, pfx), cursor, pasta, contexto_recebidas(org=ORG), lacunas=lacunas, hoje=hoje)


def test_documento_que_nunca_abre_nao_prende_os_seguintes(tmp_path, pfx_dest):  # noqa: F811
    """O NSU 2 nunca abre e há 119 documentos depois dele, em mais de uma página."""
    amb = AmbienteNsu(_docs(121, ruins=[2]), max_nsu=121)
    cursor, lacunas = 0, {}
    for rodada in range(1, nfe.TENTATIVAS_ILEGIVEL + 1):
        r = _rodada(amb, pfx_dest, tmp_path, cursor, lacunas)
        assert "ilegível" in r.aviso and r.parcial
        if rodada < nfe.TENTATIVAS_ILEGIVEL:
            assert r.ult_nsu == 1, "o cursor passou do documento antes de esgotar as tentativas"
        cursor, lacunas = r.ult_nsu, r.lacunas
    assert cursor == 121
    assert list(lacunas) == ["2"] and lacunas["2"]["tentativas"] == nfe.TENTATIVAS_ILEGIVEL
    assert "NSU 2" in r.aviso
    assert len(list(tmp_path.rglob("*.xml"))) == 120
    # no mesmo dia não consulta de novo; no seguinte, uma vez, pelo NSU
    amb.pedidos.clear()
    r = _rodada(amb, pfx_dest, tmp_path, cursor, lacunas)
    assert "nsu:2" not in amb.pedidos and "NSU 2" in r.aviso and r.parcial
    amb.docs[2] = (ESQUEMA, proc_nfe(2))
    r = _rodada(amb, pfx_dest, tmp_path, cursor, r.lacunas, DIA + timedelta(days=1))
    assert amb.pedidos.count("nsu:2") == 1
    assert r.lacunas == {} and not r.parcial and "ilegível" not in r.aviso
    assert len(_xmls(tmp_path, chave_recebida(2))) == 1 and chave_recebida(2) in r.notas


def test_documento_que_abre_na_segunda_tentativa_limpa_o_registro(tmp_path, pfx_dest):  # noqa: F811
    amb = AmbienteNsu(_docs(3, ruins=[2]), max_nsu=3)
    r = _rodada(amb, pfx_dest, tmp_path, 0, {})
    amb.docs[2] = (ESQUEMA, proc_nfe(2))
    r = _rodada(amb, pfx_dest, tmp_path, r.ult_nsu, r.lacunas)
    assert r.ult_nsu == 3 and r.lacunas == {} and not r.parcial


def test_portal_sem_o_registro_mantem_o_cursor_como_antes(tmp_path, pfx_dest):  # noqa: F811
    amb = AmbienteNsu(_docs(3, ruins=[2]), max_nsu=3)
    for _ in range(nfe.TENTATIVAS_ILEGIVEL + 2):
        r = _rodada(amb, pfx_dest, tmp_path, 0, None)
        assert r.ult_nsu == 0 and r.lacunas is None and r.parcial


def test_depois_do_prazo_da_sefaz_nao_consulta_mais_e_continua_avisando(tmp_path, pfx_dest):  # noqa: F811
    amb = AmbienteNsu(_docs(3), max_nsu=3)
    antiga = {"1": {"desde": (DIA - timedelta(days=nfe.DIAS_ILEGIVEL + 1)).isoformat(), "ultima": "2026-08-01", "tentativas": 9}}
    r = _rodada(amb, pfx_dest, tmp_path, 3, antiga)
    assert not [p for p in amb.pedidos if p.startswith("nsu:")]
    assert "prazo da SEFAZ" in r.aviso and not r.parcial and r.lacunas == antiga
    antiga["1"]["desde"] = (DIA - timedelta(days=nfe.DIAS_AVISO_ILEGIVEL + 1)).isoformat()
    r = _rodada(amb, pfx_dest, tmp_path, 3, antiga)
    assert r.lacunas == {} and "ilegível" not in r.aviso


@pytest.mark.parametrize("do_banco,enviado", [({}, True), (None, False)], ids=["banco-atual", "banco-anterior"])
def test_lacunas_vao_na_mesma_gravacao_das_notas_e_do_cursor(monkeypatch, do_banco, enviado):
    """Uma gravação só: a queda entre duas chamadas perdia a nota recuperada. Banco anterior não recebe o campo."""
    chamadas = []

    class Resposta:
        def __init__(self, valor):
            self.valor = valor

        def json(self):
            return self.valor

    def _r(self, metodo, caminho, json):
        nome = caminho.rsplit("/", 1)[-1]
        chamadas.append((nome, json))
        if nome == "xml_nfe_lacunas" and do_banco is None:
            raise robo_xml.ContratoPortalIndisponivel("sem a função")
        return Resposta({"xml_nfe_confirmar": True, "xml_nfe_lacunas": do_banco}.get(nome, 0))
    monkeypatch.setattr(robo_xml.Portal, "_r", _r)
    amb = {"5": {"desde": "2026-11-20", "ultima": "2026-11-20", "tentativas": 3}}
    monkeypatch.setattr(robo_xml, "executar_monitor", lambda cfg, m, privada, **k: {
        "status": "erro", "mensagem": "x", "ultimo_nsu": 9, "notas": [], "lacunas": None if m.get("lacunas") is None else amb})
    robo = object.__new__(robo_xml.Robo)
    robo.portal, robo.cfg, robo.privada, robo.parar = object.__new__(robo_xml.Portal), {}, None, False
    robo._um_monitor({"id": "m", "tentativa_id": "t", "org_id": ORG, "cnpj": "11222333000181", "nome": "Padaria", "ultimo_nsu": 4})
    assert [n for n, _ in chamadas] == ["xml_nfe_confirmar", "xml_nfe_lacunas", "xml_monitor_buscas_abertas", "xml_nfe_concluir"]
    assert chamadas[-1][1]["p_ultimo_nsu"] == 9
    assert ("p_lacunas" in chamadas[-1][1]) is enviado and (not enviado or chamadas[-1][1]["p_lacunas"] == amb)


# ---------------------------------------------------------------- busca para trás (NFC-e e NF-e emitidas)
def _serie(numero, **k):
    return nfce.EstadoSerie("001", chave(numero, "2611"), mes_anterior=False, **k)


def test_numeracao_que_comeca_alta_nao_e_procurada_ate_o_numero_um():
    svrs = SvrsSeries({("001", n): chave(n, "2611") for n in range(500_000, 500_011)})
    s = _serie(500_010)
    for _ in range(10):
        nfce.descobrir(_cliente(svrs, 5000), s, historico=50, tolerancia=3, hoje=DIA)
    assert s.conhecidos == set(range(500_000, 500_011))
    assert len(svrs.numeros("001")) < 150
    assert nfce.historico_terminou(s, 50) and s.vagos == []


def test_serie_grande_nao_impede_as_notas_novas_nem_o_avanco_das_outras():
    svrs = SvrsSeries({(s, n): chave(n, "2611", s) for s, t in (("001", 3000), ("002", 400)) for n in range(1, t + 1)})
    grande = _serie(2990, menor_consultado=2690, conhecidos=set(range(2690, 2991)))
    outra = nfce.EstadoSerie("002", chave(395, "2611", "002"), menor_consultado=95, conhecidos=set(range(95, 396)), mes_anterior=False)
    with pytest.raises(nfce.Pausa):
        nfce.descobrir_series(_cliente(svrs, 60), [grande, outra], 300, 5)
    assert {3000} <= grande.conhecidos and {400} <= outra.conhecidos
    assert outra.menor_consultado < 95 or grande.menor_consultado < 2690


@pytest.mark.parametrize("hoje,consulta", [(date(2026, 12, 2), True), (date(2026, 12, 3), False)])
def test_numero_sem_resposta_e_consultado_ate_o_dia_2_e_nunca_e_encerrado(hoje, consulta):
    """PO-78-17: a última consulta é no dia 2. Sem resposta da SEFAZ, o número não é dado como inutilizado."""
    svrs = SvrsSeries({("001", n): chave(n, "2611") for n in range(1, 31)})
    svrs.forcado[("001", 10)] = "999"
    s = _serie(30)
    nfce.descobrir(_cliente(svrs, 500), s, historico=300, tolerancia=3, hoje=date(2026, 11, 12))
    antes = len(svrs.pedidos)
    nfce.descobrir(_cliente(svrs, 500), s, historico=300, tolerancia=3, hoje=hoje)
    assert (10 in svrs.numeros("001", antes)) is consulta
    assert 10 in s.vagos and s.vagos_estado["10"]["inconclusiva"] and not s.vagos_estado["10"].get("encerrado")


def _rodadas(svrs, series, dias, limite=150):
    """Rodadas de monitorar com o que o portal guarda entre elas."""
    portal = {s: {"serie": s, "chave_referencia": c, "vagos": [], "vagos_estado": {}, "mes_anterior": False} for s, c in series.items()}
    conhecidos, pendentes, status = {s: set() for s in series}, {}, []
    for hoje in dias:
        r = nfce.monitorar(_cliente(svrs, limite), {"org_id": ORG, "cnpj": "11222333000181", "danfe": False,
            "series": [dict(v) for v in portal.values()], "conhecidos": {s: sorted(v) for s, v in conhecidos.items()},
            "situacao": [{"chave": c, "pendente": True} for c, p in pendentes.items() if p]}, "/tmp", {})
        status.append(r.status)
        for s in r.series:
            portal[s.serie].update(s.para_portal())
        for n in r.notas.values():
            conhecidos[n.serie].add(n.numero)
            pendentes[n.chave] = not n.situacao_consultada and pendentes.get(n.chave, True)
    return portal, conhecidos, status


@pytest.mark.parametrize("mudos", [(40, 55, 70), (20, 21, 22)], ids=["espalhados", "seguidos"])
def test_tres_numeros_sem_resposta_nao_param_a_empresa(mudos):
    svrs = SvrsSeries({(s, n): chave(n, "2611", s) for s in ("001", "002") for n in range(1, 91)})
    for n in mudos:
        svrs.forcado[("001", n)] = "999"
    portal, conhecidos, status = _rodadas(svrs, {s: chave(90, "2611", s) for s in ("001", "002")}, range(8))
    assert conhecidos["002"] == set(range(1, 91))
    assert conhecidos["001"] == set(range(1, 91)) - set(mudos)
    assert status[-1] == "ok"
    assert portal["001"]["vagos"] == sorted(mudos) and all(portal["001"]["vagos_estado"][str(n)]["inconclusiva"] for n in mudos)


def test_servico_fora_do_ar_continua_parando_a_rodada_sem_registrar_nada():
    svrs = SvrsSeries({("001", n): chave(n, "2611") for n in range(1, 91)})
    for n in range(1, 100):
        svrs.forcado[("001", n)] = "108"
    portal, conhecidos, status = _rodadas(svrs, {"001": chave(90, "2611")}, range(3))
    assert status == ["erro"] * 3 and portal["001"]["vagos"] == []
    assert len(svrs.pedidos) == 3 * nfce.LIMITE_INCONCLUSIVAS, "a cota até parar mudou"


@pytest.mark.parametrize("limite", [5000, 60])
def test_referencia_nova_acima_de_um_pulo_procura_o_intervalo(limite):
    svrs = SvrsSeries({("001", n): chave(n, "2611") for n in [*range(1, 201), *range(1000, 1101)]})
    s = _serie(1100, menor_consultado=1, maior_numero=200, conhecidos=set(range(1, 201)))
    for _ in range(40):
        try:
            nfce.descobrir(_cliente(svrs, limite), s, historico=300, tolerancia=5, hoje=DIA)
        except nfce.Pausa:
            continue
        break
    assert s.conhecidos == {*range(1, 201), *range(1000, 1101)}
    assert s.vagos == list(range(201, 1000))


def _ate_acabar(svrs, s, limite=150, historico=300):
    for rodada in range(1, 60):
        try:
            nfce.descobrir_series(_cliente(svrs, limite), [s], historico, 5)
            return rodada
        except nfce.Pausa:
            s.achadas.clear()
    raise AssertionError("a busca não terminou")


@pytest.mark.parametrize("cstat", ["217", "526", "110", "101"])
def test_qualquer_resposta_da_referencia_mostra_que_o_servico_esta_no_ar(cstat):
    svrs = SvrsSeries({(s, n): chave(n, "2611", s) for s in ("001", "002") for n in range(1, 61)})
    svrs.forcado.update({("001", 40): "999", ("001", 41): "999", ("001", 60): cstat})
    _, conhecidos, status = _rodadas(svrs, {s: chave(60, "2611", s) for s in ("001", "002")}, range(3))
    assert status[-1] == "ok"
    assert conhecidos["002"] == set(range(1, 61)) and conhecidos["001"] >= set(range(1, 60)) - {40, 41}


def test_referencia_nova_muito_acima_procura_todas_as_notas_do_meio_sem_marcar_fora_da_sequencia():
    svrs = SvrsSeries({("001", n): chave(n, "2611") for n in range(1, 3001)})
    s = _serie(3000, menor_consultado=1, maior_numero=200, conhecidos=set(range(1, 201)))
    _ate_acabar(svrs, s)
    assert s.conhecidos == set(range(1, 3001)) and s.vagos == [] and not s.reaproveitadas


@pytest.mark.parametrize("enviou_xml", [False, True], ids=["so-a-chave", "com-xml"])
def test_salto_acima_do_limite_para_e_a_referencia_no_meio_dele_retoma(enviou_xml):
    """1..200, 500..520 e 9.000..9.010. O salto não é percorrido inteiro; a chave da nota 520 acha as do meio."""
    notas = {("001", n): chave(n, "2611") for n in [*range(1, 201), *range(500, 521), *range(9000, 9011)]}
    svrs = SvrsSeries(notas)
    s = _serie(9010, menor_consultado=1, maior_numero=200, conhecidos=set(range(1, 201)))
    _ate_acabar(svrs, s)
    assert s.conhecidos == {*range(1, 201), *range(9000, 9011)}
    assert len(svrs.pedidos) < nfce.VAZIOS_ENTRE_REFERENCIAS + 200
    s.referencia, antes = chave(520, "2611"), len(svrs.pedidos)
    if enviou_xml:
        s.conhecidos.add(520)
    _ate_acabar(svrs, s)
    assert s.conhecidos == {*range(1, 201), *range(500, 521), *range(9000, 9011)}
    assert len(svrs.pedidos) - antes < 800


def test_referencia_abaixo_de_um_salto_acha_o_comeco_do_mes_sem_percorrer_o_salto():
    """É o que a tela pede: informar a última nota antes do salto."""
    svrs = SvrsSeries({("001", n): chave(n, "2611") for n in [*range(1, 201), *range(10_000, 10_101)]})
    s = _serie(10_100)
    _ate_acabar(svrs, s)
    assert min(s.conhecidos) == 10_000
    s.referencia = chave(200, "2611")
    svrs.notas[("001", 10_101)] = chave(10_101, "2611")
    antes = len(svrs.pedidos)
    _ate_acabar(svrs, s)
    assert s.conhecidos == {*range(1, 201), *range(10_000, 10_102)}
    assert len(svrs.pedidos) - antes < 230 and len(s.vagos) <= 5


def test_pausa_antes_de_procurar_o_intervalo_nao_o_esquece():
    svrs = SvrsSeries({("001", n): chave(n, "2611") for n in range(1, 206)})
    s = _serie(204, menor_consultado=1, maior_numero=200, conhecidos=set(range(1, 201)))
    with pytest.raises(nfce.Pausa):
        nfce.descobrir_series(_cliente(svrs, 1), [s], 300, 5)
    assert {201, 202, 203} <= set(s.vagos)
    _ate_acabar(svrs, s)
    assert s.conhecidos == set(range(1, 206))


def _rodada_unica(svrs, conhecidos, ref, **serie):
    return nfce.monitorar(_cliente(svrs, 500), {"org_id": ORG, "cnpj": "11222333000181", "danfe": False, "conhecidos": {"001": conhecidos},
        "series": [{"serie": "001", "chave_referencia": chave(ref, "2611"), "maior_numero": ref, "menor_consultado": 1, "vagos": [], **serie}]},
        "/tmp", {})


def test_rodada_que_acaba_em_silencio_confirma_o_servico_antes_de_dar_por_concluida():
    svrs = SvrsSeries({("001", n): chave(n, "2611") for n in range(1, 21)})
    normal = svrs.post
    def cai_na_quinta(url, data, headers, timeout):  # 21 a 24 vazios; da 5ª consulta em diante o serviço está fora
        if len(svrs.pedidos) >= 4:
            svrs.forcado.update({("001", n): "108" for n in range(1, 30)})
        return normal(url, data, headers, timeout)
    svrs.post = cai_na_quinta
    r = _rodada_unica(svrs, list(range(1, 21)), 20)
    assert r.status == "erro" and r.espera_minutos == 61 and len(svrs.pedidos) == 6
    svrs.post = normal
    svrs.forcado.clear()
    assert _rodada_unica(svrs, list(range(1, 21)), 20).status == "ok"


def test_referencia_e_outro_numero_que_nunca_respondem_nao_param_a_empresa():
    svrs = SvrsSeries({("001", n): chave(n, "2611") for n in range(1, 21)})
    svrs.forcado.update({("001", 20): "999", ("001", 25): "999"})
    assert _rodada_unica(svrs, list(range(1, 21)), 20).status == "ok"
    svrs.forcado[("001", 24)] = "999"
    assert _rodada_unica(svrs, list(range(1, 21)), 20).status == "ok"


def test_intervalo_para_na_nota_mais_antiga_que_duas_competencias():
    """PO-78-19: a atual e as duas anteriores. Empresa parada em agosto (nº 200) e religada em dezembro."""
    mes = lambda n: "2608" if n <= 1000 else "2609" if n <= 2000 else "2610" if n <= 2400 else "2611" if n <= 2800 else "2612"  # noqa: E731
    svrs = SvrsSeries({("001", n): chave(n, mes(n)) for n in range(1, 3001)})
    s = nfce.EstadoSerie("001", chave(3000, "2612"), 200, 1, [], set(range(1, 201)), mes_anterior=True)
    hoje = date(2026, 12, 10)
    def rodar():
        for _ in range(40):
            try:
                return nfce.descobrir(_cliente(svrs, 150), s, 300, 5, hoje=hoje)
            except nfce.Pausa:
                continue
        raise AssertionError("a busca não terminou")
    rodar()
    assert s.conhecidos == {*range(1, 201), *range(2000, 3001)} and s.vagos == []
    assert len(svrs.pedidos) <= 1001 + 7 * 5  # os números até o teto e as notas novas de cada uma das 7 rodadas
    antes = len(svrs.pedidos)
    rodar()
    assert len(svrs.pedidos) - antes == 5, "voltou a procurar o que ficou de fora do teto"


# ---------------------------------------------------------------- PO-78-37: número de um salto é consultado uma vez
def _em_dias(svrs, s, dias, inicio=DIA):
    """Consultas de cada dia, com quantas rodadas forem precisas."""
    por_dia = []
    for d in range(dias):
        antes = len(svrs.pedidos)
        for _ in range(60):
            try:
                nfce.descobrir(_cliente(svrs, 150), s, 300, 5, hoje=inicio + timedelta(days=d))
                break
            except nfce.Pausa:
                continue
        por_dia.append(len(svrs.pedidos) - antes)
    return por_dia


def test_numero_de_um_salto_e_consultado_uma_vez_so():
    svrs = SvrsSeries({("001", n): chave(n, "2611") for n in [*range(1, 201), *range(1900, 1951)]})
    s = _serie(1950, menor_consultado=1, maior_numero=200, conhecidos=set(range(1, 201)))
    dias = _em_dias(svrs, s, 4)
    assert dias[1:] == [5, 5, 5], "o salto foi consultado de novo"
    assert s.vagos == list(range(201, 1900)) and all(s.vagos_estado[str(n)] == {"salto": True} for n in s.vagos)
    assert s.conhecidos == {*range(1, 201), *range(1900, 1951)}


@pytest.mark.parametrize("quantos,diaria", [(nfce.SALTO_MINIMO, True), (nfce.SALTO_MINIMO + 1, False)])
def test_ate_cem_numeros_seguidos_pode_ser_contingencia_e_continua_todo_dia(quantos, diaria):
    """Venda em contingência é transmitida depois das seguintes: os números ficam sem nota por um ou dois dias."""
    ultima = 200 + quantos
    svrs = SvrsSeries({("001", n): chave(n, "2611") for n in [*range(1, 201), *range(ultima + 1, ultima + 11)]})
    s = _serie(ultima + 10, menor_consultado=1, maior_numero=200, conhecidos=set(range(1, 201)))
    assert (_em_dias(svrs, s, 2)[1] == quantos + 5) is diaria
    svrs.notas.update({("001", n): chave(n, "2611") for n in range(201, ultima + 1)})
    _em_dias(svrs, s, 1, DIA + timedelta(days=2))
    assert (s.vagos == []) is diaria


def test_numero_do_salto_sem_resposta_da_sefaz_continua_pendente():
    svrs = SvrsSeries({("001", n): chave(n, "2611") for n in [*range(1, 201), *range(1000, 1011)]})
    svrs.forcado[("001", 500)] = "999"
    s = _serie(1010, menor_consultado=1, maior_numero=200, conhecidos=set(range(1, 201)))
    _em_dias(svrs, s, 1)
    assert s.vagos_estado["500"]["inconclusiva"] and s.vagos_estado["501"] == {"salto": True}
    svrs.forcado.clear()
    svrs.notas[("001", 500)] = chave(500, "2611")
    _em_dias(svrs, s, 1, DIA + timedelta(days=1))
    assert 500 in s.conhecidos


@pytest.mark.parametrize("enviou_xml", [False, True], ids=["so-a-chave", "com-xml"])
def test_nota_informada_dentro_do_salto_reabre_a_busca(enviou_xml):
    svrs = SvrsSeries({("001", n): chave(n, "2611") for n in [*range(1, 201), *range(1000, 1011)]})
    s = _serie(1010, menor_consultado=1, maior_numero=200, conhecidos=set(range(1, 201)))
    _em_dias(svrs, s, 1)
    svrs.notas.update({("001", n): chave(n, "2611") for n in range(500, 531)})  # transmitidas depois da consulta
    s.referencia = chave(520, "2611")
    if enviou_xml:
        s.conhecidos.add(520)
    dias = _em_dias(svrs, s, 2, DIA + timedelta(days=1))
    assert set(range(500, 531)) <= s.conhecidos and not set(s.vagos) & s.conhecidos
    assert dias[0] < 400 and dias[1] == 5


# Achados do revisor C sobre 5befb3f
@pytest.mark.parametrize("cstat", ["613", "562"])
def test_numero_que_a_sefaz_diz_existir_nao_vira_salto(cstat):
    svrs = SvrsSeries({("001", n): chave(n, "2611") for n in [*range(1, 201), *range(1000, 1011)]})
    svrs.forcado.update({("001", n): cstat for n in range(500, 520)})  # existe com outra chave, que não veio na resposta
    s = _serie(1010, menor_consultado=1, maior_numero=200, conhecidos=set(range(1, 201)))
    _em_dias(svrs, s, 1)
    assert s.vagos_estado["499"] == {"salto": True} and not s.vagos_estado["500"].get("salto")
    svrs.forcado.clear()
    svrs.notas.update({("001", n): chave(n, "2611") for n in range(500, 520)})
    _em_dias(svrs, s, 1, DIA + timedelta(days=1))
    assert set(range(500, 520)) <= s.conhecidos


def test_numero_sem_resposta_no_caminho_nao_interrompe_a_busca_reaberta():
    svrs = SvrsSeries({("001", n): chave(n, "2611") for n in [*range(1, 201), *range(1000, 1011)]})
    svrs.forcado[("001", 495)] = "999"
    s = _serie(1010, menor_consultado=1, maior_numero=200, conhecidos=set(range(1, 201)))
    _em_dias(svrs, s, 1)
    svrs.notas.update({("001", n): chave(n, "2611") for n in range(480, 521)})
    s.referencia = chave(520, "2611")
    _em_dias(svrs, s, 2, DIA + timedelta(days=1))
    assert set(range(480, 521)) - {495} <= s.conhecidos


def test_queda_na_rodada_da_nota_informada_nao_perde_as_notas_logo_acima():
    svrs = SvrsSeries({("001", n): chave(n, "2611") for n in [*range(1, 201), *range(1000, 1011)]})
    s = _serie(1010, menor_consultado=1, maior_numero=200, conhecidos=set(range(1, 201)))
    _em_dias(svrs, s, 1)
    svrs.notas.update({("001", n): chave(n, "2611") for n in range(500, 531)})
    s.referencia, amanha = chave(520, "2611"), DIA + timedelta(days=1)
    with pytest.raises(nfce.Pausa):
        nfce.descobrir(_cliente(svrs, 0), s, 300, 5, hoje=amanha)
    s.conhecidos.add(520)  # o portal já gravou a nota informada
    _em_dias(svrs, s, 2, amanha)
    for _ in range(4):
        nfce.descobrir(_cliente(svrs, 150), s, 300, 5, hoje=amanha)
    assert set(range(500, 531)) <= s.conhecidos


def test_busca_para_tras_pela_metade_nao_pede_ciencia_de_um_salto_que_nao_existe():
    svrs = SvrsSeries({("001", n): chave(n, "2611") for n in range(900, 951)})
    s = _serie(950)
    for _ in range(12):
        try:
            nfce.descobrir(_cliente(svrs, 40), s, 300, 5, hoje=DIA)
            break
        except nfce.Pausa:
            assert not any(e.get("salto") for e in s.vagos_estado.values()), sorted(s.vagos_estado)[:3]
    assert s.vagos == []


@pytest.mark.parametrize("cstat", ["526", "731", "252"])
def test_recusa_da_consulta_nao_vira_nota_existente(cstat):
    """A SEFAZ recusou a chave consultada: nada diz que existe nota com aquele número."""
    svrs = SvrsSeries({("001", n): chave(n, "2611") for n in [*range(1, 201), *range(1000, 1011)]})
    svrs.forcado.update({("001", n): cstat for n in range(201, 1000)})
    s = _serie(1010, menor_consultado=1, maior_numero=200, conhecidos=set(range(1, 201)))
    assert _em_dias(svrs, s, 2)[1] == 5
    assert not any(e.get("existe") for e in s.vagos_estado.values())


def test_bloco_que_chega_tarde_dentro_do_salto_e_achado_no_mesmo_dia():
    svrs = SvrsSeries({("001", n): chave(n, "2611") for n in [*range(1, 201), *range(1000, 1011)]})
    s = _serie(1010, menor_consultado=1, maior_numero=200, conhecidos=set(range(1, 201)))
    svrs.forcado[("001", 500)] = "562"
    _em_dias(svrs, s, 1)
    svrs.forcado.clear()
    svrs.notas.update({("001", n): chave(n, "2611") for n in range(440, 561)})
    _em_dias(svrs, s, 1, DIA + timedelta(days=1))
    assert set(range(440, 561)) <= s.conhecidos


def test_dois_xmls_enviados_dentro_do_salto_nao_prendem_a_busca():
    """O escritório envia a 503 e, antes da rodada, a 520: as duas já estão gravadas como nota, e só a 520 é a referência."""
    svrs = SvrsSeries({("001", n): chave(n, "2611") for n in [*range(1, 201), *range(500, 521), *range(1000, 1011)]})
    s = _serie(1010, menor_consultado=1, maior_numero=1010, conhecidos={*range(1, 201), 503, 520, *range(1000, 1011)},
               vagos=list(range(201, 1000)), vagos_estado={str(n): {"salto": True} for n in range(201, 1000)})
    s.referencia = chave(520, "2611")
    _em_dias(svrs, s, 1)
    assert set(range(500, 521)) <= s.conhecidos
    assert not s.conhecidos & set(s.vagos), "nota gravada continuou como número sem nota"
    assert not any(e.get("novo") for e in s.vagos_estado.values()), "o aviso do salto ficaria escondido"
