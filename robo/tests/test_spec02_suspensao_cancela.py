"""PO-78-38: suspender cancela a coleta, e só um pedido novo volta a coletar. O que o robô já tinha terminado espera e vai
para o Drive na liberação, pelo banco, pela fila de entrega e pelo caminho de fim de tarefa reais. Dados fictícios."""
import json
from datetime import date

import pytest

import arquivos
import robo_xml
from armazenamento import ContextoArmazenamento
from test_spec02_entrega_e2e_pg import A, _agendar, amb, pg, pytestmark  # noqa: F401
from test_spec03_publicador_pg import CNPJ, IE, zipar
from test_spec03_rota_e2e_pg import _dias_depois, cena  # noqa: F401

SUSPENDER, LIBERAR = (f"update organizacoes set ativo={v} where id='{A}'" for v in ("false", "true"))
FATURAS = f"Documentos/Faturas {date.today():%Y-%m}.pdf"
AVISO = "Coleta cancelada porque o escritório foi suspenso. Para continuar, faça um novo pedido."


def _trabalho(c, t):
    w = robo_xml.Trabalho(IE, "Padaria", "login", "senha", t["tipos"], date.fromisoformat(t["data_inicio"]), date.fromisoformat(t["data_fim"]), CNPJ, "7",
                          contexto=ContextoArmazenamento("portal", A, "sefaz_pb", "ie", IE, "Padaria", "15", "Contábil"),
                          renovar_reserva=lambda: c.amb.portal.atualizar_tarefa_reservada(t, {}),
                          motivo_da_perda=lambda: c.amb.portal.motivo_recusa(t))
    c.robo.em_curso[id(w)] = (t, {})
    return w


def _rodada(c, monkeypatch, tipos, passos, depois=lambda: None):
    """Uma tarefa reservada e executada por executar_rodada: `passos` faz o papel do ATF."""
    _agendar(c.amb, 0)
    c.amb.sql(f"update xml_tarefas set tipos=array{tipos} where status='pendente'")
    t = json.loads(c.amb.sql("select row_to_json(r)::text from xml_atf_reservar_lote('r1', '', 15) r"))
    c.mes = t["data_inicio"][:7]
    monkeypatch.setattr(arquivos, "GERAR_PDF", False)
    e = robo_xml.Executor.__new__(robo_xml.Executor)
    e.cfg, e.ao_mei, e.recusados, e.atf, e.chrome = {"pastas": {"destino": str(c.amb.raiz)}}, None, set(), None, None
    e.ao_progresso = c.robo._andamento
    monkeypatch.setattr(e, "_garantir_chrome", lambda *a: None)
    monkeypatch.setattr(e, "_rodada", lambda ws: [passos(e, w) for w in ws])
    c.robo.executor, w = e, _trabalho(c, t)
    c.robo._executar_grupo_portal([(t, w)])
    return t, w


def _faturas(e, w):
    e._salvar_documentos(w, "faturas", [("Faturas.pdf", b"%PDF-f")])
    e._progresso(w, "faturas", "concluido", "1 arquivo(s)")


def test_servico_terminado_antes_da_suspensao_vai_ao_drive_na_liberacao(cena, monkeypatch):  # noqa: F811
    cena.rota("preparando", "nova")
    cena.coletar(certidao=[("Certidão.pdf", b"%PDF-c")])  # a pasta já existe: só recebe o que os pedidos trazem
    cena.passada()
    _dias_depois(cena)

    def passos(e, w):
        _faturas(e, w)
        e._salvar_originais(w, "nfe_saida", [("a.zip", zipar(cena.nota(1)))])  # guardado, mas o serviço não terminou
        cena.amb.sql(SUSPENDER)
        assert not w.confirmar_reserva() and w.parada_decidida
        return robo_xml.Resultado("erro", "Reserva ATF encerrada.")
    t, _ = _rodada(cena, monkeypatch, ["faturas", "nfe_saida"], passos)
    cena.passada()
    assert (cena.tarefa(t)["status"], cena.tarefa(t)["mensagem"], cena.vista()) == ("cancelado", AVISO, {"Documentos/Certidão.pdf": b"%PDF-c"}), "suspenso, nada sai"
    assert cena.tarefa(t)["parada_ate"] is None, "o robô avisou que largou a coleta"
    cena.amb.sql(LIBERAR)
    cena.passada()
    assert set(cena.vista()) == {FATURAS, "Documentos/Certidão.pdf"}
    fim = cena.tarefa(t)
    assert (fim["status"], fim["mensagem"], cena.fila()) == ("cancelado", AVISO, [])
    assert (fim["detalhes"]["faturas"]["situacao"], fim["detalhes"]["nfe_saida"]["situacao"]) == ("concluido", "cancelado")
    # só o pedido novo traz o resto
    assert cena.amb.sql("select count(*) from xml_atf_reservar_lote('r1', '', 15)") == "0"
    _dias_depois(cena)
    novo = cena.coletar(nfe_saida=[("NF-e Saida.zip", zipar(cena.nota(1)))])
    cena.passada()
    assert cena.tarefa(novo)["status"] == "concluido" and {"NF-e Saida.zip", FATURAS} <= set(cena.vista())


def test_liberado_antes_de_o_robo_perceber_a_coleta_para_do_mesmo_jeito(cena, monkeypatch):  # noqa: F811
    cena.rota("preparando", "nova")

    def passos(e, w):
        _faturas(e, w)
        cena.amb.sql(f"{SUSPENDER}; {LIBERAR}")
        assert not w.confirmar_reserva() and w.parada_decidida, "a caixa do ATF pode ser liberada"
        return robo_xml.Resultado("erro", "Reserva ATF encerrada.")
    t, _ = _rodada(cena, monkeypatch, ["faturas", "nfe_saida"], passos)
    cena.passada()
    assert set(cena.vista()) == {FATURAS} and cena.tarefa(t)["status"] == "cancelado"


@pytest.mark.parametrize("outro_lote", [False, True])
@pytest.mark.parametrize("fim", ["concluido", "erro"])
def test_servico_que_chegou_enquanto_o_outro_espera_a_releitura_da_caixa(cena, monkeypatch, fim, outro_lote):  # noqa: F811
    """O ATF respondeu um serviço e o outro ficou para a última leitura. A suspensão chega nesse intervalo, com a fila vazia ou
    com o robô já em outro lote."""
    cena.rota("preparando", "nova")

    def passos(e, w):
        for servico in w.tipos:
            e._progresso(w, servico, "aguardando", "consulta enviada; o ATF entrega em Minhas Mensagens")
        e._salvar_originais(w, "nfe_saida", [("a.zip", zipar(cena.nota(1)))])
        return robo_xml.Resultado("erro", "Aguardando.", 1, {"nfe_saida": {"situacao": fim, "mensagem": "1 nota(s)"},
                                                             "nfe_entrada": {"situacao": "aguardando"}}, pendente=True)
    cena.robo.aguardando = {}
    t, w = _rodada(cena, monkeypatch, ["nfe_saida", "nfe_entrada"], passos)
    if outro_lote:
        cena.robo.processar([])
    cena.amb.sql(SUSPENDER)
    executor = cena.robo.executor

    def repescar(ler):
        assert not w.confirmar_reserva()
        return [([w], executor._com_gravados([w], [robo_xml.Resultado("erro", "Reserva ATF encerrada.")]))], True
    monkeypatch.setattr(executor, "repescar", repescar)
    cena.robo._repescar()
    cena.amb.sql(LIBERAR)
    cena.passada()
    assert set(cena.vista()) == {f"NF-e Saida {cena.mes}.zip"}
    detalhes = cena.tarefa(t)["detalhes"]
    assert (cena.tarefa(t)["status"], detalhes["nfe_saida"]["situacao"], detalhes["nfe_entrada"]["situacao"]) == ("cancelado", fim, "cancelado")


def test_dossie_mei_que_o_banco_recusou_nao_conta_como_terminado(cena, monkeypatch):  # noqa: F811
    """O arquivo já estava pronto, mas o histórico do ano não foi gravado: o pedido novo refaz os dois juntos."""
    cena.rota("preparando", "nova")

    def passos(e, w):
        _faturas(e, w)
        w.gravados["mei"] = {"x": "1"}
        cena.amb.sql(SUSPENDER)
        cena.robo._mei(w, {"historico": {}})
        e._progresso(w, "mei", "concluido", "ok")
        return robo_xml.Resultado("erro", "Reserva ATF encerrada.")
    t, _ = _rodada(cena, monkeypatch, ["faturas", "mei"], passos)
    cena.amb.sql(LIBERAR)
    cena.passada()
    assert set(cena.vista()) == {FATURAS} and cena.tarefa(t)["detalhes"]["mei"]["situacao"] == "cancelado"


def test_nada_terminado_nada_e_registrado(cena, monkeypatch):  # noqa: F811
    cena.rota("preparando", "nova")

    def passos(e, w):
        e._salvar_originais(w, "nfe_saida", [("a.zip", zipar(cena.nota(1)))])
        cena.amb.sql(SUSPENDER)
        w.confirmar_reserva()
        return robo_xml.Resultado("erro", "Reserva ATF encerrada.")
    t, _ = _rodada(cena, monkeypatch, ["nfe_saida"], passos)
    assert cena.fila() == []
    cena.amb.sql(LIBERAR)
    cena.passada()
    assert (cena.vista(), cena.tarefa(t)["status"], cena.tarefa(t)["mensagem"]) == ({}, "cancelado", AVISO)


def test_coleta_inteira_terminada_com_a_suspensao_no_ultimo_instante_conclui(cena, monkeypatch):  # noqa: F811
    """O robô não chega a saber: o registro é recusado, o pedido espera no disco e entra inteiro na liberação."""
    cena.rota("preparando", "nova")

    def passos(e, w):
        _faturas(e, w)
        cena.amb.sql(SUSPENDER)
        return robo_xml.Resultado("concluido", "1 fatura.", 0, {"faturas": {"situacao": "concluido", "mensagem": "1 arquivo(s)"}})
    t, _ = _rodada(cena, monkeypatch, ["faturas"], passos)
    cena.passada()
    assert len(cena.fila()) == 1 and cena.vista() == {}
    cena.amb.sql(LIBERAR)
    cena.passada()
    assert (cena.tarefa(t)["status"], cena.tarefa(t)["mensagem"], set(cena.vista()), cena.fila()) == ("concluido", "1 fatura.", {FATURAS}, [])


@pytest.mark.parametrize("liberado", [False, True])
def test_pessoa_que_cancela_nao_deixa_nada_para_entregar(cena, monkeypatch, liberado):  # noqa: F811
    cena.rota("preparando", "nova")

    def passos(e, w):
        _faturas(e, w)
        cena.amb.sql(SUSPENDER)
        w.confirmar_reserva()
        return robo_xml.Resultado("erro", "Reserva ATF encerrada.")
    t, _ = _rodada(cena, monkeypatch, ["faturas", "nfe_saida"], passos)
    if liberado:
        cena.amb.sql(LIBERAR)
    cena.amb.sql("select xml_cancelar_agendamento(id) from xml_agendamentos")
    cena.amb.sql(LIBERAR)
    cena.passada()
    assert (cena.vista(), cena.fila(), cena.tarefa(t)["status"]) == ({}, [], "cancelado")


def test_pedido_guardado_por_robo_antigo_volta_depois_da_liberacao(cena, monkeypatch):  # noqa: F811
    cena.rota("preparando", "nova")

    def passos(e, w):
        _faturas(e, w)
        cena.amb.sql(SUSPENDER)
        w.confirmar_reserva()
        return robo_xml.Resultado("erro", "Reserva ATF encerrada.")
    _rodada(cena, monkeypatch, ["faturas", "nfe_saida"], passos)
    p = cena.amb.publicador
    [guardado] = p.fila.glob("*.json")
    guardado.replace(p.suspensas / guardado.name)
    p._suspensas_em = 0
    cena.passada()
    assert [*p.suspensas.glob("*.json")], "ainda suspenso: espera"
    cena.amb.sql(LIBERAR)
    p._suspensas_em = 0
    cena.passada()
    assert set(cena.vista()) == {FATURAS} and not [*p.suspensas.glob("*.json")]


def test_motivo_que_falhou_na_hora_e_perguntado_de_novo_no_fim(cena, monkeypatch):  # noqa: F811
    cena.rota("preparando", "nova")
    real, falhas = cena.amb.portal.motivo_recusa, [OSError("rede")]

    def motivo(t):
        if falhas:
            raise falhas.pop()
        return real(t)
    monkeypatch.setattr(cena.amb.portal, "motivo_recusa", motivo)

    def passos(e, w):
        _faturas(e, w)
        cena.amb.sql(SUSPENDER)
        assert not w.confirmar_reserva() and not w.parada_decidida, "sem o motivo, a caixa do ATF fica para conferência"
        return robo_xml.Resultado("erro", "Reserva ATF encerrada.")
    t, _ = _rodada(cena, monkeypatch, ["faturas", "nfe_saida"], passos)
    cena.amb.sql(LIBERAR)
    cena.passada()
    assert set(cena.vista()) == {FATURAS} and cena.tarefa(t)["status"] == "cancelado"


def _guardada_ate_a_coleta_nova(c, monkeypatch, primeira, segunda, ja_entregue=True, rota=True):
    """O registro do pedido suspenso só chega ao banco depois da coleta de um pedido novo do mesmo mês, já entregue ou não."""
    if rota:
        c.rota("preparando", "nova")
    original = c.robo._finalizar
    monkeypatch.setattr(c.robo, "_finalizar", lambda *a: (c.amb.sql(SUSPENDER), original(*a))[1])
    antigo = c.coletar(**primeira)
    monkeypatch.setattr(c.robo, "_finalizar", original)
    c.amb.sql(LIBERAR)
    p = c.amb.publicador
    [guardado] = p.fila.glob("*.json")
    guardado.replace(p.suspensas / guardado.name)
    p._suspensas_em = float("inf")
    _dias_depois(c)
    novo = c.coletar(**segunda)
    c.amb.sql(f"update xml_tarefas set tipos=array{list(segunda)} where id='{novo['id']}'")  # coletar() agenda sempre NF-e
    if ja_entregue:  # sem isso, a ordem entre os dois na mesma passada é a do nome do arquivo, que é sorteado
        c.passada()
    p._suspensas_em = 0
    for _ in range(4):
        c.passada()
    assert c.fila() == [] and not [*p.suspensas.glob("*.json")]
    return c.tarefa(antigo), c.tarefa(novo)


@pytest.mark.parametrize("ja_entregue", [False, True])
@pytest.mark.parametrize("mesmo_nome", [False, True])
def test_registro_atrasado_nao_atropela_o_pedido_novo(cena, monkeypatch, mesmo_nome, ja_entregue):  # noqa: F811
    um, dois = "NF-e Saida.zip", "NF-e Saida.zip" if mesmo_nome else "NF-e Saida (2).zip"
    antigo, novo = _guardada_ate_a_coleta_nova(cena, monkeypatch, {"nfe_saida": [(um, zipar(cena.nota(1)))]},
                                               {"nfe_saida": [(dois, zipar(cena.nota(1), cena.nota(2)))]}, ja_entregue)
    assert (antigo["status"], novo["status"], novo["mensagem"]) == ("concluido", "concluido", "fim")
    assert not [c for c in cena.vista() if "Aviso" in c], "a coleta mais nova trouxe tudo: nenhuma nota faltou"
    _dias_depois(cena)
    assert cena.coletar(nfe_saida=[("NF-e Saida (3).zip", zipar(cena.nota(1), cena.nota(2), cena.nota(3)))])


def test_pedido_novo_de_outro_servico_nao_cala_o_aviso_do_que_esperou(cena, monkeypatch):  # noqa: F811
    cena.rota("preparando", "nova")
    cena.coletar(nfe_saida=[("a.zip", zipar(cena.nota(1), cena.nota(2)))])
    cena.passada()
    _dias_depois(cena)
    _guardada_ate_a_coleta_nova(cena, monkeypatch, {"nfe_saida": [("b.zip", zipar(cena.nota(1)))]}, {"faturas": [("Faturas.pdf", b"%PDF-1")]}, rota=False)
    [aviso] = [d for c, d in cena.vista().items() if "Aviso" in c]
    assert "NF-e Saida: 1" in aviso.decode("utf-8-sig"), "a nota 2 deixou de vir"


def test_documento_atrasado_nao_troca_o_mais_novo(cena, monkeypatch):  # noqa: F811
    antigo, novo = _guardada_ate_a_coleta_nova(cena, monkeypatch, {"faturas": [("Faturas.pdf", b"%PDF-1")]}, {"faturas": [("Faturas.pdf", b"%PDF-2")]})
    assert (antigo["status"], novo["status"], cena.vista()) == ("concluido", "concluido", {"Documentos/Faturas.pdf": b"%PDF-2"})


def test_banco_ainda_sem_a_regra_devolve_a_coleta_a_fila_e_ela_recomeca(cena, monkeypatch):  # noqa: F811
    """Entre a publicação do robô e a do banco, liberar retoma a coleta. O pedido parcial não pode prender a tarefa."""
    cena.rota("preparando", "nova")
    cena.amb.sql("alter table organizacoes disable trigger xml_suspensao_cancelar")

    def passos(e, w):
        _faturas(e, w)
        cena.amb.sql(SUSPENDER)
        w.confirmar_reserva()
        return robo_xml.Resultado("erro", "Reserva ATF encerrada.")
    t, _ = _rodada(cena, monkeypatch, ["faturas", "nfe_saida"], passos)
    cena.amb.sql(LIBERAR)
    cena.passada()
    cena.amb.sql("update xml_tarefas set reserva_ate=now()-interval '1 minute'")
    cena.amb.sql("update xml_empresas set cnpj='11222333000262'")  # cadastro corrigido nesse meio tempo
    nova = json.loads(cena.amb.sql("select row_to_json(r)::text from xml_atf_reservar_lote('r1', '', 15) r"))
    assert nova["id"] == t["id"]
    contexto = ContextoArmazenamento("portal", A, "sefaz_pb", "ie", IE, "Padaria", "15", "Contábil")
    assert cena.amb.publicador.retomar(nova, contexto) is False, "a empresa é coletada de novo"
    assert cena.fila() == []


@pytest.mark.parametrize("andamento, detalhes, esperado", [
    ({"nfe_saida": "erro"}, {"faturas": "concluido"}, ("concluido", ["faturas", "nfe_saida"])),
    ({"nfe_saida": "erro", "faturas": "erro"}, {}, ("erro", ["faturas", "nfe_saida"])),
    ({"nfe_saida": "sem_movimento", "faturas": "sem_movimento"}, {}, ("sem_notas", ["faturas", "nfe_saida"])),
    ({"faturas": "concluido"}, {"nfe_saida": "erro"}, ("cancelado", ["faturas"])),
    ({}, {"nfe_saida": "concluido", "faturas": "sem_movimento"}, ("concluido", ["faturas", "nfe_saida"])),
    ({"nfe_saida": "aguardando"}, {}, ("cancelado", []))])
def test_situacao_do_pedido_interrompido(andamento, detalhes, esperado):
    r = robo_xml.Resultado("erro", "x", 3, {k: {"situacao": v} for k, v in detalhes.items()},
                           gravados={"nfe_saida": {"n": "1"}, "faturas": {"f": "1"}}, entrega={"nfe_saida": {"n": "1"}})
    r = robo_xml.so_o_que_terminou(["nfe_saida", "faturas"], r, {k: {"situacao": v, "mensagem": "m"} for k, v in andamento.items()})
    assert (r.status, sorted(r.gravados)) == esperado and set(r.entrega) <= set(r.gravados)
