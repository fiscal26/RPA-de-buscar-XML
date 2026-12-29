"""Etapa 7b: a NFS-e na pasta nova, do agendamento à pasta do Drive, com PostgreSQL real, Portal Nacional e Drive de mentira."""
import json
import re

import pytest

import entrega_drive
import nfse
import publicador_pasta
import robo_xml
from drive_de_mentira import DriveDeMentira
from entrega_drive import EntregaDrive
from publicador_pasta import PublicadorPasta
from test_nfse import C1, C2, C3, C4, DONO, chaves  # noqa: F401
from test_spec02_entrega_pg_real import A, pg, pytestmark  # noqa: F401
from test_spec03_nfse_percurso_pg import lab  # noqa: F401
from test_spec03_nfse_refeito import evento, nota
from test_spec03_publicador_pg import Queda, Vigia

BASE = f"RPA/Arquivos por empresa v2/portal/org_{A}--Contábil"
IE, OUTRA_IE = "160100003", "161234560"
AVISO = "Aviso do Sistema - NFS-e.txt"


def resumo(nome, dados):
    if nome.endswith("Aviso do Sistema - NFS-e.txt"):
        return "aviso"
    if nome.endswith(".pdf"):
        return "pdf"
    if nome.endswith(".xlsx"):
        return "planilha"
    return " ".join(str(int(c[7:])) for c in re.findall(r'Id="NFS(\d{50})"', dados.decode()))


@pytest.fixture
def e(lab, monkeypatch):  # noqa: F811
    lab.sql(f"""update xml_nfse_empresas set tipos='{{nfse_emitidas,nfse_recebidas,nfse_retencoes,nfse_pdf}}', codigo='7';
      insert into xml_empresas(org_id,ie,cnpj,codigo,nome) values('{A}','{IE}','{DONO}','7','Prestadora');
      update organizacoes set drive_rotas='{{"sefaz_pb":"preparando","nfse_nacional":"preparando"}}' where id='{A}';
      update organizacoes set drive_rotas='{{"sefaz_pb":"nova","nfse_nacional":"nova"}}' where id='{A}'""")
    lab.drive = DriveDeMentira()
    lab.drive.pastas(BASE)
    robo = lab.fila
    robo.entrega_drive = EntregaDrive(lab.raiz, "gdrive:RPA")
    robo.entrega_drive.pasta = PublicadorPasta(lab.raiz, "gdrive:RPA", lab.drive, robo.portal)

    def passada(vezes=1):
        for _ in range(vezes):
            robo.entrega_drive._espera.clear()
            robo.entrega_drive.processar(robo.portal.atualizar_tarefa_reservada, motivo=robo.portal.motivo_recusa, banco=robo.portal)

    def confirmar(ie=IE, codigo="7", nome="Prestadora", visto=""):
        return lab.sql(f"select xml_pasta_nomear('{A}','{ie}','{codigo}','{nome}','{visto}')")

    def pasta():
        arvore = lab.drive.arvore()
        assert all(len(d) == 1 for d in arvore.values()), "dois arquivos com o mesmo nome"
        return {c.removeprefix(f"{BASE}/"): resumo(c, d[0]) for c, d in arvore.items()}

    def rota(sefaz, da_nfse):
        chaves_ = [f'"{k}":"{v}"' for k, v in (("sefaz_pb", sefaz), ("nfse_nacional", da_nfse)) if v]
        lab.sql(f"update organizacoes set drive_rotas={'null' if not chaves_ else chr(39) + '{' + ','.join(chaves_) + '}' + chr(39)} where id='{A}'")

    original = lab.pedir

    def pedir(*a, **k):
        lab.sql("update xml_agendamentos set criado_em = criado_em - interval '1 hour'")  # não é o mesmo pedido repetido em seguida
        return original(*a, **k)
    lab.pedir = pedir
    lab.passada, lab.confirmar, lab.pasta, lab.rota = passada, confirmar, pasta, rota
    lab.tarefa = lambda id_: lab.sql(f"select status || '|' || mensagem from xml_tarefas where id='{id_}'").split("|", 1)
    return lab


def mes(lote, notas, canceladas=(), pasta="7-Prestadora", quando="092026", aviso=False, planilha=True):
    """A pasta esperada de um mês só com emitidas."""
    raiz, consulta = f"Empresas/{pasta}/{quando}", f"Consulta NFS-e/{pasta}/{quando}"
    chave = {1: C1, 2: C2, 3: C3, 4: C4}
    return {**({f"{raiz}/NFS-e Emitidas {quando}.xml": lote} if lote else {}),
            **({f"{raiz}/Documentos/Retenções NFS-e {quando[2:]}-{quando[:2]}.xlsx": "planilha"} if planilha else {}),
            **({f"{raiz}/{AVISO}": "aviso"} if aviso else {}),
            **{f"{consulta}/NFS-e Emitidas/{chave[n]}.{x}": str(n) if x == "xml" else "pdf" for n in notas for x in ("xml", "pdf")},
            **{f"{consulta}/Canceladas/{chave[n]}.xml": str(n) for n in canceladas}}


def _entregue(e, docs=(1, 2)):
    e.confirmar()
    t = e.pedir("2026-09", [nota(n, {1: C1, 2: C2, 3: C3}[n], str(n)) for n in docs])
    assert t["status"] == "entregando"
    e.passada()
    assert e.tarefa(t["id"])[0] == "concluido"
    return t


def test_percurso_espera_a_pasta_entrega_e_a_cancelada_sai_do_lote(e):
    t = e.pedir("2026-09", [nota(1, C1, "1"), nota(2, C2, "2")])
    assert t["status"] == "entregando" and {t["detalhes"][s]["situacao"] for s in t["tipos"]} == {"aguardando_drive"}
    assert "nfse_mes" not in t["detalhes"] and e.mei() == "2026-09-01=200.00/2", "o faturamento não espera o Drive"
    e.passada()
    assert e.pasta() == {} and e.tarefa(t["id"]) == ["entregando", entrega_drive.SEM_PASTA]
    assert e.confirmar() == "ok"
    e.passada()
    assert e.pasta() == mes("1 2", (1, 2)) and e.tarefa(t["id"])[0] == "concluido"
    detalhes = e.sql(f"select detalhes->'nfse_emitidas' from xml_tarefas where id='{t['id']}'")
    assert "2 nota(s)" in detalhes and "aguardando" not in detalhes
    # um pedido de outro mês traz o cancelamento
    t = e.pedir("2026-10", [evento(3, C1), nota(4, C3, "3", mes="2026-10")])
    e.passada()
    assert e.pasta() == {**mes("2", (2,), (1,), aviso=True), **mes("3", (3,), quando="102026")}
    assert e.sql("select string_agg(nome||':'||motivo, ' ' order by nome) from xml_publicacoes where estado='retirada' and motivo<>'substituida'") == (
        f"{C1}.pdf:cancelada {C1}.xml:cancelada")
    assert AVISO in e.sql(f"select detalhes->'nfse_emitidas'->>'mensagem' from xml_tarefas where id='{t['id']}'")
    assert e.sql(f"select detalhes->'nfse_refeitos'->>'aviso' from xml_tarefas where id='{t['id']}'") == AVISO, "é o que o sino manda abrir"
    antes = dict(e.drive.f)
    e.pedir("2026-11", [])
    e.passada()
    assert e.drive.f == antes, "nada mudou: nada é tocado"
    ultimo = "(select t.id from xml_tarefas t join xml_agendamentos a on a.id=t.agendamento_id where a.competencia='2026-11-01')"
    assert e.sql(f"select count(*) from xml_tarefas where id={ultimo} and detalhes ? 'nfse_refeitos'") == "0", "o aviso já dado não se repete"
    assert e.sql(f"select count(*) from xml_entrega_tarefas where tarefa_id={ultimo}") == "0", "mês que já chegou não é registrado de novo"


def test_pedido_que_esperou_nao_desfaz_o_mais_novo_e_os_dois_terminam(e):
    a = e.pedir("2026-09", [nota(1, C1, "1"), nota(2, C2, "2")])
    b = e.pedir("2026-09", [evento(3, C1)])
    c = e.pedir("2026-10", [evento(4, C2), nota(5, C3, "3")])
    e.sql(f"select xml_cancelar_agendamento('{c['agendamento_id']}')")  # o servidor já tem uma versão que ninguém registrou
    e.confirmar()
    e.passada(2)
    assert [e.tarefa(x["id"])[0] for x in (a, b, c)] == ["concluido", "concluido", "cancelado"]
    assert e.pasta() == mes("3", (), (1, 2), aviso=True), "o XML separado da nota que entrou vem quando o mês é pedido"
    d = e.pedir("2026-09", [])
    e.passada()
    assert e.tarefa(d["id"])[0] == "concluido" and e.sql("select count(*) from xml_entregas where estado in ('pendente','conflito')") == "0"


def test_lista_que_mudou_no_servidor_sem_pedido_que_a_registre_nao_prende_quem_espera(e, monkeypatch):
    """O pedido de outubro refaz setembro e é cancelado antes de terminar: a lista de setembro não é mais a que o banco espera."""
    e.confirmar()
    a = e.pedir("2026-09", [nota(1, C1, "1"), nota(2, C2, "2")])
    with monkeypatch.context() as m:
        publicar = nfse.publicar_arquivo

        def cancelar(caminho, escrever):
            if "102026" in caminho.parts:
                e.sql("select xml_cancelar_agendamento(a.id) from xml_agendamentos a where a.competencia='2026-10-01'")
            return publicar(caminho, escrever)
        m.setattr(nfse, "publicar_arquivo", cancelar)
        passos = [robo_xml.time.monotonic()]
        m.setattr(robo_xml.time, "monotonic", lambda: passos.append(passos[-1] + 60) or passos[-1])
        assert e.pedir("2026-10", [evento(3, C1), nota(4, C3, "3", mes="2026-10")])["status"] == "cancelado"
    [lista] = e.raiz.rglob("092026/_diagnostico/entrega.json")
    assert publicador_pasta._md5(lista.read_bytes()) not in e.sql("select string_agg(md5, ' ') from xml_entregas")
    e.passada()
    assert e.tarefa(a["id"])[0] == "concluido" and e.pasta() == mes("2", (2,), (1,), aviso=True)


@pytest.mark.parametrize("arquivo, fim", [("NFS-e Emitidas 092026.xml", "concluido"), (f"{C1}.xml", "entregando")], ids=["no lote", "na consulta"])
def test_registro_novo_no_meio_da_entrega_nao_prende_o_pedido_antigo(e, arquivo, fim):
    e.confirmar()
    a = e.pedir("2026-09", [nota(1, C1, "1")])
    original, vez = e.drive.criar, []

    def criar(*args, **k):
        if not vez and args[1] == arquivo:
            vez.append(1)
            e.novo = e.pedir("2026-09", [nota(2, C2, "2")])
        return original(*args, **k)
    e.drive.criar = criar
    e.passada()
    assert e.tarefa(a["id"])[0] == fim, "só termina com o que o banco espera agora"
    e.passada(2)
    assert [e.tarefa(x["id"])[0] for x in (a, e.novo)] == ["concluido", "concluido"] and e.pasta() == mes("1 2", (1, 2), aviso=True)


def test_pedido_cancelado_nada_publica_e_o_proximo_leva_so_o_que_ja_esteve_na_pasta(e):
    _entregue(e)
    antes = e.pasta()
    t = e.pedir("2026-10", [evento(3, C1), nota(4, C3, "3", mes="2026-10")])
    e.sql(f"select xml_cancelar_agendamento('{t['agendamento_id']}')")
    e.passada(2)
    assert e.pasta() == antes and e.tarefa(t["id"])[0] == "cancelado"
    t = e.pedir("2026-11", [])
    e.passada()
    assert e.pasta() == mes("2", (2,), (1,), aviso=True) and "09/2026" in e.sql(f"select detalhes::text from xml_tarefas where id='{t['id']}'")


def test_lote_que_fica_sem_notas_sai_e_o_que_so_falta_no_servidor_fica(e):
    _entregue(e)
    for arq in (*e.raiz.rglob(f"NFS-e Emitidas/{C2}.*"),):
        arq.unlink()
    e.pedir("2026-10", [evento(3, C1)])
    e.passada()
    assert e.pasta() == mes("2", (2,), (1,), aviso=True), "a nota 2 continua na consulta"
    e.pedir("2026-10", [evento(4, C2)])
    e.passada()
    ficou = mes("", (), (1,), aviso=True) | {f"Consulta NFS-e/7-Prestadora/092026/NFS-e Emitidas/{C2}.{x}": v for x, v in (("xml", "2"), ("pdf", "pdf"))}
    assert e.pasta() == ficou


def test_suspenso_espera_e_termina_na_liberacao(e):
    _entregue(e)
    antes = e.pasta()
    t = e.pedir("2026-10", [evento(3, C1)])
    e.sql(f"update organizacoes set ativo=false where id='{A}'")
    e.passada()
    assert e.pasta() == antes
    e.sql(f"update organizacoes set ativo=true where id='{A}'")
    e.passada()
    assert e.pasta() == mes("2", (2,), (1,), aviso=True) and e.tarefa(t["id"])[0] == "sem_notas"


def test_suspenso_no_meio_da_coleta_entrega_na_liberacao_o_mes_que_terminou(e, monkeypatch):
    """Setembro já foi refeito quando a suspensão chega; outubro, o mês pedido, não terminou."""
    _entregue(e)
    antes = e.pasta()
    with monkeypatch.context() as m:
        publicar = nfse.publicar_arquivo

        def suspender(caminho, escrever):
            if "102026" in caminho.parts and e.sql(f"select ativo from organizacoes where id='{A}'") == "t":
                e.sql(f"update organizacoes set ativo=false where id='{A}'")
            return publicar(caminho, escrever)
        m.setattr(nfse, "publicar_arquivo", suspender)
        passos = [robo_xml.time.monotonic()]
        m.setattr(robo_xml.time, "monotonic", lambda: passos.append(passos[-1] + 60) or passos[-1])  # toda pergunta confere a reserva
        t = e.pedir("2026-10", [evento(3, C1), nota(4, C3, "3", mes="2026-10")])
    assert t["status"] == "cancelado"
    e.passada()
    assert e.pasta() == antes
    e.sql(f"update organizacoes set ativo=true where id='{A}'")
    e.passada(2)
    assert e.pasta() == mes("2", (2,), (1,), aviso=True), "outubro não terminou e não vai"
    assert e.tarefa(t["id"]) == ["cancelado", "Coleta cancelada porque o escritório foi suspenso. Para continuar, faça um novo pedido."]
    assert e.sql(f"select detalhes->'nfse_refeitos'->'meses'->0->>'competencia' from xml_tarefas where id='{t['id']}'") == "2026-09"
    assert e.mei().startswith("2026-09-01=200.00/2"), "o faturamento é corrigido no pedido seguinte"


def test_pausar_so_a_nfse_para_a_nfse_e_a_volta_termina(e):
    _entregue(e)
    antes = e.pasta()
    t = e.pedir("2026-10", [evento(3, C1)])
    e.rota("nova", "pausada")
    e.passada()
    assert e.pasta() == antes and e.tarefa(t["id"]) == ["entregando", entrega_drive.PAUSADA]
    e.rota("nova", "nova")
    e.rota("pausada", "nova")
    e.passada()
    assert e.pasta() == antes and e.tarefa(t["id"])[1] == entrega_drive.PAUSADA, "a do ATF para as duas"
    e.rota("nova", "nova")
    e.passada()
    assert e.pasta() == mes("2", (2,), (1,), aviso=True)


def test_pausa_no_meio_da_troca_segura_o_resto_e_a_retomada_tambem(e):
    _entregue(e)
    original = e.drive.atualizar

    def atualizar(*a):
        e.rota("nova", "pausada")
        return original(*a)
    e.drive.atualizar = atualizar
    e.pedir("2026-10", [evento(3, C1)])
    e.passada(2)
    assert e.sql("select count(*) > 0 from xml_publicacoes where estado in ('criar','retirar')") == "t"
    assert e.sql("select count(*) from xml_pastas_pendentes()") == "0"
    e.drive.atualizar = original
    e.rota("nova", "nova")
    e.passada()
    assert e.pasta() == mes("2", (2,), (1,), aviso=True)


def test_ativacao_desfeita_encerra_sem_mandar_a_lista_para_o_drive(e):
    e.sql(f"""alter table organizacoes disable trigger xml_drive_rota_mudar; update organizacoes set
      drive_rotas='{{"sefaz_pb":"preparando","nfse_nacional":"preparando"}}' where id='{A}'; alter table organizacoes enable trigger xml_drive_rota_mudar""")
    t = e.pedir("2026-09", [nota(1, C1, "1")])
    e.passada()
    assert e.tarefa(t["id"]) == ["entregando", entrega_drive.PAUSADA]
    e.rota("", "")
    e.passada()
    assert e.tarefa(t["id"])[0] == "concluido" and e.pasta() == {}


def test_o_que_o_escritorio_apagou_so_volta_no_mes_que_ele_pede(e):
    _entregue(e)
    lote, xml = "NFS-e Emitidas 092026.xml", f"{C2}.xml"
    for nome in (lote, xml):
        e.drive.lixeira(e.drive.achar(nome))
    sem = {c: v for c, v in mes("1 2", (1, 2)).items() if not c.endswith((lote, xml))}
    e.pedir("2026-10", [])
    e.passada()
    assert e.pasta() == sem
    e.pedir("2026-10", [evento(3, C1)])  # o lote mudou: a versão nova entra; a nota 2, que não mudou, continua apagada
    e.passada()
    com_lote = {c: v for c, v in mes("2", (2,), (1,), aviso=True).items() if not c.endswith(xml)}
    assert e.pasta() == com_lote
    e.pedir("2026-09", [])
    e.passada()
    assert e.pasta() == mes("2", (2,), (1,), aviso=True)


def test_lote_que_o_escritorio_alterou_fica_e_o_novo_entra_ao_lado(e):
    _entregue(e)
    id_ = e.drive.achar("NFS-e Emitidas 092026.xml")
    e.drive.f[id_]["dados"] = b"alterado pelo escritorio"
    e.pedir("2026-10", [evento(3, C1)])
    e.passada()
    assert e.drive.f[id_]["dados"] == b"alterado pelo escritorio" and not e.drive.f[id_]["lixeira"]
    lotes = e.drive.arvore()[f"{BASE}/Empresas/7-Prestadora/092026/NFS-e Emitidas 092026.xml"]
    assert len(lotes) == 2 and any(re.findall(rb'Id="NFS(\d{50})"', d) == [C2.encode()] for d in lotes)


@pytest.mark.parametrize("depois", [False, True], ids=["antes", "depois"])
def test_queda_em_qualquer_chamada_chega_ao_mesmo_resultado(e, depois):
    """Uma queda por pedido, cada vez uma chamada adiante, trocando a nota que entra e a que sai."""
    _entregue(e)
    portal, real = e.fila.portal, e.fila.portal.rpc
    cai = 0
    while True:
        cai += 1
        vigia = Vigia()
        vigia.cai, vigia.depois = cai, depois
        valor = 100.0 + cai
        t = e.pedir("2026-10", [nota(10 + 2 * cai, C2, "2", valor=valor)] if cai < 60 else [])

        class Drive:
            def __getattr__(self, nome):
                return lambda *a, **k: vigia.chamar(nome, lambda: getattr(e.drive, nome)(*a, **k))
        portal.rpc = lambda f, **k: vigia.chamar(f, lambda: real(f, **k))
        e.fila.entrega_drive.pasta = PublicadorPasta(e.raiz, "gdrive:RPA", Drive(), portal)
        try:
            e.passada()
            caiu = False
        except Queda:
            caiu = True
        portal.rpc = real
        e.sql("delete from xml_publicadores")  # o prazo da reserva de quem morreu
        e.fila.entrega_drive.pasta = PublicadorPasta(e.raiz, "gdrive:RPA", e.drive, portal)
        e.passada()
        assert e.tarefa(t["id"])[0] in ("concluido", "sem_notas"), cai
        lote = e.drive.arvore()[f"{BASE}/Empresas/7-Prestadora/092026/NFS-e Emitidas 092026.xml"]
        assert len(lote) == 1 and f"<vServ>{valor:.2f}".encode() in lote[0], cai
        assert {c: v for c, v in e.pasta().items()} == mes("1 2", (1, 2), aviso=True), cai
        if not caiu:
            break
    assert cai > 15


def test_muitos_arquivos_continuam_na_passada_seguinte_e_o_lote_vai_antes(e, monkeypatch):
    e.confirmar()
    relogio = [0.0]
    monkeypatch.setattr(publicador_pasta.time, "monotonic", lambda: relogio[0])
    original = e.drive.criar

    def criar(*a, **k):
        relogio[0] += 50 if a[1].endswith((".pdf", ".xml")) else 0
        return original(*a, **k)
    e.drive.criar = criar
    t = e.pedir("2026-09", [nota(1, C1, "1"), nota(2, C2, "2"), nota(3, C3, "3")])
    e.passada()
    assert f"Empresas/7-Prestadora/092026/NFS-e Emitidas 092026.xml" in e.pasta()
    assert e.tarefa(t["id"]) == ["entregando", entrega_drive.OCUPADA]
    relogio[0] += 100
    e.passada()
    relogio[0] += 100
    e.passada()
    assert e.pasta() == mes("1 2 3", (1, 2, 3)) and e.tarefa(t["id"])[0] == "concluido"


def test_o_que_a_dominio_importa_de_todos_os_pedidos_vai_antes_da_consulta(e):
    e.confirmar()
    e.pedir("2026-09", [nota(1, C1, "1")])
    e.pedir("2026-10", [nota(2, C2, "2", mes="2026-10")])
    ordem, original = [], e.drive.criar

    def criar(*a, **k):
        visto = original(*a, **k)
        ordem.append(e.drive.caminho(a[0]).removeprefix(f"{BASE}/").split("/")[0])
        return visto
    e.drive.criar = criar
    e.passada()
    vieram = [o for o in ordem if o in ("Empresas", "Consulta NFS-e")]
    assert vieram == sorted(vieram, reverse=True) and len(set(vieram)) == 2


def _cancelar(e, t):
    e.sql(f"select xml_cancelar_agendamento('{t['agendamento_id']}')")


def test_mes_que_so_veio_em_pedido_cancelado_nao_vai_nem_quando_muda_e_depois_vai_sem_aviso(e):
    """N1 do C: o cancelamento de uma nota de outubro chegava no pedido de novembro e levava outubro inteiro."""
    _entregue(e)
    antes = e.pasta()
    _cancelar(e, e.pedir("2026-10", [nota(3, C3, "3", mes="2026-10"), nota(4, C4, "4", mes="2026-10")]))
    t = e.pedir("2026-11", [evento(5, C3)])
    e.passada(2)
    assert e.pasta() == antes and "nfse_refeitos" not in t["detalhes"], "ninguém recebeu outubro: não há o que avisar"
    e.pedir("2026-10", [])
    e.passada()
    assert e.pasta() == {**antes, **mes("4", (4,), (3,), quando="102026")}


@pytest.mark.parametrize("ja_pedido", [False, True], ids=["nunca pedido", "pedido antes e vazio"])
def test_servico_que_veio_em_pedido_cancelado(e, ja_pedido):
    """O que só o pedido cancelado trouxe espera ser pedido de novo. Nota nova de um serviço que o escritório já tinha recebido vazio
    é outra coisa: o lote vai com aviso, no pedido que for (PO-78-40), e as notas uma a uma quando o mês é pedido."""
    todos = e.sql("select tipos from xml_nfse_empresas")
    if not ja_pedido:
        e.sql("update xml_nfse_empresas set tipos='{nfse_emitidas,nfse_retencoes,nfse_pdf}'")
    _entregue(e)
    e.sql(f"update xml_nfse_empresas set tipos='{todos}'")
    raiz, consulta = "Empresas/7-Prestadora/092026", "Consulta NFS-e/7-Prestadora/092026/NFS-e Recebidas"
    lote, notas = {f"{raiz}/NFS-e Recebidas 092026.xml": "3"}, {f"{consulta}/{C3}.xml": "3", f"{consulta}/{C3}.pdf": "pdf"}
    _cancelar(e, e.pedir("2026-09", [nota(6, C3, "3", recebida=True)]))
    e.pedir("2026-10", [])
    e.passada(2)
    assert e.pasta() == {**mes("1 2", (1, 2), aviso=True), **(lote if ja_pedido else {})}, "o aviso é o da planilha, que mudou"
    e.pedir("2026-11", [evento(7, C1)])
    e.passada(2)
    assert e.pasta() == {**mes("2", (2,), (1,), aviso=True), **(lote if ja_pedido else {})}
    e.pedir("2026-09", [])
    e.passada()
    assert e.pasta() == {**mes("2", (2,), (1,), aviso=True), **lote, **notas}


def _cair_em(e, monkeypatch, nome, *pedido):
    with monkeypatch.context() as m:
        publicar = nfse.publicar_arquivo

        def cair(caminho, escrever):
            publicar(caminho, escrever)
            if caminho.name == nome:
                raise RuntimeError("queda")
        m.setattr(nfse, "publicar_arquivo", cair)
        assert e.pedir(*pedido)["status"] == "erro"


@pytest.mark.parametrize("de_novo", [False, True], ids=["", "e o segundo pedido foi cancelado"])
def test_coleta_que_caiu_no_meio_nao_vai_no_pedido_de_outro_mes(e, monkeypatch, de_novo):
    _entregue(e)
    _cair_em(e, monkeypatch, f"{C3}.xml", "2026-09", [nota(6, C3, "3", recebida=True)])
    if de_novo:
        _cancelar(e, e.pedir("2026-09", []))
    e.pedir("2026-10", [evento(7, C1)])
    e.passada(2)
    assert not any("Consulta" in c and C3 in c for c in e.pasta())


def test_lote_que_nasce_porque_o_mes_mudou_vai_mesmo_se_o_pedido_do_mes_caiu(e, monkeypatch):
    """O pedido de setembro caiu; a nota recebida, de um serviço que saiu vazio, chega no de outubro (PO-78-40)."""
    _entregue(e)
    _cair_em(e, monkeypatch, f"{C4}.xml", "2026-09", [nota(6, C4, "4")])
    e.pedir("2026-10", [nota(7, C3, "3", recebida=True)])
    e.passada(2)
    assert e.pasta() == {**mes("1 2 4", (1, 2), aviso=True), "Empresas/7-Prestadora/092026/NFS-e Recebidas 092026.xml": "3"}


def _tipos(e, *tipos):
    e.sql(f"update xml_nfse_empresas set tipos='{{{','.join(tipos)}}}'")


def test_dois_pedidos_do_mesmo_mes_e_o_segundo_cancelado(e):
    """O que o pedido que vale também pediu vai inteiro, no lote e na consulta. O serviço que só o cancelado pediu fica fora."""
    _tipos(e, "nfse_emitidas", "nfse_retencoes", "nfse_pdf")
    a = e.pedir("2026-09", [nota(1, C1, "1"), nota(2, C2, "2")])
    _tipos(e, "nfse_emitidas", "nfse_recebidas", "nfse_retencoes", "nfse_pdf")
    _cancelar(e, e.pedir("2026-09", [nota(3, C3, "3"), evento(4, C1), nota(5, C4, "4", recebida=True)]))
    e.confirmar()
    e.passada(2)
    assert e.tarefa(a["id"])[0] == "concluido"
    assert {c: v for c, v in e.pasta().items() if not c.endswith(AVISO)} == mes("2 3", (2, 3), (1,))


@pytest.mark.parametrize("antes", ["o outro pedido do mês", "o pedido de outro mês"])
def test_servico_que_chegou_depois_de_o_mes_ser_dado_por_entregue_continua_corrigido(e, antes):
    """7b-1 do C: o pedido das recebidas terminava com o mês já fechado, e o lote novo delas nunca mais ia."""
    todos = ("nfse_emitidas", "nfse_recebidas", "nfse_retencoes", "nfse_pdf")
    _tipos(e, "nfse_emitidas", "nfse_retencoes", "nfse_pdf")
    e.confirmar()
    e.pedir("2026-09", [nota(1, C1, "1")])
    if antes == "o pedido de outro mês":
        e.passada()
    _tipos(e, "nfse_recebidas", "nfse_pdf")
    b = e.pedir("2026-09", [nota(2, C2, "2", recebida=True)])
    _tipos(e, *todos)
    if antes == "o pedido de outro mês":
        e.pedir("2026-10", [])
    fila = e.fila.entrega_drive.registradas
    [espera] = [p for p in fila.glob("*.json") if json.loads(p.read_text())["tarefa"]["id"] == b["id"]]
    guardado = espera.read_bytes()
    espera.unlink()
    e.passada()
    espera.write_bytes(guardado)
    e.passada()
    assert e.tarefa(b["id"])[0] == "concluido"
    e.pedir("2026-10", [evento(3, C2)])
    e.passada()
    e.pedir("2026-11", [nota(4, C3, "3", recebida=True)])
    e.passada()
    assert e.pasta()["Empresas/7-Prestadora/092026/NFS-e Recebidas 092026.xml"] == "3"


def test_robo_sem_drive_nao_da_por_entregue_pela_pasta_antiga(e):
    """Ele não sabe por onde o escritório recebe: não pode apagar o que se sabe do pedido cancelado."""
    _cancelar(e, e.pedir("2026-09", [nota(1, C1, "1")]))
    drive, e.fila.entrega_drive = e.fila.entrega_drive, None
    e.pedir("2026-10", [])
    e.fila.entrega_drive = drive
    e.confirmar()
    e.pedir("2026-11", [evento(3, C1)])
    e.passada(2)
    assert e.pasta() == {}


def test_mes_corrigido_por_dois_pedidos_cancelados_nao_vai_nem_e_avisado(e):
    a = e.pedir("2026-09", [nota(1, C1, "1"), nota(2, C2, "2")])
    b = e.pedir("2026-10", [evento(3, C1)])  # o de setembro ainda vale: o serviço que saiu vazio conta como recebido
    e.confirmar()
    _cancelar(e, a)
    _cancelar(e, b)
    c = e.pedir("2026-11", [])
    e.passada(2)
    assert e.pasta() == {} and "nfse_refeitos" not in c["detalhes"]


def test_cancelado_no_instante_da_decisao_nao_deixa_um_aviso_sozinho_na_pasta(e, monkeypatch):
    e.confirmar()
    t = e.pedir("2026-09", [nota(1, C1, "1"), nota(2, C2, "2")])
    real = e.fila.portal.rpc
    with monkeypatch.context() as m:
        m.setattr(e.fila.portal, "rpc", lambda f, **k: (f == "xml_pasta_decidir" and _cancelar(e, t), real(f, **k))[1])
        e.passada()
    assert e.pasta() == {}
    e.pedir("2026-10", [evento(3, C1)])
    e.passada(2)
    assert e.pasta() == {}


def test_lote_que_saiu_vazio_volta_com_a_nota_nova_em_qualquer_pedido(e):
    _entregue(e, (1,))
    e.pedir("2026-10", [evento(3, C1)])
    e.passada()
    assert e.pasta() == mes("", (), (1,), aviso=True)
    e.pedir("2026-11", [nota(4, C2, "2")])
    e.passada()
    assert e.pasta() == mes("2", (), (1,), aviso=True)


def test_cancelado_sem_terminar_a_nota_que_ja_chegou_muda_de_pasta(e, monkeypatch):
    e.confirmar()
    t = e.pedir("2026-09", [nota(1, C1, "1"), nota(2, C2, "2")])
    with monkeypatch.context() as m:
        def cair(*a):
            raise OSError("queda")
        m.setattr(e.fila.entrega_drive, "_espera", {})
        m.setattr("publicador_nfse.EntregaNfse._chegou", cair)
        e.passada()
    assert e.pasta() == mes("1 2", (1, 2))
    _cancelar(e, t)
    e.pedir("2026-10", [evento(3, C1)])
    e.passada()
    assert e.pasta() == mes("2", (2,), (1,), aviso=True)


@pytest.mark.parametrize("quem", ["a entrega", "a coleta"])
def test_mes_entregue_pela_pasta_antiga_com_a_ativacao_desfeita_vai_quando_muda(e, quem):
    desligar = lambda: e.sql(f"""alter table organizacoes disable trigger xml_drive_rota_mudar; update organizacoes set
      drive_rotas='{{"sefaz_pb":"preparando","nfse_nacional":"preparando"}}' where id='{A}'; alter table organizacoes enable trigger xml_drive_rota_mudar""")  # noqa: E731
    desligar()
    a = e.pedir("2026-09", [nota(1, C1, "1"), nota(2, C2, "2")])
    e.rota("", "")
    if quem == "a entrega":
        e.passada()
        assert e.tarefa(a["id"])[0] == "concluido"
    else:
        _cancelar(e, a)
        e.pedir("2026-12", [])
    e.rota("preparando", "preparando")
    e.rota("nova", "nova")
    e.confirmar()
    e.pedir("2026-10", [evento(3, C1)])
    e.passada(2)
    assert e.pasta() == mes("2", (2,), (1,), aviso=True)
    [aviso] = e.raiz.rglob(AVISO)
    assert "pasta antiga não é mais atualizada" in aviso.read_text(encoding="utf-8")


def test_cancelado_depois_que_o_lote_chegou_continua_sendo_corrigido(e):
    """A pasta já tem o lote e ainda não tem a consulta: o cancelamento da nota 1 não pode passar em branco."""
    e.confirmar()
    original = e.drive.criar

    def criar(*a, **k):
        if a[1] == "Consulta NFS-e":
            raise OSError("fora do ar")
        return original(*a, **k)
    e.drive.criar = criar
    t = e.pedir("2026-09", [nota(1, C1, "1"), nota(2, C2, "2")])
    e.passada(2)
    assert any(v == "1 2" for v in e.pasta().values())
    _cancelar(e, t)
    e.drive.criar = original
    e.pedir("2026-11", [evento(5, C1)])
    e.passada(2)
    raiz = {c: v for c, v in e.pasta().items() if c.startswith("Empresas")}
    assert raiz == {c: v for c, v in mes("2", (), aviso=True).items() if c.startswith("Empresas")}


@pytest.mark.parametrize("consertar", ["2026-12", "2026-09"], ids=["outro mês", "o mês com defeito"])
def test_mes_com_defeito_nao_prende_os_outros_diz_qual_e_e_a_coleta_seguinte_conserta(e, consertar):
    """N2 do C: o lote de setembro sumiu do servidor e o pedido de novembro parava, pedindo novembro de novo."""
    _entregue(e)
    _cancelar(e, e.pedir("2026-10", [evento(3, C1)]))
    [lote] = e.raiz.rglob("NFS-e Emitidas 092026.xml")
    t = e.pedir("2026-11", [nota(4, C3, "3", mes="2026-11")])
    lote.unlink()
    e.passada(2)
    novembro = mes("3", (3,), quando="112026")
    assert novembro.items() <= e.pasta().items()
    situacao, aviso = e.tarefa(t["id"])
    assert situacao == "entregando" and "09/2026" in aviso and "11/2026" not in aviso
    u = e.pedir(consertar, [])
    e.passada(2)
    assert [e.tarefa(x["id"])[0] in ("concluido", "sem_notas") for x in (t, u)] == [True, True]
    assert e.pasta() == {**novembro, **mes("2", (2,), (1,), aviso=True)}


def test_lote_que_sumiu_do_servidor_e_depois_mudou_e_refeito_com_o_aviso_certo(e):
    """O lote que está na pasta ainda tem a nota cancelada: não basta o robô deixar de citá-lo na lista."""
    _entregue(e)
    [lote] = e.raiz.rglob("NFS-e Emitidas 092026.xml")
    lote.unlink()
    e.pedir("2026-10", [evento(3, C1)])
    e.passada()
    assert e.pasta() == mes("2", (2,), (1,), aviso=True)
    [aviso] = e.raiz.rglob(AVISO)
    assert "saiu a nota 1" in (texto := aviso.read_text(encoding="utf-8")) and "entrou" not in texto.split("Em ")[-1]


def test_mes_que_mudou_com_a_rota_desligada_nao_prende_ninguem(e):
    e.sql(f"""alter table organizacoes disable trigger xml_drive_rota_mudar; update organizacoes set
      drive_rotas='{{"sefaz_pb":"preparando","nfse_nacional":"preparando"}}' where id='{A}'; alter table organizacoes enable trigger xml_drive_rota_mudar""")
    a = e.pedir("2026-09", [nota(1, C1, "1"), nota(2, C2, "2")])
    e.rota("", "")
    e.pedir("2026-10", [evento(3, C1)])
    e.rota("preparando", "preparando")
    e.rota("nova", "nova")
    e.confirmar()
    b = e.pedir("2026-11", [nota(4, C3, "3", mes="2026-11")])
    e.passada(2)
    assert [e.tarefa(x["id"])[0] for x in (a, b)] == ["concluido", "concluido"]
    assert e.pasta()["Empresas/7-Prestadora/092026/NFS-e Emitidas 092026.xml"] == "2"


def test_nota_cancelada_sem_copia_separada_no_servidor_vai_para_canceladas(e):
    """N4 do C."""
    _entregue(e)
    for arq in list(e.raiz.rglob(f"NFS-e Emitidas/{C1}.*")):
        arq.unlink()
    e.pedir("2026-10", [evento(3, C1)])
    e.passada()
    assert e.pasta() == mes("2", (2,), (1,), aviso=True)


# ------------------------------------------------------------------------------------------------ de quem é a pasta
def _portal(e):
    return e.sql("select coalesce(string_agg(ie||' '||codigo_cadastro||' '||coalesce(nome_pasta,'-')||' '||esperando||' '||coalesce(nullif((select n.problema from xml_pastas_nfse_portal() n where n.ie=p.ie),''),'ok'), ';' order by ie),'') from xml_pastas_portal() p")


def test_duas_inscricoes_com_o_mesmo_cnpj_o_codigo_diz_qual(e):
    e.sql(f"insert into xml_empresas(org_id,ie,cnpj,codigo,nome) values('{A}','{OUTRA_IE}','{DONO}','8','Prestadora 2'); update xml_nfse_empresas set codigo=''")
    e.confirmar()  # a única pasta que existe, e não é a certa
    t = e.pedir("2026-09", [nota(1, C1, "1")])
    e.passada()
    assert e.pasta() == {} and e.tarefa(t["id"])[1] == entrega_drive.SEM_CODIGO_NFSE
    assert _portal(e) == f"{DONO}  - 1 codigo;{IE} 7 7-Prestadora 0 ok;{OUTRA_IE} 8 - 0 ok"
    assert e.confirmar(DONO, "9") == "sem_empresa", "com inscrição no cadastro, a pasta não nasce pelo CNPJ"
    e.sql("update xml_nfse_empresas set codigo=' 8 '")
    e.passada()
    assert e.pasta() == {} and e.tarefa(t["id"])[1] == entrega_drive.SEM_PASTA
    assert _portal(e) == f"{IE} 7 7-Prestadora 0 ok;{OUTRA_IE} 8 - 1 ok"
    e.confirmar(OUTRA_IE, "8", "Filial")
    e.passada()
    assert e.pasta() == mes("1", (1,), pasta="8-Filial") and e.sql("select ie from xml_pastas_entrega where nfse_cnpj is not null") == OUTRA_IE


def test_ligacao_errada_e_desfeita_depois_de_corrigir_o_codigo(e):
    _entregue(e, (1,))
    desligar = f"select xml_pasta_desligar_nfse('{A}','{DONO}')"
    assert e.sql(desligar) == "mesmo_lugar"
    e.sql(f"insert into xml_empresas(org_id,ie,cnpj,codigo,nome) values('{A}','{OUTRA_IE}','{DONO}','8','Prestadora 2'); update xml_nfse_empresas set codigo='8'")
    e.sql("update xml_publicacoes set estado='retirar' where nome like 'NFS-e Emitidas%'")
    assert e.sql(desligar) == "ocupado"
    e.sql("update xml_publicacoes set estado='publicada' where nome like 'NFS-e Emitidas%'")
    assert e.sql(desligar) == "ok" and e.sql(desligar) == "sem_ligacao"
    e.confirmar(OUTRA_IE, "8", "Filial")
    e.pedir("2026-09", [])
    e.passada()
    assert e.pasta() == {**mes("1", (1,)), **mes("1", (1,), pasta="8-Filial")}, "o que já foi entregue não é movido"


def test_empresa_sem_inscricao_nasce_pelo_cnpj_e_passa_para_a_inscricao(e):
    e.sql("delete from xml_empresas")
    t = e.pedir("2026-09", [nota(1, C1, "1")])
    e.passada()
    assert e.tarefa(t["id"])[1] == entrega_drive.SEM_PASTA and _portal(e) == f"{DONO} 7 - 1 ok"
    assert e.confirmar(DONO) == "ok"
    e.passada()
    assert e.pasta() == mes("1", (1,)) and e.tarefa(t["id"])[0] == "concluido"
    e.sql(f"insert into xml_empresas(org_id,ie,cnpj,codigo,nome) values('{A}','{IE}','{DONO}','7','Prestadora')")
    assert e.sql(f"select coalesce(codigo_de,'livre') from xml_pastas_portal() where ie='{IE}'") == "livre", "o código repetido é o dela mesma"
    assert e.confirmar(nome="Prestadora Nova") == "ok"
    assert e.sql("select ie||' '||nome||' '||renomear_de||' '||nfse_cnpj from xml_pastas_entrega") == f"{IE} 7-Prestadora Nova 7-Prestadora {DONO}"
    e.pedir("2026-09", [nota(2, C2, "2")])
    e.passada()
    assert {c.split("/")[1] for c in e.pasta()} == {"7-Prestadora"}, "a mesma pasta, com o nome que ainda tem no Drive"
    assert e.pasta()["Empresas/7-Prestadora/092026/NFS-e Emitidas 092026.xml"] == "1 2"
    assert e.sql("select string_agg(distinct split_part(caminho,'/',2), ',') from xml_pastas_drive where caminho like '%/%'") == "7-Prestadora Nova"


def test_o_banco_recusa_tirar_arquivo_sem_motivo(e):
    _entregue(e)
    pasta = e.sql("select id from xml_pastas_entrega")
    t = e.pedir("2026-09", [])
    ids = e.sql("select trim(both '[]' from jsonb_agg(jsonb_build_object('id', id))::text) from xml_publicacoes where competencia='2026-09-02' and estado='publicada' and nome not like '%.xlsx'")
    reserva = e.sql(f"select xml_publicador_reservar('{A}')")

    def decidir(competencia, arquivos="", versao=1):
        return e.sql(f"""select xml_pasta_decidir('{A}','{reserva}',id,tentativa_id,'{pasta}','{competencia}',{versao},'[{arquivos}]')
          from xml_tarefas where id='{t['id']}'""")
    planilha = e.sql("select id from xml_publicacoes where nome like '%.xlsx'")
    for sai in ("", f',{{"sai":"{planilha}","motivo":"faltou"}}'):
        with pytest.raises((RuntimeError, AssertionError), match="sem motivo"):
            decidir("2026-09-02", ids + sai)
    assert decidir("2026-09-01", versao=0) == "f", "pedido de NFS-e não mexe na pasta do ATF"


def test_a_rota_da_nfse_so_liga_com_a_do_atf(e):
    for de, para in ((("preparando", "preparando"), ("preparando", "nova")), (("nova", "nova"), ("nova", "preparando")), (("nova", "nova"), ("nova", ""))):
        e.sql(f"""alter table organizacoes disable trigger xml_drive_rota_mudar; update organizacoes set
          drive_rotas='{{"sefaz_pb":"{de[0]}","nfse_nacional":"{de[1]}"}}' where id='{A}'; alter table organizacoes enable trigger xml_drive_rota_mudar""")
        with pytest.raises((RuntimeError, AssertionError), match="Rota do Drive"):
            e.rota(*para)
    e.sql("alter table organizacoes disable trigger xml_drive_rota_mudar")
    with pytest.raises((RuntimeError, AssertionError), match="drive_rotas_check"):
        e.sql(f"""update organizacoes set drive_rotas='{{"outra":"nova"}}' where id='{A}'""")


@pytest.mark.parametrize("quebra, codigo", [("drive", "drive_fora"), ("defeito", "inesperada"), ("destino", "destino_ausente")])
def test_o_que_impede_a_entrega_da_nfse_ganha_o_motivo_certo_e_depois_ela_termina(e, monkeypatch, quebra, codigo):
    e.confirmar()
    t = e.pedir("2026-09", [nota(1, C1, "1")])
    with monkeypatch.context() as m:
        if quebra == "destino":
            m.setattr(e.fila.entrega_drive.pasta, "_topo", None)
            m.setattr(e.drive, "listar", lambda *a, **k: [])
        else:
            def falhar(*a, **k):
                raise OSError("fora do ar") if quebra == "drive" else RuntimeError("defeito")
            m.setattr(e.drive, "criar", falhar)
        e.passada()
    assert (e.tarefa(t["id"])[0], e.sql(f"select entrega_falha from xml_tarefas where id='{t['id']}'"), e.pasta()) == ("entregando", codigo, {})
    e.passada()
    assert e.tarefa(t["id"])[0] == "concluido"
