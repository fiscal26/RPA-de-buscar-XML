"""PO-78-38 em PostgreSQL real: suspender e liberar enquanto o robô reserva, registra MEI e entrega, e enquanto pessoas pedem
e cancelam. Nestas operações não há impasse (deadlock) com a suspensão; o que resta com o MEI está no desenho. Nenhuma coleta viva depois da suspensão e nenhuma de volta depois da liberação."""
import pytest

from test_spec02_d4_pausa_pg_real_b import ADMIN, _espera, _pid
from test_spec02_entrega_pg_real import A, Sessao, _banco, _psql, pg, pytestmark  # noqa: F401

VIVAS = "select count(*) from xml_tarefas where status in ('pendente','processando')"
# espera entre a primeira trava e a segunda: sem ela o cruzamento quase nunca acontece
LENTO = """create function lento() returns trigger language plpgsql as $$ begin perform pg_sleep(random() * 0.01); return new; end $$;
  create trigger zz_lento before update on xml_tarefas for each row execute function lento();
  create trigger zz_lento before update on organizacoes for each row execute function lento();"""


def _pedir(origem, acao="null", atuais="null"):
    tabela, tipos = ("xml_empresas", "'nfe_saida','mei'") if origem == "sefaz" else ("xml_nfse_empresas", "'nfse_emitidas'")
    mes = "(date_trunc('month', now()) - (random() * 3)::int * interval '1 month')::date"
    return f"""select count(xml_agendar_pedido('{A}', null, m, m, now(), '{origem}', 'x',
      (select jsonb_agg(jsonb_build_object('id', id, 'tipos', array[{tipos}])) from {tabela} where org_id='{A}'), null, true, {atuais}, {acao}))
      from (select {mes} m) x"""


def _qualquer(status):
    return f"(select * from xml_tarefas where status='{status}' and tentativa_id is not null order by random() limit 1) t"


ATUAL = "(select array_agg(id) from (select id from xml_agendamentos where origem='%s' order by random() limit 2) z)"
OPERACOES = {
    "robo": ["select count(*) from xml_atf_reservar_lote('r', '', 15)",
             f"select xml_mei_registrar_tarefa_reservada(t.id, t.tentativa_id, t.org_id, t.ie, '{{}}'::jsonb) from {_qualquer('processando')}",
             f"select xml_atualizar_tarefa_reservada(t.id, t.tentativa_id, '{{}}') from {_qualquer('processando')}"],
    "entrega": [f"""select xml_entrega_registrar(t.id, t.tentativa_id, '{{"status":"concluido"}}',
                    jsonb_build_array(jsonb_build_object('servico','nfe_saida','caminho','a/'||t.ie,'md5',md5(random()::text),'tamanho',1))) from {_qualquer(s)}"""
                for s in ("processando", "cancelado")]
    + [f"select xml_entrega_anotar(t.id, t.tentativa_id, 'x') from {_qualquer('entregando')}"],
    "pessoa1": [_pedir("sefaz"), _pedir("nfse", "'cancelar'", ATUAL % "nfse"), _pedir("sefaz", "'cancelar'", ATUAL % "sefaz")],
    "pessoa2": ["select xml_cancelar_agendamento(id) from (select id from xml_agendamentos order by random() limit 1) z",
                "select xml_pausar_agendamento(id, random() < .5) from (select id from xml_agendamentos order by random() limit 1) z"],
    "admin": [f"update organizacoes set ativo=false where id='{A}'", f"update organizacoes set ativo=true where id='{A}'"],
}


@pytest.mark.parametrize("rodada", range(2))
def test_tudo_ao_mesmo_tempo_sem_impasse(pg, rodada):  # noqa: F811
    banco = _banco(pg, 4)
    _psql(pg, banco, ADMIN + f"""update xml_empresas set tipos='{{nfe_saida,mei}}';
      insert into xml_nfse_empresas(org_id,cnpj,nome,tipos) select org_id,cnpj,nome,'{{nfse_emitidas}}' from xml_empresas;""" + LENTO)
    sessoes = {nome: Sessao(pg, banco) for nome in OPERACOES}
    try:
        for nome, ops in OPERACOES.items():
            sessoes[nome].enviar("\n".join(f"{ops[i % len(ops)]};" for i in range(45)))
        saidas = {nome: s.ler(90) for nome, s in sessoes.items()}
    finally:
        for s in sessoes.values():
            s.fechar()
    erros = [linha for texto in saidas.values() for linha in texto.splitlines() if "ERROR" in linha]
    assert not [e for e in erros if "deadlock" in e], erros
    assert not [e for e in erros if not any(ok in e for ok in ("Escritório inativo", "Pedido repetido", "Pedido alterado por outra pessoa"))], erros
    _psql(pg, banco, f"update organizacoes set ativo=false where id='{A}'")
    assert _psql(pg, banco, VIVAS) == "0"
    _psql(pg, banco, f"update organizacoes set ativo=true where id='{A}'")
    assert _psql(pg, banco, VIVAS) == "0"


def test_suspensao_espera_a_reserva_aberta_e_a_cancela(pg):  # noqa: F811
    banco = _banco(pg, 2)
    robo, admin = Sessao(pg, banco), Sessao(pg, banco)
    try:
        _psql(pg, banco, _pedir("sefaz"))
        p_robo, p_admin = _pid(robo), _pid(admin)
        robo.enviar("begin; select count(*) from xml_atf_reservar_lote('r', '', 15)")
        assert robo.ler() == "2"
        admin.enviar(f"update organizacoes set ativo=false where id='{A}'")
        assert _espera(pg, banco, p_admin, p_robo) == "advisory"
        robo.enviar("commit")
        robo.ler(), admin.ler()
        assert _psql(pg, banco, "select string_agg(distinct status || ':' || (parada_ate > now())::text, ',') from xml_tarefas") == "cancelado:true"
    finally:
        robo.fechar(), admin.fechar()


def test_pedido_que_cruza_com_a_suspensao_e_cancelado_na_liberacao(pg):  # noqa: F811
    banco = _banco(pg, 1)
    pessoa = Sessao(pg, banco)
    try:
        # o pedido já conferiu que o escritório está ativo e ainda não terminou quando a suspensão entra
        _psql(pg, banco, "create function trava() returns trigger language plpgsql as $$ begin perform pg_advisory_xact_lock(77); return null; end $$;"
                         "create trigger trava after insert on xml_tarefas for each statement execute function trava();")
        trava = Sessao(pg, banco)
        trava.enviar("begin; select pg_advisory_xact_lock(77)")
        trava.ler()
        p_pessoa, p_trava = _pid(pessoa), _pid(trava)
        pessoa.enviar(_pedir("sefaz"))
        assert _espera(pg, banco, p_pessoa, p_trava) == "advisory"
        _psql(pg, banco, f"update organizacoes set ativo=false where id='{A}'")
        trava.enviar("commit")
        trava.ler(), trava.fechar()
        assert pessoa.ler() == "1" and _psql(pg, banco, VIVAS) != "0"
        assert _psql(pg, banco, "select count(*) from xml_atf_reservar_lote('r', '', 15)") == "0", "suspenso, ninguém o coleta"
        _psql(pg, banco, f"update organizacoes set ativo=true where id='{A}'")
        assert _psql(pg, banco, VIVAS) == "0"
    finally:
        pessoa.fechar()


def test_trocar_o_pedido_de_nfse_durante_a_suspensao_nao_trava_os_dois(pg):  # noqa: F811
    """O pedido novo cancela o atual logo no começo e só toma a fila no fim: se cancelar não a tomasse antes, a suspensão
    ficaria com a fila esperando a tarefa, e o pedido com a tarefa esperando a fila."""
    banco = _banco(pg, 1)
    _psql(pg, banco, "insert into xml_nfse_empresas(org_id,cnpj,nome,tipos) select org_id,cnpj,nome,'{nfse_emitidas}' from xml_empresas;" + _pedir("nfse"))
    pessoa, admin = Sessao(pg, banco), Sessao(pg, banco)
    try:
        p_pessoa, p_admin = _pid(pessoa), _pid(admin)
        pessoa.enviar(f"begin; select xml_pedido_cancelar(id, '{A}') from xml_agendamentos")
        assert pessoa.ler() == "1"
        admin.enviar(f"update organizacoes set ativo=false where id='{A}'")
        assert _espera(pg, banco, p_admin, p_pessoa) == "advisory", "a suspensão espera antes de travar qualquer coisa"
        pessoa.enviar(_pedir("nfse") + "; commit")
        assert "ERROR" not in pessoa.ler() and "ERROR" not in admin.ler()
        assert _psql(pg, banco, f"{VIVAS}") == "0"
    finally:
        pessoa.fechar(), admin.fechar()


def test_registro_do_mei_espera_o_escritorio_sem_segurar_a_tarefa(pg):  # noqa: F811
    """A suspensão trava o escritório e depois as tarefas. O registro do MEI, no meio da coleta, segue a mesma ordem."""
    banco = _banco(pg, 1)
    _psql(pg, banco, "update xml_empresas set tipos='{nfe_saida,mei}';" + _pedir("sefaz"))
    _psql(pg, banco, "select count(*) from xml_atf_reservar_lote('r', '', 15)")
    admin, robo = Sessao(pg, banco), Sessao(pg, banco)
    try:
        p_admin, p_robo = _pid(admin), _pid(robo)
        admin.enviar(f"begin; update organizacoes set nome='x' where id='{A}'")
        admin.ler()
        robo.enviar(f"select xml_mei_registrar_tarefa_reservada(t.id, t.tentativa_id, t.org_id, t.ie, '{{}}'::jsonb) from {_qualquer('processando')}")
        _espera(pg, banco, p_robo, p_admin)
        assert _psql(pg, banco, "select count(*) from (select 1 from xml_tarefas where status='processando' for update nowait) t") == "1"
        admin.enviar("commit")
        assert "ERROR" not in admin.ler() and "ERROR" not in robo.ler()
    finally:
        admin.fechar(), robo.fechar()
