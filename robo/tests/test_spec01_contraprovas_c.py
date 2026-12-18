"""Spec 01, rodada 5 (revisor C): contraprovas dos pontos de maior risco. Dados fictícios, rclone local, sem rede."""
from __future__ import annotations

import os
import subprocess
import threading
import time
from pathlib import Path

import pytest

import drive_pdfs
import robo_xml
import suspensos
from test_rv78_integridade import _comando_drive
from test_spec01_suspensos import A, AGORA, B, _arquivo_do_escritorio

RCLONE = Path("/usr/bin/rclone")
CNPJ = "11222333000181"
ORG_A = "00000000-0000-4000-8000-0000000000a1"
ORG_B = "00000000-0000-4000-8000-0000000000b1"


@pytest.fixture(autouse=True)
def config_vazia(tmp_path, monkeypatch):
    config = tmp_path / "rclone.conf"
    config.touch()
    monkeypatch.setenv("RCLONE_CONFIG", str(config))


# ------------------------------------------------------------------ CP-C1: trava por CNPJ ocupada
class _PortalFila:
    """Emula xml_nfe_pegar_monitor/xml_nfe_devolver: devolver volta a 'fila' sem mexer em proxima_consulta."""

    def __init__(self, monitor):
        self.m = monitor
        self.status = "fila"
        self.pegas = 0
        self.devolvidas = 0
        self.trava = threading.Lock()

    def pegar_monitor(self, robo, maximo):
        with self.trava:
            self.pegas += 1
            if self.status != "fila":
                return []
            self.status = "processando"
            return [dict(self.m, tentativa_id=f"t{self.pegas}")]

    def devolver_monitor(self, m):
        with self.trava:
            self.devolvidas += 1
            self.status = "fila"
        return True


def test_cp_c1_cnpj_em_consulta_em_outro_escritorio_gira_sem_espera():
    """Escritório A consulta o CNPJ (trava presa por 1 s); o monitor do escritório B, mesmo CNPJ, está vencido.
    Mede quantas vezes B é reservado e devolvido nesse segundo."""
    robo = robo_xml.Robo.__new__(robo_xml.Robo)
    robo.parar = False
    robo._trava = threading.Lock()
    robo._travas_empresa = {}
    robo.nome = "r"
    robo.cfg = {"portal": {"intervalo_segundos": 60}}
    portal = _PortalFila({"id": "mB", "org_id": ORG_B, "cnpj": CNPJ, "nome": "Emp B"})
    robo.portal = portal
    trava = robo_xml._trava_cnpj_recebidas(CNPJ)
    assert trava.acquire(blocking=False)
    linha = threading.Thread(target=robo._fila_paralela,
                             args=("Monitor Fiscal", portal.pegar_monitor, robo._um_monitor, {}, 4), daemon=True)
    try:
        linha.start()
        time.sleep(1.0)
    finally:
        robo.parar = True
        trava.release()
        linha.join(5)
    print(f"em 1 s: {portal.pegas} reservas, {portal.devolvidas} devoluções do mesmo monitor")
    assert portal.devolvidas <= 2, f"giro sem espera: {portal.devolvidas} reserva+devolução em 1 s"


# ------------------------------------------------------------------ CP-C2: cópia do reativado e o timeout de 30 s
def _envelhecer(raiz: Path, minutos: int = 5):
    limite = time.time() - minutos * 60
    for arq in raiz.rglob("*"):
        if arq.is_file() and arq.stat().st_mtime > limite:
            os.utime(arq, (limite, limite))


def _reativar(raiz: Path, suspenso_ha_dias: int = 10):
    """Suspensão começa `suspenso_ha_dias` antes do relógio real (a janela do reativado é contada dele) e termina agora.
    Usar uma data fixa tornaria o oráculo dependente do dia em que a suíte roda."""
    from datetime import datetime, timedelta, timezone
    agora = datetime.now(timezone.utc)
    suspensos.gravar(raiz, [A], agora=agora - timedelta(days=suspenso_ha_dias))
    suspensos.gravar(raiz, [], agora=agora)
    assert suspensos.reativados_pendentes(raiz) == [A]
    exclusoes = raiz / "_diagnostico" / "drive-exclusoes.txt"
    drive_pdfs.escrever_exclusoes_copia(raiz, exclusoes)
    return exclusoes


@pytest.mark.skipif(not RCLONE.is_file(), reason="rclone indisponível")
def test_cp_c2_copia_do_reativado_que_passa_de_30_s_nunca_conclui(tmp_path, monkeypatch):
    """Uma cópia do reativado mais demorada que o timeout fixo de _rclone (30 s) é interrompida sempre."""
    raiz = tmp_path / "r"
    raiz.mkdir()
    grande = _arquivo_do_escritorio(raiz, A, "grande.zip", dias=60)
    grande.write_bytes(os.urandom(64 * 1024))
    antigo = time.time() - 60 * 86400
    os.utime(grande, (antigo, antigo))
    exclusoes = _reativar(raiz, suspenso_ha_dias=70)  # o arquivo de 60 dias foi gravado durante a suspensão
    _envelhecer(raiz)
    destino = tmp_path / "drive"
    destino.mkdir()
    monkeypatch.setenv("RCLONE_BWLIMIT", "1k")  # simula uma cópia longa (muitos arquivos ou Drive lento)
    inicio = time.monotonic()
    falhou = drive_pdfs.copiar_reativados(raiz, str(destino), exclusoes)
    duracao = time.monotonic() - inicio
    print(f"1a execução: retorno {falhou} em {duracao:.0f} s; pendentes {suspensos.reativados_pendentes(raiz)}")
    copiado = destino / grande.relative_to(raiz)
    print("no destino depois da interrupção:", copiado.stat().st_size if copiado.exists() else None, "de",
          grande.stat().st_size)
    assert duracao > 30, "pré-condição: a cópia precisa durar mais que o limite antigo (senão o teste não prova nada)"
    assert falhou == 0, "cópia do reativado interrompida pelo timeout de 30 s de _rclone"
    assert copiado.read_bytes() == grande.read_bytes() and suspensos.reativados_pendentes(raiz) == []


@pytest.mark.skipif(not RCLONE.is_file(), reason="rclone indisponível")
def test_cp_c3_reativacao_reenvia_arquivo_antigo_que_o_escritorio_ja_tirou_do_drive(tmp_path):
    """Arquivo entregue meses antes da suspensão (60 dias) e retirado do Drive pelo escritório: a cópia periódica
    (--max-age 35d) não o devolve, mas a cópia única do reativado, sem janela, devolve."""
    raiz = tmp_path / "r"
    raiz.mkdir()
    entregue_antes = _arquivo_do_escritorio(raiz, A, "entregue-em-outubro.xml", dias=60)
    exclusoes = _reativar(raiz)
    _envelhecer(raiz)
    destino = tmp_path / "drive"
    destino.mkdir()  # o escritório apagou/arquivou o arquivo no Drive depois da entrega
    assert drive_pdfs.copiar_reativados(raiz, str(destino), exclusoes) == 0
    voltou = (destino / entregue_antes.relative_to(raiz)).exists()
    print("arquivo de 60 dias, retirado pelo escritório, voltou ao Drive:", voltou)
    assert not voltou, "a reativação ressuscita no Drive arquivo antigo que o escritório retirou"


# ------------------------------------------------------------------ CP-C6: _diagnostico v2 das recebidas fora do Drive
@pytest.mark.skipif(not RCLONE.is_file(), reason="rclone indisponível")
def test_cp_c6_preservado_das_recebidas_nao_vai_ao_drive(tmp_path):
    import nfe
    from armazenamento import ContextoArmazenamento
    raiz = tmp_path / "r"
    raiz.mkdir()
    ctx = ContextoArmazenamento("portal", ORG_A, "nfe_recebidas", "cnpj", CNPJ, "Padaria", "15", "Contábil")
    doc = nfe.Documento(nsu=123, esquema="procNFe_v4.00.xsd", xml=b"<x/>")
    preservado = nfe.preservar_para_conferencia(raiz, ctx, doc)
    print("preservado em", preservado.relative_to(raiz))
    exclusoes = raiz / "_diagnostico" / "drive-exclusoes.txt"
    drive_pdfs.escrever_exclusoes_copia(raiz, exclusoes)
    _envelhecer(raiz)
    destino = tmp_path / "drive"
    destino.mkdir()
    sub, opcoes = _comando_drive()
    comando = [str(RCLONE), sub, str(raiz), str(destino)]
    for nome, valores in opcoes.items():
        if nome in ("--log-file", "--log-level"):
            continue
        valores = [str(exclusoes)] if nome == "--exclude-from" else valores
        comando += [x for v in valores for x in (nome, v)] if valores else [nome]
    subprocess.run(comando, check=True, capture_output=True, timeout=60)
    copiados = [p for p in destino.rglob("*") if p.is_file()]
    assert copiados == [], copiados
