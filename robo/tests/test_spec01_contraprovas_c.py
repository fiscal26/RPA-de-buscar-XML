"""Spec 01, rodada 5 (revisor C): contraprovas dos pontos de maior risco. Dados fictícios, rclone local, sem rede."""
from __future__ import annotations

import os
import subprocess
import threading
import time
from pathlib import Path

import pytest

import drive_pdfs
import drive_regravados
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


# ------------------------------------------------------------------ CP-K4D: K-04 no Drive (X03, PO-78-22)
def _timer_periodico(raiz: Path, destino: Path, exclusoes: Path) -> subprocess.CompletedProcess:
    sub, opcoes = _comando_drive()
    comando = [str(RCLONE), sub, str(raiz), str(destino)]
    for nome, valores in opcoes.items():
        if nome in ("--log-file", "--log-level", "--min-age"):
            continue
        valores = [str(exclusoes)] if nome == "--exclude-from" else valores
        comando += [x for v in valores for x in (nome, v)] if valores else [nome]
    return subprocess.run(comando, capture_output=True, text=True, timeout=60)


@pytest.mark.skipif(not RCLONE.is_file(), reason="rclone indisponível")
def test_cp_k4d_nota_que_ganha_protocolo_depois_de_copiada_fica_superada_no_drive(tmp_path, monkeypatch):
    import re
    import nfe
    from nfe_exemplo import contexto_recebidas, proc_nfe
    monkeypatch.setattr(nfe, "danfe", lambda xml: b"%PDF-" + (b"COM PROTOCOLO" if b"<nProt>" in xml else b"SEM VALOR FISCAL"))
    raiz = tmp_path / "r"
    raiz.mkdir()
    completo = proc_nfe(1, valor=100.0)
    corpo = re.search(rb"<NFe[ >].*?</NFe>", completo, re.S).group(0)
    ctx = contexto_recebidas()
    arquivo = nfe.salvar_nota(raiz, ctx, nfe.ler_nota(corpo), corpo)
    exclusoes = raiz / "_diagnostico" / "drive-exclusoes.txt"
    drive_pdfs.escrever_exclusoes_copia(raiz, exclusoes)
    destino = tmp_path / "drive"
    destino.mkdir()
    assert _timer_periodico(raiz, destino, exclusoes).returncode == 0
    nfe.salvar_nota(raiz, ctx, nfe.ler_nota(completo), completo)  # a mesma nota chega com protocolo
    for refeito in (arquivo, arquivo.with_suffix(".pdf")):
        antes = refeito.stat().st_mtime - 600  # a rotina espera 2 min, como a cópia periódica
        os.utime(refeito, (antes, antes))
        no_drive = destino / refeito.relative_to(raiz)  # a primeira versão foi gravada antes
        os.utime(no_drive, (antes - 600, antes - 600))
    # Spec 03: o passo da unidade que atualiza o regravado vem antes da cópia (servidor/drive.sh)
    monkeypatch.setattr(drive_regravados.suspensos_banco, "atualizar", lambda *_: True)
    assert drive_regravados.atualizar(raiz, str(destino), exclusoes, raiz / "config.json") == 0
    segunda = _timer_periodico(raiz, destino, exclusoes)
    assert segunda.returncode == 0
    rel = arquivo.relative_to(raiz)
    print("código da cópia periódica:", segunda.returncode)
    print("Drive: XML com protocolo?", (destino / rel).read_bytes() == completo,
          "| PDF:", (destino / rel.with_suffix(".pdf")).read_bytes())
    assert (destino / rel).read_bytes() == completo, "o Drive ficou com o XML sem protocolo"
    assert (destino / rel.with_suffix(".pdf")).read_bytes() == b"%PDF-COM PROTOCOLO", "o Drive ficou com o DANFE superado"


# ------------------------------------------------------------- PO-78-28: suspensão em processamento (revisor C)
def _exclusoes_copia(raiz: Path) -> Path:
    return raiz / "_diagnostico" / suspensos.EXCLUSOES_COPIA


def test_cp_s1_envio_por_tarefa_em_curso_no_mesmo_processo_segura_a_confirmacao(tmp_path):
    """Hipótese refutada: a thread "entrega-drive" do mesmo processo segura a trava da publicação (outro descritor,
    fcntl.flock) e a confirmação do sinal de vida não a atravessa."""
    from armazenamento import trava_exclusiva
    from entrega_drive import TRAVA_PUBLICACAO
    raiz = tmp_path / "r"
    raiz.mkdir()
    suspensos.gravar(raiz, [A])
    segurando, soltar = threading.Event(), threading.Event()

    def entrega():
        with trava_exclusiva(raiz / "_diagnostico" / TRAVA_PUBLICACAO):  # como EntregaDrive._processar_pedido
            segurando.set()
            soltar.wait(10)

    t = threading.Thread(target=entrega)
    t.start()
    try:
        assert segurando.wait(5)
        assert suspensos.confirmar_efetivas(raiz, [A]) == []
        assert not _exclusoes_copia(raiz).exists()
    finally:
        soltar.set()
        t.join()
    assert suspensos.confirmar_efetivas(raiz, [A]) == [A]


def test_cp_s2_lista_de_reserva_nao_confirma_suspensao_que_o_robo_nao_gravou(tmp_path):
    """Hipótese refutada: banco fora no meio do sinal de vida. Sem a lista nova gravada, nada é confirmado, nem com a
    última válida guardada pela cópia periódica."""
    raiz = tmp_path / "r"
    raiz.mkdir()
    suspensos.gravar(raiz, [])
    drive_pdfs.escrever_exclusoes_copia(raiz, _exclusoes_copia(raiz))  # guarda a última válida (vazia)

    class _Portal:
        confirmados = []

        def situacao_escritorios(self):
            raise RuntimeError("banco fora do ar")

        def suspensoes_em_processamento(self):
            return {A: None}

        def confirmar_suspensoes(self, orgs):
            self.confirmados.append(orgs)

    robo = robo_xml.Robo.__new__(robo_xml.Robo)
    robo.cfg, robo.portal = {"pastas": {"destino": str(raiz)}}, _Portal()
    robo._gravar_suspensos()
    assert robo.portal.confirmados == []
    (raiz / "_diagnostico" / suspensos.LISTA).unlink()  # lista ausente: vale a última válida, que não tem A
    assert suspensos.confirmar_efetivas(raiz, [A]) == []


# C12-P2-01: corrigido (a lista é relida antes de cada escritório reativado).
def test_cp_s3_suspenso_durante_a_copia_de_outro_reativado_nao_tem_a_propria_copia_iniciada(tmp_path, monkeypatch):
    raiz = tmp_path / "r"
    raiz.mkdir()
    suspensos.gravar(raiz, [A, B])
    suspensos.gravar(raiz, [])  # A e B reativados: os dois aguardam a cópia única
    assert suspensos.reativados_pendentes(raiz) == [A, B]
    drive_pdfs.escrever_exclusoes_copia(raiz, _exclusoes_copia(raiz))
    copiados = []

    def rclone_falso(*args):
        filtro = Path(args[args.index("--filter-from") + 1]).read_text(encoding="utf-8")
        org = A if f"org_{A}" in filtro else B
        copiados.append(org)
        if org == A:  # a cópia de A é longa; no meio dela o administrador suspende B e o robô grava a lista nova
            suspensos.gravar(raiz, [B])
        return subprocess.CompletedProcess(args, 0, "", "")

    monkeypatch.setattr(drive_pdfs, "_rclone", rclone_falso)
    drive_pdfs.copiar_reativados(raiz, "remoto:", _exclusoes_copia(raiz))
    assert copiados == [A], f"cópia de B iniciada depois da suspensão: {copiados}"


def test_cp_s5_falha_ao_preparar_a_lista_de_suspensos_nao_derruba_o_sinal_de_vida(monkeypatch):
    sinais = []
    robo = robo_xml.Robo.__new__(robo_xml.Robo)
    robo.nome, robo.chrome_ok, robo.tarefas_atuais, robo.ultimo_sinal, robo.parar = "vps", True, [], 0.0, False
    robo.cfg = {"pastas": {}}  # configuração sem a pasta de destino: a lista não pode ser gravada, o sinal continua

    class _Portal:
        def sinal(self, nome, info):
            sinais.append(nome)

    robo.portal = _Portal()
    dormir = time.sleep
    monkeypatch.setattr(robo_xml.time, "sleep", lambda s: dormir(0.001))
    t = threading.Thread(target=robo._batimento, daemon=True)
    t.start()
    dormir(0.5)
    robo.parar = True
    t.join(2)
    assert len(sinais) >= 3 and not t.is_alive(), f"sinal de vida parou depois de {len(sinais)} envio(s)"
