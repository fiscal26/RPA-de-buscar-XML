"""Spec 01 / PO-78-27 com o rclone real (local → local; nenhum Drive, nenhuma credencial).
Contraprova do emulador de test_spec01_suspensos: mesma árvore, mesmas regras, o conjunto copiado pelo rclone de
verdade tem de ser o que o emulador previu. Versão local do rclone pode diferir da produção: o Drive real continua
item de homologação."""
from __future__ import annotations

import os
import subprocess
import time
from pathlib import Path

import pytest

import drive_pdfs
import suspensos
from test_rv78_integridade import _comando_drive
from test_spec01_suspensos import A, AGORA, B, _arquivo_do_escritorio, _copia, _regras_do_filtro, _regras_do_timer

RCLONE = Path("/usr/bin/rclone")
pytestmark = pytest.mark.skipif(not RCLONE.is_file(), reason="rclone indisponível")


@pytest.fixture
def raiz(tmp_path_factory):
    return tmp_path_factory.mktemp("r")


@pytest.fixture(autouse=True)
def config_vazia(tmp_path, monkeypatch):
    config = tmp_path / "rclone.conf"
    config.touch()
    monkeypatch.setenv("RCLONE_CONFIG", str(config))


def _envelhecer_minutos(raiz: Path, minutos: int = 5):
    """--min-age 2m: arquivo recém-gravado espera o próximo ciclo. Envelhece só o que é mais novo que isso."""
    limite = time.time() - minutos * 60
    for arq in raiz.rglob("*"):
        if arq.is_file() and arq.stat().st_mtime > limite:
            os.utime(arq, (limite, limite))


def _copiados(destino: Path) -> set[str]:
    return {p.relative_to(destino).as_posix() for p in destino.rglob("*") if p.is_file()}


def _timer(raiz: Path, destino: Path, exclusoes: Path):
    """O ExecStart principal de servidor/drive.sh, com o destino e o arquivo de exclusões locais."""
    sub, opcoes = _comando_drive()
    assert sub == "copy" and opcoes["--exclude-from"]
    comando = [str(RCLONE), sub, str(raiz), str(destino)]
    for nome, valores in opcoes.items():
        if nome in ("--log-file", "--log-level"):
            continue
        if nome == "--exclude-from":
            valores = [str(exclusoes)]
        if valores:
            for v in valores:
                comando += [nome, v]
        else:
            comando.append(nome)
    subprocess.run(comando, check=True, capture_output=True, timeout=60)


def test_timer_real_nao_copia_o_suspenso_e_bate_com_o_emulador(raiz, tmp_path):
    a = _arquivo_do_escritorio(raiz, A, "a.xml")
    b = _arquivo_do_escritorio(raiz, B, "b.xml")
    velho = _arquivo_do_escritorio(raiz, B, "velho.xml", dias=60)
    suspensos.gravar(raiz, [A], agora=AGORA)
    exclusoes = raiz / "_diagnostico" / "drive-exclusoes.txt"
    drive_pdfs.escrever_exclusoes_copia(raiz, exclusoes)
    _envelhecer_minutos(raiz)
    destino = tmp_path / "drive"
    destino.mkdir()
    _timer(raiz, destino, exclusoes)
    copiados = _copiados(destino)
    assert b.relative_to(raiz).as_posix() in copiados
    assert a.relative_to(raiz).as_posix() not in copiados
    assert velho.relative_to(raiz).as_posix() not in copiados, "janela de 35 dias"
    assert copiados == _copia(raiz, _regras_do_timer(exclusoes), max_age_dias=35), "emulador diverge do rclone"
    assert a.read_bytes() == A.encode()


def test_timer_real_sem_suspensao_copia_os_dois(raiz, tmp_path):
    a = _arquivo_do_escritorio(raiz, A, "a.xml")
    suspensos.gravar(raiz, [], agora=AGORA)
    exclusoes = raiz / "_diagnostico" / "drive-exclusoes.txt"
    drive_pdfs.escrever_exclusoes_copia(raiz, exclusoes)
    _envelhecer_minutos(raiz)
    destino = tmp_path / "drive"
    destino.mkdir()
    _timer(raiz, destino, exclusoes)
    assert a.relative_to(raiz).as_posix() in _copiados(destino)


def test_reativacao_real_envia_o_guardado_alem_de_35_dias_so_do_reativado(raiz, tmp_path):
    antigo = _arquivo_do_escritorio(raiz, A, "antigo.xml", dias=60)
    recente = _arquivo_do_escritorio(raiz, A, "recente.xml")
    outro = _arquivo_do_escritorio(raiz, B, "b-antigo.xml", dias=60)
    excluido = _arquivo_do_escritorio(raiz, A, "excluido-por-plano.xml", dias=60)
    suspensos.gravar(raiz, [A], agora=AGORA)
    suspensos.gravar(raiz, [], agora=AGORA)
    exclusoes = raiz / "_diagnostico" / "drive-exclusoes.txt"
    drive_pdfs.escrever_exclusoes_copia(raiz, exclusoes)
    exclusoes.write_text(exclusoes.read_text() + f"/{excluido.relative_to(raiz).as_posix()}\n")
    _envelhecer_minutos(raiz)
    destino = tmp_path / "drive"
    destino.mkdir()
    filtros = []
    real = drive_pdfs._rclone

    def observar(*args):
        filtro = Path(args[args.index("--filter-from") + 1])
        filtros.append(_copia(raiz, _regras_do_filtro(filtro)))
        return real(*args)
    drive_pdfs._rclone, original = observar, drive_pdfs._rclone
    try:
        assert drive_pdfs.copiar_reativados(raiz, str(destino), exclusoes) == 0
    finally:
        drive_pdfs._rclone = original
    copiados = _copiados(destino)
    assert {antigo.relative_to(raiz).as_posix(), recente.relative_to(raiz).as_posix()} <= copiados
    assert outro.relative_to(raiz).as_posix() not in copiados, "só a pasta do reativado"
    assert excluido.relative_to(raiz).as_posix() not in copiados, "exclusões dos planos continuam valendo"
    assert not any(x.startswith("_diagnostico/") or "/.v2-" in x for x in copiados)
    assert filtros == [copiados], "emulador diverge do rclone"
    assert suspensos.reativados_pendentes(raiz) == []
