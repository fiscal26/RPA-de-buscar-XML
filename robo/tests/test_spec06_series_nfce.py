"""Spec 06, R40: várias séries, cota por rodada, reinício (processo morto no meio, nada chega ao portal) e
avanço entre séries. Oráculo próprio: conta os pedidos de cada rodada e as notas conhecidas por série. Dados fictícios, sem rede."""
from collections import Counter

import pytest

import nfce
from test_nfce import ORG, chave
from test_spec05_repro import SvrsSeries, _cliente


class Queda(BaseException):
    pass


class SvrsQueCai(SvrsSeries):
    def __init__(self, notas, cair_em: dict[int, int]):
        super().__init__(notas)
        self.rodada, self.cair_em, self.na_rodada = 0, cair_em, 0

    def post(self, url, data, headers, timeout):
        self.na_rodada += 1
        if self.cair_em.get(self.rodada) == self.na_rodada:
            raise Queda("robô reiniciado no meio da rodada")
        return super().post(url, data, headers, timeout)


def _rodar(totais, cair_em, rodadas=30, cota=150):
    notas = {(s, n): chave(n, "2611", s) for s, total in totais.items() for n in range(1, total + 1)}
    svrs = SvrsQueCai(notas, cair_em)
    series = {s: {"serie": s, "chave_referencia": chave(total, "2611", s), "maior_numero": None, "menor_consultado": None,
                  "vagos": [], "vagos_estado": {}, "mes_anterior": False} for s, total in totais.items()}
    conhecidos = {s: set() for s in totais}
    pendentes: dict[str, bool] = {}
    por_rodada, completa_em, quedas = [], {}, 0
    for rodada in range(rodadas):
        svrs.rodada, svrs.na_rodada = rodada, 0
        inicio = len(svrs.pedidos)
        empresa = {"org_id": ORG, "cnpj": "11222333000181", "danfe": False,
                   "series": [dict(v) for v in series.values()],
                   "conhecidos": {s: sorted(v) for s, v in conhecidos.items()},
                   "situacao": [{"chave": c, "pendente": True} for c, p in pendentes.items() if p]}
        try:
            r = nfce.monitorar(_cliente(svrs, cota), empresa, None, {})
        except Queda:
            quedas += 1
            por_rodada.append(svrs.na_rodada)
            continue  # nada foi ao portal
        por_rodada.append(len(svrs.pedidos) - inicio)
        assert r.status in ("ok", "aviso"), (rodada, r.status, r.mensagem)
        for s in r.series:  # mesma fusão do xml_nfce_concluir (least/greatest)
            p, g = s.para_portal(), series[s.serie]
            g["maior_numero"] = max(filter(None, [g["maior_numero"], p["maior_numero"]]), default=None)
            if p["menor_consultado"] is not None:
                g["menor_consultado"] = min(filter(None, [g["menor_consultado"], p["menor_consultado"]]))
            g["vagos"], g["vagos_estado"] = p["vagos"], p["vagos_estado"]
        for n in r.notas.values():
            conhecidos[n.serie].add(n.numero)
            pendentes[n.chave] = not n.situacao_consultada and pendentes.get(n.chave, True)
        for s, total in totais.items():
            if s not in completa_em and conhecidos[s] == set(range(1, total + 1)):
                completa_em[s] = rodada
    return svrs, conhecidos, por_rodada, completa_em, quedas


TOTAIS = {"001": 330, "002": 400, "003": 12}


@pytest.mark.parametrize("cair_em", [{}, {1: 70, 4: 149, 7: 1}], ids=["controle", "tres-quedas"])
def test_series_cota_reinicio_e_avanco(cair_em):
    svrs, conhecidos, por_rodada, completa_em, quedas = _rodar(TOTAIS, cair_em)
    assert quedas == len(cair_em)
    assert max(por_rodada) <= 150, f"cota estourada: {por_rodada}"
    falta = {s: total - len(conhecidos[s]) for s, total in TOTAIS.items() if conhecidos[s] != set(range(1, total + 1))}
    assert not falta, f"notas não achadas: {falta}; pedidos por rodada {por_rodada}"
    # nenhum número de nota já conhecida (e com situação conferida) é pedido de novo sem motivo
    repetidos = Counter(svrs.pedidos)
    excesso = sum(v - 1 for v in repetidos.values() if v > 1)
    print(f"\npedidos por rodada {por_rodada}; completas em {completa_em}; total {len(svrs.pedidos)}; repetidos {excesso}")
    assert excesso <= 150 * len(cair_em), excesso  # só o que a queda perdeu é refeito
    assert len(svrs.pedidos) <= 2 * sum(TOTAIS.values()) + 15 * len(por_rodada) + 150 * len(cair_em) + 100, len(svrs.pedidos)
