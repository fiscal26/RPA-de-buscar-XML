"""Spec 04, achados da revisão C nos itens 1, 3, 4 e 7 (A1 a A6). Dados fictícios, banco de papel e Drive em pasta."""
import json
import subprocess
from pathlib import Path

import pytest

import entrega_drive
import robo_xml
from entrega_drive import CONFLITO, INESPERADA, LOCAL_MUDOU, ORIGINAL_AUSENTE, EntregaDrive, codigo_da_falha
from publicador_pasta import Pendente
from test_spec02_entrega_registrada import T, amb  # noqa: F401
from test_spec04_sem_destino import CAMPOS, _robo, sem  # noqa: F401

NOME = f"{T['tentativa_id']}.json"
sem_rede = lambda *_: (_ for _ in ()).throw(OSError("rede"))  # noqa: E731


def _codigos(amb):  # noqa: F811
    return [codigo_da_falha(m) for m, caminho in amb.banco.de("anotar") if caminho is None]


# ---------------------------------------------------------------- A1
def test_arquivo_que_falta_na_rota_nova_nao_manda_pedir_de_novo(amb, monkeypatch):  # noqa: F811
    """O mês fica reservado enquanto a entrega espera: o pedido novo pararia também."""
    monkeypatch.setattr(amb.banco, "entrega_rota", lambda t: "nova", raising=False)
    amb.entrega.registrar({**T, "data_inicio": "2026-10-01"}, CAMPOS, {"nfe_saida": amb.banco.md5})

    class Pasta:
        def conferir_destino(self): pass
        def retomar(self): pass
        def entregar(self, *a): raise Pendente("original_ausente", "x")
    amb.entrega.pasta = Pasta()
    amb.passar()
    assert amb.banco.de("anotar")[-1] == (ORIGINAL_AUSENTE, None) and _codigos(amb)[-1] == "original_ausente"
    assert "Não precisa pedir de novo" in ORIGINAL_AUSENTE and "Peça" not in ORIGINAL_AUSENTE


# ---------------------------------------------------------------- A2
def test_pedido_sem_destino_guardado_nunca_passa_pelas_filas_do_robo_antigo(sem):  # noqa: F811
    sem.entrega._suspender(sem.raiz / "_diagnostico/entregas-sem-destino" / NOME)
    assert sem.fila("entregas-atf") == [] and not list((sem.raiz / "_diagnostico/entregas-atf/suspensas").glob("*.json"))
    sem.entrega._motivo = lambda t: None
    sem.entrega._recuperar_suspensas()
    assert sem.fila("entregas-atf") == [] and sem.fila("entregas-sem-destino") == [NOME]


def test_pedido_sem_destino_guardado_e_retomado_pela_reserva_nova(sem):  # noqa: F811
    sem.entrega._suspender(sem.raiz / "_diagnostico/entregas-sem-destino" / NOME)
    nova = {**T, "tentativa_id": "00000000-0000-4000-8000-0000000000cc"}
    assert sem.entrega.retomar(nova, None)
    assert sem.fila("entregas-sem-destino") == [f"{nova['tentativa_id']}.json"] and sem.fila("entregas-atf") == []
    assert not list((sem.raiz / "_diagnostico").glob("*/suspensas/*.json"))


# ---------------------------------------------------------------- A3
def test_pasta_com_o_nome_errado_e_corrigida_sem_reiniciar(sem, monkeypatch):  # noqa: F811
    sem.configurar("Pasta errada")
    with monkeypatch.context() as m:
        m.setattr(entrega_drive, "listar_arquivos_remotos", sem_rede)
        sem.passar()
    assert sem.envios == [] and sem.fila("entregas-v2") == [NOME]
    sem.configurar("p")
    sem.passar()
    assert len(sem.envios) == 3 and sem.fila("entregas-v2") == []


def test_depois_do_primeiro_envio_o_destino_nao_muda(sem, monkeypatch):  # noqa: F811
    sem.configurar("p")
    with monkeypatch.context() as m:
        m.setattr(entrega_drive, "rclone", sem_rede)  # pode ter chegado, mesmo com erro
        sem.passar()
    sem.configurar("outra")
    sem.passar()
    assert sem.envios == [] and _codigos(sem)[-1] == "destino_mudou"
    sem.configurar("p")
    sem.passar()
    assert len(sem.envios) == 3


def test_pedido_do_robo_antigo_nao_troca_de_destino(amb, monkeypatch):  # noqa: F811
    """Ele não diz se já enviou."""
    [arquivo] = (amb.raiz / "_diagnostico/entregas-atf").glob("*.json")
    pedido = json.loads(arquivo.read_text(encoding="utf-8"))
    del pedido["envio_comecou"]
    destino = amb.raiz / "_diagnostico/entregas-v2" / arquivo.name
    destino.write_text(json.dumps(pedido), encoding="utf-8")
    arquivo.unlink()
    monkeypatch.setenv("PASTA_DRIVE", "outra")
    amb.passar()
    assert amb.envios == [] and _codigos(amb)[-1] == "destino_mudou"


def test_na_rota_nova_o_pedido_so_fica_preso_a_pasta_que_existe(sem, monkeypatch):  # noqa: F811
    monkeypatch.setattr(sem.banco, "entrega_rota", lambda t: "nova", raising=False)
    sem.entrega.registrar({**T, "data_inicio": "2026-10-01"}, CAMPOS, {"nfe_saida": sem.banco.md5})
    vistas = []

    class Pasta:
        def __init__(self, raiz, destino, *_): self.destino = destino
        def retomar(self): pass

        def conferir_destino(self):
            if self.destino != "gdrive:p":
                raise Pendente("drive", "A pasta não aparece no Drive.")

        def entregar(self, *a):
            vistas.append(self.destino)
            raise Pendente("drive")
    monkeypatch.setattr(entrega_drive, "PublicadorPasta", Pasta)
    monkeypatch.setattr(entrega_drive.drive_api, "Drive", lambda: None)
    guardado = sem.raiz / "_diagnostico/entregas-v2" / NOME
    sem.configurar("Pasta errada")
    sem.passar()
    assert vistas == [] and json.loads(guardado.read_text())["envio_comecou"] is False
    sem.configurar("p")
    sem.passar()
    assert vistas == ["gdrive:p"]
    pedido = json.loads(guardado.read_text())
    assert (pedido["envio_comecou"], pedido["destino"]) == (True, "gdrive:p")


# ---------------------------------------------------------------- A4
def test_configuracao_ilegivel_nao_para_a_rotina(sem, monkeypatch):  # noqa: F811
    monkeypatch.delenv("PASTA_DRIVE")
    ler = Path.read_text

    def negar(self, *a, **k):
        if self.name == "xml-drive.env":
            raise PermissionError(13, "negado")
        return ler(self, *a, **k)
    with monkeypatch.context() as m:
        m.setattr(Path, "read_text", negar)
        sem.passar()
    assert _codigos(sem) == ["sem_destino"]
    sem.configurar()
    sem.passar()
    assert len(sem.envios) == 3


def test_erro_em_uma_passada_nao_encerra_a_rotina_de_envio(amb, monkeypatch):  # noqa: F811
    monkeypatch.setenv("PASTA_DRIVE", "p")
    robo, passadas = _robo(amb.raiz, monkeypatch), []
    robo.portal = type("P", (), {"entregas_a_tentar": lambda s: [], "atualizar_tarefa_reservada": None, "motivo_recusa": None})()

    def falhar(*a, **k):
        passadas.append(1)
        raise RuntimeError("defeito")
    monkeypatch.setattr(robo.entrega_drive, "processar", falhar)
    monkeypatch.setattr(robo_xml.time, "sleep", lambda _: setattr(robo, "parar", len(passadas) >= 3))
    robo._enviar_drive()
    assert len(passadas) == 3


# ---------------------------------------------------------------- A5
def test_dois_motivos_no_mesmo_pedido_gravam_sempre_o_mesmo(amb):  # noqa: F811
    (amb.drive / "portal/e").mkdir(parents=True, exist_ok=True)
    (amb.drive / "portal/e/n1.xml").write_bytes(b"outro")
    (amb.pasta / "n0.xml").unlink()
    for _ in range(3):
        amb.passar()
    assert _codigos(amb) == ["arquivo_perdido"] * 3
    assert CONFLITO != LOCAL_MUDOU


def test_aviso_de_um_arquivo_nao_mexe_no_motivo_do_pedido(monkeypatch):
    portal, pedidos = robo_xml.Portal("http://ficticio.test", "x"), []
    monkeypatch.setattr(portal, "_entrega", lambda acao, tarefa, **p: pedidos.append(p) or True)
    portal.entrega_anotar(T, LOCAL_MUDOU, "a.xml")
    portal.entrega_anotar(T, LOCAL_MUDOU)
    assert [p["p_codigo"] for p in pedidos] == [None, "arquivo_perdido"]


# ---------------------------------------------------------------- A6
def test_erro_fora_do_envio_tambem_diz_o_motivo_e_espera(amb, monkeypatch):  # noqa: F811
    amb.passar_uma = lambda: amb.entrega.processar(None, banco=amb.banco)
    amb.entrega.levar_ao_banco(NOME, amb.banco)
    monkeypatch.setattr(amb.banco, "entrega_rota", lambda t: (_ for _ in ()).throw(RuntimeError("500")), raising=False)
    amb.passar_uma()
    amb.passar_uma()
    assert amb.banco.de("anotar") == [(INESPERADA, None)], "a segunda passada respeita a espera"


@pytest.mark.parametrize("texto, codigo", [
    ('oauth2: cannot fetch token: 401 Unauthorized {"error": "invalid_client"}', "sem_autorizacao"),
    ('oauth2: "unauthorized_client"', "sem_autorizacao"), ('oauth2: "deleted_client"', "sem_autorizacao"),
    ("googleapi: Error 403: Google Drive API has not been used, accessNotConfigured", "sem_autorizacao"),
    ("googleapi: Error 403: limit exceeded, teamDriveFileLimitExceeded", "sem_espaco"),
    ("googleapi: Error 403: limit exceeded, activeItemCreationLimitExceeded", "sem_espaco"),
    ("googleapi: Error 403: limit exceeded, numChildrenInNonRootLimitExceeded", "sem_espaco"),
    ("googleapi: Error 403: User rate limit exceeded, userRateLimitExceeded", "drive_fora"),
    ("write /tmp/x: no space left on device", "inesperada")])
def test_cada_recusa_pede_a_providencia_certa(texto, codigo):
    assert codigo_da_falha(entrega_drive.aviso_da_falha(subprocess.CalledProcessError(1, ["rclone"], "", texto))) == codigo


def test_quem_ja_tinha_destino_segue_nele_se_a_configuracao_some(amb, monkeypatch):  # noqa: F811
    monkeypatch.setenv("PASTA_DRIVE", "")
    antes = amb.entrega.destino
    assert isinstance(amb.entrega, EntregaDrive)
    amb.passar()
    assert amb.entrega.destino == antes and len(amb.envios) == 3


# ---------------------------------------------------------------- validação B, F3
def test_com_o_drive_instavel_o_motivo_continua_sendo_o_que_o_escritorio_resolve(amb, monkeypatch):  # noqa: F811
    """Trocar de motivo a cada passada recomeçaria a contagem, e o mesmo conflito voltaria ao sino como novo."""
    primeiro = Path(next(iter(amb.banco.md5)))
    remoto = amb.drive / primeiro
    remoto.parent.mkdir(parents=True, exist_ok=True)
    remoto.write_bytes(b"do escritorio")
    amb.passar()
    with monkeypatch.context() as m:
        m.setattr(entrega_drive, "listar_arquivos_remotos", sem_rede)
        amb.passar()
        amb.passar()
    amb.passar()
    assert _codigos(amb) == ["conflito"] * 4
    remoto.unlink()
    with monkeypatch.context() as m:
        m.setattr(entrega_drive, "rclone", sem_rede)
        amb.passar()
    assert _codigos(amb)[-1] == "conflito", "o envio falhou: o conflito ainda não foi dado como resolvido"
    amb.passar()
    assert len(_codigos(amb)) == 5 and not amb.entrega._achados


def test_falta_de_espaco_aparece_mesmo_com_conflito(amb, monkeypatch):  # noqa: F811
    achados = {next(iter(amb.banco.md5)): CONFLITO}
    amb.entrega._achados[NOME] = achados

    def cheio(*_):
        raise subprocess.CalledProcessError(1, "rclone", stderr="storageQuotaExceeded")
    monkeypatch.setattr(entrega_drive, "listar_arquivos_remotos", cheio)
    amb.passar()
    assert _codigos(amb) == ["sem_espaco"]
