"""PO-78-17: número vago pendente de reconsulta: uma vez por dia, dentro da competência (dias 29 a 31: até o dia 2)."""
from datetime import date

import nfce
from test_nfce import chave
from test_nfce import SvrsFalsa, _cliente  # noqa: F401


def test_prazo_do_vago_e_o_fim_da_competencia_ou_o_dia_2_se_visto_nos_dias_29_a_31():
    assert nfce.prazo_do_vago(date(2026, 12, 10)) == date(2026, 12, 31)
    assert nfce.prazo_do_vago(date(2026, 12, 28)) == date(2026, 12, 31)
    assert nfce.prazo_do_vago(date(2026, 12, 29)) == date(2027, 1, 2)
    assert nfce.prazo_do_vago(date(2026, 12, 31)) == date(2027, 1, 2)   # vale mesmo sendo dia não útil
    assert nfce.prazo_do_vago(date(2026, 2, 28)) == date(2026, 3, 2)    # último dia de fevereiro também vai até o dia 2
    assert nfce.prazo_do_vago(date(2026, 2, 27)) == date(2026, 2, 28)
    assert nfce.prazo_do_vago(date(2028, 2, 28)) == date(2028, 2, 29)   # bissexto: o último dia é o 29
    assert nfce.prazo_do_vago(date(2028, 2, 29)) == date(2028, 3, 2)
    assert nfce.prazo_do_vago(date(2026, 4, 30)) == date(2026, 5, 2)


def _serie(vagos, estado):
    return nfce.EstadoSerie("001", chave(2581, "2611"), maior_numero=2583, menor_consultado=2551, vagos=list(vagos),
                            conhecidos={2578, 2581}, vagos_estado=estado)


def test_vago_e_reconsultado_uma_vez_por_dia_e_so_ate_o_prazo():
    est = {"2579": {"visto": "2026-12-10", "ultima": "2026-12-10"}}
    assert nfce.vagos_a_reconsultar(_serie([2579], est), date(2026, 12, 10)) == []          # já conferido hoje
    assert nfce.vagos_a_reconsultar(_serie([2579], est), date(2026, 12, 11)) == [2579]      # amanhã confere de novo
    assert nfce.vagos_a_reconsultar(_serie([2579], est), date(2026, 12, 31)) == [2579]      # último dia da competência
    assert nfce.vagos_a_reconsultar(_serie([2579], est), date(2027, 1, 1)) == []            # passou do prazo: encerrado
    visto_29 = {"2579": {"visto": "2026-12-29", "ultima": "2026-12-31"}}
    assert nfce.vagos_a_reconsultar(_serie([2579], visto_29), date(2027, 1, 1)) == [2579]   # dias 1 e 2 do mês seguinte
    assert nfce.vagos_a_reconsultar(_serie([2579], visto_29), date(2027, 1, 3)) == []


def test_vago_sem_registro_anterior_a_regra_comeca_hoje():
    assert nfce.vagos_a_reconsultar(_serie([2579], {}), date(2026, 12, 11)) == [2579]


def test_vago_vencido_fica_encerrado_no_portal_e_nao_e_mais_consultado():
    s = _serie([2579], {"2579": {"visto": "2026-11-10", "ultima": "2026-11-30"}})
    svrs = SvrsFalsa({})
    nfce.descobrir(_cliente(svrs), s, historico=3, tolerancia=1, hoje=date(2026, 12, 11))
    assert s.vagos == [2579] and s.vagos_estado["2579"]["encerrado"] is True
    assert all(n != 2579 for n in [int(c[25:34]) for c in svrs.pedidos]), "não consultou o vago vencido"
