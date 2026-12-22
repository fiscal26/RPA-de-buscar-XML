"""PO-78-28 (21/12/2026, K-03 do kit da PO): "Suspensão em processamento".

O administrador confirma a suspensão no portal; a partir daí o escritório fica "Suspensão em processamento" até o
robô confirmar no banco que a suspensão vale para tudo: a lista gravada inclui o escritório, nenhuma cópia ao Drive
está em curso (a trava da publicação estava livre) e o arquivo de exclusões que a próxima cópia lê já o exclui.
Depois da confirmação, nenhum passo da unidade do timer envia nada novo do escritório ("ou suspende tudo ou não
suspende nada"). Dados fictícios; rclone com backend local, não o Drive real."""
from __future__ import annotations

import fcntl
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

import drive_pdfs
import suspensos
from test_spec01_suspensos import A, B, _arquivo_do_escritorio
from test_spec01_suspensos_rclone import _timer

DRIVE_SH = Path(__file__).resolve().parents[2] / "servidor" / "drive.sh"
rclone_real = pytest.mark.skipif(not shutil.which("rclone"), reason="rclone indisponível")


@pytest.fixture
def raiz(tmp_path, monkeypatch):
    config = tmp_path / "rclone.conf"
    config.touch()
    monkeypatch.setenv("RCLONE_CONFIG", str(config))
    r = tmp_path / "raiz"
    r.mkdir()
    return r


def _exclusoes(raiz: Path) -> Path:
    return raiz / "_diagnostico" / suspensos.EXCLUSOES_COPIA


def test_o_arquivo_de_exclusoes_regravado_pelo_robo_e_o_que_o_timer_le():
    texto = DRIVE_SH.read_text(encoding="utf-8")
    caminho = f"/home/lotivisse/xml/arquivos/_diagnostico/{suspensos.EXCLUSOES_COPIA}"
    assert f"--exclude-from {caminho}" in texto
    assert f"--exclusoes-copia /home/lotivisse/xml/arquivos {caminho}" in texto


def test_confirma_so_o_que_esta_na_lista_e_regrava_as_exclusoes(raiz):
    suspensos.gravar(raiz, [])
    drive_pdfs.escrever_exclusoes_copia(raiz, _exclusoes(raiz))  # passo do timer, antes da suspensão
    suspensos.gravar(raiz, [A])  # B foi suspenso no banco depois desta lista: ainda não está nela
    assert suspensos.confirmar_efetivas(raiz, [A, B]) == [A]
    linhas = _exclusoes(raiz).read_text(encoding="utf-8")
    assert suspensos.exclusoes([A])[0] in linhas and suspensos.exclusoes([B])[0] not in linhas


def test_sem_lista_gravada_nada_e_confirmado(raiz):
    assert suspensos.confirmar_efetivas(raiz, [A]) == []


def test_copia_em_curso_segura_a_confirmacao(raiz):
    suspensos.gravar(raiz, [])
    drive_pdfs.escrever_exclusoes_copia(raiz, _exclusoes(raiz))
    antes = _exclusoes(raiz).read_bytes()
    suspensos.gravar(raiz, [A])
    trava = raiz / "_diagnostico" / "publicacao-drive.lock"
    copia = subprocess.Popen([sys.executable, "-c", "import fcntl, sys, time; f = open(sys.argv[1], 'a'); "
                              "fcntl.flock(f, fcntl.LOCK_EX); print('ok', flush=True); time.sleep(30)", str(trava)],
                             stdout=subprocess.PIPE, text=True)
    try:
        assert copia.stdout.readline().strip() == "ok"
        assert suspensos.confirmar_efetivas(raiz, [A]) == [], "confirmou com uma cópia em curso"
        assert _exclusoes(raiz).read_bytes() == antes
    finally:
        copia.kill()
        copia.wait()
    assert suspensos.confirmar_efetivas(raiz, [A]) == [A]


@rclone_real
@pytest.mark.parametrize("confirmada", [False, True])
def test_k03_depois_de_confirmada_nenhum_passo_do_timer_envia(raiz, tmp_path, confirmada):
    """O cenário de suspensao.py do kit: a lista muda depois de o timer preparar o filtro. Sem a confirmação o envio
    ainda acontece (é a janela "Suspensão em processamento", que o portal mostra); confirmada, nada sai."""
    suspensos.gravar(raiz, [])
    nota = _arquivo_do_escritorio(raiz, A, "nota.xml", dias=1)
    destino = tmp_path / "drive"
    destino.mkdir()
    drive_pdfs.escrever_exclusoes_copia(raiz, _exclusoes(raiz))  # ExecStartPre --exclusoes-copia
    suspensos.gravar(raiz, [A])  # o robô grava a lista nova
    if confirmada:
        assert suspensos.confirmar_efetivas(raiz, [A]) == [A]
    drive_pdfs.copiar_reativados(raiz, str(destino), _exclusoes(raiz))  # ExecStartPre --reativados
    _timer(raiz, destino, _exclusoes(raiz))  # ExecStart: o rclone copy de drive.sh
    assert (destino / nota.relative_to(raiz)).is_file() is (not confirmada)


# ------------------------------------------------------------------------------------- robô
MARCA = "2026-12-22T00:00:00.123456+00:00"


class _Portal:
    def __init__(self, suspensos_banco, pendentes):
        self.suspensos_banco, self.pendentes, self.confirmados = suspensos_banco, pendentes, []

    def situacao_escritorios(self):
        return self.suspensos_banco, [o for o in (A, B) if o not in self.suspensos_banco]

    def suspensoes_em_processamento(self):
        if isinstance(self.pendentes, Exception):
            raise self.pendentes
        return {org: MARCA for org in self.pendentes}

    def confirmar_suspensoes(self, marcas):
        assert set(marcas.values()) == {MARCA}, "a confirmação devolve a marca lida antes da conferência"
        self.confirmados.append(list(marcas))
        return len(marcas)


def _robo(raiz, portal):
    import robo_xml
    robo = robo_xml.Robo.__new__(robo_xml.Robo)
    robo.cfg, robo.portal = {"pastas": {"destino": str(raiz)}}, portal
    return robo


def test_robo_confirma_no_banco_so_as_suspensoes_efetivas(raiz):
    portal = _Portal([A], [A, B])
    _robo(raiz, portal)._gravar_suspensos()
    assert portal.confirmados == [[A]]
    assert suspensos.exclusoes([A])[0] in _exclusoes(raiz).read_text(encoding="utf-8")


def test_robo_sem_pendentes_nao_chama_o_banco(raiz):
    portal = _Portal([A], [])
    _robo(raiz, portal)._gravar_suspensos()
    assert portal.confirmados == []


def test_banco_sem_a_coluna_nova_nao_impede_a_lista(raiz):
    """Robô atualizado antes da migração: a lista continua sendo gravada; só a confirmação espera."""
    portal = _Portal([A], RuntimeError("coluna inexistente"))
    _robo(raiz, portal)._gravar_suspensos()
    assert suspensos.ler(raiz / "_diagnostico" / suspensos.LISTA)["suspensos"] == [A]
    assert portal.confirmados == []


def test_portal_rest_das_suspensoes_em_processamento(monkeypatch):
    import robo_xml
    pedidos = []

    class R:
        status_code = 200
        text = ""

        def __init__(self, corpo):
            self.corpo = corpo

        def json(self):
            return self.corpo
    respostas = iter([R([{"id": A, "suspensa_em": MARCA}]), R(1)])
    monkeypatch.setattr(robo_xml.requests, "request",
                        lambda metodo, url, **kw: pedidos.append((metodo, url, kw)) or next(respostas))
    portal = robo_xml.Portal("https://banco.invalid", "chave-ficticia")
    assert portal.suspensoes_em_processamento() == {A: MARCA}
    assert pedidos[0][1].endswith("/rest/v1/organizacoes")
    assert pedidos[0][2]["params"] == {"select": "id,suspensa_em", "ativo": "is.false", "suspensao_efetiva_em": "is.null"}
    assert portal.confirmar_suspensoes({A: MARCA}) == 1
    assert pedidos[1][0] == "POST" and pedidos[1][1].endswith("/rest/v1/rpc/xml_confirmar_suspensoes")
    assert pedidos[1][2]["json"] == {"p_orgs": [A], "p_suspensas_em": [MARCA]}
    assert all(kw["timeout"] == robo_xml.PRAZO_SUSPENSOS for _, _, kw in pedidos), "prazo curto (a lista vale 3 min)"


def test_banco_lento_na_lista_de_suspensos_nao_atrasa_o_sinal_de_vida(raiz, monkeypatch):
    """O portal dá o robô como desligado depois de 120 s sem sinal: a lista roda em outra thread."""
    import threading
    import time

    import robo_xml
    robo = _robo(raiz, _Portal([], []))
    robo.nome, robo.chrome_ok, robo.tarefas_atuais, robo.ultimo_sinal, robo.parar = "vps", True, [], 0.0, False
    sinais, solta, dentro = [], threading.Event(), threading.Event()
    robo.portal.sinal = lambda nome, info: sinais.append(info)
    robo.portal.situacao_escritorios = lambda: (dentro.set(), solta.wait(5), ([], []))[2]
    dormir = time.sleep
    monkeypatch.setattr(robo_xml.time, "sleep", lambda s: dormir(0.001))
    monkeypatch.setattr(robo, "_renovar_atf", lambda: None)
    monkeypatch.setattr(robo_xml, "registrar_saldos", lambda *a: None)
    threads = [threading.Thread(target=f, daemon=True) for f in (robo._batimento, robo._vigiar_suspensos)]
    for t in threads:
        t.start()
    assert dentro.wait(5)
    antes = len(sinais)
    dormir(0.4)
    assert len(sinais) > antes + 1, "o sinal de vida parou enquanto a lista esperava o banco"
    assert "lista_drive_em" in sinais[-1]
    robo.parar = True
    solta.set()
    for t in threads:
        t.join(3)
        assert not t.is_alive()


def test_lista_boa_atualiza_a_hora_informada_ao_portal_e_falha_do_banco_nao(raiz):
    portal = _Portal([], [])
    robo = _robo(raiz, portal)
    robo.lista_drive_em = "antes"
    portal.situacao_escritorios = lambda: (_ for _ in ()).throw(RuntimeError("banco fora"))
    robo._gravar_suspensos()
    assert robo.lista_drive_em == "antes"
    del portal.situacao_escritorios
    robo._gravar_suspensos()
    assert robo.lista_drive_em != "antes"


# ------------------------------------------------- revisor C (C11, K-03 agravado): exclusões refeitas antes da cópia
def _passos_da_unidade() -> list[str]:
    """Os passos ExecStartPre/ExecStart de drive.sh, na ordem do systemd, como 'exclusoes', 'reativados' ou 'copia'."""
    passos = []
    for linha in DRIVE_SH.read_text(encoding="utf-8").splitlines():
        if linha.startswith("ExecStartPre=") and "--exclusoes-copia" in linha:
            passos.append("exclusoes")
        elif linha.startswith("ExecStartPre=") and "--reativados" in linha:
            passos.append("reativados")
        elif linha.startswith("ExecStart=") and "/usr/bin/rclone copy" in linha:
            passos.append("copia")
    return passos


def test_exclusoes_sao_refeitas_logo_antes_da_copia_periodica():
    passos = _passos_da_unidade()
    assert passos == ["exclusoes", "reativados", "exclusoes", "copia"], passos


@rclone_real
def test_suspenso_durante_a_copia_do_reativado_nao_entra_na_copia_periodica(raiz, tmp_path):
    """A cópia do reativado não tem limite de tempo; a lista pode mudar enquanto ela roda. A cópia periódica do
    mesmo disparo já respeita a lista nova (a janela de "Suspensão em processamento" não cresce com ela)."""
    suspensos.gravar(raiz, [])
    nota = _arquivo_do_escritorio(raiz, A, "nota.xml", dias=1)
    destino = tmp_path / "drive"
    destino.mkdir()
    for passo in _passos_da_unidade():
        if passo == "exclusoes":
            drive_pdfs.escrever_exclusoes_copia(raiz, _exclusoes(raiz))
        elif passo == "reativados":
            drive_pdfs.copiar_reativados(raiz, str(destino), _exclusoes(raiz))
            suspensos.gravar(raiz, [A])  # o robô grava a lista nova enquanto a cópia do reativado roda
        else:
            _timer(raiz, destino, _exclusoes(raiz))
    assert not (destino / nota.relative_to(raiz)).exists()
