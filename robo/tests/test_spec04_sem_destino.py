"""Spec 04, item 1 (E1, ensaio 04-A): sem a pasta do Drive configurada o pedido espera, nunca conclui, e segue sem nova coleta quando ela
aparece. Dados fictícios, banco de papel e Drive em pasta."""
import json
from types import SimpleNamespace

import pytest

import config
import entrega_drive
import robo_xml
from entrega_drive import SEM_DESTINO, EntregaDrive
from robo_xml import Resultado, Robo
from test_spec02_entrega_registrada import T, amb  # noqa: F401

CAMPOS = {"status": "concluido", "mensagem": "", "detalhes": {"nfe_saida": {"situacao": "concluido"}}}


@pytest.fixture
def sem(amb, monkeypatch):  # noqa: F811
    """O mesmo ambiente, com o destino ainda por configurar e o pedido registrado nesse estado."""
    for f in (amb.raiz / "_diagnostico/entregas-atf").glob("*.json"):
        f.unlink()
    monkeypatch.setenv("PASTA_DRIVE", "")
    amb.entrega = EntregaDrive(amb.raiz, "")
    amb.entrega.registrar(T, CAMPOS, {"nfe_saida": amb.banco.md5})
    amb.configurar = lambda pasta="p": monkeypatch.setenv("PASTA_DRIVE", pasta)

    def passar(motivo=None, atualizar=lambda *_: pytest.fail("fluxo antigo"), banco=amb.banco):
        amb.entrega._espera.clear()
        amb.entrega.processar(atualizar, motivo=motivo, banco=banco)
    amb.passar = passar
    return amb


def _nada_saiu(amb, monkeypatch):
    for nome in ("rclone", "listar_arquivos_remotos"):
        monkeypatch.setattr(entrega_drive, nome, lambda *_: pytest.fail("com destino vazio, o endereço vira uma pasta do próprio servidor"))


def test_sem_destino_espera_e_segue_sozinho_quando_configurado(sem):
    sem.passar()
    assert sem.envios == [] and sem.banco.de("confirmar") == [] and sem.banco.de("anotar") == [(SEM_DESTINO, None)]
    assert sem.fila("entregas-v2") == [f"{T['tentativa_id']}.json"]
    sem.configurar()
    sem.entrega.processar(None, banco=sem.banco)  # sem reiniciar e sem esperar a próxima tentativa
    assert sorted(sem.envios) == ["n0.xml", "n1.xml", "n2.xml"] and sem.fila("entregas-v2") == []


def test_enquanto_nao_chega_ao_banco_o_robo_antigo_nao_ve_o_pedido(sem):
    """O robô antigo encerraria com erro e apagaria o pedido de outro destino."""
    assert sem.fila("entregas-sem-destino") == [f"{T['tentativa_id']}.json"] and sem.fila("entregas-atf") == []


def test_banco_sem_o_registro_de_entrega_tambem_espera(sem, monkeypatch):
    estados = []

    def atualizar(t, campos):
        estados.append(json.loads(json.dumps(campos)))
        return True
    with monkeypatch.context() as m:
        _nada_saiu(sem, m)
        sem.passar(atualizar=atualizar, banco=None)
    assert "status" not in estados[-1] and estados[-1]["mensagem"] == SEM_DESTINO
    assert estados[-1]["detalhes"]["nfe_saida"] == {"situacao": "aguardando_drive", "mensagem": SEM_DESTINO}
    sem.configurar()
    sem.passar(atualizar=atualizar, banco=None)
    assert estados[-1]["status"] == "concluido" and sorted(sem.envios) == ["n0.xml", "n1.xml", "n2.xml"]


def test_destino_que_sumiu_nao_encerra_nem_envia_o_pedido_de_antes(amb, monkeypatch):  # noqa: F811
    """O pedido foi registrado com destino; o robô voltou sem ele."""
    monkeypatch.setenv("PASTA_DRIVE", "")
    com_destino, amb.entrega = amb.entrega, EntregaDrive(amb.raiz, "")
    with monkeypatch.context() as m:
        _nada_saiu(amb, m)
        amb.entrega.processar(None, banco=amb.banco)
        amb.entrega._processar_pedido = None  # com o registro no banco, o fluxo antigo não entra
    assert amb.banco.de("anotar") == [(SEM_DESTINO, None)] and amb.fila("entregas-v2")
    com_destino.processar(None, banco=amb.banco)
    assert len(amb.envios) == 3, "voltou o mesmo destino"


def test_destino_adotado_fica_gravado_e_outro_depois_exige_conferencia(sem, monkeypatch):
    sem.configurar()
    monkeypatch.setattr(entrega_drive, "rclone", lambda *_: (_ for _ in ()).throw(OSError("sem rede")))
    sem.passar()
    [guardado] = (sem.raiz / "_diagnostico/entregas-v2").glob("*.json")
    assert json.loads(guardado.read_text())["destino"] == "gdrive:p"
    sem.configurar("outra")
    sem.entrega = EntregaDrive(sem.raiz, "gdrive:outra")
    sem.passar()
    assert sem.banco.de("anotar")[-1] == (entrega_drive.DESTINO_MUDOU, None) and sem.envios == []


@pytest.mark.parametrize("configurado", [False, True])
def test_coleta_retomada_aproveita_o_pedido_sem_destino(sem, configurado):
    if configurado:
        sem.configurar()
        sem.entrega = EntregaDrive(sem.raiz, "gdrive:p")
    nova = {**T, "tentativa_id": "00000000-0000-4000-8000-0000000000e2"}
    assert sem.entrega.retomar(nova, None) is True and sem.entrega.retomar(nova, None) is True
    achados = {p: sem.fila(p) for p in ("entregas-sem-destino", "entregas-atf")}
    assert achados == {"entregas-sem-destino": [] if configurado else [f"{nova['tentativa_id']}.json"],
                       "entregas-atf": [f"{nova['tentativa_id']}.json"] if configurado else []}


def test_nem_um_envio_direto_aceita_destino_vazio(sem, monkeypatch):
    _nada_saiu(sem, monkeypatch)
    with pytest.raises(ValueError, match="destino"):
        sem.entrega._publicar("portal/e/n0.xml", sem.banco.md5["portal/e/n0.xml"], None)


def _robo(raiz, monkeypatch, **pastas):
    monkeypatch.setattr(robo_xml.cripto, "carregar_privada", lambda _: object())
    monkeypatch.setattr(robo_xml, "Executor", lambda *_: SimpleNamespace())
    return Robo({"portal": {"supabase_url": "http://ficticio.test", "chave_service_role": "x", "nome_robo": "r", "segundos_assistido": 0},
                 "chaves": {"privada": ""}, "pastas": {"destino": str(raiz), **pastas}})


def test_robo_do_portal_sem_drive_nao_conclui_o_que_nao_entregou(tmp_path, monkeypatch, amb):  # noqa: F811
    monkeypatch.setenv("PASTA_DRIVE", "")
    robo = _robo(amb.raiz, monkeypatch)
    assert robo.executor.confirmar_entrega_drive is True
    estados = []
    robo.portal = SimpleNamespace(atualizar_tarefa_reservada=lambda t, c: estados.append(c) or True, entrega_registrar=lambda *a: True, entrega_rota=lambda t: "")
    robo._finalizar(T, Resultado("concluido", "3 notas", qtd_xml=3, detalhes={"nfe_saida": {"situacao": "concluido"}}, entrega={"nfe_saida": amb.banco.md5}))
    assert estados == [], "quem diz que terminou é o registro de entrega"
    assert robo._situacao_do_envio() == {}, "sem destino não há envio periódico a vigiar"


def test_so_neste_computador_continua_concluindo_e_nao_convive_com_o_drive(tmp_path, monkeypatch):
    monkeypatch.setenv("PASTA_DRIVE", "")
    robo = _robo(tmp_path, monkeypatch, so_neste_computador=True)
    assert robo.entrega_drive is None and robo.executor.confirmar_entrega_drive is False
    monkeypatch.setenv("PASTA_DRIVE", "p")
    with pytest.raises(SystemExit, match="so_neste_computador"):
        _robo(tmp_path, monkeypatch, so_neste_computador=True)


def test_so_neste_computador_so_aceita_verdadeiro_ou_falso(tmp_path, monkeypatch):
    arquivo = tmp_path / "config.json"
    monkeypatch.setattr(config, "ARQUIVO_CONFIG", arquivo)
    for valor, aceito in ((True, True), (False, True), ("sim", False), ("false", False)):
        arquivo.write_text(json.dumps({"pastas": {"so_neste_computador": valor}}), encoding="utf-8")
        if aceito:
            assert config.carregar(preparar_pastas=False)["pastas"]["so_neste_computador"] is valor
        else:
            with pytest.raises(config.ConfigInvalida, match="so_neste_computador"):
                config.carregar(preparar_pastas=False)
