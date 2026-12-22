"""Spec 02, D5 em PostgreSQL real: "Reprocessar agora" no instante em que a repetição automática sai da fila."""
from test_spec02_d4_pausa_pg_real_b import _espera, _pedido, _pid
from test_spec02_entrega_pg_real import Sessao, _banco, _psql, pg, pytestmark  # noqa: F401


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
