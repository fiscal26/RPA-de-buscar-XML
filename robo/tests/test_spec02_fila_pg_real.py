"""Spec 02, D4 e D5 em PostgreSQL real: agendar pausando ou cancelando o atual, "Reprocessar agora" e a reserva do robô
ao mesmo tempo. Cenários do revisor C: nenhum impasse (deadlock), e a mesma empresa não fica ativa em dois pedidos."""
import time

import pytest

from test_spec02_d4_pausa_pg_real_b import _espera, _pedido, _pid
from test_spec02_entrega_pg_real import A, Sessao, _banco, _psql, pg, pytestmark  # noqa: F401


def test_reprocessar_agora_espera_a_reserva_e_nao_apaga_o_que_ja_saiu(pg):  # noqa: F811
    banco = _banco(pg, 2)
    ag = _pedido(pg, banco)
    _psql(pg, banco, f"""update xml_tarefas set status='erro', detalhes='{{"nfe_saida":{{"situacao":"erro"}}}}' where agendamento_id='{ag}';
                         update xml_agendamentos set executar_em=now() where reprocessamento_de='{ag}'""")
    filhas = f"""select string_agg(t.id || ':' || t.status, ',' order by t.id) from xml_tarefas t
                   join xml_agendamentos g on g.id=t.agendamento_id where g.reprocessamento_de='{ag}'"""
    robo, pessoa = Sessao(pg, banco), Sessao(pg, banco)
    try:
        p_robo, p_pessoa = _pid(robo), _pid(pessoa)
        robo.enviar("begin; select count(*) from xml_atf_reservar_lote('r1', '', 15)")
        assert robo.ler() == "2"
        pessoa.enviar(f"select xml_criar_reprocessamento_sefaz('{ag}', false) is not null")
        assert _espera(pg, banco, p_pessoa, p_robo) == "advisory"
        robo.enviar("commit")
        robo.ler()
        antes = _psql(pg, banco, filhas)
        assert antes.count("processando") == 2
        assert pessoa.ler() == "t"
        assert _psql(pg, banco, filhas) == antes, "o que já saiu da fila foi apagado ou refeito"
    finally:
        robo.fechar(); pessoa.fechar()


LENTO = """create function public.lento() returns trigger language plpgsql as $$ begin
    if current_setting('lab.lento', true) = '1' then perform pg_sleep(1.5); end if; return null; end $$;
  create trigger lento after insert on xml_tarefas for each statement execute function public.lento();"""
RESERVAR = "select count(*) from xml_atf_reservar_lote('r', '', 15)"


def _agendar(de: int, ate: int, filtro: str = "true", atual: str = "", acao: str = "", tipos: str = "'nfe_saida'") -> str:
    """Meses atrás. Devolve o id do primeiro pedido."""
    mes = "(date_trunc('month', now()) - interval '%d month')::date"
    return f"""select (xml_agendar_pedido('{A}', null, {mes % de}, {mes % ate}, now(), 'sefaz', 'x',
      (select jsonb_agg(jsonb_build_object('id', id, 'tipos', array[{tipos}])) from xml_empresas where org_id='{A}' and {filtro}),
      null, true, {f"array['{atual}']::uuid[]" if atual else 'null'}, {f"'{acao}'" if acao else 'null'}))[1]"""


def _com_automatica(pg, tipos="'nfe_saida'"):  # noqa: F811
    """Seis empresas com erro (e a repetição automática delas), mais um pedido atual de outro mês."""
    banco = _banco(pg, 6)
    origem = _psql(pg, banco, _agendar(3, 3, tipos=tipos))
    _psql(pg, banco, f"""update xml_tarefas set status='erro', concluido_em=now(),
        detalhes=(select jsonb_object_agg(x, '{{"situacao":"erro"}}'::jsonb) from unnest(tipos) x) where agendamento_id='{origem}';
      update xml_agendamentos set criado_em=criado_em - interval '1 hour'""")
    atual = _psql(pg, banco, _agendar(5, 5, "ie='160100001'"))
    _psql(pg, banco, f"update xml_tarefas set tentar_novamente_em=now() + interval '10 min' where agendamento_id='{atual}';" + LENTO)
    return banco, origem, atual


def _juntos(pg, banco, primeiro: str, segundo: str) -> tuple[str, str]:  # noqa: F811
    """O segundo entra enquanto o primeiro inclui as empresas do pedido novo."""
    s1, s2 = Sessao(pg, banco), Sessao(pg, banco)
    try:
        s1.enviar("set lab.lento='1'")
        s1.ler()
        s1.enviar(primeiro)
        time.sleep(0.9)
        s2.enviar(segundo)
        return s1.ler(60), s2.ler(60)
    finally:
        s1.fechar(); s2.fechar()


@pytest.mark.parametrize("acao", ["pausar", "cancelar"])
@pytest.mark.parametrize("filtro", ["true", "ie<'160100004'"], ids=["antecipa", "retira parte"])
@pytest.mark.parametrize("outra", ["reserva", "reserva no horario", "reserva com mei fora", "reprocessar agora"])
def test_agendar_mexendo_no_atual_nao_trava_com_quem_reserva_nem_com_reprocessar(pg, acao, filtro, outra):  # noqa: F811
    mei = outra == "reserva com mei fora"
    banco, origem, atual = _com_automatica(pg, "'nfe_saida','mei'" if mei else "'nfe_saida'")
    if mei:  # o acompanhamento foi pausado depois que a automática nasceu: a reserva limpa essas linhas
        _psql(pg, banco, """create or replace function public.xml_mei_pode_consultar(p_org uuid, p_documento text, p_competencia date default null)
                            returns boolean language sql stable as 'select false'""")
    if outra == "reserva no horario":
        _psql(pg, banco, "update xml_agendamentos set executar_em=clock_timestamp() + interval '600 ms' where reprocessamento_automatico")
    segundo = f"select xml_criar_reprocessamento_sefaz('{origem}', false) is not null" if outra == "reprocessar agora" else RESERVAR
    a, b = _juntos(pg, banco, _agendar(3, 2, filtro, atual, acao), segundo)
    assert "ERROR" not in a + b, (a, b)


def test_agendar_e_reprocessar_agora_juntos_nao_deixam_a_empresa_em_dois_pedidos(pg):  # noqa: F811
    banco, origem, _ = _com_automatica(pg)
    _psql(pg, banco, "delete from xml_agendamentos where reprocessamento_automatico")
    a, b = _juntos(pg, banco, _agendar(3, 3, "ie='160100001'"), f"select xml_criar_reprocessamento_sefaz('{origem}', false) is not null")
    assert "ERROR" not in a and b == "t"
    assert _psql(pg, banco, """select count(*) from (select t.ie from xml_tarefas t join xml_agendamentos g on g.id=t.agendamento_id
      where t.status='pendente' group by t.ie, g.competencia having count(*) > 1) x""") == "0"


@pytest.mark.parametrize("acao", ["pausar", "cancelar"])
def test_mei_agendar_mexendo_no_atual_nao_trava_com_o_robo_que_termina_a_ultima_empresa(pg, acao):  # noqa: F811
    """O resultado com erro cria a automática, e o gatilho do MEI dela pedia o CNPJ que quem agenda segura."""
    banco, mei = _banco(pg, 1), "'nfe_saida','mei'"
    atual = _psql(pg, banco, _agendar(3, 3, tipos=mei))
    assert _psql(pg, banco, RESERVAR) == "1"
    _psql(pg, banco, LENTO)
    a, b = _juntos(pg, banco, _agendar(2, 2, atual=atual, acao=acao, tipos=mei), """
      select xml_atualizar_tarefa_reservada(id, tentativa_id,
        '{"status":"erro","detalhes":{"nfe_saida":{"situacao":"erro"},"mei":{"situacao":"erro"}}}') from xml_tarefas where status='processando'""")
    assert "ERROR" not in a and b == "t", (a, b)


def test_automatica_cancelada_por_outra_pessoa_durante_o_agendamento_nao_some_com_o_mes_pedido(pg):  # noqa: F811
    banco, _, _ = _com_automatica(pg)
    _psql(pg, banco, "create or replace function public.sou_admin() returns boolean language sql stable as 'select true'")
    pedido = _agendar(3, 2)
    a, b = _juntos(pg, banco, "\\set VERBOSITY sqlstate\n" + pedido,
                   "select xml_cancelar_agendamento(id) from xml_agendamentos where reprocessamento_automatico")
    assert "40001" in a and b == "6", (a, b)  # o portal repete sozinho neste código
    _psql(pg, banco, pedido)
    assert _psql(pg, banco, """select count(*) from xml_tarefas t join xml_agendamentos g on g.id=t.agendamento_id
      where t.status='pendente' and g.competencia=(date_trunc('month', now()) - interval '3 month')::date""") == "6"
