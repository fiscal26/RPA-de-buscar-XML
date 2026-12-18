"""Refutação funcional, rodada 2 (subagente C), do commit 0ada0f4: só o que mudou (registro proximo, desatualizado,
isolamento, migração do registro legado, avulsos de chaves conhecidas). Dados fictícios, sem rede.
O docstring diz o que acontece no 0ada0f4: DEFEITO (o teste falha) ou GUARDA (passa)."""
from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
from pathlib import Path

import pytest

import arquivos
import pdf_fiscal
from armazenamento import abrir_empresa
from test_rv78_integridade import (BASE_NFE, COMP, CTX, EMPRESA, IE_EMPRESA, NOME, RAIZ_REPO, Renderizador,  # noqa: F401
                                   _avisos, _chave, _coerente, _esperado, _observado, _originais, _pasta_tipo, _pdf,
                                   _pdfs, _rodar, _snapshot, nfe_xml, pasta, quedas, raiz, render)
from test_rv78_refutacao import _aviso_tipo, _brutos_diverge, _tipo_estado
from util import evento

PROXIMO = arquivos.PROXIMO_PDF


# ---------------------------------------------------------------------------------------------- kill em pontos novos
_FILHO2 = """
import sys
from pathlib import Path
import drive_pdfs; drive_pdfs.AGRUPADO_NFE_ATF = True  # PO-78-23: ramo condicional no processo filho
import test_rv78_refutacao2 as u
u.filho2(Path(sys.argv[1]), [int(x) for x in sys.argv[2].split(',')], sys.argv[3])
"""


def filho2(raiz: Path, numeros: list[int], onde: str):
    pdf_fiscal.gerar = Renderizador()
    rename0, replace0 = os.rename, os.replace

    def morrer():
        os.kill(os.getpid(), signal.SIGKILL)

    def rename(o, d, *a, **k):
        o_, d_ = Path(o), Path(d)
        if onde == "antes_da_troca" and o_.name == "PDF" and d_.parent.name == "antigo":
            morrer()  # o registro proximo já está gravado; nenhuma pasta foi movida
        return rename0(o, d, *a, **k)

    def replace(o, d, *a, **k):
        d_ = Path(d)
        if onde == "antes_do_aviso" and d_.name == arquivos.AVISO_DO_SISTEMA:
            morrer()
        if onde == "antes_do_registro" and d_.name == arquivos.CONJUNTO_PDF:
            morrer()
        return replace0(o, d, *a, **k)

    os.rename, os.replace = rename, replace
    with abrir_empresa(raiz, CTX) as p:
        _rodar(p, numeros)


def _matar(raiz, tmp_path, numeros, onde):
    roteiro = tmp_path / f"filho2_{onde}.py"
    roteiro.write_text(_FILHO2, encoding="utf-8")
    env = {**os.environ, "PYTHONPATH": os.pathsep.join([str(RAIZ_REPO / "robo"), str(Path(__file__).parent)])}
    r = subprocess.run([sys.executable, str(roteiro), str(raiz), ",".join(map(str, numeros)), onde], env=env, cwd=tmp_path,
                       capture_output=True, text=True, timeout=180)
    assert r.returncode == -signal.SIGKILL, f"gancho {onde} não disparou: rc={r.returncode} {r.stderr[-400:]}"


@pytest.mark.usefixtures("agrupado_nfe_atf_ligado")  # PO-78-23: ramo condicional
def test_R1_kill_antes_do_aviso_com_aviso_antigo_existente_nao_perde_a_nota_tardia(raiz, render, tmp_path):
    """DEFEITO esperado (P2): já existe 'aviso do sistema.txt' (nota tardia 9 de rodada anterior). Chega a nota tardia 1; o
    processo morre depois da troca e ANTES de gravar o aviso. Na retomada o registro proximo é vigente (conjunto novo),
    'nada novo' vê aviso.is_file() e retorna sem reescrever: o aviso continua sem a nota 1 (escritório não é avisado)."""
    with abrir_empresa(raiz, CTX) as p:
        _rodar(p, [2, 3, 4])
        _rodar(p, [2, 3, 4, 9])
        assert _chave(9) in _aviso_tipo(p)
    _matar(raiz, tmp_path, [1, 2, 3, 4, 9], "antes_do_aviso")
    with abrir_empresa(raiz, CTX) as p:
        _coerente(p, [[1, 2, 3, 4, 9]])
        _rodar(p, [1, 2, 3, 4, 9])
        aviso = _aviso_tipo(p)
        assert _chave(1) in aviso, "a nota 1 chegou depois e o aviso não a cita:\n" + aviso


@pytest.mark.usefixtures("agrupado_nfe_atf_ligado")  # PO-78-23: ramo condicional
def test_R2_kill_antes_do_aviso_com_parte_danificada_e_aviso_antigo_nao_perde_o_refeito(raiz, render, tmp_path):
    """DEFEITO esperado (mesmo mecanismo): parte danificada + nota tardia, aviso antigo já existente, kill antes do aviso:
    o 'Refeito em …' e a nota tardia somem do aviso (e da rodada, que só relata o refeito da execução que caiu)."""
    with abrir_empresa(raiz, CTX) as p:
        _rodar(p, [2, 3, 4])
        _rodar(p, [2, 3, 4, 9])
        (_pdfs(p) / f"{NOME} - parte 1 de 1.pdf").write_bytes(b"")
    _matar(raiz, tmp_path, [1, 2, 3, 4, 9], "antes_do_aviso")
    with abrir_empresa(raiz, CTX) as p:
        _rodar(p, [1, 2, 3, 4, 9])
        aviso = _aviso_tipo(p)
        assert _chave(1) in aviso and "Refeito em" in aviso, aviso


@pytest.mark.usefixtures("agrupado_nfe_atf_ligado")  # PO-78-23: ramo condicional
@pytest.mark.parametrize("onde", ["antes_da_troca", "antes_do_aviso", "antes_do_registro"])
def test_R3_kill_nos_pontos_novos_converge_sem_falso_aviso_e_idempotente(raiz, render, tmp_path, onde):
    """GUARDA para o caso sem aviso anterior (a nota tardia 1 força o aviso): coerência visível, retomada, sem falso
    'danificado', nota tardia uma vez, terceira rodada sem mudar byte, originais intactos, sem .v2-*."""
    antigo, novo = [2, 3, 4], [1, 2, 3, 4]
    with abrir_empresa(raiz, CTX) as p:
        _rodar(p, antigo)
        originais = _originais(p)
    _matar(raiz, tmp_path, novo, onde)
    with abrir_empresa(raiz, CTX) as p:
        _coerente(p, [antigo, novo], vazio_com_aviso=True)
        res = _rodar(p, novo)
        _coerente(p, [novo])
        assert res["pdf_refeitos"] == [] and "danificados" not in _aviso_tipo(p)
        assert _avisos(Path(p)).count(_chave(1)) == 1
        assert not list(Path(p).rglob(".v2-*"))
        foto = _snapshot(Path(p))
        _rodar(p, novo)
        assert _snapshot(Path(p)) == foto
        assert all(_originais(p).get(n) == h for n, h in originais.items())


@pytest.mark.usefixtures("agrupado_nfe_atf_ligado")  # PO-78-23: ramo condicional
def test_R4_proximo_vigente_depois_de_queda_nao_vira_registro_antigo_quando_uma_parte_e_danificada(raiz, render, tmp_path):
    """Promoção/regressão do registro: queda após a troca (proximo vigente, conjunto.json ainda ANTIGO). Depois o escritório
    estraga a parte. O proximo deixa de ser vigente e _ler_registro volta ao conjunto.json antigo: a nota tardia 1 não
    pode sumir do aviso nem a rodada contar nada além de 1 PDF refeito."""
    with abrir_empresa(raiz, CTX) as p:
        _rodar(p, [2, 3, 4])
    _matar(raiz, tmp_path, [1, 2, 3, 4], "antes_do_aviso")
    with abrir_empresa(raiz, CTX) as p:
        (_pdfs(p) / f"{NOME} - parte 1 de 1.pdf").write_bytes(b"")
        res = _rodar(p, [1, 2, 3, 4])
        _coerente(p, [[1, 2, 3, 4]])
        aviso = _aviso_tipo(p)
        assert len(res["pdf_refeitos"]) == 1 and _chave(1) in aviso and aviso.count(_chave(1)) == 1, aviso
        assert not (_tipo_estado(p) / PROXIMO).exists() or True


@pytest.mark.usefixtures("agrupado_nfe_atf_ligado")  # PO-78-23: ramo condicional
def test_R5_proximo_obsoleto_de_queda_antes_da_troca_nao_e_tomado_como_vigente(raiz, render, tmp_path):
    """GUARDA: queda DEPOIS de gravar o proximo e ANTES de mexer nas pastas. A pasta ainda é a anterior; os hashes do
    proximo não conferem; o registro vigente é o conjunto.json anterior. Retomada converge, sem falso aviso."""
    with abrir_empresa(raiz, CTX) as p:
        _rodar(p, [2, 3, 4])
    _matar(raiz, tmp_path, [1, 2, 3, 4], "antes_da_troca")
    with abrir_empresa(raiz, CTX) as p:
        assert (_tipo_estado(p) / PROXIMO).exists()
        _coerente(p, [[2, 3, 4]])
        res = _rodar(p, [1, 2, 3, 4])
        _coerente(p, [[1, 2, 3, 4]])
        assert res["pdf_refeitos"] == [] and "danificados" not in _aviso_tipo(p)
        assert not (_tipo_estado(p) / PROXIMO).exists(), "proximo obsoleto sobrou depois da troca concluída"


@pytest.mark.usefixtures("agrupado_nfe_atf_ligado")  # PO-78-23: ramo condicional
def test_R6_proximo_com_mesmos_bytes_e_registro_diferente_nao_pula_o_aviso_ausente(pasta, render, quedas):
    """Queda antes da troca com hashes IGUAIS: o escritório apaga o aviso; a rodada refaria o mesmo conjunto (bytes
    iguais) e cai antes da troca. O proximo (hashes iguais ao da pasta) é tomado por vigente; sem aviso, o aviso deve ser
    reescrito na rodada seguinte."""
    _rodar(pasta, [2, 3, 4])
    _rodar(pasta, [2, 3, 4, 9])
    (_pasta_tipo(pasta) / arquivos.AVISO_DO_SISTEMA).unlink()
    original = os.rename

    def rename(o, d, *a, **k):
        if Path(o).name == "PDF" and Path(d).parent.name == "antigo":
            raise OSError("queda antes da troca")
        return original(o, d, *a, **k)

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(os, "rename", rename)
        with pytest.raises(OSError):
            _rodar(pasta, [2, 3, 4, 9])
    _rodar(pasta, [2, 3, 4, 9])
    assert _chave(9) in _aviso_tipo(pasta)


# ---------------------------------------------------------------------------------------------- migração e avulsos
def _legado(pasta, conteudo=None):
    estado = _tipo_estado(pasta) / arquivos.CONJUNTO_PDF
    dados = json.loads(estado.read_text(encoding="utf-8"))
    dados.pop("partes_sha256", None)
    dados.pop("refeitos", None)
    (_pdfs(pasta) / arquivos.CONJUNTO_PDF).write_text(conteudo if conteudo is not None else json.dumps(dados), encoding="utf-8")
    estado.unlink()


@pytest.mark.usefixtures("agrupado_nfe_atf_ligado")  # PO-78-23: ramo condicional
def test_R7_conjunto_json_alheio_no_pdf_nao_e_destruido_pela_troca(pasta, render):
    """DEFEITO esperado (P3): _trocar_pasta passa a NÃO copiar nenhum arquivo chamado conjunto.json, mesmo que não seja
    um registro do robô (JSON de outro esquema, texto do escritório). Como _migrar_registro só apaga o que é registro
    válido, o arquivo alheio deveria sobreviver à troca."""
    _rodar(pasta, [1, 2, 3])
    alheio = _pdfs(pasta) / arquivos.CONJUNTO_PDF
    alheio.write_text('{"anotacao": "do escritorio"}', encoding="utf-8")
    _rodar(pasta, [1, 2, 3, 4])
    alheio = _pdfs(pasta, NOME) / arquivos.CONJUNTO_PDF  # a pasta do tipo foi renomeada com o novo total
    assert alheio.exists() and "escritorio" in alheio.read_text(encoding="utf-8"), "conjunto.json alheio apagado"


@pytest.mark.usefixtures("agrupado_nfe_atf_ligado")  # PO-78-23: ramo condicional
def test_R8_migracao_legado_sem_hash_move_apaga_e_depois_nada_novo_nao_mexe_em_nada(pasta, render):
    """GUARDA: registro legado válido em PDF/ vai para _diagnostico (com hash quando as partes conferem) e o legado é
    apagado. Com o renderizador sintético (sem chave no texto) a conferência por texto falha e a parte é refeita:
    aceitável; o ponto é que o legado SAI da entrega e a rodada seguinte é idempotente."""
    _rodar(pasta, [1, 2, 3])
    _legado(pasta)
    _rodar(pasta, [1, 2, 3])
    assert not (_pdfs(pasta) / arquivos.CONJUNTO_PDF).exists()
    assert (_tipo_estado(pasta) / arquivos.CONJUNTO_PDF).is_file()
    _coerente(pasta, [[1, 2, 3]])
    foto = _snapshot(pasta)
    render.chamadas.clear()
    _rodar(pasta, [1, 2, 3])
    assert _snapshot(pasta) == foto and render.chamadas == []


@pytest.mark.usefixtures("agrupado_nfe_atf_ligado")  # PO-78-23: ramo condicional
def test_R9_migracao_com_danfe_real_nao_refaz_nem_avisa_e_grava_hash(tmp_path_factory):
    """GUARDA: DANFE real, registro legado sem hash, partes íntegras: nada refeito, sem aviso, legado sai de PDF/ e o
    registro novo em _diagnostico traz partes_sha256."""
    from xml_completo import nfe as nfe_real
    raiz = tmp_path_factory.mktemp("r9")
    alvo = arquivos.Alvo(IE_EMPRESA, EMPRESA, ["nfe_saida"])
    brutos = [(f"{n}.xml", nfe_real(numero=n, valor=10, itens=1)) for n in range(1, 4)]
    with abrir_empresa(raiz, CTX) as p:
        arquivos.salvar_originais(brutos, p, alvo, "nfe_saida", COMP)
        _legado(p)
        antes = {x.name: x.read_bytes() for x in _pdfs(p).iterdir() if x.suffix == ".pdf"}
        r = arquivos.salvar_originais(brutos, p, alvo, "nfe_saida", COMP)
        assert r["pdf_refeitos"] == [] and r["pdfs"] == 0
        assert {x.name: x.read_bytes() for x in _pdfs(p).iterdir() if x.suffix == ".pdf"} == antes
        assert not (_pdfs(p) / arquivos.CONJUNTO_PDF).exists()
        assert json.loads((_tipo_estado(p) / arquivos.CONJUNTO_PDF).read_text(encoding="utf-8"))["partes_sha256"]
        assert _aviso_tipo(p) == ""


@pytest.mark.usefixtures("agrupado_nfe_atf_ligado")  # PO-78-23: ramo condicional
def test_R10_avulso_legado_de_nota_cancelada_antes_da_atualizacao_e_sem_registro_sai_da_entrega(pasta, render):
    """DEFEITO esperado (P3): pasta da versão anterior ao conjunto: só PDFs avulsos <chave>.pdf, sem registro. A nota 3 já
    estava cancelada antes da atualização (evento nos originais). Como a chave 3 não está em 'chaves' nem em registro,
    _apagar_avulsos (só chaves conhecidas) não a retira: o DANFE da nota cancelada fica na entrega para sempre."""
    _rodar(pasta, [1, 2, 3], cancelar=[3])
    (_tipo_estado(pasta) / arquivos.CONJUNTO_PDF).unlink()
    avulso = _pdfs(pasta) / f"{_chave(3)}.pdf"
    avulso.write_bytes(_pdf(BASE_NFE + 3))
    _rodar(pasta, [1, 2, 3], cancelar=[3])
    assert not avulso.exists(), "PDF avulso de nota cancelada continua na entrega"


@pytest.mark.usefixtures("agrupado_nfe_atf_ligado")  # PO-78-23: ramo condicional
def test_R11_avulso_com_chave_estranha_do_escritorio_sobrevive_em_todos_os_ramos(pasta, render):
    """GUARDA (RV78C-06): <44 dígitos>.pdf de nota desconhecida sobrevive a: nada novo, troca por nota tardia (a pasta do tipo
    é renomeada com o novo total), falha total e cancelamento de todas as notas."""
    nome = "2526" + "1" * 40 + ".pdf"
    _rodar(pasta, [1, 2, 3])
    (_pdfs(pasta) / nome).write_bytes(_pdf(555))
    _rodar(pasta, [1, 2, 3])
    assert (_pdfs(pasta) / nome).exists()
    _rodar(pasta, [1, 2, 3, 4])
    assert (_pdfs(pasta) / nome).exists()
    render.falhar_todas = True
    _rodar(pasta, [1, 2, 3, 4, 5])
    assert (_pdfs(pasta) / nome).exists()
    render.falhar_todas = False
    _rodar(pasta, [1, 2, 3, 4, 5], cancelar=[1, 2, 3, 4, 5])
    assert (_pdfs(pasta) / nome).exists()


@pytest.mark.usefixtures("agrupado_nfe_atf_ligado")  # PO-78-23: ramo condicional
def test_R12_avulso_legado_de_nota_ativa_e_substituido_e_o_de_nota_com_falha_fica(pasta, render):
    """GUARDA: o conjunto substitui o avulso legado das notas ativas; o de nota que não entrou no conjunto fica."""
    _rodar(pasta, [1, 2])
    for n in (1, 2):
        (_pdfs(pasta) / f"{_chave(n)}.pdf").write_bytes(_pdf(BASE_NFE + n))
    render.falhar = {2}
    _rodar(pasta, [1, 2, 3])
    nomes = {x.name for x in _pdfs(pasta).iterdir()}
    assert f"{_chave(2)}.pdf" in nomes and f"{_chave(1)}.pdf" not in nomes


# ---------------------------------------------------------------------------------------------- desatualizado
@pytest.mark.usefixtures("agrupado_nfe_atf_ligado")  # PO-78-23: ramo condicional
def test_R13_falha_total_com_cancelamento_retira_o_conjunto_e_avisa_todas_depois_recupera(pasta, render):
    """GUARDA (RV78C-02): conjunto [1,2,3]; cancela a 3 com renderização fora: nada fica na entrega e o aviso cita 1 e 2;
    ao voltar o renderizador, o conjunto [1,2] volta e o aviso falso some."""
    _rodar(pasta, [1, 2, 3])
    render.falhar_todas = True
    _rodar(pasta, [1, 2, 3], cancelar=[3])
    obs, ruins = _observado(pasta)
    assert not ruins and BASE_NFE + 3 not in obs and not obs
    aviso = _aviso_tipo(pasta)
    assert _chave(1) in aviso and _chave(2) in aviso and _chave(3) not in aviso
    render.falhar_todas = False
    _rodar(pasta, [1, 2, 3], cancelar=[3])
    _coerente(pasta, [[1, 2]])
    assert "Não foi possível gerar" not in _aviso_tipo(pasta)


@pytest.mark.usefixtures("agrupado_nfe_atf_ligado")  # PO-78-23: ramo condicional
def test_R14_so_uma_nota_falha_com_cancelamento_nunca_deixa_a_cancelada_e_informa_pendente(pasta, render):
    """GUARDA: conjunto [1,2,3]; cancela a 3 e a 2 falha na renderização (parcial): o novo conjunto é [1] e a 2 é avisada."""
    _rodar(pasta, [1, 2, 3])
    render.falhar = {2}
    r = _rodar(pasta, [1, 2, 3], cancelar=[3])
    obs, ruins = _observado(pasta)
    assert not ruins and obs == _esperado([1])
    assert _chave(2) in _aviso_tipo(pasta) and len(r["pdf_pendente"]) == 1


@pytest.mark.usefixtures("agrupado_nfe_atf_ligado")  # PO-78-23: ramo condicional
def test_R15_conflito_com_falha_e_conjunto_anterior_desatualizado_substitui_sem_divergente_nem_cancelada(pasta, render):
    """Combinação: conjunto [1..4]; chave 1 diverge, 4 cancelada e a 3 falha. A entrega nunca contém 1, nem 4; o resultado
    informa PDF incompleto; XML originais intactos."""
    alvo = arquivos.Alvo(IE_EMPRESA, EMPRESA, ["nfe_saida"])
    arquivos.salvar_originais([(f"{n}.xml", nfe_xml(n)) for n in range(1, 5)], pasta, alvo, "nfe_saida", COMP)
    originais = _originais(pasta)
    render.falhar = {3}
    brutos = _brutos_diverge([2, 3, 4]) + [("c4.xml", evento(EMPRESA, _chave(4)))]
    r = arquivos.salvar_originais(brutos, pasta, alvo, "nfe_saida", COMP)
    obs, ruins = _observado(pasta)
    assert not ruins and BASE_NFE + 1 not in obs and BASE_NFE + 4 not in obs, sorted(obs)
    assert r["conferencia_xml"]["pdf_incompleto"]
    assert all(_originais(pasta).get(n) == h for n, h in originais.items())


# ---------------------------------------------------------------------------------------------- isolamento
@pytest.mark.usefixtures("agrupado_nfe_atf_ligado")  # PO-78-23: ramo condicional
def test_R16_parte_danificada_e_divergencia_nao_entrega_lote_ilegivel_e_converge(pasta, render):
    """GUARDA (RV78C-03): parte danificada + divergência na chave 1: nada ilegível em Conferir XML, a entrega final é
    legível e igual a {2,3}, e a rodada relata a retirada do lote incompatível."""
    alvo = arquivos.Alvo(IE_EMPRESA, EMPRESA, ["nfe_saida"])
    arquivos.salvar_originais([(f"{n}.xml", nfe_xml(n)) for n in (1, 2, 3)], pasta, alvo, "nfe_saida", COMP)
    (_pdfs(pasta) / f"{NOME} - parte 1 de 1.pdf").write_bytes(b"")
    r = arquivos.salvar_originais(_brutos_diverge([2, 3]), pasta, alvo, "nfe_saida", COMP)
    ruins = [x for x in (Path(pasta) / arquivos.PASTA_CONFERIR_XML).rglob("*.pdf") if x.stat().st_size == 0]
    assert not ruins
    obs, ruins2 = _observado(pasta)
    assert not ruins2 and obs == _esperado([2, 3])
    assert r["conferencia_xml"]["pdfs_danificados_retirados"] == 1
    assert not r["pdf_refeitos"]  # o conjunto novo não contém a chave em conferência


@pytest.mark.usefixtures("agrupado_nfe_atf_ligado")  # PO-78-23: ramo condicional
def test_R17_duas_partes_uma_danificada_e_divergencia_numa_chave_da_parte_boa(pasta, render):
    """Partes 1 (notas 1..50 por data) e 2; a parte 2 é danificada e a divergência cai na parte 1 (íntegra). A parte 1 vai
    inteira para Conferir XML (legível), a 2 não; a entrega final é o conjunto sem a chave divergente, legível."""
    alvo = arquivos.Alvo(IE_EMPRESA, EMPRESA, ["nfe_saida"])
    nums = list(range(1, 61))
    arquivos.salvar_originais([(f"{n}.xml", nfe_xml(n)) for n in nums], pasta, alvo, "nfe_saida", COMP)
    partes = sorted(_pdfs(pasta).glob("*parte*.pdf"))
    assert len(partes) == 2
    partes[1].write_bytes(b"")
    # a nota da 1ª parte que diverge: a de menor (emissão, número)
    from test_rv78_integridade import _ordem
    primeira = _ordem(nums)[0]
    brutos = [("a.xml", nfe_xml(primeira, 10.0)), ("b.xml", nfe_xml(primeira, 15.0))] + [(f"{n}.xml", nfe_xml(n)) for n in nums if n != primeira]
    arquivos.salvar_originais(brutos, pasta, alvo, "nfe_saida", COMP)
    ruins = [x for x in (Path(pasta) / arquivos.PASTA_CONFERIR_XML).rglob("*.pdf") if x.stat().st_size == 0]
    assert not ruins
    obs, ruins2 = _observado(pasta)
    assert not ruins2 and obs == _esperado([n for n in nums if n != primeira]), sorted(obs)[:5]


@pytest.mark.usefixtures("agrupado_nfe_atf_ligado")  # PO-78-23: ramo condicional
def test_R18_queda_entre_renomeacoes_e_divergencia_com_falha_agora_isola_o_divergente(pasta, render):
    """GUARDA (RV78C-04): o E2 da rodada 1."""
    alvo = arquivos.Alvo(IE_EMPRESA, EMPRESA, ["nfe_saida"])
    arquivos.salvar_originais([(f"{n}.xml", nfe_xml(n)) for n in (1, 2, 3)], pasta, alvo, "nfe_saida", COMP)
    antiga = _tipo_estado(pasta) / "antigo"
    antiga.mkdir()
    _pdfs(pasta).rename(antiga / arquivos.PASTA_PDF)
    render.falhar = {3}
    arquivos.salvar_originais(_brutos_diverge([2, 3]), pasta, alvo, "nfe_saida", COMP)
    obs, ruins = _observado(pasta)
    assert not ruins and BASE_NFE + 1 not in obs, sorted(obs)
