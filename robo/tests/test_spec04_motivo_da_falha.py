"""Spec 04, item 3 (E7): a entrega parada diz por quê. Falta de espaço, acesso vencido e Drive fora do ar pedem ações diferentes.
Dados fictícios, banco de papel e Drive em pasta; o Drive real não é chamado."""
import errno
import subprocess

import pytest

import drive_api
import entrega_drive
import robo_xml
from drive_api import DriveIndisponivel
from entrega_drive import aviso_da_falha, codigo_da_falha
from publicador_nfse import MesComDefeito
from publicador_pasta import Pendente
from test_spec02_entrega_registrada import T, amb  # noqa: F401
from test_spec03_drive_api import lab  # noqa: F401


def _rclone(texto, codigo=1):
    return subprocess.CalledProcessError(codigo, ["/usr/bin/rclone", "copyto"], "", f"2026/12/29 10:00:00 ERROR : n.xml: Failed to copy: {texto}\n")


ESPACO = "googleapi: Error 403: The user's Drive storage quota has been exceeded., storageQuotaExceeded"
VENCIDA = 'couldn\'t fetch token: invalid_grant: maybe token expired? - try refreshing with "rclone config reconnect gdrive:"'


@pytest.mark.parametrize("erro,codigo", [
    (_rclone(ESPACO), "sem_espaco"),
    (_rclone(VENCIDA), "sem_autorizacao"),
    (_rclone("empty token found - please run \"rclone config reconnect gdrive:\""), "sem_autorizacao"),
    (_rclone("didn't find section in config file"), "sem_autorizacao"),
    (_rclone("googleapi: Error 401: Invalid Credentials, authError"), "sem_autorizacao"),
    (_rclone("googleapi: Error 403: User Rate Limit Exceeded., userRateLimitExceeded"), "drive_fora"),
    (_rclone('couldn\'t fetch token: Post "https://oauth2.googleapis.com/token": dial tcp: i/o timeout'), "drive_fora"),
    (_rclone(None), "drive_fora"),
    (subprocess.TimeoutExpired(["rclone"], 30), "drive_fora"),
    (DriveIndisponivel("x"), "drive_fora"),
    (DriveIndisponivel("x", "sem_espaco"), "sem_espaco"),
    (OSError("Não foi possível confirmar."), "drive_fora"),
    (OSError(errno.ENOSPC, "No space left on device"), "inesperada"),  # o disco do servidor, não o Drive
    (FileNotFoundError(errno.ENOENT, "/usr/bin/rclone"), "inesperada"),
    (ValueError("caminho inválido"), "inesperada"),
    (entrega_drive.ArquivoLocalMudou("a.xml"), "arquivo_perdido"),
])
def test_cada_erro_ganha_o_motivo_certo(erro, codigo):
    assert codigo_da_falha(aviso_da_falha(erro)) == codigo


def test_todo_aviso_de_espera_tem_motivo_e_os_que_nao_sao_falha_nao_tem():
    e = entrega_drive
    assert {a: codigo_da_falha(a) for a in (e.CONFLITO, e.LOCAL_MUDOU, e.SEM_PASTA, e.SEM_CODIGO_NFSE, e.DESTINO_MUDOU, e.SEM_DESTINO, e.PAUSADA, e.OCUPADA)} == {
        e.CONFLITO: "conflito", e.LOCAL_MUDOU: "arquivo_perdido", e.SEM_PASTA: "sem_pasta", e.SEM_CODIGO_NFSE: "codigo_nfse",
        e.DESTINO_MUDOU: "destino_mudou", e.SEM_DESTINO: "sem_destino", e.PAUSADA: "", e.OCUPADA: None}
    entrega = e.EntregaDrive
    assert codigo_da_falha(entrega._aviso_de(MesComDefeito(["2026-09", "2026-10"]))) == "arquivo_perdido"
    assert [codigo_da_falha(entrega._aviso_de(Pendente(m))) for m in ("drive", "original_ausente", "ocupado")] == ["drive_fora", "arquivo_perdido", None]


@pytest.mark.parametrize("falha,codigo", [
    ({"error": {"errors": [{"reason": "storageQuotaExceeded"}]}}, "sem_espaco"),
    ({"error": {"errors": [{"reason": "insufficientFilePermissions"}]}}, "sem_autorizacao"),
    ({"error": {"errors": [{"reason": "outra"}]}}, "drive_fora"),
    ("sem corpo", "drive_fora"),
])
def test_recusa_da_api_do_drive_ganha_o_motivo(monkeypatch, falha, codigo):
    class R:
        status_code = 403

        def json(self):
            if isinstance(falha, str):
                raise ValueError
            return falha
    monkeypatch.setattr(drive_api.requests, "request", lambda *a, **k: R())
    with pytest.raises(DriveIndisponivel) as erro:
        drive_api.Drive()._pedir("GET", "http://ficticio.test")
    assert erro.value.codigo == codigo


def test_acesso_vencido_e_sem_configuracao_pedem_renovacao(monkeypatch):
    for resposta in (_rclone(VENCIDA), "{}"):
        def rodar(*a, **k):
            if isinstance(resposta, Exception):
                raise resposta
            return subprocess.CompletedProcess(a, 0, resposta, "")
        with monkeypatch.context() as m:
            m.setattr(drive_api.subprocess, "run", rodar)
            with pytest.raises(DriveIndisponivel) as erro:
                drive_api.Drive()._autorizacao()
        assert erro.value.codigo == "sem_autorizacao" and "invalid_grant" not in str(erro.value)


@pytest.mark.parametrize("erro,aviso", [(_rclone(ESPACO), "SEM_ESPACO"), (_rclone(VENCIDA), "SEM_AUTORIZACAO"), (OSError("rede"), "FALHA")])
def test_o_pedido_mostra_o_motivo_e_nunca_o_texto_do_erro(amb, monkeypatch, erro, aviso):  # noqa: F811
    def falhar(*_):
        raise erro
    monkeypatch.setattr(entrega_drive, "rclone", falhar)
    amb.passar()
    [(mensagem, _)] = amb.banco.de("anotar")
    assert mensagem == getattr(entrega_drive, aviso) and "googleapi" not in mensagem and "rclone" not in mensagem
    assert amb.fila("entregas-v2"), "continua tentando"


def test_banco_sem_o_registro_tambem_mostra_o_motivo(amb, monkeypatch):  # noqa: F811
    entrega_drive.EntregaDrive(amb.raiz, "gdrive:p")
    for f in (amb.raiz / "_diagnostico/entregas-v2").glob("*.json"):
        f.replace(amb.raiz / "_diagnostico/entregas-atf" / f.name)
    monkeypatch.setattr(entrega_drive, "rclone", lambda *_: (_ for _ in ()).throw(_rclone(ESPACO)))
    estados = []
    amb.entrega.processar(lambda t, c: estados.append(c) or True)
    assert estados[-1]["mensagem"] == entrega_drive.SEM_ESPACO


def _portal(monkeypatch, ausentes=()):
    chamadas = []

    class R:
        text = ""

        def __init__(self, status):
            self.status_code = status

        def json(self):
            return True

    def request(metodo, url, **kw):
        funcao = url.rsplit("/", 1)[-1]
        chamadas.append((funcao, kw["json"]))
        return R(404 if funcao in ausentes else 200)
    monkeypatch.setattr(robo_xml.requests, "request", request)
    return robo_xml.Portal("http://ficticio.test", "x"), chamadas


def test_o_robo_manda_o_motivo_ao_banco_e_banco_antigo_recebe_so_o_aviso(monkeypatch):
    portal, chamadas = _portal(monkeypatch)
    assert portal.entrega_anotar(T, entrega_drive.CONFLITO, "a.xml") is True
    assert chamadas == [("xml_entrega_anotar_falha", {"p_tarefa": T["id"], "p_tentativa": T["tentativa_id"], "p_mensagem": entrega_drive.CONFLITO,
                                                     "p_caminho": "a.xml", "p_codigo": None})], "o motivo do pedido vai no fim da passada"
    portal, chamadas = _portal(monkeypatch)
    assert portal.entrega_anotar(T, entrega_drive.CONFLITO) is True and chamadas[0][1]["p_codigo"] == "conflito"
    portal, chamadas = _portal(monkeypatch, {"xml_entrega_anotar_falha"})
    assert portal.entrega_anotar(T, entrega_drive.CONFLITO) is True
    assert chamadas[-1] == ("xml_entrega_anotar", {"p_tarefa": T["id"], "p_tentativa": T["tentativa_id"], "p_mensagem": entrega_drive.CONFLITO, "p_caminho": None})
