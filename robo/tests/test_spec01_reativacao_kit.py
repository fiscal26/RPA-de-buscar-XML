"""PO-78-27 / M05: contraprovas do kit de migração da PO (21/12/2026) convertidas em testes do produto.

K-01: o timer conclui o escritório A enquanto o robô (outro processo) registra B como reativado. A conclusão de A
não pode apagar B: B continua pendente e chega ao Drive no ciclo seguinte.
K-02: a lista muda entre o passo --exclusoes-copia e o passo --reativados do mesmo disparo do timer. O reativado não
pode ser dado como concluído sem que a sua pasta tenha entrado na cópia.
Dados fictícios; rclone com backend local (não é o Drive real); a unidade do timer é reproduzida passo a passo."""
from __future__ import annotations

import inspect
import os
import shutil
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

import drive_pdfs
import suspensos
from test_spec01_suspensos import A, B, _arquivo_do_escritorio

ROBO = Path(__file__).resolve().parents[1]
rclone_real = pytest.mark.skipif(not shutil.which("rclone"), reason="rclone indisponível")


@pytest.fixture
def raiz(tmp_path, monkeypatch):
    config = tmp_path / "rclone.conf"
    config.touch()
    monkeypatch.setenv("RCLONE_CONFIG", str(config))
    r = tmp_path / "raiz"
    r.mkdir()
    return r


def _reativar_em_outro_processo(raiz: Path) -> subprocess.Popen:
    """O robô é outro processo: grava a lista nova (B reativado) com o próprio interpretador e módulos do produto."""
    return subprocess.Popen([sys.executable, "-c", "import sys; sys.path.insert(0, sys.argv[1]); import suspensos; "
                             "suspensos.gravar(sys.argv[2], [])", str(ROBO), str(raiz)])


def _linha_da_gravacao(funcao) -> int:
    linhas, inicio = inspect.getsourcelines(funcao)
    return inicio + next(i for i, linha in enumerate(linhas) if "gravar_json_atomico(" in linha)


def test_k01_conclusao_de_a_em_processo_do_timer_preserva_b_reativado_pelo_robo(raiz):
    suspensos.gravar(raiz, [], agora=datetime.now(timezone.utc) - timedelta(days=50))
    suspensos.gravar(raiz, [A, B], agora=datetime.now(timezone.utc) - timedelta(days=45))
    suspensos.gravar(raiz, [B])  # A reativado
    assert suspensos.reativados_pendentes(raiz) == [A]
    gravacao = _linha_da_gravacao(suspensos.concluir_reativado)
    robo = []

    def entre_leitura_e_gravacao(frame, evento, arg):
        if evento == "line" and frame.f_code is suspensos.concluir_reativado.__code__ and frame.f_lineno == gravacao \
                and not robo:
            robo.append(_reativar_em_outro_processo(raiz))
            try:  # sem coordenação o robô termina aqui, no meio do ler-alterar-gravar do timer
                robo[0].wait(3)
            except subprocess.TimeoutExpired:
                pass  # com a trava entre processos o robô espera o timer terminar
        return entre_leitura_e_gravacao

    sys.settrace(entre_leitura_e_gravacao)
    try:
        suspensos.concluir_reativado(raiz, A)
    finally:
        sys.settrace(None)
    assert robo, "pré-condição: o robô rodou no meio da conclusão de A"
    assert robo[0].wait(30) == 0
    assert suspensos.reativados_pendentes(raiz) == [B], "a conclusão de A apagou o reativado B"
    assert suspensos.janela_do_reativado(raiz, B) is not None, "B perdeu o início da retenção"


def test_k01_robo_no_meio_do_registro_nao_ressuscita_nem_perde_reativados(raiz):
    """Sentido inverso: o timer conclui A enquanto o robô está no meio de registrar B."""
    suspensos.gravar(raiz, [], agora=datetime.now(timezone.utc) - timedelta(days=50))
    suspensos.gravar(raiz, [A, B], agora=datetime.now(timezone.utc) - timedelta(days=45))
    suspensos.gravar(raiz, [B])  # A reativado
    timer = []
    codigo = ("import sys; sys.path.insert(0, sys.argv[1]); import suspensos; "
              "suspensos.concluir_reativado(sys.argv[2], sys.argv[3])")
    original = suspensos.gravar_json_atomico

    def gravacao_do_robo(caminho, dados):
        if caminho.name == suspensos.REATIVADOS and not timer:
            timer.append(subprocess.Popen([sys.executable, "-c", codigo, str(ROBO), str(raiz), A]))
            try:
                timer[0].wait(3)
            except subprocess.TimeoutExpired:
                pass
        original(caminho, dados)

    suspensos.gravar_json_atomico = gravacao_do_robo
    try:
        suspensos.gravar(raiz, [])  # B reativado
    finally:
        suspensos.gravar_json_atomico = original
    assert timer and timer[0].wait(30) == 0
    assert suspensos.reativados_pendentes(raiz) == [B], suspensos.reativados_pendentes(raiz)


def _passos_do_timer(raiz: Path, destino: Path, exclusoes: Path, *, entre_os_passos=None) -> int:
    """--exclusoes-copia, --reativados e a cópia periódica, na ordem da unidade (servidor/drive.sh)."""
    drive_pdfs.escrever_exclusoes_copia(raiz, exclusoes)
    if entre_os_passos:
        entre_os_passos()
    codigo = drive_pdfs.copiar_reativados(raiz, str(destino), exclusoes)
    drive_pdfs._rclone("copy", str(raiz), str(destino), "--immutable", "--checksum", "--no-traverse", "--min-age", "2m",
                       "--max-age", "35d", "--exclude", "_diagnostico/**", "--exclude", ".v2-*",
                       "--exclude-from", str(exclusoes))
    return codigo


@rclone_real
@pytest.mark.parametrize("intercalar", [False, True])
def test_k02_reativacao_entre_os_passos_do_timer_entrega_o_guardado(raiz, tmp_path, intercalar):
    agora = datetime.now(timezone.utc)
    suspensos.gravar(raiz, [], agora=agora - timedelta(days=63))
    suspensos.gravar(raiz, [A], agora=agora - timedelta(days=62))
    suspensos.gravar(raiz, [A], agora=agora)  # ciclo normal do robô: A segue suspenso
    guardado = _arquivo_do_escritorio(raiz, A, "nota.xml", dias=40)  # gravado durante a suspensão
    destino = tmp_path / "drive"
    destino.mkdir()
    exclusoes = raiz / "_diagnostico" / "drive-exclusoes.txt"
    if not intercalar:
        suspensos.gravar(raiz, [])
    reativar = (lambda: suspensos.gravar(raiz, [])) if intercalar else None
    for ciclo in (1, 2):
        assert _passos_do_timer(raiz, destino, exclusoes, entre_os_passos=reativar if ciclo == 1 else None) == 0
        if ciclo == 1 and suspensos.reativados_pendentes(raiz):
            continue  # pendência explícita e recuperável: o ciclo seguinte entrega
    alvo = destino / guardado.relative_to(raiz)
    assert alvo.is_file(), "o guardado de A não chegou ao Drive e a pendência sumiu"
    assert alvo.read_bytes() == guardado.read_bytes()
    assert suspensos.reativados_pendentes(raiz) == []


@rclone_real
def test_k02_suspenso_de_novo_entre_os_passos_nao_recebe_nem_conclui(raiz, tmp_path):
    agora = datetime.now(timezone.utc)
    suspensos.gravar(raiz, [], agora=agora - timedelta(days=63))
    suspensos.gravar(raiz, [A], agora=agora - timedelta(days=62))
    suspensos.gravar(raiz, [], agora=agora - timedelta(minutes=30))  # reativado
    suspensos.gravar(raiz, [], agora=agora)  # ciclo normal do robô: A segue ativo
    guardado = _arquivo_do_escritorio(raiz, A, "nota.xml", dias=40)
    destino = tmp_path / "drive"
    destino.mkdir()
    exclusoes = raiz / "_diagnostico" / "drive-exclusoes.txt"
    _passos_do_timer(raiz, destino, exclusoes, entre_os_passos=lambda: suspensos.gravar(raiz, [A]))
    assert not (destino / guardado.relative_to(raiz)).exists()
    assert suspensos.reativados_pendentes(raiz) == [A]
