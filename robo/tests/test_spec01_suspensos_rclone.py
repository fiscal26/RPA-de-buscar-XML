"""Spec 01 / PO-78-27 com o rclone real (local → local; nenhum Drive, nenhuma credencial).
Contraprova do emulador de test_spec01_suspensos: mesma árvore, mesmas regras, o conjunto copiado pelo rclone de
verdade tem de ser o que o emulador previu. Versão local do rclone pode diferir da produção: o Drive real continua
item de homologação."""
from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone
import subprocess
import time
from pathlib import Path

import pytest

import copia_drive
import drive_pdfs
import drive_regravados
import suspensos
from test_rv78_integridade import _comando_drive
from test_spec01_suspensos import (A, AGORA, B, _arquivo_do_escritorio, _copia, _regras_do_filtro, _regras_do_timer,
                                   suspenso_ha_70_dias)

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
    suspensos.gravar(raiz, [A])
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
    suspensos.gravar(raiz, [])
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
    suspenso_ha_70_dias(raiz, [A])  # o guardado de 60 dias foi gravado durante a suspensão
    suspensos.gravar(raiz, [])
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


# ------------------------------------------------------- a unidade do timer como o systemd a executa (oneshot)
def _linhas_da_unidade() -> list[tuple[str, bool, str]]:
    """(diretiva, ignora_falha, comando) de [Service] em servidor/drive.sh, na ordem, com continuações unidas."""
    texto = (Path(__file__).resolve().parents[2] / "servidor" / "drive.sh").read_text(encoding="utf-8")
    inicio = texto.index("[Service]")
    unidade = texto[inicio:texto.index("\nEOF", inicio)].replace("\\\n", " ")
    linhas = []
    for linha in unidade.splitlines():
        diretiva, _, comando = linha.partition("=")
        if diretiva in ("ExecStartPre", "ExecStart", "ExecStopPost"):
            linhas.append((diretiva, comando.startswith("-"), comando.lstrip("-")))
    return linhas


def _executar_unidade(raiz: Path, destino: Path, exclusoes: Path) -> tuple[bool, list[str]]:
    """Semântica de Type=oneshot (systemd.service(5)): ExecStartPre e ExecStart em ordem; o primeiro que falha sem o
    prefixo '-' encerra a sequência e a unidade falha; ExecStopPost roda sempre. Cada comando é executado pelos
    mesmos pontos de entrada, com o destino local no lugar do Drive."""
    falhou, rodados = False, []
    for diretiva, ignora, comando in _linhas_da_unidade():
        if falhou and diretiva != "ExecStopPost":
            continue
        if "mkdir -p" in comando:
            codigo = 0
        elif "suspensos_banco.py" in comando:  # consulta bem-sucedida simulada pela lista da fixture
            assert not ignora, "PO-78-30 exige consulta bem-sucedida"
            assert suspensos.suspensos_para_copia(raiz) is not None
            codigo = 0
        elif "copia_drive.py" in comando:  # Spec 04: anota o resultado
            assert ignora, "não saber o resultado não pode impedir o envio"
            registro, codigo = raiz.parent / "drive.log", 0
            if diretiva == "ExecStartPre":
                copia_drive.inicio(raiz, registro)
            else:
                copia_drive.fim(raiz, registro, "exit-code" if falhou else "success")
        elif "--exclusoes-copia" in comando:
            drive_pdfs.escrever_exclusoes_copia(raiz, exclusoes)
            codigo = 0
        elif "drive_regravados.py" in comando:  # Spec 03: nada foi regravado nestes cenários
            assert ignora, "uma falha aqui não pode impedir o envio dos arquivos novos"
            codigo = drive_regravados.atualizar(raiz, str(destino), exclusoes, raiz / "sem-config.json")
        elif "--reativados" in comando:
            codigo = drive_pdfs.copiar_reativados(raiz, str(destino), exclusoes)
        elif "/usr/bin/rclone copy" in comando:
            try:
                _timer(raiz, destino, exclusoes)
                codigo = 0
            except subprocess.CalledProcessError as erro:
                codigo = erro.returncode
        elif diretiva == "ExecStopPost" and "drive_pdfs.py" in comando:
            codigo = drive_pdfs.reconciliar(raiz, str(destino))
        else:
            raise AssertionError(f"comando da unidade sem emulação: {comando}")
        rodados.append(f"{diretiva}{'(-)' if ignora else ''}:{codigo}")
        if codigo and not ignora and diretiva != "ExecStopPost":
            falhou = True
    return falhou, rodados


def test_unidade_com_conflito_imutavel_em_outro_escritorio_entrega_o_guardado_do_reativado(raiz, tmp_path):
    """B9-02: B tem um XML que já está no Drive com outro conteúdo (cópia periódica sai com 6). A foi reativado e
    tem um XML de 60 dias guardado na VPS. O guardado de A chega na primeira execução, a unidade continua marcando a
    falha da cópia periódica (nada escondido) e A sai da lista de pendentes."""
    guardado = _arquivo_do_escritorio(raiz, A, "guardado.xml", dias=60)
    conflito = _arquivo_do_escritorio(raiz, B, "substituido.xml")
    suspenso_ha_70_dias(raiz, [A])  # o guardado de 60 dias foi gravado durante a suspensão
    suspensos.gravar(raiz, [])
    exclusoes = raiz / "_diagnostico" / "drive-exclusoes.txt"
    _envelhecer_minutos(raiz)
    destino = tmp_path / "drive"
    alvo = destino / conflito.relative_to(raiz)
    alvo.parent.mkdir(parents=True)
    alvo.write_bytes(b"versao anterior ja no Drive")
    falhou, rodados = _executar_unidade(raiz, destino, exclusoes)
    assert (destino / guardado.relative_to(raiz)).is_file(), rodados
    assert falhou and "ExecStart:6" in rodados, "a falha da cópia periódica continua visível na unidade"
    assert alvo.read_bytes() == b"versao anterior ja no Drive"
    assert suspensos.reativados_pendentes(raiz) == []


def test_reativado_com_conflito_imutavel_na_propria_pasta_conclui_e_entrega_o_resto(raiz, tmp_path, caplog):
    guardado = _arquivo_do_escritorio(raiz, A, "guardado.xml", dias=60)
    refeito = _arquivo_do_escritorio(raiz, A, "refeito.xml", dias=60)
    suspenso_ha_70_dias(raiz, [A])  # o guardado de 60 dias foi gravado durante a suspensão
    suspensos.gravar(raiz, [])
    exclusoes = raiz / "_diagnostico" / "drive-exclusoes.txt"
    drive_pdfs.escrever_exclusoes_copia(raiz, exclusoes)
    destino = tmp_path / "drive"
    alvo = destino / refeito.relative_to(raiz)
    alvo.parent.mkdir(parents=True)
    alvo.write_bytes(b"outra versao")
    assert drive_pdfs.copiar_reativados(raiz, str(destino), exclusoes) == 0
    assert (destino / guardado.relative_to(raiz)).is_file() and alvo.read_bytes() == b"outra versao"
    assert suspensos.reativados_pendentes(raiz) == []
    assert "não foram substituídos" in caplog.text and refeito.name in caplog.text


def test_reativado_com_erro_que_nao_e_conflito_fica_pendente(raiz, tmp_path):
    _arquivo_do_escritorio(raiz, A, "guardado.xml", dias=60)
    suspenso_ha_70_dias(raiz, [A])  # o guardado de 60 dias foi gravado durante a suspensão
    suspensos.gravar(raiz, [])
    exclusoes = raiz / "_diagnostico" / "drive-exclusoes.txt"
    drive_pdfs.escrever_exclusoes_copia(raiz, exclusoes)
    destino = tmp_path / "nao-e-pasta"
    destino.write_bytes(b"arquivo comum no lugar do destino")  # o rclone falha sem ser conflito --immutable
    assert drive_pdfs.copiar_reativados(raiz, str(destino), exclusoes) == 1
    assert suspensos.reativados_pendentes(raiz) == [A]


def test_conflito_imutavel_reconhece_so_a_mensagem_do_rclone():
    def erro(codigo, texto):
        return subprocess.CalledProcessError(codigo, "rclone", stderr=texto)
    msg = "2026/12/18 19:38:13 ERROR : a/x.xml: Source and destination exist but do not match: immutable file modified\n"
    tail = "2026/12/18 19:38:13 ERROR : Can't retry any of the errors - not attempting retries\n"
    assert drive_pdfs._so_conflitos_imutaveis(erro(6, msg + tail)) == ["a/x.xml"]
    assert drive_pdfs._so_conflitos_imutaveis(erro(1, msg)) is None
    assert drive_pdfs._so_conflitos_imutaveis(erro(6, msg + "2026 ERROR : b.xml: permission denied\n")) is None
    assert drive_pdfs._so_conflitos_imutaveis(erro(6, tail)) is None


def test_falha_do_passo_dos_reativados_nao_impede_a_copia_periodica(raiz, tmp_path, monkeypatch):
    """B9-02 (outra metade): se a cópia do reativado falha (ou a trava vence), a cópia periódica dos demais roda."""
    b = _arquivo_do_escritorio(raiz, B, "b.xml")
    _arquivo_do_escritorio(raiz, A, "guardado.xml", dias=60)
    suspenso_ha_70_dias(raiz, [A])  # o guardado de 60 dias foi gravado durante a suspensão
    suspensos.gravar(raiz, [])
    exclusoes = raiz / "_diagnostico" / "drive-exclusoes.txt"
    _envelhecer_minutos(raiz)
    monkeypatch.setattr(drive_pdfs, "copiar_reativados", lambda *a: 1)
    destino = tmp_path / "drive"
    destino.mkdir()
    falhou, rodados = _executar_unidade(raiz, destino, exclusoes)
    assert (destino / b.relative_to(raiz)).is_file(), rodados
    assert not falhou and "ExecStartPre(-):1" in rodados
    assert suspensos.reativados_pendentes(raiz) == [A], "tenta de novo no próximo ciclo"


def test_copia_do_reativado_sem_o_limite_de_30_s_conclui(raiz, tmp_path, monkeypatch):
    """C10-P1-01: a cópia de pasta inteira do reativado não é interrompida aos 30 s (as operações pontuais mantêm
    o limite). Arquivo dentro da janela da suspensão, cópia com banda limitada para durar mais de 30 s."""
    grande = _arquivo_do_escritorio(raiz, A, "grande.zip", dias=60)
    grande.write_bytes(os.urandom(40 * 1024))
    antigo = time.time() - 60 * 86400
    os.utime(grande, (antigo, antigo))
    suspenso_ha_70_dias(raiz, [A])
    suspensos.gravar(raiz, [])
    exclusoes = raiz / "_diagnostico" / "drive-exclusoes.txt"
    drive_pdfs.escrever_exclusoes_copia(raiz, exclusoes)
    destino = tmp_path / "drive"
    destino.mkdir()
    monkeypatch.setenv("RCLONE_BWLIMIT", "1k")
    inicio = time.monotonic()
    assert drive_pdfs.copiar_reativados(raiz, str(destino), exclusoes) == 0
    assert time.monotonic() - inicio > 30, "pré-condição: a cópia durou mais que o limite antigo"
    assert (destino / grande.relative_to(raiz)).read_bytes() == grande.read_bytes()
    assert suspensos.reativados_pendentes(raiz) == []


def test_limite_de_tempo_so_sai_da_copia_de_pasta_inteira(monkeypatch):
    vistos = {}

    def run(argv, **k):
        vistos[argv[1]] = k.get("timeout")
        return subprocess.CompletedProcess(argv, 0, stdout="[]")
    monkeypatch.setattr(drive_pdfs.subprocess, "run", run)
    for sub in ("copy", "lsjson", "copyto", "moveto", "deletefile"):
        drive_pdfs._rclone(sub, "a", "b")
    assert vistos == {"copy": None, "lsjson": 30, "copyto": 30, "moveto": 30, "deletefile": 30}


def test_reativacao_leva_o_que_mudou_na_suspensao_e_nao_o_retirado_antes(raiz, tmp_path):
    """C10-P2-02 com controle: suspenso há 10 dias; arquivo de 5 dias (gravado na suspensão) chega; arquivo de 60
    dias (entregue antes e retirado do Drive pelo escritório) não volta."""
    na_suspensao = _arquivo_do_escritorio(raiz, A, "na-suspensao.xml", dias=5)
    retirado = _arquivo_do_escritorio(raiz, A, "retirado.xml", dias=60)
    agora = datetime.now(timezone.utc)
    suspensos.gravar(raiz, [A], agora=agora - timedelta(days=10))
    suspensos.gravar(raiz, [A], agora=agora - timedelta(days=3))  # ciclos seguintes não mudam o início
    suspensos.gravar(raiz, [], agora=agora)
    exclusoes = raiz / "_diagnostico" / "drive-exclusoes.txt"
    drive_pdfs.escrever_exclusoes_copia(raiz, exclusoes)
    destino = tmp_path / "drive"
    destino.mkdir()
    assert drive_pdfs.copiar_reativados(raiz, str(destino), exclusoes) == 0
    assert (destino / na_suspensao.relative_to(raiz)).is_file()
    assert not (destino / retirado.relative_to(raiz)).exists()


def test_inicio_da_suspensao_fica_o_mais_antigo_e_sai_com_a_conclusao(raiz):
    agora = datetime.now(timezone.utc)
    suspensos.gravar(raiz, [A], agora=agora - timedelta(days=20))
    suspensos.gravar(raiz, [], agora=agora - timedelta(days=15))       # reativado; cópia ainda não rodou
    suspensos.gravar(raiz, [A], agora=agora - timedelta(days=5))        # suspenso de novo
    suspensos.gravar(raiz, [], agora=agora)                             # reativado de novo
    janela = suspensos.janela_do_reativado(raiz, A, agora=agora)
    assert janela == 20 * 86400 + suspensos.JANELA_DIAS * 86400
    suspensos.concluir_reativado(raiz, A)
    assert suspensos.reativados_pendentes(raiz) == [] and suspensos.janela_do_reativado(raiz, A) is None


def test_inicio_desconhecido_copia_sem_janela_e_o_guardado_chega(raiz, tmp_path):
    """Ressalva do B (rodada 5) de ponta a ponta com o rclone: build anterior sem o registro do início, robô
    reiniciado há 1 dia, reativado. O guardado de 60 dias chega (antes, a janela de 36 dias o deixava de fora)."""
    guardado = _arquivo_do_escritorio(raiz, A, "guardado.xml", dias=60)
    agora = datetime.now(timezone.utc)
    (raiz / "_diagnostico").mkdir(exist_ok=True)
    suspensos.gravar_json_atomico(raiz / "_diagnostico" / suspensos.LISTA,
                                  {"gerado_em": (agora - timedelta(days=70)).isoformat(), "suspensos": [A]})
    suspensos.gravar(raiz, [A], agora=agora - timedelta(days=1))
    suspensos.gravar(raiz, [], agora=agora)
    exclusoes = raiz / "_diagnostico" / "drive-exclusoes.txt"
    drive_pdfs.escrever_exclusoes_copia(raiz, exclusoes)
    destino = tmp_path / "drive"
    destino.mkdir()
    assert drive_pdfs.copiar_reativados(raiz, str(destino), exclusoes) == 0
    assert (destino / guardado.relative_to(raiz)).read_bytes() == guardado.read_bytes()
    assert suspensos.reativados_pendentes(raiz) == []
