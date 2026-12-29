"""Spec 01, rodada 4: contraprovas adversariais do revisor B (papel B), com dados fictícios e serviços simulados.

Cada teste descreve o cenário e o oráculo. Os que esperam falha no HEAD b64edb6 estão marcados com o achado.
"""
import json
import re
import threading
from datetime import datetime, timedelta, timezone

import pytest

import drive_pdfs
import entrega_drive
import nfe
import suspensos
from armazenamento import ArmazenamentoOcupado, PASTA_CONTEXTOS, trava_exclusiva
from nfe_exemplo import DEST, chave, contexto_recebidas, doczip, pasta_recebidas, proc_evento, proc_nfe, ret_dist
from test_nfe import AmbienteFalso, _cliente

ORG_A = "0a0a0a0a-1111-4222-8333-444444444444"
ORG_B = "0b0b0b0b-1111-4222-8333-444444444444"


# ---------------------------------------------------------------- recebidas: confirmação com falha do portal

@pytest.mark.parametrize("erro", [RuntimeError("POST /rest/v1/rpc/xml_nfe_confirmar -> 503: indisponivel"),
                                  ValueError("resposta do portal ilegível")])
def test_falha_do_portal_ao_confirmar_antes_da_gravacao_nao_pula_o_nsu(tmp_path, erro):
    """Portal responde 5xx (RuntimeError de Portal._r) na confirmação antes de gravar o 2º documento. Oráculo: ou o
    documento é gravado, ou o NSU não passa dele (ele volta na próxima rodada). Nunca: NSU avançado sem o arquivo."""
    amb = AmbienteFalso({0: ret_dist("138", 2, 2, [doczip(1, "procNFe_v4.00.xsd", proc_nfe(1)),
                                                    doczip(2, "procNFe_v4.00.xsd", proc_nfe(2))])})
    chamadas = []

    def confirmar():
        chamadas.append(1)
        if len(chamadas) == 2:
            raise erro
        return True

    relogio = iter(range(0, 10_000, 31))  # cada gravação já passou dos 30 s: confirma antes de cada uma
    original = nfe._confirmador
    nfe_confirmador = lambda c, relogio_=None: original(c, relogio=lambda: next(relogio))  # noqa: E731
    try:
        nfe._confirmador = nfe_confirmador
        try:
            r = nfe.monitorar(_cliente(amb), 0, tmp_path, contexto_recebidas(), confirmar_reserva=confirmar)
        except Exception:
            return  # erro propagado: nada concluído, NSU do banco intacto — aceitável
    finally:
        nfe._confirmador = original
    gravada = (pasta_recebidas(tmp_path, "112026") / f"{chave(2)}.xml").exists()
    assert gravada or r.ult_nsu < 2, f"NSU {r.ult_nsu} avançou sem gravar a nota do NSU 2 (perda silenciosa)"


# ---------------------------------------------------------------- recebidas: nome de evento
def test_evento_sem_nseq_vira_sequencia_1_e_nao_sobrescreve_a_sequencia_2(tmp_path):
    """nSeqEvento ausente vira 1 (o leiaute proíbe zero à esquerda, por isso '01' não é cenário real)."""
    ctx = contexto_recebidas()
    sem = proc_evento(1, "110110").replace(b"<nSeqEvento>1</nSeqEvento>", b"")
    seq2 = proc_evento(1, "110110").replace(b"<nSeqEvento>1</nSeqEvento>", b"<nSeqEvento>2</nSeqEvento>")
    for xml in (sem, seq2):
        nfe.salvar_evento(tmp_path, ctx, chave(1), "110110", xml)
    eventos = pasta_recebidas(tmp_path, "112026") / "Eventos"
    assert sorted(p.name for p in eventos.iterdir() if not p.name.startswith(".")) == \
        [f"{chave(1)}-110110-1.xml", f"{chave(1)}-110110-2.xml"]
    assert (eventos / f"{chave(1)}-110110-1.xml").read_bytes() == sem


def test_evento_com_rotulos_longos_e_sequencia_20_grava_na_v2_e_avanca_o_nsu():
    """Raiz curta como a de produção + código de 20 dígitos + nome de 82 caracteres + CC-e de sequência 20 (nome
    mais longo possível). Oráculo: o evento fica na pasta v2 (não no _diagnostico), com caminho <= 259, e o NSU avança."""
    import shutil
    import tempfile
    from pathlib import Path
    raiz = Path(tempfile.mkdtemp(prefix="b9", dir="/tmp")) / "xml" / "arquivos"
    try:
        ctx = contexto_recebidas(codigo="9" * 20, nome="PADARIA E CONFEITARIA " + "X" * 60)
        ev = proc_evento(1, "110110").replace(b"<nSeqEvento>1</nSeqEvento>", b"<nSeqEvento>20</nSeqEvento>")
        amb = AmbienteFalso({0: ret_dist("138", 1, 1, [doczip(1, "procEventoNFe_v1.00.xsd", ev)])})
        r = nfe.monitorar(_cliente(amb), 0, raiz, ctx)
        assert r.ult_nsu == 1 and not r.aviso
        (arq,) = list(raiz.rglob(f"{chave(1)}-110110-20.xml"))
        assert "_diagnostico" not in arq.parts and len(str(arq)) <= 259
    finally:
        shutil.rmtree(raiz.parents[1])


# ---------------------------------------------------------------- PO-78-27: lista de suspensos
def test_lista_de_suspensos_com_uuid_em_maiusculas_exclui_a_pasta_v2(tmp_path):
    """O banco devolve UUID em minúsculas, mas a lista pode vir de outra fonte em maiúsculas. Oráculo: o filtro
    cobre a pasta org_<uuid minúsculo> criada pelo armazenamento."""
    suspensos.gravar(tmp_path, [ORG_A.upper()])
    regras = suspensos.exclusoes(suspensos.suspensos_para_copia(tmp_path))
    assert regras == [f"/{PASTA_CONTEXTOS}/portal/org_{ORG_A}*/**\n"]


def test_reativado_e_suspenso_de_novo_antes_do_timer_nao_copia_e_fica_pendente(tmp_path):
    """Reativação seguida de nova suspensão antes da cópia única. Oráculo: nenhuma cópia do escritório, que continua
    pendente para a próxima reativação; a cópia periódica o exclui."""
    suspensos.gravar(tmp_path, [ORG_A, ORG_B])
    assert suspensos.gravar(tmp_path, [ORG_B]) == [ORG_A]  # reativado
    suspensos.gravar(tmp_path, [ORG_A, ORG_B])  # suspenso de novo no ciclo seguinte
    chamadas = []
    original = drive_pdfs._rclone
    drive_pdfs._rclone = lambda *a: chamadas.append(a)
    try:
        exclusoes = tmp_path / "_diagnostico" / "drive-exclusoes.txt"
        drive_pdfs.escrever_exclusoes_copia(tmp_path.resolve(), exclusoes)
        assert drive_pdfs.copiar_reativados(tmp_path.resolve(), "gdrive:X", exclusoes) == 0
    finally:
        drive_pdfs._rclone = original
    assert not chamadas
    assert suspensos.reativados_pendentes(tmp_path) == [ORG_A]
    assert f"org_{ORG_A}*/**" in exclusoes.read_text(encoding="utf-8")


def test_reativacao_no_mesmo_ciclo_em_que_outro_e_suspenso(tmp_path):
    """A reativado e B suspenso no mesmo ciclo. Oráculo: A reativado, B excluído, A não excluído."""
    suspensos.gravar(tmp_path, [ORG_A])
    assert suspensos.gravar(tmp_path, [ORG_B]) == [ORG_A]
    lista = suspensos.suspensos_para_copia(tmp_path)
    assert lista == [ORG_B] and suspensos.reativados_pendentes(tmp_path) == [ORG_A]


def test_lista_corrompida_depois_de_valida_mantem_a_ultima_e_nao_deduz_reativacao(tmp_path):
    suspensos.gravar(tmp_path, [ORG_A])
    assert suspensos.suspensos_para_copia(tmp_path) == [ORG_A]  # guarda a última válida
    (tmp_path / "_diagnostico" / suspensos.LISTA).write_text("{corrompida", encoding="utf-8")
    assert suspensos.suspensos_para_copia(tmp_path) == [ORG_A]
    assert suspensos.gravar(tmp_path, []) == []  # anterior ilegível: não inventa reativação de A
    # Consequência registrada: A foi reativado no banco, mas a reativação não é detectada (cópia única perdida).


def test_lista_com_gerado_em_sem_fuso_nao_derruba_a_copia(tmp_path):
    """gerado_em sem fuso (naive) e agora com fuso: a subtração levanta TypeError fora do tratamento."""
    diag = tmp_path / "_diagnostico"
    diag.mkdir()
    (diag / suspensos.LISTA).write_text(json.dumps({"gerado_em": datetime.now(timezone.utc).replace(tzinfo=None).isoformat(),
                                                    "suspensos": [ORG_A]}),
                                        encoding="utf-8")
    assert suspensos.suspensos_para_copia(tmp_path) == [ORG_A]


# ---------------------------------------------------------------- 01-D: C4 e trava
def test_trava_da_publicacao_ocupada_pela_entrega_no_mesmo_processo_espera_e_libera(tmp_path):
    """fcntl.flock por descritor: outra thread do mesmo processo segurando a trava bloqueia o C4 até soltar."""
    raiz = tmp_path.resolve()
    diag = raiz / "_diagnostico"
    diag.mkdir()
    solta = threading.Event()
    pegou = threading.Event()

    def entrega():
        with trava_exclusiva(diag / entrega_drive.TRAVA_PUBLICACAO):
            pegou.set()
            solta.wait(5)

    t = threading.Thread(target=entrega)
    t.start()
    pegou.wait(5)
    tempos = iter([0, 0.5, 1.0, 1.5, 2.0, 100.0])
    dormidas = []
    with pytest.raises(ArmazenamentoOcupado):
        with entrega_drive.trava_publicacao(raiz, espera=60, dormir=dormidas.append, relogio=lambda: next(tempos)):
            pass
    assert dormidas, "não esperou: a trava não conflitou dentro do mesmo processo"
    solta.set()
    t.join()
    with entrega_drive.trava_publicacao(raiz, espera=0):
        pass


# ---------------------------------------------------------------- 01-D: comportamento XML da V1 com a constante desligada
# Os testes de conferência abaixo foram decorados com agrupado_nfe_atf_ligado porque usavam o PDF só para achar a
# pasta; as asserções de XML (apuração, legado, Conferir XML) deixaram de rodar na configuração da V1. Aqui elas rodam
# com a constante no valor do código-fonte, achando a pasta do tipo sem depender do PDF.
def _pasta_tipo(mes):
    (tipo,) = [p for p in mes.iterdir() if p.is_dir() and p.name.startswith("NF-e Saida")]
    return tipo


def test_v1_xml_legado_sem_chave_corrente_nao_entra_na_apuracao(tmp_path_factory):
    from test_conferencia_xml import _lote, _rodada
    from xml_completo import nfe as nfe_xml
    assert drive_pdfs.AGRUPADO_NFE_ATF is False
    raiz = tmp_path_factory.mktemp("xml")
    nota_atual = nfe_xml(numero=1, valor=100, itens=1)
    _, empresa = _rodada(raiz, _lote(nota_atual))
    legado = _pasta_tipo(empresa / "112026") / "antigo.xml"
    legado.write_bytes(nfe_xml(numero=2, valor=30, itens=1))
    r, _ = _rodada(raiz, _lote(nota_atual))
    assert r.status == "concluido" and r.qtd_xml == 1
    assert r.detalhes["nfe_saida"]["valor"] == 100
    assert legado.exists() and not (empresa / "Aviso do Sistema.txt").exists()


@pytest.mark.parametrize("local", ["tipo", "raiz", "numerado"])
def test_v1_legado_da_chave_corrente_continua_localizavel(tmp_path_factory, local):
    from test_conferencia_xml import _lote, _rodada
    from xml_completo import chave as chave_xml, nfe as nfe_xml
    raiz = tmp_path_factory.mktemp("xml")
    a, b = nfe_xml(numero=1, valor=100, itens=1), nfe_xml(numero=1, valor=150, itens=1)
    limpa = nfe_xml(numero=2, valor=89, itens=1)
    _, empresa = _rodada(raiz, _lote(limpa))
    mes = empresa / "112026"
    tipo = _pasta_tipo(mes)
    controle = tipo / "informação do escritório.txt"
    controle.write_bytes(b"arquivo do cliente")
    nome = "NF-e Saida 2026-11 (2).xml" if local == "numerado" else "antigo.xml"
    legado = (mes if local == "raiz" else tipo) / nome
    legado.write_bytes(a)
    sem_par = tipo / "sem-par.xml"
    xml_sem_par = nfe_xml(numero=3, valor=666, itens=1)
    sem_par.write_bytes(xml_sem_par)
    if local == "numerado":
        (mes / nome).write_bytes(b)
    resultado, _ = _rodada(raiz, _lote(b))
    assert resultado.status == "erro" and resultado.detalhes["nfe_saida"]["valor"] == 89
    conferencia = empresa / "Conferir XML" / "112026" / chave_xml("55", 1)
    assert {p.read_bytes() for p in conferencia.glob("*.xml")} == {a, b}
    destino = mes / "NF-e Saida"
    assert (destino / controle.name).read_bytes() == b"arquivo do cliente"
    assert (destino / sem_par.name).read_bytes() == xml_sem_par
    original = (mes / "NF-e Saida 2026-11 (3).xml" if local == "numerado"
                else (mes if local == "raiz" else destino) / nome)
    assert original.read_bytes() == a
    assert not list(conferencia.rglob("*.pdf")), "agrupado desligado: nenhuma parte copiada para Conferir XML"


# ---------------------------------------------------------------- 01-D: C4 com trava ocupada e com registro ilegível
@pytest.fixture
def renderizador_b(monkeypatch):
    import arquivos
    import pdf_fiscal
    from test_rv78_integridade import Renderizador
    monkeypatch.setattr(arquivos, "GERAR_PDF", True)
    monkeypatch.setattr(pdf_fiscal, "gerar", Renderizador())


def _agrupado_antigo(raiz, monkeypatch):
    """Versão anterior (constante ligada): uma nota gera a parte do agrupado com registro e hash."""
    from armazenamento import abrir_empresa
    from test_rv78_integridade import CTX, _pdfs, _rodar
    monkeypatch.setattr(drive_pdfs, "AGRUPADO_NFE_ATF", True)
    with abrir_empresa(raiz, CTX) as empresa:
        _rodar(empresa, [1])
        (parte,) = _pdfs(empresa).glob("* - parte *.pdf")
        nome_antes = _pdfs(empresa).parent.name
    monkeypatch.setattr(drive_pdfs, "AGRUPADO_NFE_ATF", False)
    return parte.name, nome_antes


def test_c4_com_a_trava_da_publicacao_ocupada_nao_conclui_como_se_tivesse_renomeado(tmp_path_factory, monkeypatch,
                                                                                   renderizador_b):
    """O timer segura publicacao-drive.lock por mais que a espera (rclone copy longo). Oráculo: ou o tipo não conclui
    (erro transitório, tenta de novo), ou conclui com a pasta pelo total novo e a parte superada fora da pasta ativa.
    Nunca: concluir com a pasta no nome antigo (total errado) e o PDF superado ainda ativo, sem aviso."""
    import arquivos
    from armazenamento import abrir_empresa
    from test_rv78_integridade import CTX, _rodar
    raiz = tmp_path_factory.mktemp("c4t").resolve()
    nome_parte, nome_antes = _agrupado_antigo(raiz, monkeypatch)
    diag = raiz / "_diagnostico"
    diag.mkdir(exist_ok=True)
    original = arquivos.salvar_originais

    def com_trava_curta(*a, **k):  # mesma trava do robô, sem esperar 60 s no teste
        return original(*a, **k, trava_publicacao=lambda: entrega_drive.trava_publicacao(raiz, espera=0))
    monkeypatch.setattr(arquivos, "salvar_originais", com_trava_curta)
    with trava_exclusiva(diag / entrega_drive.TRAVA_PUBLICACAO):  # o timer está copiando
        with abrir_empresa(raiz, CTX) as empresa:
            try:
                r = _rodar(empresa, [1, 2])
            except Exception:
                return  # não concluiu: aceitável (transitório)
    pasta = __import__("pathlib").Path(r["pasta"])
    ativa = (pasta / arquivos.PASTA_PDF / nome_parte).exists()
    assert not (pasta.name == nome_antes and ativa), \
        f"concluiu com a pasta antiga '{pasta.name}' e o DANFE superado ativo (r['notas']={r['notas']})"


def test_c4_com_registro_do_agrupado_ilegivel_avisa_que_o_pdf_pode_estar_superado(tmp_path_factory, monkeypatch,
                                                                                 renderizador_b):
    """Registro do agrupado corrompido: o C4 não prova autoria e mantém a parte (correto pelo desenho). Oráculo
    mínimo: o escritório é avisado de que o DANFE agrupado não é gerado nesta versão (o PDF antigo segue no caminho
    novo sem as notas novas)."""
    import arquivos
    from armazenamento import abrir_empresa
    from test_rv78_integridade import CTX, _pdfs, _rodar
    raiz = tmp_path_factory.mktemp("c4r").resolve()
    nome_parte, _ = _agrupado_antigo(raiz, monkeypatch)
    for registro in raiz.rglob(arquivos.CONJUNTO_PDF):
        registro.write_text("{ilegível", encoding="utf-8")
    with abrir_empresa(raiz, CTX) as empresa:
        r = _rodar(empresa, [1, 2])
        pasta = _pdfs(empresa).parent
    assert r["notas"] == 2
    if (pasta / arquivos.PASTA_PDF / nome_parte).exists():
        aviso = pasta / arquivos.AVISO_DO_SISTEMA
        assert aviso.exists() and "não é gerado nesta versão" in aviso.read_text(encoding="utf-8"), \
            "PDF agrupado antigo (só a nota 1) segue ativo na pasta renomeada sem nenhum aviso"


def test_c4_com_registro_legado_sem_hash_avisa_que_o_pdf_pode_estar_superado(tmp_path_factory, monkeypatch,
                                                                            renderizador_b):
    """Registro de versão anterior sem partes_sha256 (caso G2 da suíte): o C4 mantém a parte (sem prova de autoria).
    Oráculo mínimo: aviso ao escritório, pois o PDF antigo vai para o caminho renomeado pelo total novo."""
    import arquivos
    from armazenamento import abrir_empresa
    from test_rv78_integridade import CTX, _pdfs, _rodar
    raiz = tmp_path_factory.mktemp("c4h").resolve()
    nome_parte, nome_antes = _agrupado_antigo(raiz, monkeypatch)
    registros = list(raiz.rglob(arquivos.CONJUNTO_PDF))
    assert registros
    for registro in registros:
        dados = json.loads(registro.read_text(encoding="utf-8"))
        dados.pop("partes_sha256", None)
        registro.write_text(json.dumps(dados), encoding="utf-8")
    with abrir_empresa(raiz, CTX) as empresa:
        r = _rodar(empresa, [1, 2])
        pasta = _pdfs(empresa).parent
    assert r["notas"] == 2 and pasta.name != nome_antes
    if (pasta / arquivos.PASTA_PDF / nome_parte).exists():
        aviso = pasta / arquivos.AVISO_DO_SISTEMA
        assert aviso.exists() and "não é gerado nesta versão" in aviso.read_text(encoding="utf-8"), \
            f"PDF agrupado antigo (só a nota 1) ativo em '{pasta.name}' sem aviso"


# ---------------------------------------------------------------- PO-78-27: unidade do timer com o rclone real
@pytest.mark.skipif(not __import__("pathlib").Path("/usr/bin/rclone").is_file(), reason="rclone indisponível")
def test_unidade_do_timer_com_conflito_imutavel_em_outro_escritorio_ainda_entrega_o_reativado(tmp_path_factory, tmp_path,
                                                                                             monkeypatch):
    """Sequência do lotivisse-xml-drive.service como o systemd executa um oneshot (systemd.service(5)): ExecStartPre e
    ExecStart em ordem; o primeiro que sai com código diferente de zero sem o prefixo '-' encerra a sequência. A ordem
    e os prefixos são lidos do próprio drive.sh (pré-condição adaptada na reverificação: não supõe mais a estrutura
    antiga de dois ExecStart). Cenário: escritório B tem um XML que já está no Drive com outro conteúdo (o rclone com
    --immutable sai com 6); escritório A foi reativado e tem um XML de 60 dias guardado na VPS.
    Oráculo PO-78-27 (inalterado): o guardado de A chega ao Drive; o conflito de B não é sobrescrito."""
    import os
    import subprocess
    import time
    from pathlib import Path
    from test_spec01_suspensos import A, AGORA, B, _arquivo_do_escritorio, suspenso_ha_70_dias
    from test_spec01_suspensos_rclone import _timer
    config = tmp_path / "rclone.conf"
    config.touch()
    monkeypatch.setenv("RCLONE_CONFIG", str(config))
    texto = (Path(__file__).resolve().parents[2] / "servidor" / "drive.sh").read_text(encoding="utf-8")
    inicio = texto.index("[Service]")
    unidade = texto[inicio:texto.index("\nEOF", inicio)].replace("\\\n", " ")
    passos = []  # (ignora_falha, tipo) na ordem do systemd, só ExecStartPre/ExecStart
    for linha in unidade.splitlines():
        diretiva, _, comando = linha.partition("=")
        if diretiva not in ("ExecStartPre", "ExecStart"):
            continue
        if "suspensos_banco.py" in comando:  # passo da PO-78-30: consulta bem-sucedida simulada pela lista da fixture
            assert not comando.startswith("-"), "PO-78-30 exige consulta bem-sucedida"
            continue
        if "drive_regravados.py" in comando:  # Spec 03: nada foi regravado neste cenário; test_spec03_regravados.py cobre
            assert comando.startswith("-"), "uma falha aqui não pode impedir o envio dos arquivos novos"
            continue
        if "copia_drive.py" in comando:  # Spec 04: só anota o resultado; test_spec04_copia_drive.py cobre
            assert comando.startswith("-"), "não saber o resultado não pode impedir o envio"
            continue
        tipo = ("mkdir" if "mkdir -p" in comando else "exclusoes" if "--exclusoes-copia" in comando
                else "reativados" if "--reativados" in comando else "copia" if "/usr/bin/rclone copy" in comando else None)
        assert tipo, f"passo da unidade sem emulação: {comando}"
        passos.append((comando.startswith("-"), tipo))
    assert {t for _, t in passos} == {"mkdir", "exclusoes", "reativados", "copia"}, passos
    assert "SuccessExitStatus" not in unidade
    raiz = tmp_path_factory.mktemp("r")
    guardado = _arquivo_do_escritorio(raiz, A, "guardado.xml", dias=60)
    conflito = _arquivo_do_escritorio(raiz, B, "substituido.xml")
    suspenso_ha_70_dias(raiz, [A])  # C10-P2-02: o guardado de 60 dias foi gravado durante a suspensão
    suspensos.gravar(raiz, [])  # A reativado
    exclusoes = raiz / "_diagnostico" / "drive-exclusoes.txt"
    limite = time.time() - 300
    os.utime(conflito, (limite, limite))
    destino = tmp_path / "drive"
    alvo = destino / conflito.relative_to(raiz)
    alvo.parent.mkdir(parents=True)
    alvo.write_bytes(b"versao anterior ja no Drive")
    codigos = []
    for _ in range(3):  # três execuções do timer
        for ignora, tipo in passos:
            if tipo == "mkdir":
                codigo = 0
            elif tipo == "exclusoes":
                drive_pdfs.escrever_exclusoes_copia(raiz, exclusoes)
                codigo = 0
            elif tipo == "reativados":
                codigo = drive_pdfs.copiar_reativados(raiz, str(destino), exclusoes)
            else:
                try:
                    _timer(raiz, destino, exclusoes)
                    codigo = 0
                except subprocess.CalledProcessError as erro:
                    codigo = erro.returncode
            codigos.append((tipo, codigo))
            if codigo and not ignora:
                break  # systemd: a unidade falha e os passos seguintes não rodam
    assert ("copia", 6) in codigos, f"pré-condição: o conflito --immutable faz a cópia periódica sair com 6: {codigos}"
    assert (destino / guardado.relative_to(raiz)).is_file(), f"guardado do reativado nunca chega ao Drive: {codigos}"
    assert alvo.read_bytes() == b"versao anterior ja no Drive"


@pytest.mark.skipif(not __import__("pathlib").Path("/usr/bin/rclone").is_file(), reason="rclone indisponível")
def test_reativado_com_acervo_grande_e_destino_lento_conclui_so_com_copia_integra(tmp_path_factory, tmp_path, monkeypatch):
    """Destino lento emulado com RCLONE_BWLIMIT (o Drive real aceita poucos arquivos por segundo). Oráculo: quando o
    escritório sai da lista de reativados, todo arquivo guardado dele está no destino com os mesmos bytes da VPS."""
    import os
    import time
    from test_spec01_suspensos import A, AGORA, _arquivo_do_escritorio, suspenso_ha_70_dias
    config = tmp_path / "rclone.conf"
    config.touch()
    monkeypatch.setenv("RCLONE_CONFIG", str(config))
    monkeypatch.setenv("RCLONE_BWLIMIT", "500k")
    raiz = tmp_path_factory.mktemp("r")
    guardados = []
    for i in range(300):
        p = _arquivo_do_escritorio(raiz, A, f"guardado-{i:04d}.xml", dias=60)
        p.write_bytes(os.urandom(100_000))
        antigo = time.time() - 60 * 86400
        os.utime(p, (antigo, antigo))
        guardados.append(p)
    suspenso_ha_70_dias(raiz, [A])  # C10-P2-02: o guardado de 60 dias foi gravado durante a suspensão
    suspensos.gravar(raiz, [])
    exclusoes = raiz / "_diagnostico" / "drive-exclusoes.txt"
    drive_pdfs.escrever_exclusoes_copia(raiz, exclusoes)
    destino = tmp_path / "drive"
    destino.mkdir()
    for _ in range(3):
        drive_pdfs.copiar_reativados(raiz, str(destino), exclusoes)
        if not suspensos.reativados_pendentes(raiz):
            break
    if suspensos.reativados_pendentes(raiz):
        return  # ainda pendente: nada concluído falsamente
    ruins = [p.name for p in guardados if (destino / p.relative_to(raiz)).read_bytes() != p.read_bytes()]
    assert not ruins, f"reativação concluída com {len(ruins)} arquivo(s) divergentes no destino: {ruins[:5]}"


def test_trava_ocupada_no_c4_de_uma_empresa_nao_derruba_a_outra_empresa_da_rodada(tmp_path_factory, monkeypatch,
                                                                                  renderizador_b):
    """Rodada ATF com duas empresas do mesmo login (ordem: A com DANFE agrupado antigo a retirar, depois B). O timer
    segura a trava da publicação além da espera. Só a parte de ATF é emulada (_rodada_com_caixa faz exatamente o
    que as linhas de distribuição e resultado da rodada fazem). Oráculo: B conclui com o XML salvo; e nenhuma empresa
    recebe a mensagem 'XMLs já estão salvos' sem os XMLs na pasta."""
    from datetime import date
    import arquivos
    from armazenamento import ContextoArmazenamento
    from atf_pb import Envio, Recolha
    from robo_xml import Executor, Trabalho
    from util import IE_EMPRESA, IE_OUTRA, nfe as nfe_util
    raiz = tmp_path_factory.mktemp("rod").resolve()
    org = "7b245ed0-a8a0-4242-bcf0-24c8eb2895c6"
    empresas = {IE_EMPRESA: "11222333000181", IE_OUTRA: "12345678000195"}

    def trabalho(ie):
        ctx = ContextoArmazenamento("portal", org, "sefaz_pb", "ie", ie, f"Empresa {ie}", "7")
        return Trabalho(ie, f"Empresa {ie}", "login-ficticio", "ficticia", ["nfe_saida"], date(2026, 11, 1),
                        date(2026, 11, 30), empresas[ie], contexto=ctx)

    def lote(ie, numeros):
        return [(f"{ie}-{n}.xml", nfe_util(empresas[ie], "99888777000166", n, data="2026-11-10", ie_emit=ie, valor=10.0 * n))
                for n in numeros]

    executor = Executor({"pastas": {"destino": str(raiz)}, "atf": {"leituras_mensagens": 1}})

    def rodada_emulada(self, trabalhos, marcador, envios_xml):
        respostas = {(t.ie, "nfe_saida"): self._b9_lotes[t.ie] for t in trabalhos}
        recolha = Recolha(respostas=respostas)
        alvos = [arquivos.Alvo(t.ie, t.cnpj, t.tipos) for t in trabalhos]
        envios = {k: Envio(*k) for k in respostas}
        por_destino = self._salvar_recolha(trabalhos, alvos, recolha, salvar_empresas=False)
        return [self._resultado(t, envios, por_destino, recolha, set(), {}, final=True) for t in trabalhos], True

    monkeypatch.setattr(Executor, "_rodada_com_caixa", rodada_emulada)
    monkeypatch.setattr(Executor, "_garantir_chrome", lambda self, diag: None)
    monkeypatch.setattr(Executor, "_trava_publicacao", lambda self: entrega_drive.trava_publicacao(raiz, espera=0))
    # 1) versão anterior: A tem DANFE agrupado com registro e hash (nota 1)
    monkeypatch.setattr(drive_pdfs, "AGRUPADO_NFE_ATF", True)
    executor._b9_lotes = {IE_EMPRESA: lote(IE_EMPRESA, [1])}
    (r0,) = executor._executar_rodada([trabalho(IE_EMPRESA)])
    assert r0.status == "concluido", r0.mensagem
    # 2) V1: nota tardia em A (C4 precisa da trava) e primeira coleta de B, com o timer segurando a trava
    monkeypatch.setattr(drive_pdfs, "AGRUPADO_NFE_ATF", False)
    executor._b9_lotes = {IE_EMPRESA: lote(IE_EMPRESA, [1, 2]), IE_OUTRA: lote(IE_OUTRA, [1])}
    (raiz / "_diagnostico").mkdir(exist_ok=True)
    with trava_exclusiva(raiz / "_diagnostico" / entrega_drive.TRAVA_PUBLICACAO):
        ra, rb = executor._executar_rodada([trabalho(IE_EMPRESA), trabalho(IE_OUTRA)])
    xmls = [p.relative_to(raiz).as_posix() for p in raiz.rglob("*.xml") if "_diagnostico" not in p.parts]
    salvos_b = [x for x in xmls if f"/ie_{IE_OUTRA}-" in x]
    assert any(f"/ie_{IE_EMPRESA}-" in x for x in xmls), f"cenário inválido, XML de A não achado: {xmls}"
    for r, salvos in ((ra, True), (rb, bool(salvos_b))):
        assert not ("XMLs já estão salvos" in (r.mensagem or "") and not salvos), \
            f"mensagem diz que os XMLs estão salvos, mas a pasta não tem XML: {r.status} {r.mensagem}"
    assert rb.status == "concluido" and salvos_b, f"empresa B derrubada pela trava do C4 de A: {rb.status} {rb.mensagem}"
    # Rodada 5: a empresa A fica em erro só no tipo afetado, com a mensagem da trava, e a nota nova dela está gravada.
    assert ra.status != "concluido", f"empresa A concluída com a pasta por reorganizar: {ra.status} {ra.mensagem}"
    assert entrega_drive.OCUPADO_PUBLICACAO in (ra.mensagem or ""), ra.mensagem
    assert (ra.detalhes or {}).get("nfe_saida", {}).get("situacao") == "erro", ra.detalhes
    assert any("<nNF>2</nNF>" in (raiz / x).read_text(encoding="utf-8") for x in xmls if f"/ie_{IE_EMPRESA}-" in x), \
        "a nota nova de A não foi gravada, mas a mensagem diz que os XMLs estão salvos"


def _pasta_com_agrupado_duvidoso(raiz):
    pasta = raiz / "NF-e Saida"
    pasta.mkdir(parents=True)
    parte = pasta / "DANFE agrupado NF-e Saida 2026-11.pdf"
    parte.write_bytes(b"%PDF-1.4 ficticio")
    return pasta, parte


def test_aviso_do_agrupado_mantido_nao_e_regravado_a_cada_rodada(tmp_path, monkeypatch):
    """B9-04 (idempotência). Mata o mutante N14: com o mesmo texto, a segunda rodada não publica o aviso de novo
    (regravar a cada rodada geraria nova versão no Drive e conflito com --immutable)."""
    import arquivos
    pasta, parte = _pasta_com_agrupado_duvidoso(tmp_path)
    publicados = []
    original = arquivos.publicar_arquivo
    monkeypatch.setattr(arquivos, "publicar_arquivo", lambda alvo, f: (publicados.append(alvo.name), original(alvo, f))[1])
    arquivos._guardar_agrupado_superado(pasta, [], [parte])
    aviso = pasta / arquivos.AVISO_DO_SISTEMA
    antes = (aviso.read_bytes(), aviso.stat().st_mtime_ns, aviso.stat().st_ino)
    assert arquivos.AVISO_AGRUPADO_MANTIDO in aviso.read_text(encoding="utf-8")
    arquivos._guardar_agrupado_superado(pasta, [], [parte])
    assert publicados == [arquivos.AVISO_DO_SISTEMA], f"aviso publicado de novo sem mudança: {publicados}"
    assert (aviso.read_bytes(), aviso.stat().st_mtime_ns, aviso.stat().st_ino) == antes
    assert parte.exists(), "a parte duvidosa tem de ficar na pasta"


def test_aviso_escrito_pelo_escritorio_nao_e_sobrescrito_pelo_aviso_do_agrupado(tmp_path):
    """B9-04. Mata o mutante N15: um arquivo de aviso que não é do robô (não começa com 'AVISO DO SISTEMA')
    fica byte a byte como o escritório deixou."""
    import arquivos
    pasta, parte = _pasta_com_agrupado_duvidoso(tmp_path)
    aviso = pasta / arquivos.AVISO_DO_SISTEMA
    texto_do_escritorio = "Anotação do escritório: conferir a nota 12 com o cliente.\n".encode("utf-8")
    aviso.write_bytes(texto_do_escritorio)
    arquivos._guardar_agrupado_superado(pasta, [], [parte])
    assert aviso.read_bytes() == texto_do_escritorio


def test_cnpj_ocupado_com_erro_do_portal_na_espera_devolve_sem_consultar(monkeypatch):
    """C10-P2-01 (rodada 5). Mata o mutante M13: se o portal falha ao confirmar a reserva durante a espera do CNPJ,
    a recebida volta à fila uma vez e não é consultada (nem a trava do outro escritório é solta)."""
    from test_spec01_recebidas import ORG_B, _Portal, _cnpj_ocupado, _m, _robo

    class Portal(_Portal):
        def confirmar_monitor(self, m):
            raise RuntimeError("portal fora do ar (simulado)")
    portal = Portal()
    trava, chamadas = _cnpj_ocupado(monkeypatch, portal, espera=30, confirmar_a_cada=1)
    robo = _robo(portal)
    try:
        robo._um_monitor(_m("m2", org=ORG_B))
        assert trava.locked(), "a trava do CNPJ, que é do outro escritório, foi solta"
    finally:
        if trava.locked():
            trava.release()
    assert portal.devolvidos == ["m2"] and not chamadas and not portal.concluidos and not robo.parar


def test_inicio_da_suspensao_sobrevive_as_gravacoes_seguintes_da_lista(tmp_path):
    """C10-P2-02 (rodada 5). Mata o mutante M4: o robô grava a lista a cada partida. O início da suspensão é o da
    primeira gravação, senão a janela da reativação encolhe e o guardado antigo nunca chega ao Drive."""
    from datetime import timedelta
    from test_spec01_suspensos import A, AGORA
    for dias in (70, 30, 1):  # suspenso há 70 dias; o robô reiniciou depois disso
        suspensos.gravar(tmp_path, [A], agora=AGORA - timedelta(days=dias))
    suspensos.gravar(tmp_path, [], agora=AGORA)
    assert suspensos.janela_do_reativado(tmp_path, A, agora=AGORA) == (70 + suspensos.JANELA_DIAS) * 86400


def test_conclusao_de_um_reativado_preserva_o_inicio_dos_outros(tmp_path):
    """C10-P2-02 (rodada 5). Mata o mutante M3: concluir A não pode apagar o início da suspensão de B, ainda
    pendente (sem ele a cópia de B roda sem janela e devolve ao Drive o que o escritório retirou)."""
    from datetime import timedelta
    from test_spec01_suspensos import A, AGORA, B
    suspensos.gravar(tmp_path, [A, B], agora=AGORA - timedelta(days=70))
    suspensos.gravar(tmp_path, [], agora=AGORA)
    suspensos.concluir_reativado(tmp_path, A)
    assert suspensos.reativados_pendentes(tmp_path) == [B]
    assert suspensos.janela_do_reativado(tmp_path, B, agora=AGORA) == (70 + suspensos.JANELA_DIAS) * 86400


def test_k04_falha_ao_retirar_o_pdf_superado_nao_deixa_o_xml_novo_ao_lado_dele(tmp_path, monkeypatch):
    """Kit da PO, K-04 (PO-78-22, X03). Mata o mutante K11 (PDF retirado depois do XML novo): se a retirada do PDF
    superado falhar, o XML novo ainda não pode estar publicado; senão a rodada seguinte acha o XML vigente com o PDF
    antigo presente e não refaz o DANFE ("SEM VALOR FISCAL" fica valendo)."""
    from pathlib import Path
    monkeypatch.setattr(nfe, "danfe", lambda xml: b"%PDF-" + (b"COM PROTOCOLO" if b"<nProt>" in xml else b"SEM VALOR FISCAL"))
    completo = proc_nfe(1, valor=100.0)
    corpo = re.search(rb"<NFe[ >].*?</NFe>", completo, re.S).group(0)
    ctx = contexto_recebidas()
    arquivo = nfe.salvar_nota(tmp_path, ctx, nfe.ler_nota(corpo), corpo)
    pdf = arquivo.with_suffix(".pdf")
    assert pdf.read_bytes() == b"%PDF-SEM VALOR FISCAL"
    retirar = Path.unlink

    def falhar(caminho, *a, **k):
        if Path(caminho) == pdf:
            raise PermissionError("falha injetada ao retirar o PDF superado")
        return retirar(caminho, *a, **k)
    monkeypatch.setattr(Path, "unlink", falhar)
    with pytest.raises(OSError):
        nfe.salvar_nota(tmp_path, ctx, nfe.ler_nota(completo), completo)
    monkeypatch.setattr(Path, "unlink", retirar)
    nota = nfe.ler_nota(completo)
    nfe.salvar_nota(tmp_path, ctx, nota, completo)  # rodada seguinte: o mesmo documento
    assert arquivo.read_bytes() == completo
    assert pdf.read_bytes() == b"%PDF-COM PROTOCOLO" and nota.pdf, f"DANFE ao lado do XML vigente: {pdf.read_bytes()!r}"


_K_TIMER = """
import random, subprocess, sys, time
from pathlib import Path
sys.path.insert(0, sys.argv[1])
import drive_pdfs as d
raiz, dest, ex = Path(sys.argv[2]), sys.argv[3], Path(sys.argv[4])
random.seed(int(sys.argv[5]))
for _ in range(10):
    d.escrever_exclusoes_copia(raiz, ex)
    time.sleep(random.random() * 0.05)
    try:
        d.copiar_reativados(raiz, dest, ex)
    except Exception as e:  # a unidade tolera (ExecStartPre=-): fica para o próximo disparo
        print("reativados falhou:", e, flush=True)
    subprocess.run(["/usr/bin/rclone", "copy", str(raiz), dest, "--immutable", "--checksum", "--no-traverse",
                    "--min-age", "2m", "--max-age", "35d", "--exclude", "_diagnostico/**", "--exclude", ".v2-*",
                    "--exclude-from", str(ex)])
"""
_K_ROBO = """
import json, random, sys, time
sys.path.insert(0, sys.argv[1])
import suspensos as s
raiz, orgs = sys.argv[2], json.loads(sys.argv[3])
random.seed(int(sys.argv[4]))
lista, ordem = list(orgs), random.sample(orgs, len(orgs))
for org in ordem:
    lista.remove(org)
    s.gravar(raiz, lista)
    time.sleep(random.random() * 0.08)
    if random.random() < 0.5:  # ressuspenso e reativado de novo no meio dos ciclos do timer
        s.gravar(raiz, lista + [org])
        time.sleep(random.random() * 0.05)
        s.gravar(raiz, lista)
"""


@pytest.mark.skipif(not __import__("pathlib").Path("/usr/bin/rclone").is_file(), reason="rclone indisponível")
@pytest.mark.parametrize("semente", [1, 4, 7])
def test_k01_k02_robo_e_dois_timers_em_processos_reais_entregam_todo_reativado(tmp_path, monkeypatch, semente):
    """Kit da PO, K-01/K-02 (PO-78-27, M05), com processos de verdade: um robô reativa (e às vezes ressuspende)
    cinco escritórios em ordem aleatória, enquanto dois processos rodam os passos do timer em laço. Parados todos,
    dois ciclos do timer. Oráculo: o XML de 40 dias de cada reativado está no destino com os mesmos bytes; nenhum
    reativado foi esquecido. Em 7a7a4cb estas sementes perdem escritórios."""
    import os
    import subprocess
    import sys
    import time
    from pathlib import Path
    from test_spec01_suspensos import _arquivo_do_escritorio
    monkeypatch.setenv("RCLONE_CONFIG", str(tmp_path / "rclone.conf"))
    (tmp_path / "rclone.conf").touch()
    raiz, destino = tmp_path / "raiz", tmp_path / "drive"
    raiz.mkdir()
    destino.mkdir()
    orgs = [f"00000000-0000-4000-8000-{i:012x}" for i in range(1, 6)]
    notas = {org: _arquivo_do_escritorio(raiz, org, "nota.xml", dias=40) for org in orgs}
    suspensos.gravar(raiz, orgs, agora=datetime.now(timezone.utc) - timedelta(days=45))
    suspensos.gravar(raiz, orgs)
    exclusoes = raiz / "_diagnostico" / "drive-exclusoes.txt"
    robo = str(Path(drive_pdfs.__file__).resolve().parent)
    processos = [subprocess.Popen([sys.executable, "-c", _K_TIMER, robo, str(raiz), str(destino), str(exclusoes),
                                   str(semente * 10 + i)]) for i in range(2)]
    time.sleep(0.05)
    processos.append(subprocess.Popen([sys.executable, "-c", _K_ROBO, robo, str(raiz), json.dumps(orgs), str(semente)]))
    for p in processos:
        assert p.wait(timeout=240) == 0
    for _ in range(2):
        drive_pdfs.escrever_exclusoes_copia(raiz, exclusoes)
        drive_pdfs.copiar_reativados(raiz, str(destino), exclusoes)
    faltam = [org[-2:] for org, nota in notas.items()
              if not (destino / nota.relative_to(raiz)).is_file()
              or (destino / nota.relative_to(raiz)).read_bytes() != nota.read_bytes()]
    assert not faltam, f"reativados sem o guardado no destino: {faltam}; pendentes {suspensos.reativados_pendentes(raiz)}"
    assert suspensos.reativados_pendentes(raiz) == []


@pytest.mark.skipif(not __import__("pathlib").Path("/usr/bin/rclone").is_file(), reason="rclone indisponível")
def test_k03_falha_ao_refazer_as_exclusoes_antes_da_copia_impede_a_copia(tmp_path, monkeypatch):
    """K-03 / PO-78-28 (e2e25af). Mata o mutante P7 (passo novo com '-'): X é suspenso enquanto a cópia do reativado
    roda (depois do 1º --exclusoes-copia) e o passo que refaz as exclusões falha. A cópia periódica não pode rodar
    com as exclusões velhas, que ainda não excluem X. Semântica oneshot: falha sem '-' encerra a sequência."""
    from test_spec01_suspensos import _arquivo_do_escritorio
    from test_spec01_suspensos_rclone import _envelhecer_minutos, _linhas_da_unidade, _timer
    monkeypatch.setenv("RCLONE_CONFIG", str(tmp_path / "rclone.conf"))
    (tmp_path / "rclone.conf").touch()
    raiz, destino = tmp_path / "raiz", tmp_path / "drive"
    raiz.mkdir()
    destino.mkdir()
    X = "00000000-0000-4000-8000-0000000000c1"
    novo = _arquivo_do_escritorio(raiz, X, "novo.xml")
    suspensos.gravar(raiz, [])
    _envelhecer_minutos(raiz)
    exclusoes = raiz / "_diagnostico" / "drive-exclusoes.txt"
    passos_de_exclusao = 0
    falhou, rodados = False, []
    for diretiva, ignora, comando in _linhas_da_unidade():
        if falhou and diretiva != "ExecStopPost":
            continue
        codigo = 0
        if "--exclusoes-copia" in comando:
            passos_de_exclusao += 1
            if passos_de_exclusao == 1:
                drive_pdfs.escrever_exclusoes_copia(raiz, exclusoes)
                suspensos.gravar(raiz, [X])  # suspenso durante a cópia do reativado
            else:
                codigo = 1  # o passo que refaz as exclusões falha (disco, lista, trava)
        elif "--reativados" in comando:
            codigo = drive_pdfs.copiar_reativados(raiz, str(destino), exclusoes)
        elif "/usr/bin/rclone copy" in comando:
            _timer(raiz, destino, exclusoes)
        rodados.append(f"{diretiva}{'(-)' if ignora else ''}:{codigo}")
        if codigo and not ignora and diretiva != "ExecStopPost":
            falhou = True
    assert passos_de_exclusao == 2, f"a unidade deveria refazer as exclusões antes da cópia: {rodados}"
    assert not (destino / novo.relative_to(raiz)).exists(), f"cópia periódica rodou com exclusões velhas: {rodados}"


@pytest.mark.skipif(not __import__("pathlib").Path("/usr/bin/flock").is_file()
                    or not __import__("pathlib").Path("/usr/bin/rclone").is_file(), reason="flock/rclone indisponível")
@pytest.mark.parametrize("intervalo", range(5))
def test_po_78_28_confirmacao_entre_os_passos_reais_do_timer_nada_vai_depois(tmp_path, monkeypatch, intervalo):
    """PO-78-28 ("ou suspende tudo ou não suspende nada"), com processos reais: os passos da unidade rodam como no
    drive.sh (flock -w 60 + drive_pdfs.py / rclone), e o robô grava a lista e confirma num dos intervalos. Uma
    confirmação devolvida enquanto outro processo segura a trava da publicação é recusada ([]); depois de confirmar,
    nenhum passo envia nada do escritório."""
    import subprocess
    import sys
    from test_spec01_suspensos import _arquivo_do_escritorio
    from test_spec01_suspensos_rclone import _envelhecer_minutos
    monkeypatch.setenv("RCLONE_CONFIG", str(tmp_path / "rclone.conf"))
    (tmp_path / "rclone.conf").touch()
    raiz, destino = tmp_path / "raiz", tmp_path / "drive"
    raiz.mkdir()
    destino.mkdir()
    X = "00000000-0000-4000-8000-0000000000c1"
    arquivo = _arquivo_do_escritorio(raiz, X, "pendente.xml").relative_to(raiz)
    suspensos.gravar(raiz, [])
    _envelhecer_minutos(raiz)
    trava = str(raiz / "_diagnostico" / entrega_drive.TRAVA_PUBLICACAO)
    exclusoes = str(raiz / "_diagnostico" / "drive-exclusoes.txt")
    robo = str(__import__("pathlib").Path(drive_pdfs.__file__).resolve().parent)
    passos = {"exclusoes": [sys.executable, f"{robo}/drive_pdfs.py", "--exclusoes-copia", str(raiz), exclusoes],
              "reativados": [sys.executable, f"{robo}/drive_pdfs.py", "--reativados", str(raiz), str(destino), exclusoes,
                             str(tmp_path / "config.json")],
              "copia": ["/usr/bin/rclone", "copy", str(raiz), str(destino), "--immutable", "--checksum", "--no-traverse",
                        "--min-age", "2m", "--max-age", "35d", "--exclude", "_diagnostico/**", "--exclude", ".v2-*",
                        "--exclude-from", exclusoes]}
    ordem = ["exclusoes", "reativados", "exclusoes", "copia"]
    # uma cópia em curso (outro processo) segura a trava: o robô não confirma
    segura = subprocess.Popen(["/usr/bin/flock", trava, "sleep", "2"])
    __import__("time").sleep(0.3)
    Y = "00000000-0000-4000-8000-0000000000d1"  # outro escritório: X continua ativo (sem reativação a copiar)
    suspensos.gravar(raiz, [Y])
    assert suspensos.confirmar_efetivas(raiz, [Y]) == [], "confirmou com a trava da publicação ocupada"
    segura.wait()
    assert suspensos.reativados_pendentes(raiz) == []
    confirmado_em, envios = None, []
    for i, nome in enumerate(ordem + [None]):
        if i == intervalo:
            suspensos.gravar(raiz, [X, Y])
            assert suspensos.confirmar_efetivas(raiz, [X]) == [X]
            confirmado_em = i
        if nome is None:
            break
        antes = (destino / arquivo).is_file()
        subprocess.run(["/usr/bin/flock", "-w", "60", trava] + passos[nome], capture_output=True)
        if not antes and (destino / arquivo).is_file():
            envios.append(i)
    assert not [i for i in envios if i >= confirmado_em], f"enviado depois da confirmação: passos {envios}"
