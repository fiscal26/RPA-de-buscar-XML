"""Testes escritos para matar mutantes que sobreviveram aos testes do item 3 (subagente B7)."""
import re
from datetime import date, datetime, timedelta, timezone

import pytest

import nfce
import nfe
import nfe_emitidas as ne
import test_nfce as tn
import test_nfe_emitidas as tne
from nfe_exemplo import chave as nchave, contexto_recebidas, doczip, proc_evento, proc_nfe, ret_dist
from test_item3_qualidade import Nfce, Nfe, SvrsRoteirizada, _empresa_docs, notas_do_mes, series_iniciais
from test_nfe import AmbienteFalso, _cliente as _cliente_nfe

ORG, CNPJ = tn.ORG, tn.CNPJ


# --------------------------------------------------------------- vagos_estado atravessa as rodadas (uma vez por dia)
@pytest.mark.parametrize("ad", [pytest.param(Nfce, id="nfce"), pytest.param(Nfe, id="nfe")])
def test_segunda_rodada_no_mesmo_dia_nao_reconsulta_o_vago_e_o_dia_seguinte_sim(ad, tmp_path, monkeypatch):
    """Mata: monitorar() descartar o vagos_estado vindo do portal (cada rodada reconsultaria o vago e o prazo nunca venceria)."""
    dia = {"d": date(2026, 12, 10)}
    monkeypatch.setattr(nfce, "hoje_fortaleza", lambda: dia["d"])
    notas = notas_do_mes(ad)
    refs = {s["serie"]: s["chave_referencia"] for s in series_iniciais(ad)}
    conhecidos = {"001": [n for n in notas if n < 9000 and n != 2559], "002": [n for n in notas if n >= 9000]}

    def rodada(series):
        svrs = SvrsRoteirizada(notas)
        emp = ad.empresa(series, conhecidos=conhecidos)
        r = ad.rodar(svrs, emp, tmp_path, {"historico": 30, "pdf": False, "danfe": False})
        return svrs, [dict(s.para_portal(), chave_referencia=refs[s.serie]) for s in r.series]

    def vago(svrs):
        return [c for c in svrs.pedidos if int(c[25:34]) == 2579 and c[22:25] == "001"]

    svrs1, series = rodada(series_iniciais(ad))
    assert vago(svrs1) and series[0]["vagos"] == [2579] and series[0]["vagos_estado"]["2579"]["ultima"] == "2026-12-10"
    svrs2, series = rodada(series)
    assert vago(svrs2) == [], "segunda rodada do mesmo dia reconsultou o vago"
    dia["d"] = date(2026, 12, 11)
    svrs3, series = rodada(series)
    assert len(vago(svrs3)) == 1, "no dia seguinte o vago volta a ser conferido uma vez"
    dia["d"] = date(2027, 1, 1)   # passou do fim da competência em que foi visto (10/12)
    svrs4, series = rodada(series)
    assert vago(svrs4) == [] and series[0]["vagos_estado"]["2579"]["encerrado"] is True


def test_vago_na_ultima_data_do_prazo_ainda_nao_e_marcado_encerrado():
    """Mata `hoje >= prazo` no fechamento de descobrir(): no último dia ele ainda é reconsultado e fica pendente."""
    s = nfce.EstadoSerie("001", tn.chave(2583, "2611"), maior_numero=2583, menor_consultado=2551, vagos=[2579],
                         conhecidos={2578, 2581}, vagos_estado={"2579": {"visto": "2026-12-10", "ultima": "2026-12-30"}})
    nfce.descobrir(tn._cliente(tn.SvrsFalsa({})), s, historico=3, tolerancia=1, hoje=date(2026, 12, 31))
    assert s.vagos_estado["2579"].get("encerrado") is not True and s.vagos_estado["2579"]["ultima"] == "2026-12-31"
    nfce.descobrir(tn._cliente(tn.SvrsFalsa({})), s, historico=3, tolerancia=1, hoje=date(2027, 1, 1))
    assert s.vagos_estado["2579"]["encerrado"] is True


def test_vago_visto_dia_29_e_reconsultado_ate_o_dia_2_inclusive_e_nao_no_3():
    est = {"2579": {"visto": "2026-12-29", "ultima": "2027-01-01"}}
    mk = lambda: nfce.EstadoSerie("001", tn.chave(2583, "2611"), 2583, 2551, [2579], {2578, 2581}, vagos_estado=dict(est))
    assert nfce.vagos_a_reconsultar(mk(), date(2027, 1, 2)) == [2579]
    assert nfce.vagos_a_reconsultar(mk(), date(2027, 1, 3)) == []


def test_data_do_vago_usa_o_dia_de_fortaleza_e_nao_o_utc(monkeypatch):
    """Mata hoje_fortaleza() em UTC: 22h de 31/12 em Fortaleza já é 01h de 01/01 em UTC (prazo iria de 02/01 a 31/01)."""
    import datetime as dt

    class Falso(dt.datetime):
        @classmethod
        def now(cls, tz=None):
            return dt.datetime(2027, 1, 1, 1, 0, tzinfo=dt.timezone.utc).astimezone(tz)
    monkeypatch.setattr(nfce, "datetime", Falso)
    assert nfce.hoje_fortaleza() == date(2026, 12, 31)


# --------------------------------------------------------------- NSU
class AmbienteQueCai(AmbienteFalso):
    """Falha de rede (exceção) a partir da consulta com ultNSU >= `cai_em`."""
    def __init__(self, lotes, cai_em):
        super().__init__(lotes)
        self.cai_em = cai_em

    def post(self, url, data, headers, timeout):
        m = re.search(r"<ultNSU>(\d+)</ultNSU>", data.decode())
        if m and int(m.group(1)) >= self.cai_em:
            raise OSError("rede caiu")
        return super().post(url, data, headers, timeout)


def test_queda_de_rede_numa_pagina_seguinte_preserva_o_avanco_das_anteriores(tmp_path):
    """Mata: re-lançar o ErroSefaz de transporte depois de a página 1 já estar gravada (rodada perderia o NSU 2 -> 656)."""
    amb = AmbienteQueCai({0: ret_dist("138", 2, 9, [doczip(1, "procNFe_v4.00.xsd", proc_nfe(1)),
                                                      doczip(2, "procNFe_v4.00.xsd", proc_nfe(2))])}, cai_em=2)
    r = nfe.monitorar(_cliente_nfe(amb), 0, tmp_path, contexto_recebidas())
    assert r.ult_nsu == 2 and r.novas_completas == 2
    assert "leitura parou no NSU 2" in r.aviso and r.espera_minutos == 61


def test_queda_de_rede_na_primeira_pagina_continua_sendo_erro_da_rodada(tmp_path):
    amb = AmbienteQueCai({}, cai_em=0)
    with pytest.raises(nfe.ErroSefaz):
        nfe.monitorar(_cliente_nfe(amb), 0, tmp_path, contexto_recebidas())


def test_evento_que_nao_grava_nao_avanca_o_nsu(tmp_path, monkeypatch):
    """Mata: engolir o OSError de salvar_evento (o cancelamento do NSU 2 sumiria para sempre)."""
    amb = AmbienteFalso({0: ret_dist("138", 2, 2, [doczip(1, "procNFe_v4.00.xsd", proc_nfe(1)),
                                                    doczip(2, "procEventoNFe_v1.00.xsd", proc_evento(1))])})

    def falha(*a, **k):
        raise OSError("disco cheio")
    monkeypatch.setattr(nfe, "salvar_evento", falha)
    r = nfe.monitorar(_cliente_nfe(amb), 0, tmp_path, contexto_recebidas())
    assert r.ult_nsu == 1 and "NSU 2 não pôde ser gravado" in r.aviso and r.espera_minutos == 61


def test_documentos_fora_de_ordem_na_pagina_nao_fazem_o_nsu_pular_a_nota_que_falhou(tmp_path, monkeypatch):
    """Mata: tirar o sorted(): com o NSU 3 antes do 2, a falha do 2 deixaria o cursor em 3 e a nota 2 se perderia."""
    amb = AmbienteFalso({0: ret_dist("138", 3, 3, [doczip(3, "procNFe_v4.00.xsd", proc_nfe(3)),
                                                    doczip(1, "procNFe_v4.00.xsd", proc_nfe(1)),
                                                    doczip(2, "procNFe_v4.00.xsd", proc_nfe(2))])})
    original = nfe.salvar_nota

    def falha_na_segunda(destino, contexto, nota, xml, pdf=True):
        if nota.chave == nchave(2):
            raise OSError("disco cheio")
        return original(destino, contexto, nota, xml, pdf)
    monkeypatch.setattr(nfe, "salvar_nota", falha_na_segunda)
    r = nfe.monitorar(_cliente_nfe(amb), 0, tmp_path, contexto_recebidas())
    assert r.ult_nsu == 1 and r.espera_minutos == 61


# --------------------------------------------------------------- rodízio da fila de XML das NF-e emitidas
def test_nfe_emitidas_rodizio_da_fila_de_xml_muda_de_janela_a_cada_rodada(tmp_path):
    """Mata: `fila[:limite]` em nfe_emitidas (as mesmas 30 primeiras prenderiam a fila inteira)."""
    chaves = [Nfe.chave(n) for n in range(100, 160)]
    vistos = set()
    for rodada in range(12):
        portal = tne.PortalFalso()
        ne.monitorar(Nfe.cliente(tn.SvrsFalsa({})), _empresa_docs(chaves), tmp_path / str(rodada),
                     {"xml_por_rodada": 30, "rodizio": rodada, "pdf": False}, portal=portal)
        vistos |= set(portal.pedidos)
    assert vistos == set(chaves)


# --------------------------------------------------------------- cota da rodada: nota nova antes de vago
def test_cota_curta_gasta_primeiro_com_a_nota_nova_e_so_depois_com_os_vagos():
    """Mata a inversão de ordem em descobrir(): reconsultar vagos antes de olhar para a frente consome a cota e a nota nova espera."""
    notas = {n: {"chave": tn.chave(n, "2611")} for n in (2578, 2581, 2583, 2584)}
    s = nfce.EstadoSerie("001", tn.chave(2583, "2611"), maior_numero=2583, menor_consultado=2578, vagos=[2579, 2580, 2582],
                         conhecidos={2578, 2581, 2583}, vagos_estado={str(n): {"visto": "2026-12-01", "ultima": "2026-12-09"}
                                                                      for n in (2579, 2580, 2582)})
    with pytest.raises(nfce.Pausa):
        nfce.descobrir(tn._cliente(tn.SvrsFalsa(notas), limite=2), s, historico=5, tolerancia=3, hoje=date(2026, 12, 10))
    assert 2584 in s.achadas, "a nota nova ficou para depois dos vagos"
