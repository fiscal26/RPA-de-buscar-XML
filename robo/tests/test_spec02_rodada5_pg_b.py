"""Revisor B, rodada 5 (61a6626): o gatilho do MEI confere de novo depois da trava do CNPJ. Dois pedidos do mesmo MEI
ao mesmo tempo (por exemplo, quem agenda e a repetição automática criada pelo robô, que não passam pela mesma trava
de agendamento) criam um complemento NFS-e só. PostgreSQL 17 real, dados fictícios."""
from test_spec02_d4_pausa_pg_real_b import _espera, _pid
from test_spec02_entrega_pg_real import A, Sessao, _banco, _psql, pg, pytestmark  # noqa: F401

COMPLEMENTOS = "select count(*) from xml_agendamentos where nome_arquivo = 'Complemento NFS-e do MEI (ATF)'"


def _pedido_mei(nome: str) -> str:
    return f"""with a as (insert into xml_agendamentos(org_id, competencia, executar_em, total, origem, nome_arquivo)
                 values ('{A}', date_trunc('month', now())::date, now(), 1, 'sefaz', '{nome}') returning id)
               insert into xml_tarefas(org_id, agendamento_id, empresa_id, ie, nome, tipos)
               select '{A}', a.id, e.id, e.ie, e.nome, array['nfe_saida', 'mei'] from a, xml_empresas e where e.org_id = '{A}'"""


def test_dois_pedidos_do_mesmo_mei_ao_mesmo_tempo_criam_um_complemento(pg):  # noqa: F811
    banco = _banco(pg, 1)
    s1, s2 = Sessao(pg, banco), Sessao(pg, banco)
    try:
        p1, p2 = _pid(s1), _pid(s2)
        s1.enviar("begin; " + _pedido_mei("primeiro"))
        s1.ler()
        assert _psql(pg, banco, COMPLEMENTOS) == "0", "o complemento do primeiro ainda não é visível"
        s2.enviar(_pedido_mei("segundo"))
        assert _espera(pg, banco, p2, p1) == "advisory", "o segundo espera a trava do CNPJ"
        s1.enviar("commit")
        s1.ler()
        s2.ler(30)
        assert _psql(pg, banco, COMPLEMENTOS) == "1"
    finally:
        s1.fechar(); s2.fechar()
