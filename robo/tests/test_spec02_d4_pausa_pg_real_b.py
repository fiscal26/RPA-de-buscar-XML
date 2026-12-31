"""Spec 02 / D4, P6 (revisor B, antes da implementação): pausar e reservar ao mesmo tempo, em PostgreSQL real com
duas sessões. Ou a empresa já estava em coleta quando a pausa valeu, ou não sai. Nunca uma reserva gravada depois
de "Pausado" (pausa gravada sem nenhuma empresa em coleta visível). Contrato: V1.0.0-SPEC02-DESENHO.md, D4.
Pulado sem /var/tmp/lvlab/pg17. Dados fictícios."""
from __future__ import annotations

import time

import pytest

from test_spec02_entrega_pg_real import A, Sessao, _banco, _psql, pg  # noqa: F401

ADMIN = "create or replace function public.sou_admin() returns boolean language sql stable as 'select true';"


def _pedido(sock, banco) -> str:
    _psql(sock, banco, ADMIN)
    return _psql(sock, banco, f"""select (xml_agendar_periodo('{A}'::uuid, null, date_trunc('month', now())::date,
      date_trunc('month', now())::date, now(), 'sefaz', 'x',
      (select jsonb_agg(jsonb_build_object('id', id, 'tipos', array['nfe_saida'])) from xml_empresas where org_id='{A}'), null))[1]""")


def _terminou(s: Sessao, prazo: float = 1.5) -> str | None:
    try:
        return s.ler(prazo)
    except TimeoutError:
        return None


@pytest.mark.parametrize("rodada", range(3))
def test_p6_reserva_aberta_e_pausa_ao_mesmo_tempo(pg, rodada):  # noqa: F811
    """A reserva ainda sem commit quando a pausa chega: a pausa espera, ou a reserva não pode valer depois dela."""
    banco = _banco(pg, 2)
    ag = _pedido(pg, banco)
    s1, s2 = Sessao(pg, banco), Sessao(pg, banco)
    try:
        s1.enviar("begin; select count(*) from xml_atf_reservar_lote('r1', '', 15)")
        assert s1.ler() == "2"
        s2.enviar(f"select xml_pausar_agendamento('{ag}'::uuid, true)")
        pausou_antes = _terminou(s2) is not None
        s1.enviar("commit")
        s1.ler()
        if not pausou_antes:
            s2.ler(30)
        em_coleta = _psql(pg, banco, f"select count(*) from xml_tarefas where agendamento_id='{ag}' and status='processando'")
        assert _psql(pg, banco, f"select pausado_em is not null from xml_agendamentos where id='{ag}'") == "t"
        assert not (pausou_antes and em_coleta != "0"), "a pausa voltou antes e a reserva aberta valeu depois dela"
    finally:
        s1.fechar(); s2.fechar()


@pytest.mark.parametrize("rodada", range(3))
def test_p6_pausa_aberta_e_reserva_ao_mesmo_tempo(pg, rodada):  # noqa: F811
    """A pausa ainda sem commit quando a reserva chega: a reserva que só termina depois da pausa não traz o pedido."""
    banco = _banco(pg, 2)
    ag = _pedido(pg, banco)
    s1, s2 = Sessao(pg, banco), Sessao(pg, banco)
    try:
        s2.enviar(f"begin; select xml_pausar_agendamento('{ag}'::uuid, true)")
        s2.ler()
        s1.enviar("select count(*) from xml_atf_reservar_lote('r1', '', 15)")
        antes = _terminou(s1)
        s2.enviar("commit")
        s2.ler()
        depois = antes if antes is not None else s1.ler(30)
        if antes is None:
            assert depois == "0", "a reserva terminou depois da pausa e mesmo assim trouxe empresas do pedido pausado"
        time.sleep(0.1)
        assert _psql(pg, banco, f"select pausado_em is not null from xml_agendamentos where id='{ag}'") == "t"
    finally:
        s1.fechar(); s2.fechar()


def test_p6_pausado_nao_sai(pg):  # noqa: F811
    banco = _banco(pg, 2)
    ag = _pedido(pg, banco)
    _psql(pg, banco, f"select xml_pausar_agendamento('{ag}'::uuid, true)")
    assert _psql(pg, banco, "select count(*) from xml_atf_reservar_lote('r1', '', 15)") == "0"


# Rodada 4: prova direta de que um espera o outro. Em vez de inferir pelo tempo, pergunta ao próprio PostgreSQL quem
# está bloqueando quem (pg_blocking_pids) enquanto a primeira transação segue aberta.
def _pid(s: Sessao) -> int:
    s.enviar("select pg_backend_pid()")
    return int(s.ler())


def _espera(sock, banco, pid: int, por: int, prazo: float = 10) -> str:
    fim = time.time() + prazo
    while time.time() < fim:
        r = _psql(sock, banco, f"""select coalesce((select string_agg(l.locktype, ',') from pg_locks l
                                                      where l.pid = {pid} and not l.granted), '?')
                                   where {por} = any(pg_blocking_pids({pid}))""")
        if r:
            return r
        time.sleep(0.05)
    raise AssertionError(f"a sessão {pid} não ficou esperando a {por}")


def test_p6_pausa_espera_a_reserva_aberta_e_devolve_o_que_nao_comecou(pg):  # noqa: F811
    banco = _banco(pg, 2)
    ag = _pedido(pg, banco)
    s1, s2 = Sessao(pg, banco), Sessao(pg, banco)
    try:
        p1, p2 = _pid(s1), _pid(s2)
        s1.enviar("begin; select count(*) from xml_atf_reservar_lote('r1', '', 15)")
        assert s1.ler() == "2"
        s2.enviar(f"select xml_pausar_agendamento('{ag}'::uuid, true)")
        print("pausa espera por:", _espera(pg, banco, p2, p1))
        assert _terminou(s2, 0.5) is None, "a pausa voltou com a reserva ainda aberta"
        s1.enviar("commit")
        s1.ler()
        assert s2.ler(30) == "t"
        assert _psql(pg, banco, f"""select string_agg(status || ':' || (tentativa_id is null)::text, ',')
                                      from xml_tarefas where agendamento_id='{ag}'""") == "pendente:true,pendente:true"
        assert _psql(pg, banco, "select count(*) from xml_atf_reservar_lote('r2', '', 15)") == "0"
    finally:
        s1.fechar(); s2.fechar()


def test_p6_reserva_espera_a_pausa_aberta_e_nao_traz_o_pedido(pg):  # noqa: F811
    banco = _banco(pg, 2)
    ag = _pedido(pg, banco)
    s1, s2 = Sessao(pg, banco), Sessao(pg, banco)
    try:
        p1, p2 = _pid(s1), _pid(s2)
        s2.enviar(f"begin; select xml_pausar_agendamento('{ag}'::uuid, true)")
        assert s2.ler() == "t"
        s1.enviar("select count(*) from xml_atf_reservar_lote('r1', '', 15)")
        print("reserva espera por:", _espera(pg, banco, p1, p2))
        assert _terminou(s1, 0.5) is None, "a reserva voltou com a pausa ainda aberta"
        s2.enviar("commit")
        s2.ler()
        assert s1.ler(30) == "0"
    finally:
        s1.fechar(); s2.fechar()
