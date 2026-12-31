"""Item 3 (progresso fiscal): resposta inconclusiva da SVRS não avança o cursor nem vira "número vago", e a fila de
documentos faz rodízio. SVRS de mentira, CNPJ fictício."""
import re

import pytest

import nfce
from test_nfce import ORG, Resposta, SvrsFalsa, _cliente, _novembro, _ret, chave


class SvrsForaDoAr(SvrsFalsa):
    """Responde `cstat` (serviço paralisado etc.) a partir da consulta `a_partir_de` e depois volta ao normal."""

    def __init__(self, notas, a_partir_de, cstat="108", volta_em=None):
        super().__init__(notas)
        self.a_partir_de, self.cstat, self.volta_em = a_partir_de, cstat, volta_em

    def post(self, url, data, headers, timeout):
        enviada = re.search(r"<chNFe>(\d{44})</chNFe>", data.decode()).group(1)
        n = len(self.pedidos) + 1
        if n >= self.a_partir_de and not (self.volta_em and n >= self.volta_em):
            self.pedidos.append(enviada)
            return Resposta(_ret(self.cstat, "Servico Paralisado Momentaneamente", enviada))
        return super().post(url, data, headers, timeout)


def _serie(numero_referencia=2583):
    return nfce.EstadoSerie("001", chave(numero_referencia, "2611"))


@pytest.mark.parametrize("cstat", ["108", "109", ""])
def test_resposta_inconclusiva_nao_vira_numero_vago_nem_avanca_o_cursor(cstat):
    svrs = SvrsForaDoAr(_novembro(), a_partir_de=4, cstat=cstat)
    s = _serie()
    with pytest.raises(nfce.Inconclusiva):
        nfce.descobrir(_cliente(svrs), s, historico=40)
    consultados = [int(c[25:34]) for c in svrs.pedidos]
    inconclusivo = consultados[-1]
    assert inconclusivo not in s.vagos, "número sem resposta foi dado como vago"
    assert s.menor_consultado is not None and s.menor_consultado > inconclusivo, "o cursor passou pelo número sem resposta"


def test_depois_da_queda_a_mesma_busca_recomeca_do_ponto_e_acha_tudo():
    notas = _novembro()
    s = _serie()
    with pytest.raises(nfce.Inconclusiva):
        nfce.descobrir(_cliente(SvrsForaDoAr(notas, a_partir_de=6)), s, historico=40)
    nfce.descobrir(_cliente(SvrsFalsa(notas)), s, historico=40)
    achados = set(s.conhecidos)
    assert all(n in achados for n in notas if n >= 2560 and n >= 2583 - 40), "nota perdida depois da queda"


def test_monitorar_com_a_svrs_fora_do_ar_marca_erro_e_nao_conta_nota_vista(tmp_path):
    svrs = SvrsForaDoAr(_novembro(), a_partir_de=1)
    empresa = {"org_id": ORG, "cnpj": "11222333000181", "series": [{"serie": "001", "chave_referencia": chave(2583, "2611")}],
               "danfe": False}
    r = nfce.monitorar(_cliente(svrs), empresa, tmp_path, {"historico": 10})
    assert r.status == "erro" and r.espera_minutos == 61
    assert not any(n.situacao_consultada for n in r.notas.values())
    assert all(not s.vagos for s in r.series)


def test_situacao_inconclusiva_de_nota_pedida_nao_fica_como_consultada(tmp_path):
    """Uma chave isolada sem resposta fica pendente e a empresa segue; só 3 respostas inconclusivas seguidas = serviço fora."""
    notas = _novembro()
    alvo = notas[2575]["chave"]
    svrs = SvrsForaDoAr(notas, a_partir_de=1)
    empresa = {"org_id": ORG, "cnpj": "11222333000181", "series": [], "danfe": False,
               "situacao": [{"chave": alvo, "pendente": True}]}
    r = nfce.monitorar(_cliente(svrs), empresa, tmp_path, {})
    assert r.status == "ok", "uma chave isolada não derruba a rodada"
    assert not r.notas.get(alvo) or not r.notas[alvo].situacao_consultada
    tres = [{"chave": notas[n]["chave"], "pendente": True} for n in (2575, 2576, 2577)]
    r = nfce.monitorar(_cliente(SvrsForaDoAr(notas, a_partir_de=1)), {**empresa, "situacao": tres}, tmp_path, {})
    assert r.status == "erro" and r.espera_minutos == 61, "3 seguidas: o serviço está fora do ar"
    assert not any(n.situacao_consultada for n in r.notas.values())


def test_numero_do_historico_que_a_svrs_nunca_responde_nao_trava_a_descoberta_para_a_frente():
    """Antes: um número com 999 fixo travava a empresa para sempre. Agora é pulado (vago pendente, volta na próxima rodada)."""
    notas = _novembro()
    ruim = 2570
    svrs = SvrsForaDoAr(notas, a_partir_de=10**6)
    original = svrs.post

    def post(url, data, headers, timeout):
        import re
        enviada = re.search(r"<chNFe>(\d{44})</chNFe>", data.decode()).group(1)
        if int(enviada[25:34]) == ruim:
            from test_nfce import Resposta, _ret
            return Resposta(_ret("999", "Erro nao catalogado", enviada))
        return original(url, data, headers, timeout)
    svrs.post = post
    s = _serie()
    nfce.descobrir(_cliente(svrs), s, historico=30, tolerancia=3)
    assert s.maior_numero >= 2583 and ruim in s.vagos and ruim not in s.conhecidos
    assert "ultima" not in s.vagos_estado[str(ruim)], "inconclusiva não gasta a reconsulta do dia"
    nfce.descobrir(_cliente(svrs), s, historico=30, tolerancia=3)   # próxima rodada: tenta de novo e continua
    assert ruim in s.vagos and s.maior_numero >= 2583


def test_rodizio_da_fila_alcanca_todos_mesmo_com_rodadas_puladas_e_fila_que_muda():
    fila = [f"c{n}" for n in range(60)]
    for passo in (1, 2, 3):  # relógio que pula rodadas não pode deixar metade da fila de fora
        vistos = set()
        for k in range(30):
            janela = nfce.janela_rodizio(fila, 30, k * passo)
            assert len(janela) == 30 and len(set(janela)) == 30
            vistos |= set(janela)
        assert vistos == set(fila), f"passo {passo}: itens nunca tentados"
    menor = fila[:45]
    assert set(nfce.janela_rodizio(menor, 30, 7)) <= set(menor)
    assert nfce.janela_rodizio(fila[:10], 30, 5) == fila[:10]
    assert nfce.janela_rodizio([], 30, 1) == [] and nfce.janela_rodizio(fila, 0, 1) == []


def test_rodizio_nota_que_falha_nao_prende_as_outras(tmp_path, monkeypatch):
    """As 30 primeiras da fila sempre falham: nas rodadas seguintes as demais são tentadas."""
    notas = {n: {"chave": chave(n, "2611")} for n in range(1, 61)}
    tentadas: list[str] = []

    def baixar(nota, *a, **k):
        tentadas.append(nota.chave)
        return "falha" if int(nota.chave[25:34]) <= 30 else ""
    monkeypatch.setattr(nfce, "baixar_documentos", baixar)
    import nfce_xml_importacao  # noqa: F401
    for rodada in range(12):  # cada rodada sorteia outra janela: em poucas rodadas todas as notas boas são tentadas
        empresa = {"org_id": ORG, "cnpj": "11222333000181", "series": [], "danfe": True,
                   "documentos": [{"chave": n["chave"]} for n in notas.values()]}
        nfce.monitorar(_cliente(SvrsFalsa(notas)), empresa, tmp_path, {"rodizio": rodada}, captcha=object())
    assert {int(c[25:34]) for c in tentadas} == set(range(1, 61))


@pytest.mark.parametrize("cstat", ["526", "236", "614", "225", "252"])
def test_chave_pendente_com_rejeicao_fixa_nao_trava_a_empresa(tmp_path, cstat):
    """Rejeição fixa de UMA chave não é falha do serviço: a rodada segue, a chave sai da fila de pendentes e a descoberta roda."""
    notas = _novembro()
    ruim = chave(1, "2501")

    class Svrs(SvrsFalsa):
        def post(self, url, data, headers, timeout):
            enviada = re.search(r"<chNFe>(\d{44})</chNFe>", data.decode()).group(1)
            if enviada == ruim:
                self.pedidos.append(enviada)
                return Resposta(_ret(cstat, "Rejeicao fixa", enviada))
            return super().post(url, data, headers, timeout)
    svrs = Svrs(notas)
    empresa = {"org_id": ORG, "cnpj": "11222333000181", "danfe": False,
               "series": [{"serie": "001", "chave_referencia": chave(2583, "2611")}],
               "situacao": [{"chave": ruim, "pendente": True}]}
    r = nfce.monitorar(_cliente(svrs), empresa, tmp_path, {"historico": 10})
    assert r.status == "ok", r.mensagem
    assert r.notas[ruim].situacao_consultada, "a chave ruim voltaria primeiro em toda rodada"
    assert any(int(c[25:34]) == 2583 for c in svrs.pedidos) and r.series[0].achadas, "a descoberta não rodou"
