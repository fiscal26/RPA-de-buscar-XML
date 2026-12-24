"""Refutação funcional (subagente C) da correção RV78 do commit c498048. Dados fictícios, sem rede.

Cada teste é um contraexemplo próprio, derivado dos invariantes do escritório (nunca conjunto misto/incompleto/duplicado,
nunca PDF ilegível ou de nota cancelada, aviso verdadeiro, nada auxiliar entregue, XML originais intactos, idempotência).
O docstring de cada teste diz o que acontece no c498048: DEFEITO (o teste falha) ou GUARDA (passa).
Reaproveita só os insumos sintéticos do módulo do revisor B; os oráculos são próprios.
"""
from __future__ import annotations

import io
import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

import arquivos
import pdf_fiscal
from armazenamento import abrir_empresa
from test_rv78_integridade import (BASE_NFE, COMP, CTX, EMPRESA, IE_EMPRESA, NOME, OUTRA, RAIZ_REPO, Renderizador,  # noqa: F401
                                   _avisos, _chave, _coerente, _esperado, _mes, _observado, _originais, _pasta_tipo, _pdf,
                                   _pdfs, _rodar, _snapshot, nfe_xml, pasta, quedas, raiz, render)
from util import cte, evento

ESTADO = arquivos.PASTA_ESTADO


def _tipo_estado(pasta, nome=NOME) -> Path:
    return _pasta_tipo(pasta, nome) / ESTADO


def _aviso_tipo(pasta, nome=NOME) -> str:
    arq = _pasta_tipo(pasta, nome) / arquivos.AVISO_DO_SISTEMA
    return arq.read_text(encoding="utf-8-sig") if arq.exists() else ""


# ------------------------------------------------------------------------------------------------ A. aviso verdadeiro
@pytest.mark.usefixtures("agrupado_nfe_atf_ligado")  # PO-78-23: ramo condicional
def test_A1_queda_ao_gravar_o_registro_nao_gera_falso_aviso_de_pdf_danificado(pasta, render, quedas):
    """DEFEITO esperado: a queda entre a troca da pasta de PDFs e a gravação do registro (RV78-02) deixa o registro ANTIGO
    com hash antigo e as partes NOVAS na pasta. Na retomada, a conferência por hash vê as partes novas como 'danificadas'
    e avisa o escritório (e a LotiVisse) que PDFs 'foram refeitos porque estavam danificados', o que é falso: nada estava
    danificado, o robô só caiu."""
    antigo, novo = [2, 3, 4], [1, 2, 3, 4]
    _rodar(pasta, antigo)
    q = quedas(registro=True)
    with pytest.raises(OSError):
        _rodar(pasta, novo)
    assert q.disparou
    q.desfazer()
    r = _rodar(pasta, novo)
    _coerente(pasta, [novo])
    assert r["pdf_refeitos"] == [], f"aviso falso ao escritório/LotiVisse: {r['pdf_refeitos']}"
    assert "danificados" not in _aviso_tipo(pasta), _aviso_tipo(pasta)


@pytest.mark.usefixtures("agrupado_nfe_atf_ligado")  # PO-78-23: ramo condicional
def test_A2_kill_real_apos_a_troca_antes_do_registro_nao_gera_falso_aviso(raiz, render, tmp_path):
    """DEFEITO esperado (mesmo mecanismo de A1, com SIGKILL real num subprocesso logo ANTES de gravar o registro)."""
    with abrir_empresa(raiz, CTX) as p:
        _rodar(p, [2, 3, 4])
    r = _filho(raiz, tmp_path, [1, 2, 3, 4], onde="registro")
    assert r.returncode == -signal.SIGKILL, r.stderr[-500:]
    with abrir_empresa(raiz, CTX) as p:
        _coerente(p, [[1, 2, 3, 4]], vazio_com_aviso=True)
        res = _rodar(p, [1, 2, 3, 4])
        _coerente(p, [[1, 2, 3, 4]])
        assert res["pdf_refeitos"] == [] and "danificados" not in _aviso_tipo(p), _aviso_tipo(p)


_FILHO = """
import os, signal, sys
from pathlib import Path
import drive_pdfs; drive_pdfs.AGRUPADO_NFE_ATF = True  # PO-78-23: ramo condicional no processo filho
import test_rv78_integridade as t
import test_rv78_refutacao as u
u.filho(Path(sys.argv[1]), [int(x) for x in sys.argv[2].split(',')], sys.argv[3])
"""


def filho(raiz: Path, numeros: list[int], onde: str):
    """Mata o processo (SIGKILL) num ponto da sequência de _conjunto_de_nfe."""
    pdf_fiscal.gerar = Renderizador()
    original_rename, original_replace = os.rename, os.replace

    def morrer():
        os.kill(os.getpid(), signal.SIGKILL)

    def rename(origem, destino, *a, **k):
        d, o = Path(destino), Path(origem)
        if onde == "entre_renomeacoes" and o.name == "PDF" and d.parent.name == "antigo":
            original_rename(origem, destino, *a, **k)  # a pasta entregue sai do lugar...
            morrer()                                   # ...e o processo morre antes de pôr a nova
        if onde == "apos_troca" and d.name == "PDF" and o.parent.name == "novo":
            original_rename(origem, destino, *a, **k)
            morrer()
        return original_rename(origem, destino, *a, **k)

    def replace(origem, destino, *a, **k):
        d = Path(destino)
        if onde == "antes_do_aviso" and d.name == arquivos.AVISO_DO_SISTEMA:
            morrer()
        if onde == "depois_do_aviso" and d.name == arquivos.AVISO_DO_SISTEMA:
            original_replace(origem, destino, *a, **k)
            morrer()
        if onde == "registro" and d.name == arquivos.CONJUNTO_PDF:
            morrer()
        return original_replace(origem, destino, *a, **k)

    os.rename, os.replace = rename, replace
    with abrir_empresa(raiz, CTX) as p:
        _rodar(p, numeros)


def _filho(raiz, tmp_path, numeros, onde):
    roteiro = tmp_path / f"filho_{onde}.py"
    roteiro.write_text(_FILHO, encoding="utf-8")
    env = {**os.environ, "PYTHONPATH": os.pathsep.join([str(RAIZ_REPO / "robo"), str(Path(__file__).parent)])}
    return subprocess.run([sys.executable, str(roteiro), str(raiz), ",".join(map(str, numeros)), onde], env=env,
                          cwd=tmp_path, capture_output=True, text=True, timeout=180)


@pytest.mark.usefixtures("agrupado_nfe_atf_ligado")  # PO-78-23: ramo condicional
@pytest.mark.parametrize("onde", ["entre_renomeacoes", "apos_troca", "antes_do_aviso", "depois_do_aviso", "registro"])
def test_A3_kill_em_cada_ponto_da_sequencia_estado_visivel_coerente_e_retomada_sem_falso_aviso(raiz, render, tmp_path, onde):
    """Cobre a linha de ataque (a) com SIGKILL real em cada ponto. Oráculo: (1) o visível nunca mistura/duplica/ilegível
    (pode estar vazio só se há aviso); (2) a retomada converge para o conjunto novo; (3) nenhum 'danificado' falso;
    (4) a nota tardia aparece uma vez; (5) uma terceira rodada não muda nenhum byte; (6) XML originais iguais.
    Pontos que falham no c498048 são DEFEITOS (ver relatório)."""
    antigo, novo = [2, 3, 4], [1, 2, 3, 4]
    with abrir_empresa(raiz, CTX) as p:
        _rodar(p, antigo)
        originais = _originais(p)
    r = _filho(raiz, tmp_path, novo, onde)
    assert r.returncode == -signal.SIGKILL, f"o gancho {onde} não disparou: rc={r.returncode} {r.stderr[-400:]}"
    with abrir_empresa(raiz, CTX) as p:
        if onde == "entre_renomeacoes":  # janela de milissegundos: a pasta entregue está em _diagnostico/antigo, sem PDF visível
            assert not _pdfs(p).exists() and (_tipo_estado(p) / "antigo" / "PDF").is_dir()
        else:
            _coerente(p, [antigo, novo], vazio_com_aviso=True)
        res = _rodar(p, novo)
        _coerente(p, [novo])
        assert res["pdf_refeitos"] == [], f"falso 'danificado' na retomada: {res['pdf_refeitos']}"
        assert "danificados" not in _aviso_tipo(p)
        assert _avisos(Path(p)).count(_chave(1)) == 1
        assert not list(Path(p).rglob(".v2-*")) and not (_tipo_estado(p) / "novo").exists() \
            and not (_tipo_estado(p) / "antigo").exists()
        foto = _snapshot(Path(p))
        _rodar(p, novo)
        assert _snapshot(Path(p)) == foto, "terceira rodada mudou bytes"
        assert all(_originais(p).get(n) == h for n, h in originais.items())


# ------------------------------------------------------------------------------------------------ B. cancelamento
def test_B1_cancelamento_com_falha_total_de_renderizacao_nao_deixa_danfe_de_nota_cancelada(pasta, render):
    """DEFEITO esperado: se a renderização falha por inteiro (biblioteca ausente/XML nenhum desenhável) quando chega o
    cancelamento da nota 3, o ramo 'not pdfs' preserva a cópia 'válida' ANTERIOR, que contém o DANFE da nota cancelada, e
    o aviso só fala das notas SEM PDF, nunca da cancelada que continua no PDF. Invariante: nunca PDF de nota cancelada."""
    _rodar(pasta, [1, 2, 3])
    render.falhar_todas = True
    _rodar(pasta, [1, 2, 3], cancelar=[3])
    obs, ruins = _observado(pasta)
    assert not ruins
    assert BASE_NFE + 3 not in obs or "cancel" in _avisos(Path(pasta)).lower(), \
        "o DANFE da nota 3 (cancelada) segue na entrega e nada avisa: " + str(sorted(obs))


# ------------------------------------------------------------------------------------------------ C. nada auxiliar entregue
def _instalar_registro_legado(pasta):
    """Reproduz o que a versão anterior (0c23f15) deixou: conjunto.json DENTRO de PDF/ e nada em _diagnostico."""
    estado = _tipo_estado(pasta) / arquivos.CONJUNTO_PDF
    dados = json.loads(estado.read_text(encoding="utf-8"))
    dados.pop("partes_sha256", None)
    dados.pop("refeitos", None)
    (_pdfs(pasta) / arquivos.CONJUNTO_PDF).write_text(json.dumps(dados), encoding="utf-8")
    estado.unlink()


@pytest.mark.usefixtures("agrupado_nfe_atf_ligado")  # PO-78-23: ramo condicional
def test_C1_registro_legado_em_pdf_nao_fica_na_entrega_apos_atualizar_o_conjunto(pasta, render, monkeypatch):
    """DEFEITO esperado: em pasta criada pela versão anterior, PDF/conjunto.json é cópia como 'arquivo alheio' na troca e
    continua sendo entregue ao Drive (RV78-08: registro interno não é entregável). Depois de uma troca completa, o
    registro novo mora em _diagnostico; o legado deveria ter sido retirado."""
    _rodar(pasta, [1, 2, 3])
    _instalar_registro_legado(pasta)
    # texto das partes: o renderizador sintético não imprime a chave; o legado sem hash cai em 'abre + chaves no texto'.
    # Para isolar o ponto, uma nota tardia força a troca completa (independe da conferência do registro legado).
    _rodar(pasta, [1, 2, 3, 4])
    entregue = sorted(p.name for p in _pdfs(pasta).iterdir())
    assert arquivos.CONJUNTO_PDF not in entregue, f"registro interno continua na entrega: {entregue}"


@pytest.mark.usefixtures("agrupado_nfe_atf_ligado")  # PO-78-23: ramo condicional
def test_C2_registro_legado_em_pdf_nao_fica_na_entrega_com_rodada_sem_novidade(tmp_path_factory, monkeypatch):
    """DEFEITO esperado: com DANFE real e registro legado (sem hash) íntegro, a rodada sem novidade cai em 'nada novo' e
    retorna sem migrar o registro nem retirar PDF/conjunto.json: o auxiliar legado fica entregue indefinidamente e a
    conferência por texto (lenta) se repete a cada rodada."""
    from xml_completo import nfe as nfe_real
    raiz = tmp_path_factory.mktemp("c2")
    alvo = arquivos.Alvo(IE_EMPRESA, EMPRESA, ["nfe_saida"])
    brutos = [(f"{n}.xml", nfe_real(numero=n, valor=10, itens=1)) for n in (1, 2)]
    with abrir_empresa(raiz, CTX) as p:
        arquivos.salvar_originais(brutos, p, alvo, "nfe_saida", COMP)
        _instalar_registro_legado(p)
        arquivos.salvar_originais(brutos, p, alvo, "nfe_saida", COMP)
        entregue = sorted(x.name for x in _pdfs(p).iterdir())
    assert arquivos.CONJUNTO_PDF not in entregue, f"registro interno legado continua entregue: {entregue}"


# ------------------------------------------------------------------------------------------------ D. caminho longo (Windows)
@pytest.mark.usefixtures("agrupado_nfe_atf_ligado")  # PO-78-23: ramo condicional
def test_D1_caminho_no_limite_da_reserva_com_total_grande_e_101_notas(tmp_path_factory, render):
    """GUARDA (estático convertido em teste): a empresa em caminho de exatamente 259-104 caracteres (o limite que
    validar_espaco_atf aceita) e a pasta do tipo com o maior total plausível: nenhum caminho do rascunho/antigo/
    temporário estoura LIMITE_CAMINHO (259)."""
    from armazenamento import LIMITE_CAMINHO, RESERVA_ARQUIVOS_ATF, _unidades_windows, validar_espaco_atf
    base = tmp_path_factory.mktemp("d1")
    with abrir_empresa(base, CTX) as p0:
        pass
    # alonga a raiz até a empresa caber por 1 caractere no limite aceito
    sobra = LIMITE_CAMINHO - RESERVA_ARQUIVOS_ATF - _unidades_windows(str(p0))
    assert sobra > 0
    raiz = base / ("r" * (sobra - 1))
    with abrir_empresa(raiz, CTX) as p:
        validar_espaco_atf(p)
        maior = {n: 9_000_000.0 for n in range(1, 102)}
        r = _rodar(p, list(range(1, 102)), valores=maior)
        assert r["pdfs"] == 3
        mais_longo = max(_unidades_windows(str(x)) for x in Path(p).rglob("*"))
        assert mais_longo <= LIMITE_CAMINHO, mais_longo
        # a troca (rascunho + antigo) passa pelo caminho mais longo: força uma segunda troca no mesmo limite
        _rodar(p, list(range(1, 103)), valores=maior)
        assert max(_unidades_windows(str(x)) for x in Path(p).rglob("*")) <= LIMITE_CAMINHO


def test_D2_o_pico_de_caminho_durante_a_troca_cabe_em_259(tmp_path_factory, render, monkeypatch):
    """Mede o MAIOR caminho (em unidades UTF-16) que o robô toca durante a troca, não só o que sobra no disco."""
    from armazenamento import LIMITE_CAMINHO, RESERVA_ARQUIVOS_ATF, _unidades_windows
    base = tmp_path_factory.mktemp("d2")
    with abrir_empresa(base, CTX) as p0:
        pass
    sobra = LIMITE_CAMINHO - RESERVA_ARQUIVOS_ATF - _unidades_windows(str(p0))
    raiz = base / ("r" * (sobra - 1))
    picos = []
    rename, replace = os.rename, os.replace
    monkeypatch.setattr(os, "rename", lambda a, b, *x, **k: (picos.append(max(_unidades_windows(str(a)), _unidades_windows(str(b)))),
                                                             rename(a, b, *x, **k))[1])
    monkeypatch.setattr(os, "replace", lambda a, b, *x, **k: (picos.append(max(_unidades_windows(str(a)), _unidades_windows(str(b)))),
                                                              replace(a, b, *x, **k))[1])
    with abrir_empresa(raiz, CTX) as p:
        maior = {n: 9_000_000.0 for n in range(1, 102)}
        _rodar(p, list(range(1, 102)), valores=maior)
        _rodar(p, list(range(1, 103)), valores=maior)
    assert picos and max(picos) <= LIMITE_CAMINHO, max(picos)


# ------------------------------------------------------------------------------------------------ E. conferência de XML (Codex) x PDF
def _brutos_diverge(numeros_limpos, chave_div=1):
    a, b = nfe_xml(chave_div, 10.0), nfe_xml(chave_div, 15.0)
    return [("a.xml", a), ("b.xml", b)] + [(f"{n}.xml", nfe_xml(n)) for n in numeros_limpos]


@pytest.mark.usefixtures("agrupado_nfe_atf_ligado")  # PO-78-23: ramo condicional
def test_E1_parte_danificada_e_divergencia_na_mesma_rodada_nao_leva_pdf_ilegivel_para_conferir_xml(pasta, render):
    """DEFEITO esperado: um lote do robô corrompido NÃO pode ficar na entrega (decisão da PO). Mas _isolar_partes_de_nfe
    copia as partes para 'Conferir XML/<mês>/<chave>/Lote N.pdf' sem verificar se abrem (esta pasta também é entregue)."""
    alvo = arquivos.Alvo(IE_EMPRESA, EMPRESA, ["nfe_saida"])
    brutos0 = [(f"{n}.xml", nfe_xml(n)) for n in (1, 2, 3)]
    arquivos.salvar_originais(brutos0, pasta, alvo, "nfe_saida", COMP)
    (_pdfs(pasta) / f"{NOME} - parte 1 de 1.pdf").write_bytes(b"")  # danificado
    arquivos.salvar_originais(_brutos_diverge([2, 3]), pasta, alvo, "nfe_saida", COMP)
    ruins = [p for p in (Path(pasta) / arquivos.PASTA_CONFERIR_XML).rglob("*.pdf") if p.stat().st_size == 0]
    assert not ruins, f"PDF vazio/danificado entregue em Conferir XML: {ruins}"


@pytest.mark.usefixtures("agrupado_nfe_atf_ligado")  # PO-78-23: ramo condicional
def test_E2_queda_entre_renomeacoes_seguida_de_divergencia_e_falha_de_renderizacao_nao_deixa_danfe_divergente(pasta, render):
    """DEFEITO esperado (borda): a pasta de PDFs está em _diagnostico/antigo (queda entre as renomeações). Na rodada
    seguinte chega uma divergência na nota 1 e a nota 3 falha na renderização. _registrar_divergencias roda ANTES da
    recuperação (que só ocorre dentro de _conjunto_de_nfe), não encontra PDF/, não isola nada; a recuperação devolve o
    conjunto antigo (com o DANFE da nota 1, agora divergente) e o ramo 'conflito and falhas' o mantém na entrega."""
    alvo = arquivos.Alvo(IE_EMPRESA, EMPRESA, ["nfe_saida"])
    arquivos.salvar_originais([(f"{n}.xml", nfe_xml(n)) for n in (1, 2, 3)], pasta, alvo, "nfe_saida", COMP)
    antiga = _tipo_estado(pasta) / "antigo"
    antiga.mkdir()
    _pdfs(pasta).rename(antiga / arquivos.PASTA_PDF)
    render.falhar = {3}
    arquivos.salvar_originais(_brutos_diverge([2, 3]), pasta, alvo, "nfe_saida", COMP)
    obs, ruins = _observado(pasta)
    assert not ruins and BASE_NFE + 1 not in obs, f"DANFE da chave divergente na entrega: {sorted(obs)}"


# ------------------------------------------------------------------------------------------------ F. CT-e
def test_F1_cte_antigo_sem_registro_com_dacte_real_nao_e_dado_como_danificado(tmp_path_factory):
    """GUARDA: PDF de CT-e deixado pela versão anterior (sem individuais.json) é conferido por 'abre + chave no texto';
    com DACTE REAL a chave está impressa, então nada é refeito nem avisado como danificado."""
    from xml_completo import cte as cte_real, chave as chave_real
    raiz = tmp_path_factory.mktemp("f1")
    xml = cte_real(numero=3)
    alvo = arquivos.Alvo("160987652", "11222333000181", ["cte_rem"])
    # o emitente do xml_completo é 11222333000181; o remetente 99888777000166 (IE 160123453)
    alvo = arquivos.Alvo(IE_EMPRESA, "99888777000166", ["cte_rem"])
    with abrir_empresa(raiz, CTX) as p:
        r = arquivos.salvar_originais([("c.xml", xml)], p, alvo, "cte_rem", COMP)
        tipo = arquivos._pasta_do_tipo(arquivos.pasta_da_competencia(p, COMP), "CT-e Remetente")
        assert r["notas"] == 1 and list((tipo / "PDF").glob("*.pdf")), r
        (tipo / ESTADO / arquivos.INDIVIDUAIS_PDF).unlink()  # como se viesse da versão anterior
        r = arquivos.salvar_originais([("c.xml", xml)], p, alvo, "cte_rem", COMP)
        assert r["pdf_refeitos"] == [] and r["pdf_pendente"] == []


# ------------------------------------------------------------------------------------------------ G. DANFE real, fronteiras, tempo
def _texto_partes(pdfs_dir: Path) -> dict[str, str]:
    import re
    from pypdf import PdfReader
    saida = {}
    for p in sorted(pdfs_dir.glob("*parte*.pdf")):
        leitor = PdfReader(str(p))
        saida[p.name] = re.sub(r"\s+", "", " ".join(pg.extract_text() or "" for pg in leitor.pages))
    return saida


@pytest.mark.usefixtures("agrupado_nfe_atf_ligado")  # PO-78-23: ramo condicional
@pytest.mark.parametrize("quantas, itens", [(49, 1), (50, 1), (51, 1), (100, 1), (101, 1), (50, 45)])
def test_G1_fronteiras_com_danfe_real_cada_parte_cita_so_as_suas_chaves(tmp_path_factory, quantas, itens):
    """GUARDA: DANFE REAL (pdf_fiscal), não sintético; (50, 45) = 50 notas de 45 itens (DANFE multipágina). Cada parte cita
    exatamente as chaves esperadas na ordem do registro, sem sobra nem duplicata; a repetição não renderiza de novo."""
    from xml_completo import chave as chave_real, nfe as nfe_real
    raiz = tmp_path_factory.mktemp("g1")
    alvo = arquivos.Alvo(IE_EMPRESA, EMPRESA, ["nfe_saida"])
    brutos = [(f"{n}.xml", nfe_real(numero=n, valor=10, itens=itens)) for n in range(1, quantas + 1)]
    with abrir_empresa(raiz, CTX) as p:
        t0 = time.time()
        r = arquivos.salvar_originais(brutos, p, alvo, "nfe_saida", COMP)
        gerar = time.time() - t0
        assert r["pdfs"] == -(-quantas // 50) and r["pdf_pendente"] == [] and r["pdf_refeitos"] == []
        textos = _texto_partes(_pdfs(p))
        todas = [chave_real("55", n) for n in range(1, quantas + 1)]
        achadas = []
        for nome, t in textos.items():
            ch_na_parte = [c for c in todas if c in t]
            assert len(ch_na_parte) <= 50, nome
            achadas += ch_na_parte
        assert sorted(achadas) == sorted(todas), "chave faltando ou duplicada entre as partes"
        t0 = time.time()
        r2 = arquivos.salvar_originais(brutos, p, alvo, "nfe_saida", COMP)
        repetir = time.time() - t0
        assert r2["pdfs"] == 0
        print(f"\n[G1] {quantas} notas x {itens} itens: gerar={gerar:.1f}s repetir={repetir:.2f}s")
        assert not list(Path(p).rglob(".v2-*"))


@pytest.mark.usefixtures("agrupado_nfe_atf_ligado")  # PO-78-23: ramo condicional
def test_G2_registro_legado_sem_hash_custa_extracao_de_texto_a_cada_rodada_e_nunca_migra(tmp_path_factory):
    """MEDIÇÃO + DEFEITO MENOR esperado: com registro legado (sem hash) o 'nada novo' não regrava o registro; assim a
    conferência por texto (PdfReader.extract_text de todas as páginas) se repete em TODAS as rodadas seguintes. Falha se a
    rodada sem novidade não migrar o registro para o formato com hash (para que a próxima seja só leitura+hash)."""
    from xml_completo import nfe as nfe_real
    raiz = tmp_path_factory.mktemp("g2")
    alvo = arquivos.Alvo(IE_EMPRESA, EMPRESA, ["nfe_saida"])
    brutos = [(f"{n}.xml", nfe_real(numero=n, valor=10, itens=1)) for n in range(1, 102)]
    with abrir_empresa(raiz, CTX) as p:
        arquivos.salvar_originais(brutos, p, alvo, "nfe_saida", COMP)
        t0 = time.time()
        arquivos.salvar_originais(brutos, p, alvo, "nfe_saida", COMP)
        com_hash = time.time() - t0
        _instalar_registro_legado(p)
        t0 = time.time()
        arquivos.salvar_originais(brutos, p, alvo, "nfe_saida", COMP)
        sem_hash = time.time() - t0
        t0 = time.time()
        arquivos.salvar_originais(brutos, p, alvo, "nfe_saida", COMP)
        sem_hash_2 = time.time() - t0
        print(f"\n[G2] 101 DANFE reais: rodada com hash={com_hash:.2f}s; 1a com registro legado={sem_hash:.2f}s; 2a={sem_hash_2:.2f}s")
        registro = _tipo_estado(p) / arquivos.CONJUNTO_PDF
        assert registro.exists() and "partes_sha256" in registro.read_text(encoding="utf-8"), \
            "o registro legado nunca é migrado para o formato com hash"


# ------------------------------------------------------------------------------------------------ H. arquivos alheios, concorrência
@pytest.mark.usefixtures("agrupado_nfe_atf_ligado")  # PO-78-23: ramo condicional
def test_H1_pdf_avulso_com_nome_de_chave_colocado_pelo_escritorio_em_PDF_nao_e_apagado_na_rodada_sem_novidade(pasta, render):
    """DEFEITO esperado (P3, política): o escritório salva em PDF/ o DANFE baixado da SEFAZ de OUTRA nota (nome =
    chave, 44 dígitos). Na rodada sem novidade o robô chama _apagar_avulsos(pasta, set()) e apaga QUALQUER <44 dígitos>.pdf,
    não só os das notas do conjunto (o código antigo só apagava os avulsos das chaves do conjunto)."""
    _rodar(pasta, [1, 2, 3])
    alheio = _pdfs(pasta) / ("2526" + "1" * 40 + ".pdf")
    alheio.write_bytes(_pdf(555))
    _rodar(pasta, [1, 2, 3])
    assert alheio.exists(), "arquivo do escritório apagado pelo robô"


@pytest.mark.xfail(strict=True, reason="a camada de armazenamento recusa link simbólico dentro da pasta da empresa (regra de segurança anterior ao PR); afrouxá-la aguarda decisão da PO (PO-78-P4)")
def test_H2_link_simbolico_em_PDF_nao_impede_para_sempre_a_atualizacao_do_conjunto(pasta, render, tmp_path):
    """DEFEITO esperado (P3): um link simbólico (ou qualquer entrada que não seja arquivo/diretório comum) em PDF/ faz
    _trocar_pasta levantar IdentidadeArmazenamentoInvalida em TODA rodada: o conjunto nunca mais é atualizado e a rodada
    do tipo acusa erro. Antes da correção, o alheio era ignorado."""
    _rodar(pasta, [1, 2])
    alvo = tmp_path / "fora.txt"
    alvo.write_text("x", encoding="utf-8")
    (_pdfs(pasta) / "atalho.txt").symlink_to(alvo)
    _rodar(pasta, [1, 2, 3])
    _coerente(pasta, [[1, 2, 3]])


@pytest.mark.usefixtures("agrupado_nfe_atf_ligado")  # PO-78-23: ramo condicional
@pytest.mark.parametrize("quem", ["a_ocupa", "dois_simultaneos"])
def test_H3_duas_execucoes_na_mesma_empresa_nao_misturam_conjuntos(raiz, render, tmp_path, quem):
    """Linha (b): a trava exclusiva da empresa (abrir_empresa, LOCK_NB) serializa os escritores: o segundo falha rápido com
    ArmazenamentoOcupado em vez de escrever. Oráculo: o estado final é um conjunto coerente, sem resíduo."""
    roteiro = tmp_path / "par.py"
    roteiro.write_text(
        "import sys, time\nfrom pathlib import Path\nimport pdf_fiscal\n"
        "import drive_pdfs; drive_pdfs.AGRUPADO_NFE_ATF = True  # PO-78-23: ramo condicional no processo filho\n"
        "import test_rv78_integridade as t\n"
        "from armazenamento import abrir_empresa, ArmazenamentoOcupado\n"
        "r = t.Renderizador(); orig = r.__call__\n"
        "class Lento(t.Renderizador):\n"
        "    def __call__(self, xml, modelo=None, rodape=''):\n"
        "        time.sleep(0.05); return super().__call__(xml, modelo, rodape)\n"
        "pdf_fiscal.gerar = Lento()\n"
        "try:\n"
        "    with abrir_empresa(Path(sys.argv[1]), t.CTX) as p:\n"
        "        t._rodar(p, [int(x) for x in sys.argv[2].split(',')])\n"
        "    print('ok')\n"
        "except ArmazenamentoOcupado:\n    print('ocupado')\n", encoding="utf-8")
    env = {**os.environ, "PYTHONPATH": os.pathsep.join([str(RAIZ_REPO / "robo"), str(Path(__file__).parent)])}
    novo = ",".join(map(str, range(1, 62)))
    procs = [subprocess.Popen([sys.executable, str(roteiro), str(raiz), lista], env=env, cwd=tmp_path, stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, text=True)
             for lista in (novo, ",".join(map(str, range(2, 62))))]
    saidas = [p.communicate(timeout=120) for p in procs]
    assert all(p.returncode == 0 for p in procs), saidas
    with abrir_empresa(raiz, CTX) as p:
        obs, ruins = _observado(p)
        assert not ruins
        assert obs in (_esperado(range(1, 62)), _esperado(range(2, 62))), "conjunto misto depois de duas execuções simultâneas"
        assert not list(Path(p).rglob(".v2-*"))


# ------------------------------------------------------------------------------------------------ E (cont.) divergência combinada
@pytest.mark.usefixtures("agrupado_nfe_atf_ligado")  # PO-78-23: ramo condicional
def test_E3_divergencia_tardia_e_cancelamento_juntos_convergem_e_sao_idempotentes(pasta, render):
    """GUARDA: conjunto [1..5]; depois a chave 1 diverge (2 XML), a 2 é cancelada e chega a 6. Entrega = {3,4,5,6}; a 1 só
    em Conferir XML; aviso cita a 6 uma vez e não cita 1/2; a repetição não muda um byte nem renderiza."""
    alvo = arquivos.Alvo(IE_EMPRESA, EMPRESA, ["nfe_saida"])
    arquivos.salvar_originais([(f"{n}.xml", nfe_xml(n)) for n in range(1, 6)], pasta, alvo, "nfe_saida", COMP)
    brutos = _brutos_diverge([2, 3, 4, 5, 6]) + [("c2.xml", evento(EMPRESA, _chave(2)))]
    r = arquivos.salvar_originais(brutos, pasta, alvo, "nfe_saida", COMP)
    obs, ruins = _observado(pasta)
    assert not ruins and obs == _esperado([3, 4, 5, 6]), sorted(obs)
    assert r["conferencia_xml"]["quantidade"] == 1 and not r["conferencia_xml"].get("pdf_incompleto")
    assert _avisos(Path(pasta)).count(_chave(6)) == 1 and _chave(2) not in _aviso_tipo(pasta)
    foto = _snapshot(Path(pasta))
    render.chamadas.clear()
    arquivos.salvar_originais(brutos, pasta, alvo, "nfe_saida", COMP)
    assert _snapshot(Path(pasta)) == foto and render.chamadas == []


@pytest.mark.usefixtures("agrupado_nfe_atf_ligado")  # PO-78-23: ramo condicional
def test_E4_falha_total_de_renderizacao_durante_divergencia_nao_deixa_danfe_divergente_nem_mistura(pasta, render):
    """GUARDA: conjunto [1,2,3] íntegro; chega divergência na 1 e a renderização cai por inteiro. A 1 não pode ficar na
    entrega (o isolamento a retira antes) e o resultado informa PDF incompleto."""
    alvo = arquivos.Alvo(IE_EMPRESA, EMPRESA, ["nfe_saida"])
    arquivos.salvar_originais([(f"{n}.xml", nfe_xml(n)) for n in (1, 2, 3)], pasta, alvo, "nfe_saida", COMP)
    render.falhar_todas = True
    r = arquivos.salvar_originais(_brutos_diverge([2, 3]), pasta, alvo, "nfe_saida", COMP)
    obs, ruins = _observado(pasta)
    assert not ruins and BASE_NFE + 1 not in obs
    assert r["conferencia_xml"]["pdf_incompleto"]


# ------------------------------------------------------------------------------------------------ I. resultado da rodada (consumidor do portal)
@pytest.mark.usefixtures("agrupado_nfe_atf_ligado")  # PO-78-23: ramo condicional
def test_I1_resultado_da_rodada_com_pdf_pendente_e_refeito_e_serializavel_e_consistente(tmp_path_factory, monkeypatch):
    from test_rv78_integridade import _lote, _rodada
    r = Renderizador()
    monkeypatch.setattr(pdf_fiscal, "gerar", r)
    raiz = tmp_path_factory.mktemp("i1")
    res, empresa = _rodada(raiz, _lote(*(nfe_xml(n) for n in (1, 2))))
    assert res.status == "concluido" and "pdf" not in res.detalhes["nfe_saida"]
    assert res.detalhes["nfe_saida"]["competencia"] == COMP
    r.falhar_todas = True
    res, _ = _rodada(raiz, _lote(*(nfe_xml(n) for n in (1, 2, 3))))
    d = res.detalhes["nfe_saida"]
    json.dumps(res.detalhes)  # vai para o portal
    assert d["pdf"]["pendentes"] == 1 and d["competencia"] == COMP
    assert "PDF de 1 nota" in res.mensagem
    # sem alteração: a pendência continua informada (não some só porque a rodada se repetiu)
    res2, _ = _rodada(raiz, _lote(*(nfe_xml(n) for n in (1, 2, 3))))
    assert res2.detalhes["nfe_saida"]["pdf"]["pendentes"] == 1, res2.detalhes
    r.falhar_todas = False
    res3, _ = _rodada(raiz, _lote(*(nfe_xml(n) for n in (1, 2, 3))))
    assert "pdf" not in res3.detalhes["nfe_saida"] and "PDF" not in res3.mensagem, (res3.mensagem, res3.detalhes)
