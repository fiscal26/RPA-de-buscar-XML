"""PO-78-38: suspender cancela a coleta, e só um pedido novo volta a coletar. O que o robô já tinha terminado espera e vai
para o Drive na liberação, pelo banco, pela fila de entrega e pelo caminho de fim de tarefa reais. Dados fictícios."""
from datetime import date

import pytest

import arquivos
import robo_xml
from armazenamento import ContextoArmazenamento
from test_spec02_entrega_e2e_pg import A, amb, pg, pytestmark  # noqa: F401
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
    from test_spec02_entrega_e2e_pg import _agendar
    import json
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


@pytest.mark.parametrize("fim", ["concluido", "erro"])
def test_servico_que_chegou_enquanto_o_outro_espera_a_releitura_da_caixa(cena, monkeypatch, fim):  # noqa: F811
    """O ATF respondeu um serviço e o outro ficou para a última leitura. A suspensão chega nesse intervalo, com o robô já em outro lote."""
    cena.rota("preparando", "nova")

    def passos(e, w):
        e._salvar_originais(w, "nfe_saida", [("a.zip", zipar(cena.nota(1)))])
        return robo_xml.Resultado("erro", "Aguardando.", 1, {"nfe_saida": {"situacao": fim, "mensagem": "1 nota(s)"},
                                                             "nfe_entrada": {"situacao": "aguardando"}}, pendente=True)
    cena.robo.aguardando = {}
    t, w = _rodada(cena, monkeypatch, ["nfe_saida", "nfe_entrada"], passos)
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


@pytest.mark.parametrize("andamento, detalhes, esperado", [
    ({"nfe_saida": "erro"}, {"faturas": "concluido"}, ("concluido", ["faturas", "nfe_saida"])),
    ({"nfe_saida": "erro", "faturas": "erro"}, {}, ("erro", ["faturas", "nfe_saida"])),
    ({"nfe_saida": "sem_movimento", "faturas": "sem_movimento"}, {}, ("sem_notas", ["faturas", "nfe_saida"])),
    ({"faturas": "concluido"}, {"nfe_saida": "erro"}, ("cancelado", ["faturas"])),
    ({"nfe_saida": "aguardando"}, {}, ("cancelado", []))])
def test_situacao_do_pedido_interrompido(andamento, detalhes, esperado):
    r = robo_xml.Resultado("erro", "x", 3, {k: {"situacao": v} for k, v in detalhes.items()},
                           gravados={"nfe_saida": {"n": "1"}, "faturas": {"f": "1"}}, entrega={"nfe_saida": {"n": "1"}})
    r = robo_xml.so_o_que_terminou(["nfe_saida", "faturas"], r, {k: {"situacao": v, "mensagem": "m"} for k, v in andamento.items()})
    assert (r.status, sorted(r.gravados)) == esperado and set(r.entrega) <= set(r.gravados)
