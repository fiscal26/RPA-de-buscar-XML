"""SPEC 01 (LotiVisse V1.0.0) — reprodução ANTES da correção (papel B, Quality Engineering).

Oráculos independentes: bytes e caminhos no disco local e no "Drive" fictício (pasta local), inode do objeto do
operador, chamadas de rclone efetivamente feitas. Nada de rede, Chrome, SEFAZ, ATF, Drive ou dados reais.

- 01-A / R26: dois escritórios (org_id distintos) com o MESMO nome de escritório, mesma empresa (nome, código, CNPJ)
  e a mesma chave, mas conteúdos diferentes. A segunda gravação não pode alterar a primeira.
- 01-C (lado robô): a execução que perdeu a reserva das NF-e recebidas não pode gravar arquivos tarde.
- 01-D: com o DANFE agrupado da NF-e do ATF retirado da V1 (PO-78-23), nenhum caminho (tarefa, reinício, timer do
  drive.sh, plano de retirada persistido) pode retirar objeto do operador, nem segurar o XML; CT-e (DACTE) continua.

A configuração da candidata V1 é aplicada como o robô faz ao iniciar (robo_xml.main: `arquivos.GERAR_PDF =
cfg["pastas"]["pdf_das_notas"]`) a partir de config.PADRAO. Se a correção criar outro interruptor, `_iniciar_robo_v1`
é o único ponto a ajustar — o oráculo não muda.
"""
from __future__ import annotations

import copy
import hashlib
import json
import os
import runpy
import shutil
import subprocess
from datetime import date
from pathlib import Path
from uuid import uuid4

import pytest

import arquivos
import config
import drive_pdfs
import entrega_drive
import nfe
import nfe_emitidas as ne
import pdf_fiscal
from armazenamento import ContextoArmazenamento, abrir_empresa, criar_subpasta_validada, pasta_da_competencia
from nfe_exemplo import DEST, chave, doczip, proc_nfe, ret_dist
from test_conferencia_xml import _lote, _rodada
from test_nfe import AmbienteFalso
from test_nfse import _pfx, chaves  # noqa: F401 (fixture)
from test_rv78_integridade import CTX, EMPRESA, Renderizador, _pdfs, _rodar
from util import IE_EMPRESA, cte

ORG_A = "0a0a0a0a-0000-4000-8000-00000000000a"
ORG_B = "0b0b0b0b-0000-4000-8000-00000000000b"
ESCRITORIO = "Contábil Sousa"  # o mesmo nome nos dois escritórios (homônimos)
DRIVE_SH = Path(__file__).resolve().parents[2] / "servidor" / "drive.sh"


def _arquivos(base: Path) -> dict[str, bytes]:
    return {p.relative_to(base).as_posix(): p.read_bytes() for p in sorted(base.rglob("*")) if p.is_file()}


# ================================================================================ 01-A / R26 — Monitor NF-e recebidas
def _monitor(org_id: str, monitor_id: str, publica) -> dict:
    import cripto
    pfx = _pfx(f"PADARIA CENTRAL LTDA:{DEST}")
    return {"id": monitor_id, "org_id": org_id, "cnpj": DEST, "nome": "Padaria", "codigo": "15", "ciencia": True,
            "ultimo_nsu": 0, "org_nome": ESCRITORIO, "pendentes": [], "tentativa_id": str(uuid4()),
            "pfx_cifrado": cripto.cifrar_arquivo(pfx, publica), "senha_cifrada": cripto.cifrar("1234", publica)}


@pytest.mark.parametrize("por_escritorio", [True, False], ids=["vps-por-escritorio", "pasta-unica"])
def test_r26_recebidas_de_escritorios_homonimos_nao_se_sobrescrevem(tmp_path, chaves, por_escritorio):  # noqa: F811
    """R26 / 01-A. Esperado no HEAD 454c72c: FALHA (o segundo escritório sobrescreve o XML do primeiro)."""
    import robo_xml
    privada, publica = chaves
    cfg = {"pastas": {"destino": str(tmp_path), "por_escritorio": por_escritorio},
           "monitor_nfe": {"uf_autor": "25", "pdf": False}}
    xml_a, xml_b = proc_nfe(1, valor=10.0), proc_nfe(1, valor=999.0)
    assert xml_a != xml_b
    for org, mid, xml in ((ORG_A, str(uuid4()), xml_a), (ORG_B, str(uuid4()), xml_b)):
        amb = AmbienteFalso({0: ret_dist("138", 1, 1, [doczip(1, "procNFe_v4.00.xsd", xml)])})
        r = robo_xml.executar_monitor(cfg, _monitor(org, mid, publica), privada, sessao_falsa=amb)
        assert r["status"] == "ok", r
        if org == ORG_A:
            depois_de_a = _arquivos(tmp_path)
            assert list(depois_de_a.values()).count(xml_a) == 1
    depois_de_b = _arquivos(tmp_path)
    alterados = {k: v for k, v in depois_de_a.items() if depois_de_b.get(k) != v}
    assert not alterados, f"a gravação do escritório B alterou arquivos do escritório A: {sorted(alterados)}"
    caminhos = {k for k, v in depois_de_b.items() if k.endswith(f"{chave(1)}.xml")}
    assert sorted(depois_de_b[k] for k in caminhos) == sorted([xml_a, xml_b]), \
        f"esperado um XML por escritório em caminhos distintos; achado: {sorted(caminhos)}"


# ------------------------------------------------------------------- 01-A controles (caminhos com identidade estável)
def test_r26_controle_emitidas_por_org_id(tmp_path):
    """Controle: NF-e emitidas já gravam por UUID do escritório (armazenamento v2). Esperado: PASSA."""
    from test_nfe_emitidas import chave as ch_emit, proc
    c = ch_emit(7001)
    xmls = {ORG_A: proc(c, valor="10.00"), ORG_B: proc(c, valor="999.00")}
    for org, xml in xmls.items():
        contexto = ContextoArmazenamento("portal", org, "nfe_emitidas", "cnpj", "11222333000181", "Padaria", "15",
                                         ESCRITORIO)
        ne.guardar_documentos(ne.NotaEmitida(c, situacao="autorizada"), xml, tmp_path, contexto, pdf=False)
        if org == ORG_A:
            antes = _arquivos(tmp_path)
    depois = _arquivos(tmp_path)
    assert all(depois[k] == v for k, v in antes.items())
    assert sorted(v for k, v in depois.items() if k.endswith(f"{c}.xml")) == sorted(xmls.values())


def test_r26_controle_nfce_monitor_por_org_id(tmp_path):
    """Controle da camada usada por nfce.baixar_documentos (abrir_empresa com origem nfce_monitor). Esperado: PASSA."""
    pastas = {}
    for org in (ORG_A, ORG_B):
        contexto = ContextoArmazenamento("portal", org, "nfce_monitor", "cnpj", "11222333000181", "Padaria", "15",
                                         ESCRITORIO)
        with abrir_empresa(tmp_path, contexto) as empresa:
            pasta = criar_subpasta_validada(pasta_da_competencia(empresa, "2026-11"), "NFC-e")
            (pasta / "nota.xml").write_bytes(org.encode())
            pastas[org] = pasta
    assert pastas[ORG_A] != pastas[ORG_B]
    assert (pastas[ORG_A] / "nota.xml").read_bytes() == ORG_A.encode()


def test_r26_controle_atf_por_org_id(tmp_path, monkeypatch):
    """Controle: ATF (sefaz_pb) grava por UUID do escritório. Esperado: PASSA."""
    from xml_completo import nfe as nfe_atf
    monkeypatch.setattr(arquivos, "GERAR_PDF", False)
    lote_a, lote_b = _lote(nfe_atf(numero=1, valor=10, itens=1)), _lote(nfe_atf(numero=1, valor=999, itens=1))
    _, empresa_a = _rodada(tmp_path, lote_a, org=ORG_A)
    antes = _arquivos(tmp_path)
    _, empresa_b = _rodada(tmp_path, lote_b, org=ORG_B)
    depois = _arquivos(tmp_path)
    assert empresa_a != empresa_b
    assert all(depois[k] == v for k, v in antes.items())


# ======================================================== 01-C (lado robô) — recebidas gravam depois de perder a reserva
class _PortalSemReserva:
    """Portal fictício em que a tentativa já foi substituída: toda confirmação/conclusão é recusada."""

    def __init__(self):
        self.chamadas = []

    def concluir_monitor(self, *args):
        self.chamadas.append("concluir_monitor")
        return 0

    def __getattr__(self, nome):  # qualquer confirmação de reserva que a correção venha a usar: recusada
        if nome.startswith(("confirmar", "renovar", "atualizar")):
            def recusar(*args, **kwargs):
                self.chamadas.append(nome)
                return False
            return recusar
        raise AttributeError(nome)


def test_01c_recebidas_execucao_vencida_nao_grava_arquivos_tarde(tmp_path, chaves, monkeypatch):  # noqa: F811
    """01-C (robô). A reserva de A venceu e B já reservou: A não pode gravar XML no disco. Esperado: FALHA no HEAD —
    o Monitor de recebidas não confirma a reserva antes de gravar (robo_xml._um_monitor / executar_monitor)."""
    import robo_xml
    privada, publica = chaves
    m = _monitor(ORG_A, str(uuid4()), publica)
    cfg = {"pastas": {"destino": str(tmp_path), "por_escritorio": True}, "monitor_nfe": {"uf_autor": "25", "pdf": False}}
    amb = AmbienteFalso({0: ret_dist("138", 1, 1, [doczip(1, "procNFe_v4.00.xsd", proc_nfe(1))])})
    original = robo_xml.executar_monitor
    monkeypatch.setattr(robo_xml, "executar_monitor",
                        lambda cfg_, m_, privada_, **kw: original(cfg_, m_, privada_, sessao_falsa=amb, **kw))
    robo = robo_xml.Robo.__new__(robo_xml.Robo)
    robo.cfg, robo.privada, robo.parar, robo.portal = cfg, privada, False, _PortalSemReserva()
    robo._um_monitor(m)
    gravados = [k for k in _arquivos(tmp_path) if k.endswith(".xml")]
    assert not gravados, f"execução sem reserva gravou {gravados}; chamadas ao portal: {robo.portal.chamadas}"


# ========================================================================================= 01-D — agrupado fora da V1
class DriveFicticio:
    """Emula o rclone (subprocess) num diretório local: 'gdrive:PASTA/x' -> <base>/x. Registra cada chamada.
    deletefile vai para <lixeira> (não some), para o teste ver o que seria apagado."""

    def __init__(self, base: Path, lixeira: Path):
        self.base, self.lixeira, self.chamadas = base, lixeira, []
        self.real = subprocess.run

    def local(self, remoto: str) -> Path:
        if remoto.startswith("gdrive:"):
            remoto = remoto.split(":", 1)[1].split("/", 1)[1] if "/" in remoto.split(":", 1)[1] else ""
            return self.base / remoto
        return Path(remoto)

    def __call__(self, argv, *args, **kwargs):
        if not argv or argv[0] != "/usr/bin/rclone":
            return self.real(argv, *args, **kwargs)
        sub, resto = argv[1], argv[2:]
        self.chamadas.append((sub, *resto))
        saida = ""
        if sub == "lsjson":
            pasta = self.local(resto[-1])
            if not pasta.is_dir():
                raise subprocess.CalledProcessError(3, argv)
            saida = json.dumps([{"Name": p.name, "Hashes": {"md5": hashlib.md5(p.read_bytes()).hexdigest()}}
                                for p in sorted(pasta.iterdir()) if p.is_file()])
        elif sub in ("copyto", "moveto"):
            origem, destino = self.local(resto[-2]), self.local(resto[-1])
            if destino.exists():  # --immutable
                if destino.read_bytes() != origem.read_bytes():
                    raise subprocess.CalledProcessError(1, argv)
            else:
                destino.parent.mkdir(parents=True, exist_ok=True)
                (origem.rename if sub == "moveto" else lambda d: shutil.copyfile(origem, d))(destino)
        elif sub == "deletefile":
            alvo = self.local(resto[-1])
            self.lixeira.mkdir(parents=True, exist_ok=True)
            alvo.rename(self.lixeira / f"{len(self.chamadas)}-{alvo.name}")
        else:
            raise AssertionError(f"subcomando rclone não emulado: {sub}")
        return subprocess.CompletedProcess(argv, 0, stdout=saida, stderr="")

    def copia_periodica(self, raiz: Path, exclusoes: Path):
        """ExecStart de drive.sh: 'rclone copy --immutable' sem _diagnostico, .v2-* e o --exclude-from."""
        excluidos = {linha.strip() for linha in exclusoes.read_text(encoding="utf-8").splitlines() if linha.strip()}
        for p in sorted(raiz.rglob("*")):
            rel = p.relative_to(raiz).as_posix()
            if (not p.is_file() or "_diagnostico/" in f"{rel}/" or p.name.startswith(".v2-")
                    or f"/{rel}" in excluidos):
                continue
            alvo = self.base / rel
            if alvo.exists():
                continue  # --immutable: nunca sobrescreve (conflito fica como está)
            alvo.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(p, alvo)


def _timer_drive(raiz: Path, drive: DriveFicticio, monkeypatch):
    """Uma rodada do lotivisse-xml-drive.service (servidor/drive.sh), pelos mesmos pontos de entrada."""
    texto = DRIVE_SH.read_text(encoding="utf-8")
    assert "drive_pdfs.py --exclusoes-copia" in texto and 'drive_pdfs.py /home/lotivisse/xml/arquivos "gdrive:' in texto
    exclusoes = raiz / "_diagnostico" / "drive-exclusoes.txt"
    exclusoes.parent.mkdir(parents=True, exist_ok=True)
    script = str(Path(drive_pdfs.__file__))
    monkeypatch.setenv("DRIVE_RESERVA_PRIVADA", "s")  # reserva privada confirmada na instalação (drive.sh)
    for argv in (["drive_pdfs.py", "--exclusoes-copia", str(raiz), str(exclusoes)], None,
                 ["drive_pdfs.py", str(raiz), "gdrive:RPA XML LotiVisse"]):
        if argv is None:
            drive.copia_periodica(raiz, exclusoes)
            continue
        monkeypatch.setattr("sys.argv", argv)
        with pytest.raises(SystemExit):
            runpy.run_path(script, run_name="__main__")


def _iniciar_robo_v1():
    """Reinício do robô com a configuração padrão da candidata V1 (como robo_xml.main faz ao subir)."""
    cfg = copy.deepcopy(config.PADRAO)
    arquivos.GERAR_PDF = bool(cfg["pastas"].get("pdf_das_notas", True))  # robo_xml.py:2243
    return cfg


def _rodar_cte(pasta, numeros):
    alvo = arquivos.Alvo(IE_EMPRESA, EMPRESA, ["cte_dest"])
    brutos = [(f"cte{n}.xml", cte("99888777000166", EMPRESA, n, data=f"2026-11-{10 + n:02d}", ie_dest=IE_EMPRESA))
              for n in numeros]
    return arquivos.salvar_originais(brutos, pasta, alvo, "cte_dest", "2026-11")


@pytest.fixture
def gerar_pdf_restaurado(monkeypatch):
    monkeypatch.setattr(arquivos, "GERAR_PDF", arquivos.GERAR_PDF)  # restaura o global depois do teste
    monkeypatch.setattr(pdf_fiscal, "gerar", Renderizador())


def test_01d_configuracao_v1_nao_gera_agrupado_nfe_atf_mas_mantem_dacte(tmp_path_factory, gerar_pdf_restaurado):
    """PO-78-23. Configuração padrão da V1: NF-e do ATF sem DANFE agrupado; CT-e continua com um DACTE por nota.
    Esperado no HEAD: FALHA (pdf_das_notas=True gera o agrupado; e o único interruptor desliga também o CT-e)."""
    _iniciar_robo_v1()
    with abrir_empresa(tmp_path_factory.mktemp("v1"), CTX) as empresa:
        _rodar(empresa, [1, 2])
        _rodar_cte(empresa, [1])
        agrupados = sorted(p.name for p in _pdfs(empresa).glob("*.pdf")) if _pdfs(empresa).is_dir() else []
        dactes = sorted(p.name for p in _pdfs(empresa, "CT-e Destinatario").glob("*.pdf")) \
            if _pdfs(empresa, "CT-e Destinatario").is_dir() else []
    assert len(dactes) == 1, f"CT-e perdeu o DACTE: {dactes}"
    assert not agrupados, f"DANFE agrupado da NF-e do ATF ainda é gerado na V1: {agrupados}"


def test_01d_renderizador_falhando_nao_segura_entrega_do_xml(tmp_path_factory, monkeypatch, gerar_pdf_restaurado):
    """T07 linha 1 / N7. Configuração V1 + entrega no Drive + renderizador de PDF falhando: o XML entra no mapa de
    entrega e a tarefa conclui. Esperado no HEAD: FALHA (status erro e mapa de entrega vazio)."""
    from robo_xml import Executor
    from xml_completo import nfe as nfe_atf
    _iniciar_robo_v1()
    pdf_fiscal.gerar.falhar_todas = True
    iniciar = Executor.__init__

    def com_entrega(executor, *args, **kwargs):
        iniciar(executor, *args, **kwargs)
        executor.confirmar_entrega_drive = True

    monkeypatch.setattr(Executor, "__init__", com_entrega)
    raiz = tmp_path_factory.mktemp("render")
    resultado, empresa = _rodada(raiz, _lote(nfe_atf(numero=1, itens=1)))
    zips = sorted(p.relative_to(raiz).as_posix() for p in (empresa / "112026").glob("*.zip"))
    assert zips, "o XML nem foi gravado localmente"
    entregues = sorted(resultado.entrega.get("nfe_saida", {}))
    assert entregues == zips and resultado.status == "concluido", \
        f"XML esperando PDF: status={resultado.status} entrega={resultado.entrega} msg={resultado.mensagem}"


def test_01d_plano_persistido_operador_desligamento_reinicio_e_timer(tmp_path_factory, monkeypatch,
                                                                     gerar_pdf_restaurado):
    """01-D / T07 linha 2. Plano de retirada persistido (agrupado ainda ligado) + operador recria no Drive o PDF com os
    MESMOS bytes + agrupado desligado (V1) + reinício + nova tarefa + timer do drive.sh duas vezes.
    Oráculo: objeto do operador intacto (mesmo inode e bytes), nenhum deletefile/moveto, XML da tarefa confirmado no
    Drive, DACTE do CT-e e PDF próprio do escritório intactos. Esperado no HEAD: FALHA."""
    raiz = tmp_path_factory.mktemp("arq")
    destino = tmp_path_factory.mktemp("drive")
    drive = DriveFicticio(destino, tmp_path_factory.mktemp("lixeira"))
    monkeypatch.setattr(subprocess, "run", drive)

    # 1) Antes da decisão: agrupado ligado, entrega e nota tardia criam o plano de retirada persistido.
    # Pré-condição adaptada na rodada 4 (dono do oráculo, B): desde PO-78-23 o agrupado só existe com
    # drive_pdfs.AGRUPADO_NFE_ATF ligado; a versão anterior é simulada ligando-o aqui. O valor da V1 é o do código-fonte,
    # restaurado na etapa 3 (se o fonte voltar a ligar o agrupado, o oráculo volta a falhar).
    agrupado_v1 = drive_pdfs.AGRUPADO_NFE_ATF
    monkeypatch.setattr(arquivos, "GERAR_PDF", True)
    monkeypatch.setattr(drive_pdfs, "AGRUPADO_NFE_ATF", True)
    with abrir_empresa(raiz, CTX) as empresa:
        _rodar(empresa, [1])
        _rodar_cte(empresa, [1])
        mes = _pdfs(empresa).parents[1]
    drive.copia_periodica(raiz, _vazio(raiz))
    (pdf_antigo,) = (destino / _pdfs_rel(raiz)).glob("*.pdf")
    (dacte,) = (destino / _pdfs_rel(raiz, "CT-e Destinatario")).glob("*.pdf")
    bytes_antigos, bytes_dacte = pdf_antigo.read_bytes(), dacte.read_bytes()
    with abrir_empresa(raiz, CTX) as empresa:
        _rodar(empresa, [1, 2])  # nota tardia: o conjunto muda e o plano fica persistido
    (plano,) = list(raiz.rglob("drive-saida.json"))
    assert json.loads(plano.read_text())["antigos"], "pré-condição: plano de retirada persistido"

    # 2) O operador apaga e recria no Drive o mesmo PDF, com os mesmos bytes (outro objeto), e guarda um PDF seu
    pdf_antigo.unlink()
    pdf_antigo.write_bytes(bytes_antigos)
    inode_operador = pdf_antigo.stat().st_ino
    proprio = pdf_antigo.parent / "Relatório do escritório.pdf"
    proprio.write_bytes(b"%PDF-1.4 escritorio")

    # 3) Desligamento (V1) + reinício do robô + nova tarefa com XML a entregar
    monkeypatch.setattr(drive_pdfs, "AGRUPADO_NFE_ATF", agrupado_v1)
    _iniciar_robo_v1()
    with abrir_empresa(raiz, CTX) as empresa:
        _rodar(empresa, [1, 2, 3])
    xmls = {p.relative_to(raiz).as_posix(): entrega_drive.assinatura(p) for p in mes.iterdir()
            if p.suffix in (".xml", ".zip")}
    publicador = entrega_drive.EntregaDrive(raiz, "gdrive:RPA XML LotiVisse")
    estados = []
    publicador.registrar({"id": str(uuid4()), "tentativa_id": str(uuid4())},
                         {"status": "concluido", "mensagem": "ok", "detalhes": {"nfe_saida": {"situacao": "concluido"}}},
                         {"nfe_saida": xmls})

    # 4) Timer do drive.sh (duas rodadas) e o envio por tarefa
    for _ in range(2):
        _timer_drive(raiz, drive, monkeypatch)
        publicador.processar(lambda _t, campos: estados.append(copy.deepcopy(campos)) or True)

    removidos = [c for c in drive.chamadas if c[0] in ("deletefile", "moveto")]
    assert pdf_antigo.is_file() and pdf_antigo.read_bytes() == bytes_antigos \
        and pdf_antigo.stat().st_ino == inode_operador, \
        f"objeto do operador retirado/trocado; chamadas de retirada: {removidos}"
    assert not removidos, f"retirada residual com o agrupado desligado: {removidos}"
    assert proprio.read_bytes() == b"%PDF-1.4 escritorio"
    assert dacte.read_bytes() == bytes_dacte
    for rel in xmls:
        assert (destino / rel).is_file() and (destino / rel).read_bytes() == (raiz / rel).read_bytes(), rel
    assert estados and estados[-1].get("status") == "concluido", \
        f"XML esperando a reconciliação de PDF: {[e.get('mensagem') for e in estados]}"


def _vazio(raiz: Path) -> Path:
    arquivo = raiz / "_diagnostico" / "drive-exclusoes.txt"
    arquivo.parent.mkdir(parents=True, exist_ok=True)
    arquivo.write_text("", encoding="utf-8")
    return arquivo


def _pdfs_rel(raiz: Path, nome="NF-e Saida") -> str:
    (pasta,) = [p for p in raiz.rglob("PDF") if p.is_dir() and p.parent.name.startswith(nome)
                and "_diagnostico" not in p.parts]
    return pasta.relative_to(raiz).as_posix()
