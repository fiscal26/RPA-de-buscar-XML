"""Spec 01 / 01-D (PO-78-23): DANFE agrupado da NF-e do ATF fora da V1 em todos os caminhos, sem apagar nada.
Testes do autor (papel A) para as condições 01-D-1/2/3 do revisor C. A variante do cenário do oráculo do B liga a
constante AGRUPADO_NFE_ATF na etapa "antes da decisão" (a versão anterior do robô) e a desliga no reinício."""
from __future__ import annotations

import copy
import hashlib
import json
import subprocess
from pathlib import Path
from uuid import uuid4

import pytest

import arquivos
import drive_pdfs
import entrega_drive
import pdf_fiscal
from armazenamento import abrir_empresa
from test_rv78_integridade import CTX, Renderizador, _pdfs, _rodar
from test_spec01_reproducao import DriveFicticio, _iniciar_robo_v1, _pdfs_rel, _rodar_cte, _timer_drive, _vazio


@pytest.fixture
def renderizador(monkeypatch):
    monkeypatch.setattr(arquivos, "GERAR_PDF", arquivos.GERAR_PDF)
    monkeypatch.setattr(drive_pdfs, "AGRUPADO_NFE_ATF", drive_pdfs.AGRUPADO_NFE_ATF)
    r = Renderizador()
    monkeypatch.setattr(pdf_fiscal, "gerar", r)
    return r


def test_constante_da_v1_desligada_e_fora_do_config():
    import config
    assert drive_pdfs.AGRUPADO_NFE_ATF is False
    assert "agrupado" not in json.dumps(config.PADRAO).lower(), "chave de código, não de config.json (C6)"


def test_plano_persistido_de_versao_anterior_nao_retira_nada_e_xml_conclui(tmp_path_factory, monkeypatch, renderizador):
    """Cenário do oráculo 01-D (B), com a versão anterior simulada pela constante ligada na etapa 1."""
    raiz = tmp_path_factory.mktemp("arq")
    destino = tmp_path_factory.mktemp("drive")
    drive = DriveFicticio(destino, tmp_path_factory.mktemp("lixeira"))
    monkeypatch.setattr(subprocess, "run", drive)
    # 1) versão anterior: agrupado ligado; nota tardia deixa o plano de retirada persistido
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
        _rodar(empresa, [1, 2])
    (plano,) = list(raiz.rglob("drive-saida.json"))
    assert json.loads(plano.read_text())["antigos"], "pré-condição: plano de retirada persistido"
    plano_antes = plano.read_bytes()
    # 2) operador recria o mesmo PDF no Drive (outro objeto) e guarda um PDF seu
    pdf_antigo.unlink()
    pdf_antigo.write_bytes(bytes_antigos)
    inode = pdf_antigo.stat().st_ino
    proprio = pdf_antigo.parent / "Relatório do escritório.pdf"
    proprio.write_bytes(b"%PDF-1.4 escritorio")
    # 3) V1: agrupado desligado + reinício + nova tarefa
    monkeypatch.setattr(drive_pdfs, "AGRUPADO_NFE_ATF", False)
    _iniciar_robo_v1()
    with abrir_empresa(raiz, CTX) as empresa:
        _rodar(empresa, [1, 2, 3])
    xmls = {p.relative_to(raiz).as_posix(): entrega_drive.assinatura(p) for p in mes.iterdir() if p.suffix in (".xml", ".zip")}
    publicador = entrega_drive.EntregaDrive(raiz, "gdrive:RPA XML LotiVisse")
    estados = []
    publicador.registrar({"id": str(uuid4()), "tentativa_id": str(uuid4())},
                         {"status": "concluido", "mensagem": "ok", "detalhes": {"nfe_saida": {"situacao": "concluido"}}},
                         {"nfe_saida": xmls})
    for _ in range(2):
        _timer_drive(raiz, drive, monkeypatch)
        publicador.processar(lambda _t, campos: estados.append(copy.deepcopy(campos)) or True)
    assert not [c for c in drive.chamadas if c[0] in ("deletefile", "moveto")]
    assert pdf_antigo.read_bytes() == bytes_antigos and pdf_antigo.stat().st_ino == inode
    assert proprio.read_bytes() == b"%PDF-1.4 escritorio" and dacte.read_bytes() == bytes_dacte
    for rel in xmls:
        assert (destino / rel).read_bytes() == (raiz / rel).read_bytes(), rel
    assert estados and estados[-1]["status"] == "concluido"
    assert plano.read_bytes() == plano_antes, "plano persistido fica como evidência, sem efeito"
    # 01-D-1: o PDF superado não aparece no caminho renomeado, nem local nem no Drive
    with abrir_empresa(raiz, CTX) as empresa:
        partes_ativas = list(_pdfs(empresa).glob("* - parte *.pdf")) if _pdfs(empresa).is_dir() else []
    assert not partes_ativas
    publicados = list(destino.rglob("* - parte *.pdf"))
    assert publicados and all(x.parent == pdf_antigo.parent for x in publicados), \
        f"parte do agrupado publicada fora do caminho original: {publicados}"


def test_c4_parte_superada_sai_antes_do_renome_e_vai_para_diagnostico(tmp_path_factory, monkeypatch, renderizador):
    raiz = tmp_path_factory.mktemp("c4")
    monkeypatch.setattr(arquivos, "GERAR_PDF", True)
    monkeypatch.setattr(drive_pdfs, "AGRUPADO_NFE_ATF", True)
    with abrir_empresa(raiz, CTX) as empresa:
        _rodar(empresa, [1])
        pasta_tipo_antes = _pdfs(empresa).parent
        (parte,) = _pdfs(empresa).glob("* - parte *.pdf")
        bytes_parte = parte.read_bytes()
        operador = _pdfs(empresa) / "NF-e Saida - parte 9 de 9.pdf"  # mesmo padrão de nome, sem hash do robô
        operador.write_bytes(b"%PDF-1.4 do operador")
    monkeypatch.setattr(drive_pdfs, "AGRUPADO_NFE_ATF", False)
    renomeacoes = []
    original = arquivos.renomear_subpasta_validada

    def observar(pasta, nome):
        renomeacoes.append(sorted(p.name for p in (pasta / arquivos.PASTA_PDF).glob("* - parte *.pdf")))
        return original(pasta, nome)
    monkeypatch.setattr(arquivos, "renomear_subpasta_validada", observar)
    with abrir_empresa(raiz, CTX) as empresa:
        _rodar(empresa, [1, 2])
        pasta_tipo = _pdfs(empresa).parent
        guardadas = list((pasta_tipo / "_diagnostico" / "danfe-agrupado-superado").glob("*.pdf"))
        aviso = (pasta_tipo / arquivos.AVISO_DO_SISTEMA).read_text(encoding="utf-8")
        restantes = sorted(p.name for p in (pasta_tipo / arquivos.PASTA_PDF).glob("*.pdf"))
    assert pasta_tipo != pasta_tipo_antes, "pré-condição: houve renome pelo total"
    assert renomeacoes == [["NF-e Saida - parte 9 de 9.pdf"]], "a parte do robô saiu antes do renome"
    assert [g.read_bytes() for g in guardadas] == [bytes_parte]
    assert restantes == ["NF-e Saida - parte 9 de 9.pdf"], "arquivo sem hash do robô não é tocado"
    assert aviso.startswith("AVISO DO SISTEMA") and "não é gerado nesta versão" in aviso


def test_c4_pdf_antigo_ainda_valido_fica(tmp_path_factory, monkeypatch, renderizador):
    raiz = tmp_path_factory.mktemp("c4v")
    monkeypatch.setattr(arquivos, "GERAR_PDF", True)
    monkeypatch.setattr(drive_pdfs, "AGRUPADO_NFE_ATF", True)
    with abrir_empresa(raiz, CTX) as empresa:
        _rodar(empresa, [1, 2])
        antes = sorted(p.name for p in _pdfs(empresa).glob("*.pdf"))
    monkeypatch.setattr(drive_pdfs, "AGRUPADO_NFE_ATF", False)
    with abrir_empresa(raiz, CTX) as empresa:
        _rodar(empresa, [1, 2])  # mesmos XMLs: o conjunto antigo continua fiel
        depois = sorted(p.name for p in _pdfs(empresa).glob("*.pdf"))
    assert antes == depois and antes


def test_sem_aviso_falso_de_pdf_incompleto_e_renderizador_nao_afeta_nfe(tmp_path_factory, monkeypatch, renderizador):
    """01-D-2: com o agrupado desligado, NF-e não entra em sem_pdf (nem no caminho de exceção) e não há PDF a esperar."""
    _iniciar_robo_v1()
    renderizador.falhar_todas = True
    with abrir_empresa(tmp_path_factory.mktemp("inc"), CTX) as empresa:
        r = _rodar(empresa, [1, 2])
    assert r["pdf_pendente"] == [] and not r["pdfs"]


def test_cte_continua_com_dacte_e_pendencia_quando_o_renderizador_falha(tmp_path_factory, monkeypatch, renderizador):
    """01-D-4: o comportamento do CT-e não muda (texto da spec 01, linha 28: 'sem afetar CT-e individual')."""
    _iniciar_robo_v1()
    with abrir_empresa(tmp_path_factory.mktemp("cte"), CTX) as empresa:
        ok = _rodar_cte(empresa, [1])
    assert ok["pdfs_cte_entrega"] and ok["pdf_pendente"] == []
    renderizador.falhar_todas = True
    with abrir_empresa(tmp_path_factory.mktemp("cte2"), CTX) as empresa:
        falha = _rodar_cte(empresa, [1])
    assert falha["pdf_pendente"], "falha do DACTE continua sinalizada, como antes da V1"


def test_divergencia_nao_copia_partes_antigas_para_conferir_xml(tmp_path_factory, monkeypatch, renderizador):
    """01-D-2: _isolar_partes_de_nfe copiaria o PDF antigo para 'Conferir XML' (publicado) e apagaria o local."""
    from test_rv78_integridade import nfe_xml
    raiz = tmp_path_factory.mktemp("div")
    monkeypatch.setattr(arquivos, "GERAR_PDF", True)
    monkeypatch.setattr(drive_pdfs, "AGRUPADO_NFE_ATF", True)
    with abrir_empresa(raiz, CTX) as empresa:
        _rodar(empresa, [1])
    monkeypatch.setattr(drive_pdfs, "AGRUPADO_NFE_ATF", False)
    with abrir_empresa(raiz, CTX) as empresa:
        r = _rodar(empresa, [1], valores={1: 99.0})  # mesma chave, XML diferente: divergência
        conferir = list(empresa.rglob(f"{arquivos.PASTA_CONFERIR_XML}/**/*.pdf"))
    assert r["conferencia_xml"], "pré-condição: divergência registrada"
    assert not conferir, conferir


def test_v1_nfe_do_atf_sem_danfe_cte_individual_e_nfce_sem_pdf(tmp_path_factory):
    """Contraparte V1 de test_arquivos::test_pdf_do_atf_nfe_reunida_cte_individual_e_nfce_sem_pdf (que passou ao
    ramo condicional): com a constante desligada a NF-e do ATF não ganha PDF nem registro de conjunto, o CT-e
    continua com um DACTE por chave (spec 01: "sem afetar CT-e individual") e a NFC-e segue sem PDF."""
    import xml_completo as xc
    from test_arquivos import CTX as CTX_ATF, EMPRESA, _zip
    from util import IE_EMPRESA, evento
    assert drive_pdfs.AGRUPADO_NFE_ATF is False and arquivos.GERAR_PDF
    cancelada = xc.chave("55", 2)
    pacote = _zip({"1.xml": xc.nfe("55", 1), "2.xml": xc.nfe("55", 2), "5.xml": xc.nfe("55", 5),
                   "c.xml": evento(EMPRESA, cancelada), "3.xml": xc.nfe("65", 3), "4.xml": xc.cte(4)})
    alvo = arquivos.Alvo(IE_EMPRESA, EMPRESA, ["nfe_saida", "nfce", "cte_rem"])
    por, _, _ = arquivos.distribuir_por_empresa([("Dados.zip", pacote)], [alvo])
    with abrir_empresa(tmp_path_factory.mktemp("v1"), CTX_ATF) as pasta:
        r = arquivos.salvar_originais(por[(IE_EMPRESA, "nfe_saida")], pasta, alvo, "nfe_saida", "2026-11")
        assert r["notas"] == 2 and r["pdfs"] == 0
        assert not (Path(r["pasta"]) / arquivos.PASTA_PDF).exists()
        assert not (Path(r["pasta"]) / arquivos.PASTA_ESTADO / arquivos.CONJUNTO_PDF).exists()
        assert not (Path(r["pasta"]) / arquivos.AVISO_DO_SISTEMA).exists(), "sem aviso falso de PDF pendente"

        r = arquivos.salvar_originais(por[(IE_EMPRESA, "cte_rem")], pasta, alvo, "cte_rem", "2026-11")
        pdfs = Path(r["pasta"]) / arquivos.PASTA_PDF
        assert r["pdfs"] == 1 and {p.name for p in pdfs.iterdir()} == {f"{xc.chave('57', 4)}.pdf"}
        assert (pdfs / f"{xc.chave('57', 4)}.pdf").read_bytes().startswith(b"%PDF")

        r = arquivos.salvar_originais(por[(IE_EMPRESA, "nfce")], pasta, alvo, "nfce", "2026-11")
        assert r["notas"] == 1 and r["pdfs"] == 0 and not (Path(r["pasta"]) / arquivos.PASTA_PDF).exists()


def _pronto_para_retirar(raiz, destino):
    """Versão anterior (agrupado ligado): nota tardia, cópia do conjunto novo e plano confirmado, faltando só a
    reconciliação do timer (ExecStopPost) para retirar o DANFE superado do Drive."""
    from test_rv78_integridade import _copiar_com_rclone
    with abrir_empresa(raiz, CTX) as empresa:
        _rodar(empresa, [1, 2, 3])
        anteriores = [p.relative_to(raiz) for p in _pdfs(empresa).glob("*.pdf")]
    _copiar_com_rclone(raiz, destino)
    with abrir_empresa(raiz, CTX) as empresa:
        _rodar(empresa, [1, 2, 3, 4])
    _copiar_com_rclone(raiz, destino)
    assert anteriores and all((destino / p).is_file() for p in anteriores)
    return anteriores


@pytest.mark.skipif(not Path("/usr/bin/rclone").is_file(), reason="rclone indisponível")
@pytest.mark.parametrize("ligado", [False, True])
def test_reconciliar_com_agrupado_desligado_nao_retira_plano_ja_confirmado(tmp_path_factory, monkeypatch, renderizador,
                                                                          ligado):
    """01-D (C1/C2): plano de retirada já confirmado pela versão anterior não tira nada do Drive na V1.
    Controle positivo (ligado=True): no mesmo estado, a reconciliação da versão anterior retira o superado."""
    raiz, destino = tmp_path_factory.mktemp("rec"), tmp_path_factory.mktemp("drive")
    monkeypatch.setattr(arquivos, "GERAR_PDF", True)
    monkeypatch.setattr(drive_pdfs, "AGRUPADO_NFE_ATF", True)
    anteriores = _pronto_para_retirar(raiz, destino)
    planos = {p: p.read_bytes() for p in raiz.rglob("drive-*.json")}
    assert planos, "pré-condição: plano persistido"
    monkeypatch.setattr(drive_pdfs, "AGRUPADO_NFE_ATF", ligado)
    for _ in range(2):
        assert drive_pdfs.reconciliar(raiz, str(destino)) == 0
    presentes = [(destino / p).is_file() for p in anteriores]
    if ligado:
        assert not any(presentes), "controle: a versão anterior retiraria o superado"
    else:
        assert all(presentes), "V1: nada é retirado do Drive"
        assert {p: p.read_bytes() for p in raiz.rglob("drive-*.json")} == planos, "plano fica como evidência"


@pytest.mark.parametrize("ligado", [False, True])
def test_caminho_de_excecao_so_lista_o_que_tem_pdf_na_v1(tmp_path_factory, monkeypatch, renderizador, ligado):
    """01-D-2: falha inesperada na etapa de PDF não lista NF-e como 'sem PDF' com o agrupado desligado
    (não haveria PDF a esperar). Controle (ligado=True): na versão anterior a NF-e entrava na lista."""
    monkeypatch.setattr(arquivos, "GERAR_PDF", True)
    monkeypatch.setattr(drive_pdfs, "AGRUPADO_NFE_ATF", ligado)

    def quebrar(*_a, **_k):
        raise RuntimeError("biblioteca de PDF indisponível")
    monkeypatch.setattr(arquivos, "gerar_pdfs", quebrar)
    with abrir_empresa(tmp_path_factory.mktemp("exc"), CTX) as empresa:
        r = _rodar(empresa, [1, 2])
    assert r["notas"] == 2
    assert bool(r["pdf_pendente"]) == ligado


@pytest.mark.parametrize("ligado", [False, True])
def test_pedido_antigo_com_parte_do_agrupado_entrega_so_o_xml(tmp_path_factory, monkeypatch, renderizador, ligado):
    """01-D-3: pedido de entrega gravado pela versão anterior (com partes do agrupado na lista) conclui o XML sem
    depender das partes e sem publicá-las. Controle (ligado=True): a versão anterior publicava a parte."""
    raiz = tmp_path_factory.mktemp("ped")
    destino = tmp_path_factory.mktemp("drive")
    drive = DriveFicticio(destino, tmp_path_factory.mktemp("lixeira"))
    monkeypatch.setattr(subprocess, "run", drive)
    monkeypatch.setattr(arquivos, "GERAR_PDF", True)
    monkeypatch.setattr(drive_pdfs, "AGRUPADO_NFE_ATF", True)
    with abrir_empresa(raiz, CTX) as empresa:
        _rodar(empresa, [1, 2])
        (parte,) = _pdfs(empresa).glob("* - parte *.pdf")
        mes = _pdfs(empresa).parents[1]
    entrega = {p.relative_to(raiz).as_posix(): entrega_drive.assinatura(p)
               for p in [*mes.iterdir(), parte] if p.is_file() and p.suffix in (".xml", ".zip", ".pdf")}
    rel_parte = parte.relative_to(raiz).as_posix()
    assert rel_parte in entrega and len(entrega) > 1
    publicador = entrega_drive.EntregaDrive(raiz, "gdrive:RPA XML LotiVisse")
    publicador.registrar({"id": str(uuid4()), "tentativa_id": str(uuid4())},
                         {"status": "concluido", "mensagem": "ok", "detalhes": {"nfe_saida": {"situacao": "concluido"}}},
                         {"nfe_saida": entrega})
    monkeypatch.setattr(drive_pdfs, "AGRUPADO_NFE_ATF", ligado)
    estados = []
    publicador.processar(lambda _t, campos: estados.append(copy.deepcopy(campos)) or True)
    assert estados and estados[-1]["status"] == "concluido"
    for rel in entrega:
        if rel != rel_parte:
            assert (destino / rel).read_bytes() == (raiz / rel).read_bytes(), rel
    assert (destino / rel_parte).is_file() == ligado


def test_c4_com_parte_a_retirar_usa_a_trava_da_publicacao(tmp_path_factory, monkeypatch, renderizador):
    """01-D-1: a retirada local (C4) e o renome acontecem dentro da trava da publicação no Drive; sem parte a
    retirar, a trava não é pedida."""
    raiz = tmp_path_factory.mktemp("trv")
    monkeypatch.setattr(arquivos, "GERAR_PDF", True)
    monkeypatch.setattr(drive_pdfs, "AGRUPADO_NFE_ATF", True)
    with abrir_empresa(raiz, CTX) as empresa:
        _rodar(empresa, [1])
    monkeypatch.setattr(drive_pdfs, "AGRUPADO_NFE_ATF", False)
    eventos = []
    original = arquivos.renomear_subpasta_validada
    monkeypatch.setattr(arquivos, "renomear_subpasta_validada", lambda p, n: eventos.append("renome") or original(p, n))
    guardar = arquivos._guardar_agrupado_superado
    monkeypatch.setattr(arquivos, "_guardar_agrupado_superado", lambda p, ps, *resto: eventos.append(("c4", len(ps))) or guardar(p, ps, *resto))

    class Trava:
        def __enter__(self):
            eventos.append("trava")

        def __exit__(self, *_):
            eventos.append("solta")
    from test_rv78_integridade import COMP, EMPRESA, IE_EMPRESA, nfe_xml
    alvo = arquivos.Alvo(IE_EMPRESA, EMPRESA, ["nfe_saida"])
    with abrir_empresa(raiz, CTX) as empresa:
        arquivos.salvar_originais([(f"{n}.xml", nfe_xml(n, 10.0)) for n in (1, 2)], empresa, alvo, "nfe_saida", COMP,
                                  trava_publicacao=Trava)
    assert eventos == ["trava", ("c4", 1), "renome", "solta"]
    eventos.clear()
    with abrir_empresa(raiz, CTX) as empresa:  # nada mais a retirar: sem trava
        arquivos.salvar_originais([(f"{n}.xml", nfe_xml(n, 10.0)) for n in (1, 2, 3)], empresa, alvo, "nfe_saida",
                                  COMP, trava_publicacao=Trava)
    assert "trava" not in eventos and "renome" in eventos


def test_trava_da_publicacao_espera_o_timer_e_desiste_como_ocupado(tmp_path):
    """A espera é a mesma do timer (flock -w 60); depois dela, ArmazenamentoOcupado (transitório: tenta no próximo
    ciclo). Outro descritor no mesmo processo conflita como um processo do timer (flock por descrição de arquivo)."""
    from armazenamento import ArmazenamentoOcupado, trava_exclusiva
    assert entrega_drive.ESPERA_TRAVA_SEGUNDOS == 60
    assert "flock -w 60" in (Path(entrega_drive.__file__).parents[1] / "servidor" / "drive.sh").read_text()
    (tmp_path / "_diagnostico").mkdir()
    relogio = [0.0]
    esperas = []

    def dormir(s):
        esperas.append(s)
        relogio[0] += s
    with trava_exclusiva(tmp_path / "_diagnostico" / entrega_drive.TRAVA_PUBLICACAO):
        with pytest.raises(ArmazenamentoOcupado):
            with entrega_drive.trava_publicacao(tmp_path, espera=5, dormir=dormir, relogio=lambda: relogio[0]):
                pass
    assert sum(esperas) == 5
    with entrega_drive.trava_publicacao(tmp_path, espera=5, dormir=dormir, relogio=lambda: relogio[0]):
        with pytest.raises(ArmazenamentoOcupado):  # dentro da trava, o timer (outro descritor) não entra
            with trava_exclusiva(tmp_path / "_diagnostico" / entrega_drive.TRAVA_PUBLICACAO):
                pass


def test_robo_passa_a_trava_da_publicacao_ao_salvar(tmp_path, monkeypatch):
    import robo_xml
    vistos = {}
    monkeypatch.setattr(robo_xml.arquivos, "salvar_originais", lambda *a, **k: vistos.update(k) or {})
    executor = robo_xml.Executor.__new__(robo_xml.Executor)
    executor.cfg = {"pastas": {"destino": str(tmp_path)}}
    from contextlib import nullcontext
    monkeypatch.setattr(executor, "_pasta_empresa", lambda _t: nullcontext(tmp_path), raising=False)

    class T:
        ie, cnpj = "1", "2"
        from datetime import date as _d
        inicio = fim = _d(2026, 11, 1)
    executor._salvar_originais(T(), "nfe_saida", [])
    with vistos["trava_publicacao"]():
        assert (tmp_path / "_diagnostico" / entrega_drive.TRAVA_PUBLICACAO).is_file()


def test_trava_ocupada_no_c4_nao_conclui_o_tipo_e_avisa_em_portugues(tmp_path_factory, monkeypatch, renderizador):
    """B9-03: com a trava da publicação ocupada além da espera, o tipo não conclui com a pasta pelo total antigo;
    a falha é transitória, com mensagem legível para o escritório, e os XMLs ficam salvos."""
    from armazenamento import ArmazenamentoOcupado, trava_exclusiva
    from test_rv78_integridade import COMP, EMPRESA, IE_EMPRESA, nfe_xml
    raiz = tmp_path_factory.mktemp("ocup").resolve()
    monkeypatch.setattr(arquivos, "GERAR_PDF", True)
    monkeypatch.setattr(drive_pdfs, "AGRUPADO_NFE_ATF", True)
    with abrir_empresa(raiz, CTX) as empresa:
        _rodar(empresa, [1])
        nome_antes = _pdfs(empresa).parent.name
    monkeypatch.setattr(drive_pdfs, "AGRUPADO_NFE_ATF", False)
    (raiz / "_diagnostico").mkdir(exist_ok=True)
    alvo = arquivos.Alvo(IE_EMPRESA, EMPRESA, ["nfe_saida"])
    with trava_exclusiva(raiz / "_diagnostico" / entrega_drive.TRAVA_PUBLICACAO):
        with abrir_empresa(raiz, CTX) as empresa:
            with pytest.raises(ArmazenamentoOcupado) as erro:
                arquivos.salvar_originais([(f"{n}.xml", nfe_xml(n, 10.0)) for n in (1, 2)], empresa, alvo, "nfe_saida",
                                          COMP, trava_publicacao=lambda: entrega_drive.trava_publicacao(raiz, espera=0))
            assert _pdfs(empresa).parent.name == nome_antes  # nada reorganizado pela metade
            assert len(list(_pdfs(empresa).glob("* - parte *.pdf"))) == 1
            mes = _pdfs(empresa).parents[1]
            salvos = b"".join(p.read_bytes() for p in mes.iterdir() if p.is_file() and p.suffix in (".xml", ".zip"))
    assert nfe_xml(2, 10.0) in salvos or b"2.xml" in salvos, "a mensagem diz que os XMLs estão salvos"
    assert "Google Drive" in str(erro.value) and "XMLs já estão salvos" in str(erro.value)


@pytest.mark.parametrize("publicacao", [True, False])
def test_so_a_trava_da_publicacao_fica_restrita_ao_tipo(tmp_path_factory, monkeypatch, publicacao):
    """C10-P3-R2: a trava da publicação ocupada (XMLs já gravados) fica no tipo; a trava da empresa (abrir_empresa,
    nada gravado) continua interrompendo a rodada, como antes do B9-11."""
    import entrega_drive
    from armazenamento import ArmazenamentoOcupado
    from robo_xml import Executor
    from test_conferencia_xml import _lote, _rodada
    from xml_completo import nfe as nfe_completa
    erro = (entrega_drive.PublicacaoOcupada(entrega_drive.OCUPADO_PUBLICACAO) if publicacao
            else ArmazenamentoOcupado("Trava em uso em /pasta/da/empresa"))

    def ocupado(self, *a, **k):
        raise erro
    monkeypatch.setattr(Executor, "_salvar_originais", ocupado)
    raiz = tmp_path_factory.mktemp("xml")
    if publicacao:
        r, _ = _rodada(raiz, _lote(nfe_completa(numero=1, valor=100, itens=1)))
        assert r.status == "erro" and r.detalhes["nfe_saida"]["situacao"] == "erro"
        assert r.detalhes["nfe_saida"]["mensagem"] == entrega_drive.OCUPADO_PUBLICACAO
    else:
        with pytest.raises(ArmazenamentoOcupado) as pego:
            _rodada(raiz, _lote(nfe_completa(numero=1, valor=100, itens=1)))
        assert not isinstance(pego.value, entrega_drive.PublicacaoOcupada)
