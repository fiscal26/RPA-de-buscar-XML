"""Spec 04, item 6 (E8): a cópia periódica diz por que falhou e desde quando. Registros do rclone de verdade, quando há, e linhas do
Google simuladas. Dados fictícios."""
import json
import os
import re
import shutil
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

import copia_drive
from copia_drive import classificar

ROBO = Path(copia_drive.__file__).parent
H = "2026/12/29 02:42:03 "
DIFERENTE = H + "ERROR : a/1.xml: Source and destination exist but do not match: immutable file modified\n"
ESPACO = H + "ERROR : a/2.xml: Failed to copy: googleapi: Error 403: The user's Drive storage quota has been exceeded., storageQuotaExceeded\n"
REDE = H + "ERROR : a/3.xml: Failed to copy: Post \"https://www.googleapis.com/upload\": dial tcp: i/o timeout\n"
tentativa = lambda n, erro: H + f"ERROR : Attempt {n}/3 failed with 1 errors and: {erro}\n"  # noqa: E731


@pytest.mark.parametrize("registro, esperado", [
    (DIFERENTE + H + "ERROR : Can't retry any of the errors - not attempting retries\n" + H + "Failed to copy: immutable file modified\n", ("copia_conflito", 1)),
    # o código de saída do rclone seria só o do conflito
    (ESPACO + DIFERENTE + tentativa(3, "immutable file modified"), ("sem_espaco", 1)),
    (REDE + DIFERENTE + tentativa(1, "i/o timeout") + DIFERENTE + tentativa(2, "immutable file modified"), ("copia_conflito", 1)),
    (REDE + tentativa(1, "timeout") + REDE + tentativa(2, "timeout") + REDE + tentativa(3, "timeout") + H + "Failed to copy with 1 errors: last error was: timeout\n", ("drive_fora", 0)),
    (H + "Failed to create file system for \"gdrive:p\": didn't find section in config file\n", ("sem_autorizacao", 0)),
    (H + 'Failed to create file system for "gdrive:p": couldn\'t fetch token: invalid_grant\n', ("sem_autorizacao", 0)),
    (REDE + ESPACO, ("sem_espaco", 0)),
    (H + "ERROR : a/4.xml: Failed to copy: open /tmp/x: no space left on device\n", ("inesperada", 0)),  # o disco do servidor, não o Drive
    ("", ("copia_parada", 0)),
    (H + "NOTICE: arquivo ERRO.xml ignorado\n", ("copia_parada", 0))])
def test_motivo_pelas_linhas_do_registro(registro, esperado):
    assert classificar(registro) == esperado


@pytest.fixture
def copia(tmp_path):
    raiz, registro = tmp_path / "arquivos", tmp_path / "drive.log"
    raiz.mkdir()

    def ciclo(texto="", resultado="exit-code", rodar=None):
        copia_drive.inicio(raiz, registro)
        if rodar:
            rodar()
        with registro.open("a", encoding="utf-8") as f:
            f.write(texto)
        copia_drive.fim(raiz, registro, resultado)
        return copia_drive.situacao(raiz)
    return SimpleNamespace(raiz=raiz, registro=registro, ciclo=ciclo, estado=raiz / "_diagnostico" / copia_drive.ESTADO)


def test_so_as_linhas_deste_ciclo_contam(copia):
    assert copia.ciclo(ESPACO)["codigo"] == "sem_espaco"
    assert copia.ciclo(REDE)["codigo"] == "drive_fora"
    assert copia.ciclo("")["codigo"] == "copia_parada", "a preparação falhou e o rclone nem rodou"
    assert copia.ciclo("", "success") is None


def test_o_inicio_vale_enquanto_o_motivo_e_o_mesmo(copia):
    primeiro = copia.ciclo(ESPACO)["desde"]
    assert copia.ciclo(ESPACO)["desde"] == primeiro
    assert copia.ciclo(REDE)["desde"] > primeiro
    copia.ciclo("", "success")
    assert copia.ciclo(ESPACO)["desde"] > primeiro


def test_registro_rodado_no_meio_do_ciclo_e_lido_do_comeco(copia):
    copia.registro.write_text("x" * 50_000)
    assert copia.ciclo(ESPACO, rodar=lambda: copia.registro.write_text(""))["codigo"] == "sem_espaco"


def test_sem_a_marca_do_comeco_nao_culpa_uma_falha_antiga(copia):
    copia.registro.write_text(ESPACO)
    copia_drive.fim(copia.raiz, copia.registro, "exit-code")
    assert copia_drive.situacao(copia.raiz)["codigo"] == "copia_parada"


def test_estado_ilegivel_ou_velho_nao_vira_aviso(copia):
    copia.ciclo(ESPACO)
    d = json.loads(copia.estado.read_text())
    copia.estado.write_text(json.dumps({**d, "em": (datetime.now(timezone.utc) - timedelta(minutes=61)).isoformat()}))
    assert copia_drive.situacao(copia.raiz) is None
    copia.estado.write_text("{")
    assert copia_drive.situacao(copia.raiz) is None
    assert copia.ciclo(ESPACO)["codigo"] == "sem_espaco"


@pytest.mark.skipif(not shutil.which("rclone"), reason="rclone ausente")
def test_com_o_rclone_de_verdade(copia, tmp_path):
    """Os textos são os do rclone, não os que eu escrevi."""
    destino = tmp_path / "destino"
    (copia.raiz / "a").mkdir()
    (destino / "a").mkdir(parents=True)
    (copia.raiz / "a/1").write_text("nova")
    (destino / "a/1").write_text("do escritório")
    conf = tmp_path / "c.conf"
    conf.write_text(f"[g]\ntype = alias\nremote = {destino}\n")
    codigos = []

    def rodar(remoto):
        return lambda: codigos.append(subprocess.run(["rclone", "--config", str(conf), "copy", str(copia.raiz), remoto, "--immutable", "--checksum", "--exclude", "_diagnostico/**",
                                                      "--log-file", str(copia.registro), "--log-level", "NOTICE"], timeout=60).returncode)
    assert copia.ciclo(rodar=rodar("g:"))["codigo"] == "copia_conflito" and codigos[-1] != 0
    assert copia.ciclo(rodar=rodar("g:"))["diferentes"] == 1
    assert copia.ciclo(rodar=rodar("sumiu:p"))["codigo"] == "sem_autorizacao"
    (destino / "a/1").unlink()
    assert copia.ciclo(rodar=rodar("g:"), resultado="success") is None and codigos[-1] == 0


def test_a_unidade_marca_o_comeco_e_le_o_fim_sem_nunca_impedir_a_copia():
    linhas = [x for x in (ROBO.parent / "servidor/drive.sh").read_text(encoding="utf-8").splitlines() if x.startswith("Exec")]
    nossas = [x for x in linhas if "copia_drive.py" in x]
    assert [re.sub(r"=.*copia_drive.py (\w+) .*", r" \1", x) for x in nossas] == ["ExecStartPre inicio", "ExecStopPost fim"]
    assert all("=-/usr/bin/python3 " in x for x in nossas)
    assert linhas.index(nossas[0]) == 1 and [x for x in linhas if x.startswith("ExecStopPost")][0] == nossas[1]
    registro = re.search(r"--log-file (\S+)", (ROBO.parent / "servidor/drive.sh").read_text(encoding="utf-8")).group(1)
    assert all(x.endswith(f" /home/lotivisse/xml/arquivos {registro}") for x in nossas)


def test_na_linha_de_comando_o_systemd_diz_o_resultado(copia):
    """Sem as bibliotecas do robô: a unidade usa o Python do sistema."""
    def chamar(fase, **ambiente):
        r = subprocess.run([sys.executable, "-S", "-B", str(ROBO / "copia_drive.py"), fase, str(copia.raiz), str(copia.registro)], capture_output=True, text=True,
                           env={"PATH": os.environ["PATH"], **ambiente})
        assert r.returncode == 0, r.stderr
    chamar("inicio")
    copia.registro.write_text(ESPACO)
    chamar("fim", SERVICE_RESULT="exit-code")
    assert copia_drive.situacao(copia.raiz)["codigo"] == "sem_espaco"
    chamar("inicio")
    chamar("fim", SERVICE_RESULT="success")
    assert copia_drive.situacao(copia.raiz) is None


def test_o_sinal_de_vida_leva_a_falha_aberta(copia, monkeypatch):
    from test_spec04_sem_destino import _robo
    monkeypatch.setenv("PASTA_DRIVE", "p")
    robo = _robo(copia.raiz, monkeypatch)
    assert "copia_drive" not in robo._situacao_do_envio()
    copia.ciclo(ESPACO + DIFERENTE)
    enviado = robo._situacao_do_envio()["copia_drive"]
    assert (enviado["codigo"], enviado["diferentes"], sorted(enviado)) == ("sem_espaco", 1, ["codigo", "desde", "diferentes"])
