"""A NFS-e na pasta nova vista pelo escritório, com PostgreSQL real, fila real, Portal Nacional e Drive de mentira. O primeiro percurso foi
escrito pelo revisor B na validação da etapa 7b: agosto sai pela pasta antiga; liga a rota; setembro espera a pasta e é entregue; outubro só
em pedido cancelado; a nota cancelada chega em novembro; suspensão e liberação; pausa só da NFS-e; agosto muda e vai à pasta nova. Os outros
cobrem o que o banco recusa sozinho, sem depender de o robô ou a tela conferirem antes."""
import pytest

import entrega_drive
from drive_de_mentira import DriveDeMentira
from entrega_drive import EntregaDrive
from publicador_pasta import PublicadorPasta
from test_nfse import C1, C2, C3, C4, DONO, chaves  # noqa: F401
from test_spec02_entrega_pg_real import A, pg, pytestmark  # noqa: F401
from test_spec03_nfse_pasta_pg import BASE, IE, OUTRA_IE, mes, resumo
from test_spec03_nfse_percurso_pg import lab  # noqa: F401
from test_spec03_nfse_refeito import evento, nota

B = "00000000-0000-4000-8000-0000000000b2"
C5 = f"2507507{5:043d}"


@pytest.fixture
def e(lab):  # noqa: F811
    lab.sql(f"""update xml_nfse_empresas set tipos='{{nfse_emitidas,nfse_recebidas,nfse_retencoes,nfse_pdf}}', codigo='7';
      insert into xml_empresas(org_id,ie,cnpj,codigo,nome) values('{A}','{IE}','{DONO}','7','Prestadora');
      insert into organizacoes(id,nome) values('{B}','Vizinho');
      update organizacoes set drive_rotas='{{"sefaz_pb":"preparando","nfse_nacional":"preparando"}}' where id='{B}';
      update organizacoes set drive_rotas='{{"sefaz_pb":"nova","nfse_nacional":"nova"}}' where id='{B}';""")
    lab.drive = DriveDeMentira()
    lab.drive.pastas(BASE)
    robo = lab.fila
    robo.entrega_drive = EntregaDrive(lab.raiz, "gdrive:RPA")
    robo.entrega_drive.pasta = PublicadorPasta(lab.raiz, "gdrive:RPA", lab.drive, robo.portal)

    def passada(vezes=1):
        for _ in range(vezes):
            robo.entrega_drive._espera.clear()
            robo.entrega_drive.processar(robo.portal.atualizar_tarefa_reservada, motivo=robo.portal.motivo_recusa, banco=robo.portal)

    def pasta():
        arvore = lab.drive.arvore()
        assert all(len(d) == 1 for d in arvore.values()), "dois arquivos com o mesmo nome"
        return {c.removeprefix(f"{BASE}/"): resumo(c, d[0]) for c, d in arvore.items()}

    def rota(sefaz, da_nfse):
        lab.sql(f"""update organizacoes set drive_rotas='{{"sefaz_pb":"{sefaz}","nfse_nacional":"{da_nfse}"}}' where id='{A}'""")

    def como(org, sql, admin=False):
        """O portal: authenticated, com a organização e o papel de quem está na tela. Tudo volta no fim."""
        return lab.sql(f"""begin; grant usage on schema public to authenticated;
          create or replace function public.sou_admin() returns boolean language sql stable as 'select {str(admin).lower()}';
          create or replace function public.minha_org() returns uuid language sql stable as 'select ''{org}''::uuid';
          set local role authenticated; {sql}; rollback;""")

    original = lab.pedir

    def pedir(*a, **k):
        lab.sql("update xml_agendamentos set criado_em = criado_em - interval '1 hour'")
        return original(*a, **k)
    lab.pedir, lab.passada, lab.pasta, lab.rota, lab.como = pedir, passada, pasta, rota, como
    lab.tarefa = lambda id_: lab.sql(f"select status || '|' || mensagem from xml_tarefas where id='{id_}'").split("|", 1)
    return lab


def _ligar(e):
    e.rota("preparando", "preparando")
    e.rota("nova", "nova")
    assert e.sql(f"select xml_pasta_nomear('{A}','{IE}','7','Prestadora','')") == "ok"


def _erro(e, org, sql):
    with pytest.raises((RuntimeError, AssertionError)) as falha:
        e.como(org, sql)
    return str(falha.value)


def test_percurso_completo_da_nfse_na_pasta_nova(e):
    # A. sem rota: nada da pasta nova é gravado e o pedido termina como antes
    t = e.pedir("2026-08", [nota(1, C4, "4", mes="2026-08")])
    assert t["status"] == "concluido" and not list(e.raiz.rglob("entrega.json")) and e.pasta() == {}
    # B. ligar: a da NFS-e não chega a "nova" sem a do ATF
    e.sql(f"""update organizacoes set drive_rotas='{{"sefaz_pb":"preparando","nfse_nacional":"preparando"}}' where id='{A}'""")
    with pytest.raises((RuntimeError, AssertionError), match="só pode ser ligada com a do ATF"):
        e.rota("preparando", "nova")
    e.rota("nova", "preparando")
    e.rota("nova", "nova")
    with pytest.raises((RuntimeError, AssertionError), match="não é permitido"):
        e.sql(f"update organizacoes set drive_rotas='{{\"sefaz_pb\":\"nova\"}}' where id='{A}'")
    # C. setembro espera a pasta; a tela do escritório mostra só o dele
    set_ = e.pedir("2026-09", [nota(2, C1, "1"), nota(3, C2, "2")])
    assert set_["status"] == "entregando"
    e.passada()
    assert e.pasta() == {} and e.tarefa(set_["id"]) == ["entregando", entrega_drive.SEM_PASTA]
    meu = e.como(A, "select string_agg(ie||':'||esperando||':'||pode_mudar, ' ' order by ie) from xml_pastas_portal()")
    assert meu == f"{IE}:1:true", meu
    assert e.como(A, "select string_agg(org_id||':'||cnpj||':'||ie||':'||ligada||':'||problema, ' ') from xml_pastas_nfse_portal()") == f"{A}:{DONO}:{IE}:false:"
    assert e.como(B, f"select count(*) from xml_pastas_nfse_portal() where org_id='{A}'") == "0"
    assert e.como(B, f"select count(*) from xml_pastas_portal() where org_id='{A}'") == "0"
    assert "Só a LotiVisse" in _erro(e, A, f"select xml_pasta_desligar_nfse('{A}','{DONO}')")
    assert "permission denied" in _erro(e, A, f"select xml_pasta_da_nfse('{A}','{DONO}')")
    assert e.como(A, f"select xml_pasta_nomear('{A}','{IE}','7','Prestadora','')") == "ok"
    e.sql(f"select xml_pasta_nomear('{A}','{IE}','7','Prestadora','')")  # o begin/rollback desfez: agora de verdade
    e.passada()
    assert e.pasta() == mes("1 2", (1, 2)) and e.tarefa(set_["id"])[0] == "concluido"
    assert e.como(A, "select ligada from xml_pastas_nfse_portal()") == "t"
    assert e.como(A, f"select pode_mudar from xml_pastas_portal() where ie='{IE}'") == "f", "depois da entrega, só a LotiVisse"
    # D. outubro só num pedido cancelado: nada vai
    setembro = e.pasta()
    out = e.pedir("2026-10", [evento(4, C1), nota(5, C3, "3", mes="2026-10")])
    e.sql(f"select xml_cancelar_agendamento('{out['agendamento_id']}')")
    e.passada(2)
    assert e.pasta() == setembro and e.tarefa(out["id"])[0] == "cancelado"
    # E. o pedido seguinte leva a nota cancelada de setembro, com aviso; outubro fica
    nov = e.pedir("2026-11", [])
    e.passada()
    depois_de_novembro = mes("2", (2,), (1,), aviso=True)
    assert e.pasta() == depois_de_novembro and e.tarefa(nov["id"])[0] in ("concluido", "sem_notas")
    assert "Aviso do Sistema - NFS-e.txt" in e.sql(f"select detalhes::text from xml_tarefas where id='{nov['id']}'")
    # F. outubro pedido de novo; suspensão segura, liberação entrega
    out2 = e.pedir("2026-10", [])
    e.sql(f"update organizacoes set ativo=false where id='{A}'")
    e.passada()
    assert e.pasta() == depois_de_novembro
    e.sql(f"update organizacoes set ativo=true where id='{A}'")
    e.passada()
    outubro = mes("3", (3,), quando="102026")
    assert e.pasta() == {**depois_de_novembro, **outubro} and e.tarefa(out2["id"])[0] == "concluido"
    # G. pausa só da NFS-e: o cancelamento da nota 3 espera; a volta termina
    dez = e.pedir("2026-12", [evento(6, C3)])
    e.rota("nova", "pausada")
    e.passada()
    assert e.pasta() == {**depois_de_novembro, **outubro} and e.tarefa(dez["id"]) == ["entregando", entrega_drive.PAUSADA]
    e.rota("nova", "nova")
    e.passada()
    assert e.pasta() == {**depois_de_novembro, **mes("", (), (3,), quando="102026", aviso=True)}
    # H. agosto, recebido pela pasta antiga, muda: vai inteiro para a nova, com aviso
    dez2 = e.pedir("2026-12", [nota(7, C5, "5", mes="2026-08")])
    e.passada(2)
    agosto = {k: v for k, v in e.pasta().items() if "082026" in k}
    assert agosto.get("Empresas/7-Prestadora/082026/NFS-e Emitidas 082026.xml") == "4 5" and "Empresas/7-Prestadora/082026/Aviso do Sistema - NFS-e.txt" in agosto
    # I. nada pendente, e o faturamento acompanha
    assert e.sql("select count(*) from xml_entregas where estado in ('pendente','conflito')") == "0"
    assert e.sql("select count(*) from xml_tarefas where status in ('entregando','processando','pendente')") == "0", e.sql("select string_agg(status, ' ') from xml_tarefas")
    assert e.tarefa(dez2["id"])[0] == "sem_notas", "o pedido só corrigiu agosto: dezembro não teve nota"


def test_empresa_removida_no_meio_ainda_entrega(e):
    """Item 9 do desenho: rota, espera e encerramento pela origem do agendamento; nfse_empresa_id fica vazio quando a empresa sai."""
    _ligar(e)
    t = e.pedir("2026-09", [nota(2, C1, "1"), nota(3, C2, "2")])
    assert t["status"] == "entregando"
    e.sql(f"delete from xml_nfse_empresas where org_id='{A}'")
    assert e.sql(f"select nfse_empresa_id is null from xml_tarefas where id='{t['id']}'") == "t"
    e.rota("nova", "pausada")
    e.passada()
    assert e.pasta() == {} and e.tarefa(t["id"]) == ["entregando", entrega_drive.PAUSADA], "a pausa da NFS-e vale sem o vínculo"
    e.rota("nova", "nova")
    e.passada()
    assert e.tarefa(t["id"])[0] == "concluido" and e.pasta() == mes("1 2", (1, 2))


def test_mes_que_mudou_e_esta_pela_metade_segura_o_pedido_de_outro_mes(e):
    """Item 7 do desenho: o pedido de outubro mexeu em setembro. O banco não o encerra enquanto setembro não chegar inteiro."""
    _ligar(e)
    e.pedir("2026-09", [nota(2, C1, "1"), nota(3, C2, "2")])
    e.passada()
    t = e.pedir("2026-10", [evento(4, C1), nota(5, C3, "3", mes="2026-10")])
    arquivos = """(select jsonb_object_agg(e.caminho, jsonb_build_object('estado', 'so_na_vps', 'md5', jsonb_build_array(e.md5)))
      from xml_entrega_tarefas v join xml_entregas e on e.id = v.entrega_id where v.tarefa_id = t.id)"""
    encerrar = f"select xml_entrega_encerrar(t.id, t.tentativa_id, {arquivos}) from xml_tarefas t where t.id='{t['id']}'"
    de_setembro = "where competencia='2026-09-02' and nome like 'NFS-e Emitidas%'"
    e.sql(f"update xml_publicacoes set estado='retirar' {de_setembro}")
    assert e.sql(encerrar) == "f" and e.tarefa(t["id"])[0] == "entregando"
    e.sql(f"update xml_publicacoes set estado='publicada' {de_setembro}")
    assert e.sql(encerrar) == "t" and e.tarefa(t["id"])[0] == "concluido"


def test_com_a_nfse_pausada_o_banco_nao_aceita_decisao(e):
    _ligar(e)
    e.pedir("2026-09", [nota(2, C1, "1")])
    e.passada()
    t = e.pedir("2026-09", [])
    ficam = e.sql("select jsonb_agg(jsonb_build_object('id', id)) from xml_publicacoes where competencia='2026-09-02' and estado='publicada'")
    reserva = e.sql(f"select xml_publicador_reservar('{A}')")
    decidir = f"""select xml_pasta_decidir('{A}','{reserva}',t.id,t.tentativa_id,p.id,'2026-09-02',m.versao,'{ficam}') from xml_tarefas t, xml_pastas_entrega p
      join xml_pasta_meses m on m.pasta_id=p.id and m.competencia='2026-09-02' where t.id='{t['id']}'"""
    e.rota("nova", "pausada")
    assert e.sql(decidir) == "f", "o robô confere antes, mas a pausa pode chegar entre a conferência e a decisão"
    e.rota("nova", "nova")
    assert e.sql(decidir) == "t"


def test_nfse_ainda_em_coleta_nao_entra_na_pasta(e):
    """A antecipação (Spec 04, item 11) é só do ATF: o lote da NFS-e é um só e precisa da coleta inteira."""
    _ligar(e)
    e.pedir("2026-09", [nota(2, C1, "1")])
    e.passada()
    t = e.pedir("2026-09", [])
    ficam = e.sql("select jsonb_agg(jsonb_build_object('id', id)) from xml_publicacoes where competencia='2026-09-02' and estado='publicada'")
    reserva = e.sql(f"select xml_publicador_reservar('{A}')")
    decidir = f"""select xml_pasta_decidir('{A}','{reserva}',t.id,t.tentativa_id,p.id,'2026-09-02',m.versao,'{ficam}') from xml_tarefas t, xml_pastas_entrega p
      join xml_pasta_meses m on m.pasta_id=p.id and m.competencia='2026-09-02' where t.id='{t['id']}'"""
    e.sql(f"set session_replication_role=replica; update xml_tarefas set status='processando', reserva_ate=now() + interval '1 hour' where id='{t['id']}'")
    assert e.sql(decidir) == "f"
    e.sql(f"set session_replication_role=replica; update xml_tarefas set status='entregando' where id='{t['id']}'")
    assert e.sql(decidir) == "t"


def test_pasta_com_nfse_pedida_nao_passa_para_outra_empresa(e):
    """A inscrição saiu do cadastro, mas a NFS-e do mesmo CNPJ ainda está a caminho desta pasta."""
    _ligar(e)
    e.pedir("2026-09", [nota(2, C1, "1")])
    e.passada()
    e.pedir("2026-09", [])
    e.sql(f"delete from xml_empresas; insert into xml_empresas(org_id,ie,cnpj,codigo,nome) values('{A}','{OUTRA_IE}','99888777000166','7','Outra')")
    nomear = f"select xml_pasta_nomear('{A}','{OUTRA_IE}','7','Outra','')"
    assert e.sql(nomear) == "codigo_repetido"
    e.passada()
    assert e.sql(nomear) == "codigo_de_removida", "sem pedido a caminho, a LotiVisse pode decidir"


def test_duas_inscricoes_codigo_em_qualquer_caixa_e_o_errado_nao_se_corrige_na_pasta(e):
    _ligar(e)
    e.sql(f"insert into xml_empresas(org_id,ie,cnpj,codigo,nome) values('{A}','{OUTRA_IE}','{DONO}','8A','Prestadora 2'); update xml_nfse_empresas set codigo='9'")
    e.pedir("2026-09", [nota(2, C1, "1")])
    pode = f"select pode_mudar from xml_pastas_portal() where ie='{DONO}'"
    assert (e.como(A, pode), e.como(A, pode, admin=True)) == ("f", "f"), "corrige-se a planilha da NFS-e, e não o nome da pasta"
    e.sql("update xml_nfse_empresas set codigo='8a'")
    assert e.como(A, "select ie||problema from xml_pastas_nfse_portal()") == OUTRA_IE
    e.sql(f"select xml_pasta_nomear('{A}','{OUTRA_IE}','8A','Filial','')")
    e.passada()
    assert e.pasta() == mes("1", (1,), pasta="8A-Filial")


def test_falha_ao_guardar_a_entrega_marca_todos_os_servicos_do_pedido(e, monkeypatch):
    _ligar(e)

    def sem_disco(*a, **k):
        raise OSError("sem espaço")
    monkeypatch.setattr(e.fila.entrega_drive, "registrar", sem_disco)
    t = e.pedir("2026-09", [nota(2, C1, "1")])
    assert t["status"] == "erro" and "não pôde ser registrada" in t["mensagem"]
    assert {(t["detalhes"][s]["situacao"], t["detalhes"][s]["mensagem"]) for s in t["tipos"]} == {("erro", t["mensagem"])}
