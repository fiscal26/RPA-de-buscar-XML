"""Spec 04, itens 1, 3, 4 e 7 ponta a ponta: o robô real, o schema em PostgreSQL real e o Drive em pasta local pelo rclone. Do fim da coleta à
entrega, sem declarar nada no config.json. Pulado sem o laboratório. Dados fictícios."""
import json
import threading
import time
from types import SimpleNamespace

import pytest

from robo_xml import Resultado
from test_spec02_entrega_e2e_pg import _coleta, _estados, _status, amb, pg, pytestmark  # noqa: F401
from test_spec04_sem_destino import _robo


@pytest.fixture
def robo(amb, monkeypatch):  # noqa: F811
    monkeypatch.setenv("PASTA_DRIVE", "")
    r = _robo(amb.raiz, monkeypatch)
    r.portal = amb.portal
    # o intermediário do laboratório só atende funções: a leitura da tabela vai direto ao banco
    monkeypatch.setattr(amb.portal, "entregas_a_tentar", lambda: json.loads(amb.sql(
        "select coalesce(json_agg(t), '[]') from (select tentativa_id, entrega_tentar_em from xml_tarefas where status = 'entregando' and entrega_tentar_em is not null) t")))
    # a coleta do laboratório termina por onde a de verdade termina
    amb.publicador = SimpleNamespace(registrar=lambda tarefa, campos, arquivos: r._finalizar(
        tarefa, Resultado(campos["status"], campos["mensagem"], qtd_xml=campos["qtd_xml"], detalhes=campos["detalhes"], entrega=arquivos)))

    def passada():
        r._atender_tentar_agora()
        r.entrega_drive.processar(amb.portal.atualizar_tarefa_reservada, motivo=amb.portal.motivo_recusa, banco=amb.portal)
    r.passada = passada
    r.falha = lambda t: amb.sql(f"select entrega_falha from xml_tarefas where id='{t['id']}'")
    r.clicar = lambda: amb.sql("select xml_entrega_tentar_agora(agendamento_id) from xml_tarefas")
    return r


def test_da_coleta_sem_drive_ate_a_entrega_depois_de_configurar(robo, amb, monkeypatch):  # noqa: F811
    t, [rel] = _coleta(amb, levar=False)
    robo.passada()
    assert (_status(amb, t), robo.falha(t), _estados(amb)) == ("entregando", "sem_destino", "pendente")
    assert robo.clicar() == "0", "não é o escritório que resolve"
    assert not amb.drive.exists()
    monkeypatch.setenv("PASTA_DRIVE", "pasta")
    robo.passada()
    assert (amb.drive / rel).read_bytes() == (amb.raiz / rel).read_bytes()
    assert (_status(amb, t), robo.falha(t), _estados(amb)) == ("concluido", "", "confirmada")


def test_conflito_resolvido_pelo_escritorio_e_tentado_no_clique(robo, amb, monkeypatch):  # noqa: F811
    monkeypatch.setenv("PASTA_DRIVE", "pasta")
    t, [rel] = _coleta(amb, levar=False)
    (amb.drive / rel).parent.mkdir(parents=True)
    (amb.drive / rel).write_bytes(b"do escritorio")
    robo.passada()
    assert (_status(amb, t), robo.falha(t)) == ("entregando", "conflito")
    (amb.drive / rel).unlink()
    robo.passada()
    assert _status(amb, t) == "entregando", "ainda na espera"
    assert robo.clicar() == "1" and robo.clicar() == "0"
    robo.passada()
    assert (_status(amb, t), robo.falha(t)) == ("concluido", "")


def test_tentar_agora_espera_a_suspensao_em_andamento(robo, amb):  # noqa: F811
    """Sem a mesma trava, o clique valeria para um escritório que está sendo suspenso."""
    _coleta(amb, levar=False)
    robo.passada()
    trava = "select pg_advisory_xact_lock(hashtextextended('entrega:' || id::text, 0)) from organizacoes"
    outra = threading.Thread(target=lambda: amb.sql(f"begin; {trava}; select pg_sleep(3); commit"))
    outra.start()
    livre = "select count(*) from pg_locks where locktype='advisory' and granted"
    for _ in range(100):
        if amb.sql(livre) != "0":
            break
        time.sleep(0.02)
    with pytest.raises(RuntimeError, match="lock timeout"):
        amb.sql("set lock_timeout='300ms'; select xml_entrega_tentar_agora(agendamento_id) from xml_tarefas")
    outra.join()
    assert robo.clicar() == "0"
