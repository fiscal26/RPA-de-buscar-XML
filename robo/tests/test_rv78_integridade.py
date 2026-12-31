"""Integridade do agrupamento de DANFEs do ATF (PR 78): oráculos derivados do parecer RV78 v1.2 e das decisões da PO.

Estes testes foram escritos ANTES de estudar a correção e comparam o que o ESCRITÓRIO enxerga (arquivos entregáveis
na pasta, avisos, resultado da rodada, e o que uma cópia ao Drive levaria), não a implementação:

- cada nota ganha um PDF sintético de UMA página cuja LARGURA identifica a nota (1000 + nº; CT-e 2000 + nº). Assim
  compara-se o conjunto esperado x observado (inclusive duplicatas, omissões e troca de nota), não só contagem de páginas;
- "entregável" = PDF visível na pasta da entrega (sem arquivos ocultos), mais o que o rclone levaria ao destino
  (servidor/drive.sh é lido, e os casos de retirada usam rclone em destino local fictício);
- nenhum teste usa dados reais, rede, ATF, SEFAZ ou Drive.

Cada teste cita o achado (RV78-xx) que prova. Os que falham no HEAD 0c23f15 falham por defeito do produto, não do teste.
"""
from __future__ import annotations

import hashlib
import io
import json
import os
import re
import shlex
import shutil
import signal
import subprocess
import sys
import time
from collections import Counter
from datetime import date
from pathlib import Path
from uuid import uuid4

import pytest
from pypdf import PdfReader, PdfWriter

import arquivos
import drive_pdfs
import entrega_drive
import pdf_fiscal
from armazenamento import ContextoArmazenamento, abrir_empresa
from util import IE_EMPRESA, chave, cte, evento

EMPRESA = "11222333000181"
OUTRA = "45723174000110"
COMP = "2026-11"
NOME = "NF-e Saida"
BASE_NFE, BASE_CTE = 1000, 2000
CTX = ContextoArmazenamento("portal", "7b245ed0-a8a0-4242-bcf0-24c8eb2895c6", "sefaz_pb", "ie", IE_EMPRESA, "Empresa", "7")
RAIZ_REPO = Path(__file__).resolve().parents[2]
DRIVE_SH = RAIZ_REPO / "servidor" / "drive.sh"
PARTE = re.compile(r"parte \d+ de \d+\.pdf")


# --------------------------------------------------------------------------------------------- insumos sintéticos
def _pdf(largura: int) -> bytes:
    saida, escritor = io.BytesIO(), PdfWriter()
    escritor.add_blank_page(largura, 100)
    escritor.write(saida)
    return saida.getvalue()


class Renderizador:
    """Substitui pdf_fiscal.gerar: a página tem largura = identidade da nota. Permite falha total/parcial e lixo."""

    def __init__(self):
        self.falhar_todas = False
        self.falhar: set[int] = set()
        self.lixo: set[int] = set()
        self.chamadas: list[int] = []

    def __call__(self, xml, modelo=None, rodape=""):
        n = int(re.search(rb"<n(?:NF|CT)>(\d+)</n(?:NF|CT)>", xml).group(1))
        self.chamadas.append(n)
        if self.falhar_todas or n in self.falhar:
            return None
        if n in self.lixo:
            return b"%PDF-1.4\nlixo que nao e um pdf"
        return _pdf((BASE_CTE if modelo == "57" else BASE_NFE) + n)


@pytest.fixture
def render(monkeypatch):
    r = Renderizador()
    monkeypatch.setattr(pdf_fiscal, "gerar", r)
    return r


@pytest.fixture
def raiz(tmp_path_factory):
    return tmp_path_factory.mktemp("rv78")


@pytest.fixture
def pasta(raiz):
    with abrir_empresa(raiz, CTX) as p:
        yield p


def _data(n: int) -> str:  # emissões embaralhadas: a ordem esperada é (emissão, nº), não só o nº
    return f"2026-11-{1 + (n * 7) % 28:02d}"


def _chave(n: int) -> str:
    return chave(EMPRESA, "2611", "55", n)


def _ordem(numeros) -> list[int]:
    return sorted(numeros, key=lambda n: (_data(n), n))


def _nota(n: int, valor: float = 10.0):
    return f"{n}.xml", nfe_xml(n, valor)


def nfe_xml(n: int, valor: float = 10.0) -> bytes:
    from util import nfe
    return nfe(EMPRESA, OUTRA, n, data=_data(n), ie_emit=IE_EMPRESA, valor=valor)


def _rodar(pasta, numeros, cancelar=(), valores=None, tipo="nfe_saida", cstat_cancelamento=None):
    alvo = arquivos.Alvo(IE_EMPRESA, EMPRESA, [tipo])
    brutos = [(f"{n}.xml", nfe_xml(n, (valores or {}).get(n, 10.0))) for n in numeros]
    for n in cancelar:
        chave_nota = _chave(n)
        dados = evento(EMPRESA, chave_nota)
        if cstat_cancelamento:
            retorno = (f"<retEvento><infEvento><cStat>{cstat_cancelamento}</cStat><chNFe>{chave_nota}</chNFe>"
                       "<tpEvento>110111</tpEvento></infEvento></retEvento></procEventoNFe>")
            dados = dados.replace(b"</procEventoNFe>", retorno.encode())
        brutos.append((f"c{n}.xml", dados))
    return arquivos.salvar_originais(brutos, pasta, alvo, tipo, COMP)


def _mes(pasta) -> Path:
    return arquivos.pasta_da_competencia(pasta, COMP)


def _pasta_tipo(pasta, nome=NOME) -> Path:
    return arquivos._pasta_do_tipo(_mes(pasta), nome)


def _pdfs(pasta, nome=NOME) -> Path:
    return _pasta_tipo(pasta, nome) / arquivos.PASTA_PDF


# --------------------------------------------------------------------------------------------- observação (o que o escritório vê)
def _larguras(arquivo: Path):
    try:
        return [round(float(p.mediabox.width)) for p in PdfReader(str(arquivo)).pages]
    except Exception:
        return None


def _entregaveis(pasta, nome=NOME) -> dict[str, list[int] | None]:
    """PDFs visíveis na pasta de PDFs do tipo (sem ocultos): nome -> larguras das páginas (None = ilegível)."""
    d = _pdfs(pasta, nome)
    if not d.is_dir():
        return {}
    return {p.name: _larguras(p) for p in sorted(d.iterdir()) if p.is_file() and p.suffix.lower() == ".pdf"
            and not p.name.startswith(".")}


def _observado(pasta, nome=NOME):
    ent = _entregaveis(pasta, nome)
    return (Counter(w for v in ent.values() if v for w in v),
            sorted(n for n, v in ent.items() if v is None or not v))


def _esperado(numeros, base=BASE_NFE) -> Counter:
    return Counter(base + n for n in numeros)


def _diferenca(obs: Counter, esp: Counter) -> str:
    falta = sorted((esp - obs).elements())
    sobra = sorted((obs - esp).elements())
    return f"faltam(larg)={falta[:8]} sobram/duplicadas(larg)={sobra[:8]}"


def _avisos(pasta) -> str:
    """Todo texto de aviso do sistema sob a empresa (qualquer pasta), para não presumir o local da correção."""
    textos = [p.read_text(encoding="utf-8-sig", errors="replace") for p in Path(pasta).rglob("*.txt")
              if "aviso do sistema" in p.name.lower()]
    return "\n".join(textos)


def _snapshot(base: Path) -> dict[str, str]:
    return {str(p.relative_to(base)): hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(base.rglob("*")) if p.is_file()}


def _originais(pasta) -> dict[str, str]:
    """ZIP/XML/GZ guardados soltos na competência: devem permanecer byte a byte (decisão da PO)."""
    return {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(_mes(pasta).iterdir())
            if p.is_file() and p.suffix.lower() in arquivos._EXT_ORIGINAIS}


def _coerente(pasta, validos: list[list[int]], *, vazio_com_aviso: bool = False, base=BASE_NFE, nome=NOME):
    """Nunca conjunto misto, incompleto, duplicado ou com PDF ilegível entre o que o escritório enxerga."""
    obs, ruins = _observado(pasta, nome)
    assert not ruins, f"PDF ilegível/vazio ficou na entrega: {ruins}"
    if any(obs == _esperado(v, base) for v in validos):
        return
    if vazio_com_aviso and not obs and _avisos(Path(pasta)):
        return
    alvo = min((_esperado(v, base) for v in validos), key=lambda e: len((e - obs)) + len((obs - e)))
    pytest.fail("conjunto misto/incompleto/duplicado visível ao escritório: " + _diferenca(obs, alvo))


# --------------------------------------------------------------------------------------------- gancho de falha no nível do sistema de arquivos
class Quedas:
    """Falha (OSError) ou SIGKILL na N-ésima publicação de uma parte de DANFE, ou na gravação do registro, observando só
    os.replace/os.rename (vale para qualquer mecanismo de publicação atômica que a correção use). Tem monkeypatch próprio:
    'desfazer()' não desfaz o renderizador sintético."""

    def __init__(self, *, parte: int | None = None, registro: bool = False, matar: bool = False):
        self.parte, self.registro, self.matar = parte, registro, matar
        self.contagem = 0
        self.disparou = False
        self.mp = pytest.MonkeyPatch()
        self.mp.setattr(os, "replace", self._gancho(os.replace))
        self.mp.setattr(os, "rename", self._gancho(os.rename))

    def desfazer(self):
        self.mp.undo()

    def _decide(self, destino) -> bool:
        nome = Path(destino).name
        if self.parte is not None and PARTE.fullmatch(nome.split(" - ", 1)[-1]):
            self.contagem += 1
            return self.contagem == self.parte
        return self.registro and nome == arquivos.CONJUNTO_PDF

    def _gancho(self, original):
        def f(origem, destino, *a, **k):
            if self._decide(destino):
                self.disparou = True
                if self.matar:
                    os.kill(os.getpid(), signal.SIGKILL)
                raise OSError("queda simulada na publicação")
            return original(origem, destino, *a, **k)
        return f


@pytest.fixture
def quedas():
    criadas = []

    def fazer(**opcoes):
        criadas.append(Quedas(**opcoes))
        return criadas[-1]

    yield fazer
    for q in criadas:
        q.desfazer()


# =============================================================================================== RV78-01
@pytest.mark.usefixtures("agrupado_nfe_atf_ligado")  # PO-78-23: ramo condicional
@pytest.mark.parametrize("dano", ["zero_bytes", "truncado", "lixo", "de_outra_nota"])
def test_rv78_01_parte_existente_corrompida_ou_de_outra_nota_e_refeita(pasta, render, dano):
    """RV78-01 (P1): hoje a existência do arquivo basta (completo() só checa is_file). Oráculo: depois de rodar de novo,
    o que o escritório vê é exatamente o conjunto das notas ativas, legível e sem PDF de outra nota."""
    _rodar(pasta, [1, 2, 3])
    originais = _originais(pasta)
    parte = _pdfs(pasta) / f"{NOME} - parte 1 de 1.pdf"
    bom = parte.read_bytes()
    parte.write_bytes({"zero_bytes": b"", "truncado": bom[: len(bom) // 2], "lixo": b"nao e um PDF",
                       "de_outra_nota": _pdf(BASE_NFE + 77)}[dano])
    _rodar(pasta, [1, 2, 3])
    _coerente(pasta, [[1, 2, 3]])
    assert _originais(pasta) == originais


@pytest.mark.usefixtures("agrupado_nfe_atf_ligado")  # PO-78-23: ramo condicional
def test_rv78_01_parte_corrompida_sem_como_refazer_sai_da_entrega_e_avisa(raiz, pasta, render):
    """RV78-01 + decisão da PO: arquivo do robô corrompido não fica na entrega; se não dá para refazer, avisa o escritório
    e a LotiVisse (aviso com as chaves + rodada não concluída com motivo de PDF)."""
    _rodar(pasta, [1, 2, 3])
    parte = _pdfs(pasta) / f"{NOME} - parte 1 de 1.pdf"
    parte.write_bytes(b"")
    render.falhar_todas = True
    _rodar(pasta, [1, 2, 3])
    obs, ruins = _observado(pasta)
    assert not ruins, f"PDF corrompido continua na entrega: {ruins}"
    aviso = _avisos(pasta)
    assert all(_chave(n) in aviso for n in (1, 2, 3)) or sum(obs.values()) == 3, "nada avisa que as notas ficaram sem PDF"


@pytest.mark.parametrize("dano", ["zero_bytes", "truncado", "de_outra_nota"])
def test_rv78_01_cte_avulso_existente_corrompido_ou_de_outra_nota_e_refeito(pasta, render, dano):
    """RV78-01 (P1): CT-e individual também usa 'se existe, pula' (gerar_pdfs). O DACTE visível deve ser o da própria nota."""
    transp = OUTRA
    xml = cte(transp, EMPRESA, 4, ie_dest=IE_EMPRESA)
    alvo = arquivos.Alvo(IE_EMPRESA, EMPRESA, ["cte_dest"])
    arquivos.salvar_originais([("c.xml", xml)], pasta, alvo, "cte_dest", COMP)
    nome = "CT-e Destinatario"
    (arquivo,) = [p for p in _pdfs(pasta, nome).iterdir() if p.suffix == ".pdf"]
    bom = arquivo.read_bytes()
    arquivo.write_bytes({"zero_bytes": b"", "truncado": bom[: len(bom) // 2], "de_outra_nota": _pdf(BASE_CTE + 99)}[dano])
    arquivos.salvar_originais([("c.xml", xml)], pasta, alvo, "cte_dest", COMP)
    _coerente(pasta, [[4]], base=BASE_CTE, nome=nome)


# =============================================================================================== RV78-02
def _cenario_boundary_mesmas_partes():
    """60 notas (2 partes: 50 + 10); chega a nota 1 e a ordenação desloca TODAS as partes (61 notas, 2 partes)."""
    return list(range(2, 62)), list(range(1, 62))


@pytest.mark.usefixtures("agrupado_nfe_atf_ligado")  # PO-78-23: ramo condicional
def test_rv78_02_queda_na_segunda_parte_nao_deixa_conjunto_misto(pasta, render, quedas):
    """RV78-02 (P1): entre a parte 1 nova e a parte 2 (ainda antiga) falta/duplica nota e nada avisa."""
    antigo, novo = _cenario_boundary_mesmas_partes()
    _rodar(pasta, antigo)
    q = quedas(parte=2)
    with pytest.raises(OSError):
        _rodar(pasta, novo)
    assert q.disparou
    _coerente(pasta, [antigo, novo], vazio_com_aviso=True)


@pytest.mark.usefixtures("agrupado_nfe_atf_ligado")  # PO-78-23: ramo condicional
def test_rv78_02_queda_ao_mudar_o_numero_de_partes_nao_duplica_notas(pasta, render, quedas):
    """RV78-02 (P1): 100 -> 101 notas troca '... de 2' por '... de 3'; com queda na 2ª parte nova, as partes antigas e a
    nova 1 coexistem (nota repetida no que o escritório abre)."""
    antigo, novo = list(range(1, 101)), list(range(1, 102))
    _rodar(pasta, antigo)
    q = quedas(parte=2)
    with pytest.raises(OSError):
        _rodar(pasta, novo)
    assert q.disparou
    _coerente(pasta, [antigo, novo], vazio_com_aviso=True)


@pytest.mark.usefixtures("agrupado_nfe_atf_ligado")  # PO-78-23: ramo condicional
def test_rv78_02_queda_na_gravacao_do_registro_deixa_conjunto_novo_coerente_e_retoma(pasta, render, quedas):
    """RV78-02: partes já publicadas, registro (conjunto.json) não gravado: o visível é o conjunto novo completo e a
    reexecução converge sem aviso duplicado. Guarda de regressão: passa no HEAD."""
    antigo, novo = [2, 3, 4], [1, 2, 3, 4]
    _rodar(pasta, antigo)
    originais = _originais(pasta)
    q = quedas(registro=True)
    with pytest.raises(OSError):
        _rodar(pasta, novo)
    assert q.disparou
    _coerente(pasta, [antigo, novo], vazio_com_aviso=True)
    q.desfazer()
    _rodar(pasta, novo)
    _coerente(pasta, [novo])
    assert _avisos(pasta).count(_chave(1)) == 1
    assert all(n in _originais(pasta) and _originais(pasta)[n] == h for n, h in originais.items())


@pytest.mark.usefixtures("agrupado_nfe_atf_ligado")  # PO-78-23: ramo condicional
@pytest.mark.parametrize("onde", [{"parte": 2}, {"registro": True}])
def test_rv78_02_retomada_converge_e_repeticao_e_idempotente(pasta, render, quedas, onde):
    """RV78-02/§5: depois da queda, a reexecução entrega o conjunto novo exato e uma terceira rodada não muda nenhum byte
    nem renderiza de novo. Guarda de regressão (o autor relatou recuperação)."""
    antigo, novo = _cenario_boundary_mesmas_partes()
    _rodar(pasta, antigo)
    q = quedas(**onde)
    with pytest.raises(OSError):
        _rodar(pasta, novo)
    q.desfazer()
    _rodar(pasta, novo)
    _coerente(pasta, [novo])
    assert not list(Path(pasta).rglob(".v2-*")), "resíduo de arquivo temporário depois da retomada"
    aviso = _avisos(pasta)  # aviso verdadeiro: a nota tardia (1) uma única vez; nenhuma nota do 1º conjunto
    assert aviso.count(_chave(1)) == 1 and _chave(30) not in aviso and "Não foi possível gerar" not in aviso
    foto = _snapshot(Path(pasta))
    render.chamadas.clear()
    _rodar(pasta, novo)
    assert _snapshot(Path(pasta)) == foto and render.chamadas == []


_FILHO = """
import os, signal, sys
from pathlib import Path
import drive_pdfs; drive_pdfs.AGRUPADO_NFE_ATF = True  # PO-78-23: ramo condicional no processo filho
import test_rv78_integridade as t
t.filho_com_kill(Path(sys.argv[1]), [int(x) for x in sys.argv[2].split(',')])
"""


def filho_com_kill(raiz: Path, numeros: list[int]):
    """Roda em subprocesso: mata o processo (SIGKILL, sem finally/atexit) na 2ª parte, depois de escrever o temporário."""
    pdf_fiscal.gerar = Renderizador()
    Quedas(parte=2, matar=True)
    with abrir_empresa(raiz, CTX) as p:
        _rodar(p, numeros)


@pytest.mark.usefixtures("agrupado_nfe_atf_ligado")  # PO-78-23: ramo condicional
def test_rv78_02_kill_entre_partes_nao_deixa_conjunto_misto_nem_residuo_e_retoma(raiz, render, tmp_path):
    """RV78-02 (P1) com SIGKILL real (nenhum finally roda): estado visível coerente (sem misto/duplicado) e, na retomada,
    o conjunto novo exato sem arquivo temporário '.v2-*.pdf' (parcial) sobrando na entrega."""
    antigo, novo = _cenario_boundary_mesmas_partes()
    with abrir_empresa(raiz, CTX) as p:
        _rodar(p, antigo)
    roteiro = tmp_path / "filho.py"
    roteiro.write_text(_FILHO, encoding="utf-8")
    env = {**os.environ, "PYTHONPATH": os.pathsep.join([str(RAIZ_REPO / "robo"), str(Path(__file__).parent)])}
    r = subprocess.run([sys.executable, str(roteiro), str(raiz), ",".join(map(str, novo))], env=env, cwd=tmp_path,
                       capture_output=True, text=True, timeout=120)
    assert r.returncode == -signal.SIGKILL, f"o gancho de kill não disparou (rc={r.returncode}): {r.stderr[-400:]}"
    with abrir_empresa(raiz, CTX) as p:
        _coerente(p, [antigo, novo], vazio_com_aviso=True)
        _rodar(p, novo)
        _coerente(p, [novo])
        assert not list(Path(p).rglob(".v2-*")), "temporário parcial do processo morto continua na pasta entregue"


# =============================================================================================== RV78-03
@pytest.mark.usefixtures("agrupado_nfe_atf_ligado")  # PO-78-23: ramo condicional
def test_rv78_03_falha_total_de_renderizacao_com_pdf_antigo_avisa_a_nota_sem_pdf(raiz, pasta, render):
    """RV78-03 (P1): chega a nota 3, o renderizador falha em tudo; o PDF antigo (notas 1-2) fica, mas nada avisa que a
    3 não tem PDF. Oráculo: cópia válida preservada E nota faltante citada no aviso."""
    _rodar(pasta, [1, 2])
    render.falhar_todas = True
    _rodar(pasta, [1, 2, 3])
    obs, ruins = _observado(pasta)
    assert not ruins
    assert _chave(3) in _avisos(Path(pasta)), "nota 3 sem PDF e sem aviso (falha perdida)"
    assert obs == _esperado([1, 2]) or obs == _esperado([1, 2, 3])


@pytest.mark.usefixtures("agrupado_nfe_atf_ligado")  # PO-78-23: ramo condicional
def test_rv78_03_falha_total_vira_rodada_nao_concluida_com_motivo_de_pdf(tmp_path_factory, monkeypatch):
    """RV78-03 (P1, consumidor robo_xml): hoje só o fluxo de divergência propaga 'pdf_incompleto'. Aqui a falha de PDF
    obrigatório (nota nova, renderizador fora) não pode fechar como 'concluido' sem menção ao PDF."""
    r = Renderizador()
    monkeypatch.setattr(pdf_fiscal, "gerar", r)
    raiz = tmp_path_factory.mktemp("rv78e")
    _rodada(raiz, _lote(*(nfe_xml(n) for n in (1, 2))))
    r.falhar_todas = True
    resultado, _ = _rodada(raiz, _lote(*(nfe_xml(n) for n in (1, 2, 3))))
    assert resultado.detalhes["nfe_saida"]["pdf"] == {"pendentes": 1, "chaves": [_chave(3)], "refeitos": []}
    assert "PDF de 1 nota(s) ainda não foi gerado; os XML estão completos" in resultado.mensagem


@pytest.mark.usefixtures("agrupado_nfe_atf_ligado")  # PO-78-23: ramo condicional
def test_rv78_03_falha_parcial_por_nota_nao_descarta_o_pdf_ja_entregue_e_a_recuperacao_limpa_o_aviso(pasta, render):
    """RV78-03 (P2, oráculo forte): nota 2 já tinha DANFE válido; uma falha transitória só nela não pode tirar o PDF da
    nota 2 da entrega sem que ela seja citada no aviso; ao recuperar, aviso falso some e conjunto fecha com as 3."""
    _rodar(pasta, [1, 2, 3])
    render.falhar = {2}
    _rodar(pasta, [1, 2, 3])
    obs, ruins = _observado(pasta)
    assert not ruins
    assert obs == _esperado([1, 2, 3]) or _chave(2) in _avisos(Path(pasta)), "nota 2 sumiu da entrega sem aviso"
    render.falhar = set()
    _rodar(pasta, [1, 2, 3])
    _coerente(pasta, [[1, 2, 3]])
    assert "Não foi possível gerar" not in _avisos(Path(pasta)), "aviso falso permaneceu após recuperação"


@pytest.mark.usefixtures("agrupado_nfe_atf_ligado")  # PO-78-23: ramo condicional
def test_rv78_03_pdf_ilegivel_gerado_pelo_renderizador_nao_entra_e_e_avisado(pasta, render):
    """RV78-03: o renderizador devolve bytes que não são PDF para a nota 2 (nem a biblioteca reabre). A nota 2 fica fora
    do conjunto, é citada no aviso, e as válidas seguem."""
    render.lixo = {2}
    _rodar(pasta, [1, 2, 3])
    _coerente(pasta, [[1, 3]])
    assert _chave(2) in _avisos(Path(pasta))
    render.lixo = set()
    _rodar(pasta, [1, 2, 3])
    _coerente(pasta, [[1, 2, 3]])
    assert "Não foi possível gerar" not in _avisos(Path(pasta))


# =============================================================================================== RV78-05
@pytest.mark.usefixtures("agrupado_nfe_atf_ligado")  # PO-78-23: ramo condicional
@pytest.mark.parametrize("registro", ["apagado", "ilegivel", "vazio"])
def test_rv78_05_sem_notas_ativas_e_registro_perdido_nao_oferece_pdf_antigo(pasta, render, registro):
    """RV78-05 (P1): todas as notas canceladas + conjunto.json ausente/ilegível: o PDF reunido antigo não pode continuar
    na entrega como se valesse (nota cancelada oferecida). XML originais preservados."""
    _rodar(pasta, [1, 2])
    originais = _originais(pasta)
    arq = _pasta_tipo(pasta) / arquivos.PASTA_ESTADO / arquivos.CONJUNTO_PDF  # o registro fica fora da entrega (RV78-08)
    if registro == "apagado":
        arq.unlink()
    else:
        arq.write_text("" if registro == "vazio" else "{lixo", encoding="utf-8")
    r = _rodar(pasta, [1, 2], cancelar=[1, 2])
    assert r["notas"] == 0
    obs, ruins = _observado(pasta)
    assert not obs and not ruins, f"PDF de nota cancelada continua na entrega: {_diferenca(obs, Counter())}"
    assert all(h == _originais(pasta).get(n) for n, h in originais.items())


def test_rv78_05_cancelamento_com_registro_integro_continua_limpando(pasta, render):
    """RV78-05 (controle): com registro íntegro o caminho de limpeza funciona (não regredir)."""
    _rodar(pasta, [1, 2])
    _rodar(pasta, [1, 2], cancelar=[1, 2])
    assert _observado(pasta) == (Counter(), [])


@pytest.mark.usefixtures("agrupado_nfe_atf_ligado")  # PO-78-23: ramo condicional
def test_rv78_05_pdf_avulso_legado_de_nota_cancelada_nao_fica_na_entrega(pasta, render):
    """RV78-05/§contrato legado: versão anterior gravava <chave>.pdf por nota. Nota 3 foi cancelada e as outras seguem
    ativas: o PDF avulso da cancelada não pode ficar na pasta entregue."""
    _rodar(pasta, [1, 2, 3])
    avulso = _pdfs(pasta) / f"{_chave(3)}.pdf"
    avulso.write_bytes(_pdf(BASE_NFE + 3))
    _rodar(pasta, [1, 2, 3], cancelar=[3])
    obs, ruins = _observado(pasta)
    assert not ruins
    assert obs == _esperado([1, 2]), "PDF da nota cancelada continua oferecido: " + _diferenca(obs, _esperado([1, 2]))


# =============================================================================================== fronteiras, tardia, cancelamento, repetição
@pytest.mark.usefixtures("agrupado_nfe_atf_ligado")  # PO-78-23: ramo condicional
@pytest.mark.parametrize("quantas", [49, 50, 51, 100, 101])
def test_fronteiras_ordem_e_identidade_por_parte(pasta, render, quantas):
    """§5 (49/50/51/100/101): cada parte tem exatamente as notas esperadas, na ordem (emissão, nº), sem sobra de
    partes de outro conjunto e sem arquivo estranho. Mais forte que contar páginas."""
    numeros = list(range(1, quantas + 1))
    r = _rodar(pasta, numeros)
    total = -(-quantas // 50)
    assert r["pdfs"] == total
    ordem = _ordem(numeros)
    ent = _entregaveis(pasta)
    assert sorted(ent) == [f"{NOME} - parte {i} de {total}.pdf" for i in range(1, total + 1)]
    for i in range(total):
        assert ent[f"{NOME} - parte {i + 1} de {total}.pdf"] == [BASE_NFE + n for n in ordem[i * 50:(i + 1) * 50]]
    assert not list(Path(r["pasta"]).rglob(".v2-*"))


@pytest.mark.usefixtures("agrupado_nfe_atf_ligado")  # PO-78-23: ramo condicional
def test_fronteiras_transicoes_50_51_50_101(pasta, render):
    """§5: a nota tardia que cruza 50 refaz tudo; o cancelamento que volta a 50 apaga a 2ª parte; o aviso só cita a tardia
    viva; nada de parte 'de 2' sobrando junto de 'de 1'."""
    _rodar(pasta, list(range(1, 51)))
    originais = _originais(pasta)
    _rodar(pasta, list(range(1, 52)))
    ent = _entregaveis(pasta)
    assert sorted(ent) == [f"{NOME} - parte 1 de 2.pdf", f"{NOME} - parte 2 de 2.pdf"]
    assert _chave(51) in _avisos(Path(pasta)) and _chave(1) not in _avisos(Path(pasta))
    _rodar(pasta, list(range(1, 52)), cancelar=[51])
    assert sorted(_entregaveis(pasta)) == [f"{NOME} - parte 1 de 1.pdf"]
    _coerente(pasta, [list(range(1, 51))])
    assert _chave(51) not in _avisos(Path(pasta))
    # o cancelamento da 51 continua valendo (o evento fica entre os originais); chegam mais notas: 101 ativas = 3 partes
    _rodar(pasta, list(range(1, 103)), cancelar=[51])
    assert sorted(_entregaveis(pasta)) == [f"{NOME} - parte 1 de 3.pdf", f"{NOME} - parte 2 de 3.pdf", f"{NOME} - parte 3 de 3.pdf"]
    _coerente(pasta, [[n for n in range(1, 103) if n != 51]])
    assert all(_originais(pasta).get(n) == h for n, h in originais.items())


@pytest.mark.usefixtures("agrupado_nfe_atf_ligado")  # PO-78-23: ramo condicional
def test_nota_tardia_e_cancelamento_no_mesmo_lote(pasta, render):
    """§5 condições combinadas: tardia (6) e cancelamento (2) chegam juntos; conjunto = {1,3,4,5,6}; aviso cita só a 6."""
    _rodar(pasta, [1, 2, 3, 4, 5])
    _rodar(pasta, [1, 2, 3, 4, 5, 6], cancelar=[2])
    _coerente(pasta, [[1, 3, 4, 5, 6]])
    aviso = _avisos(Path(pasta))
    assert _chave(6) in aviso and _chave(2) not in aviso and _chave(1) not in aviso


def test_repeticao_identica_nao_renderiza_nem_muda_um_byte(pasta, render):
    """§5 repetição idempotente: segunda e terceira rodadas iguais; entrega, avisos e originais bit a bit iguais."""
    _rodar(pasta, [1, 2, 3])
    _rodar(pasta, [1, 2, 3, 4])
    foto = _snapshot(Path(pasta))
    render.chamadas.clear()
    for _ in range(2):
        r = _rodar(pasta, [1, 2, 3, 4])
        assert r["pdfs"] == 0
    assert _snapshot(Path(pasta)) == foto and render.chamadas == []


@pytest.mark.usefixtures("agrupado_nfe_atf_ligado")  # PO-78-23: ramo condicional
def test_condicoes_combinadas_tardia_cancelamento_falha_parcial_e_queda_no_registro(pasta, render, quedas):
    """Matriz de condições combinadas (guarda): chega a 6 (tardia), a 2 é cancelada, a renderização da 4 falha e o processo
    cai ao gravar o registro. Visível: nunca a 2; nunca ilegível. Retomada: 4 citada como sem PDF, 6 como tardia (uma vez);
    ao recuperar o renderizador a 4 volta ao conjunto e o aviso falso some."""
    _rodar(pasta, [1, 2, 3, 4, 5])
    originais = _originais(pasta)
    render.falhar = {4}
    q = quedas(registro=True)
    with pytest.raises(OSError):
        _rodar(pasta, [1, 2, 3, 4, 5, 6], cancelar=[2])
    assert q.disparou
    obs, ruins = _observado(pasta)
    assert not ruins and BASE_NFE + 2 not in obs
    q.desfazer()
    _rodar(pasta, [1, 2, 3, 4, 5, 6], cancelar=[2])
    _coerente(pasta, [[1, 3, 5, 6]])
    aviso = _avisos(pasta)
    assert _chave(4) in aviso and aviso.count(_chave(6)) == 1 and _chave(2) not in aviso
    render.falhar = set()
    _rodar(pasta, [1, 2, 3, 4, 5, 6], cancelar=[2])
    _coerente(pasta, [[1, 3, 4, 5, 6]])
    assert "Não foi possível gerar" not in _avisos(pasta)
    assert all(_originais(pasta).get(n) == h for n, h in originais.items())


# =============================================================================================== RV78-04 (só revisão do que o Codex fez)
@pytest.mark.usefixtures("agrupado_nfe_atf_ligado")  # PO-78-23: ramo condicional
def test_rv78_04_conflito_de_xml_mais_queda_ao_publicar_o_conjunto_limpo(pasta, render, quedas):
    """Condição combinada com RV78-04 (revisão do que o Codex fez): chave 1 diverge (2 XMLs), 2 e 3 são limpas; queda na
    publicação do conjunto limpo. Nunca o DANFE da chave divergente na entrega; XMLs de conflito preservados; pendência
    de PDF sinalizada; retomada converge."""
    alvo = arquivos.Alvo(IE_EMPRESA, EMPRESA, ["nfe_saida"])
    a, b = nfe_xml(1, 10.0), nfe_xml(1, 15.0)
    brutos = [("a.xml", a), ("b.xml", b), ("2.xml", nfe_xml(2)), ("3.xml", nfe_xml(3))]
    q = quedas(parte=1)
    r = arquivos.salvar_originais(brutos, pasta, alvo, "nfe_saida", COMP)
    assert q.disparou and r["conferencia_xml"]["pdf_incompleto"]
    obs, ruins = _observado(pasta)
    assert not ruins and BASE_NFE + 1 not in obs
    q.desfazer()
    r = arquivos.salvar_originais(brutos, pasta, alvo, "nfe_saida", COMP)
    obs, ruins = _observado(pasta)
    assert not ruins and obs == _esperado([2, 3]) and r["conferencia_xml"]["quantidade"] == 1
    assert not r["conferencia_xml"].get("pdf_incompleto")
    copias = {p.read_bytes() for p in (Path(pasta) / arquivos.PASTA_CONFERIR_XML).rglob("*.xml")}
    assert copias == {a, b}


# =============================================================================================== E2E mínimo pelo Executor (consumidor robo_xml)
def _lote(*xmls):
    import zipfile
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as pacote:
        for n, xml in enumerate(xmls, 1):
            pacote.writestr(f"{n}.xml", xml)
    return [("Notas do ATF.zip", buf.getvalue())]


def _rodada(raiz: Path, anexos):
    from atf_pb import Envio, Recolha
    from robo_xml import Executor, Trabalho
    t = Trabalho(IE_EMPRESA, "Empresa fictícia", "teste", "fictícia", ["nfe_saida"], date(2026, 11, 1), date(2026, 11, 30),
                 EMPRESA, contexto=CTX)
    executor = Executor({"pastas": {"destino": str(raiz)}, "atf": {"leituras_mensagens": 1}})
    k = (t.ie, "nfe_saida")
    recolha = Recolha(respostas={k: anexos})
    destinos = executor._salvar_recolha([t], [arquivos.Alvo(t.ie, EMPRESA, t.tipos)], recolha)
    r = executor._resultado(t, {k: Envio(*k)}, destinos, recolha, set())
    return r, raiz / r.pasta


# =============================================================================================== RV78-06 (captura)
class _SemEventos:
    pages = ()

    def on(self, *_):
        pass

    route = on


def test_rv78_06_listagem_inicial_falha_arquivo_antigo_nao_e_atribuido(tmp_path, monkeypatch):
    """RV78-06 (controle, passa no HEAD): se a listagem inicial falha, um PDF que já existia (mtime muito anterior ao
    início) não pode ser atribuído à consulta."""
    from navegador import CapturadorArquivos
    antigo = tmp_path / "extrato_antigo.pdf"
    antigo.write_bytes(_pdf(200))
    t0 = time.time()
    os.utime(antigo, (t0 - 3600, t0 - 3600))
    iterdir = Path.iterdir
    falhou = []

    def iterdir_falha(p):
        if p == tmp_path and not falhou:
            falhou.append(1)
            raise PermissionError("listagem indisponível")
        return iterdir(p)

    monkeypatch.setattr(Path, "iterdir", iterdir_falha)
    capt = CapturadorArquivos(_SemEventos(), str(tmp_path), documentos=True)
    monkeypatch.setattr("navegador.time.time", lambda: t0 + 30)
    assert capt.verificar() == 0 and capt.recebidos == []


def test_rv78_06_documento_criado_durante_a_falha_da_listagem_inicial_e_capturado(tmp_path, monkeypatch):
    """RV78-06 (P2): a 1ª listagem confiável vira baseline e engole o PDF CRIADO depois do início da consulta (mtime >
    início), sem evento do navegador. Oráculo: arquivo criado após o início é capturado (ou a incerteza fica explícita)."""
    from navegador import CapturadorArquivos
    iterdir = Path.iterdir
    falhou = []

    def iterdir_falha(p):
        if p == tmp_path and not falhou:
            falhou.append(1)
            raise PermissionError("listagem indisponível")
        return iterdir(p)

    monkeypatch.setattr(Path, "iterdir", iterdir_falha)
    capt = CapturadorArquivos(_SemEventos(), str(tmp_path), documentos=True)
    novo = tmp_path / "extrato_novo.pdf"
    conteudo = _pdf(321)
    novo.write_bytes(conteudo)
    os.utime(novo, (capt.inicio + 5, capt.inicio + 5))
    monkeypatch.setattr("navegador.time.time", lambda: capt.inicio + 30)
    capt.verificar()
    capt.verificar()
    assert (novo.name, conteudo) in capt.recebidos, "documento legítimo criado durante a falha não foi capturado"


# =============================================================================================== RV78-07/08: o que o 'rclone copy' de drive.sh leva
def _comando_drive():
    texto = DRIVE_SH.read_text(encoding="utf-8")
    m = re.search(r"^ExecStart=[^\n]*?(/usr/bin/rclone(?:[^\n]*\\\n)*[^\n]*)", texto, re.MULTILINE)
    assert m, "não achei o ExecStart do rclone em servidor/drive.sh"
    tokens = shlex.split(m.group(1).replace("\\\n", " "))
    sub, resto = tokens[1], tokens[2:]
    opcoes: dict[str, list[str]] = {}
    i = 2  # pula origem e destino
    while i < len(resto):
        if resto[i].startswith("--") and i + 1 < len(resto) and not resto[i + 1].startswith("--"):
            opcoes.setdefault(resto[i], []).append(resto[i + 1])
            i += 2
        else:
            opcoes.setdefault(resto[i], [])
            i += 1
    return sub, opcoes


def _regex_filtro(padrao: str):
    ancorado, padrao = padrao.startswith("/"), padrao.lstrip("/")
    saida, i = "", 0
    while i < len(padrao):
        if padrao[i:i + 2] == "**":
            saida, i = saida + ".*", i + 2
        elif padrao[i] == "*":
            saida, i = saida + "[^/]*", i + 1
        elif padrao[i] == "?":
            saida, i = saida + "[^/]", i + 1
        else:
            saida, i = saida + re.escape(padrao[i]), i + 1
    return re.compile(("^" if ancorado else "^(?:.*/)?") + saida + "$")


def _duracao(texto: str) -> float:
    unidade = {"s": 1, "m": 60, "h": 3600, "d": 86400}
    return float(texto[:-1]) * unidade[texto[-1]]


def rclone_simulado(origem: Path, destino: Path, agora: float):
    """Modelo mínimo do rclone do servidor/drive.sh: 'copy' nunca apaga; 'sync' apaga o que não está na origem; aplica
    --min-age/--max-age/--exclude. Limites: sem --filter/--include, sem {a,b} nem [x]; ocultos SÃO copiados (como no rclone)."""
    sub, op = _comando_drive()
    assert sub in ("copy", "sync"), f"subcomando rclone {sub!r} não modelado: ampliar rclone_simulado conscientemente"
    excluir = [_regex_filtro(p) for p in op.get("--exclude", [])]
    minimo = _duracao(op["--min-age"][0]) if "--min-age" in op else 0
    maximo = _duracao(op["--max-age"][0]) if "--max-age" in op else float("inf")
    levar = {}
    for p in origem.rglob("*"):
        if not p.is_file():
            continue
        rel = p.relative_to(origem).as_posix()
        idade = agora - p.stat().st_mtime
        if any(r.match(rel) for r in excluir) or not (minimo <= idade <= maximo):
            continue
        levar[rel] = p
    for rel, p in levar.items():
        alvo = destino / rel
        alvo.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(p, alvo)
    if sub == "sync":
        for q in sorted(destino.rglob("*"), reverse=True):
            rel = q.relative_to(destino).as_posix()
            if q.is_file() and rel not in levar and not any(r.match(rel) for r in excluir):
                q.unlink()


def _envelhecer(origem: Path, agora: float, segundos: float = 3 * 3600):
    for p in origem.rglob("*"):
        if p.is_file():
            os.utime(p, (agora - segundos, agora - segundos))


def _visto_no_drive(destino: Path, nome=NOME) -> tuple[Counter, list[str]]:
    c, ruins = Counter(), []
    for p in sorted(destino.rglob("*.pdf")):
        if f"/{nome}" not in p.as_posix() or "/PDF/" not in p.as_posix():
            continue
        v = _larguras(p)
        if v is None:
            ruins.append(p.name)
        else:
            c.update(v)
    return c, ruins


def _sincronizar(raiz: Path, destino: Path):
    agora = time.time()
    _envelhecer(raiz, agora)
    rclone_simulado(raiz, destino, agora)


def _copiar_com_rclone(raiz, destino):
    _envelhecer(raiz, time.time())
    sub, opcoes = _comando_drive()
    comando = ["/usr/bin/rclone", sub, str(raiz), str(destino)]
    for nome in ("--min-age", "--max-age", "--exclude"):
        for valor in opcoes[nome]:
            comando.extend([nome, valor])
    subprocess.run(comando, check=True, capture_output=True, timeout=30)


@pytest.mark.usefixtures("agrupado_nfe_atf_ligado")  # PO-78-23: ramo condicional
@pytest.mark.skipif(not Path("/usr/bin/rclone").is_file(), reason="rclone indisponível")
@pytest.mark.parametrize("nome_ocupado", [False, True])
def test_retirada_preserva_pdf_substituido_pelo_escritorio_durante_movimento(
        raiz, render, tmp_path, monkeypatch, nome_ocupado):
    destino = tmp_path / "drive"
    with abrir_empresa(raiz, CTX) as pasta:
        _rodar(pasta, [1])
        antigo = next(_pdfs(pasta).glob("*.pdf")).relative_to(raiz)
    _copiar_com_rclone(raiz, destino)
    with abrir_empresa(raiz, CTX) as pasta:
        _rodar(pasta, [1, 2])
    _copiar_com_rclone(raiz, destino)
    caminho = destino / antigo
    arquivo_escritorio = _pdf(900)
    mover = drive_pdfs._mover

    def substituir_no_inicio(origem, alvo):
        retirando = origem == str(caminho)
        if retirando:
            caminho.write_bytes(arquivo_escritorio)
        mover(origem, alvo)
        if retirando and nome_ocupado:
            caminho.write_bytes(_pdf(901))

    monkeypatch.setattr(drive_pdfs, "_mover", substituir_no_inicio)
    assert drive_pdfs.reconciliar(raiz, str(destino)) == 0
    if nome_ocupado:
        (preservado,) = caminho.parent.glob("PDF preservado - *.pdf")
        assert preservado.read_bytes() == arquivo_escritorio
        assert caminho.read_bytes() == _pdf(901)
    else:
        assert caminho.read_bytes() == arquivo_escritorio
    assert not list((destino / "_diagnostico").rglob("*.pdf"))
    assert list(raiz.rglob("drive-saida.json"))


@pytest.mark.usefixtures("agrupado_nfe_atf_ligado")  # PO-78-23: ramo condicional
@pytest.mark.skipif(not Path("/usr/bin/rclone").is_file(), reason="rclone indisponível")
@pytest.mark.parametrize("mudanca", ["nota tardia", "cancelamento", "renumeracao"])
def test_rv78_07_reconciliacao_retira_apenas_o_danfe_superado(raiz, render, tmp_path, mudanca):
    destino = tmp_path / "drive"
    numeracao = mudanca == "renumeracao"
    numeros = list(range(1, 52)) if numeracao else [1, 2, 3]
    valores = {51: 0.0} if numeracao else None
    with abrir_empresa(raiz, CTX) as pasta:
        _rodar(pasta, numeros, valores=valores)
        pdfs_anteriores = [p.relative_to(raiz) for p in _pdfs(pasta).glob("*.pdf")]
        nome_antes = _pasta_tipo(pasta).name
    _copiar_com_rclone(raiz, destino)
    assert _visto_no_drive(destino)[0] == _esperado(numeros)
    original = destino / pdfs_anteriores[0]
    bytes_anteriores = original.read_bytes()
    arquivo_escritorio = original.parent.parent / "Arquivo do escritório.pdf"
    arquivo_escritorio.write_bytes(_pdf(900))

    canceladas = [51] if numeracao else [3] if mudanca == "cancelamento" else []
    depois = numeros if canceladas else [1, 2, 3, 4]
    with abrir_empresa(raiz, CTX) as pasta:
        _rodar(pasta, depois, cancelar=canceladas, valores=valores, cstat_cancelamento="135")
        nome_depois = _pasta_tipo(pasta).name
        substituto = next(_pdfs(pasta).glob("*.pdf")).relative_to(raiz)
    assert (nome_depois == nome_antes) == numeracao
    assert drive_pdfs.reconciliar(raiz, str(destino)) == 0
    assert original.read_bytes() == bytes_anteriores  # antes da entrega, mantém o anterior

    _copiar_com_rclone(raiz, destino)
    assert not list(destino.rglob("drive-*.json"))
    (destino / substituto).write_bytes(_pdf(901))
    assert drive_pdfs.reconciliar(raiz, str(destino)) == 0
    assert original.read_bytes() == bytes_anteriores  # substituto errado não autoriza a retirada

    (destino / substituto).write_bytes((raiz / substituto).read_bytes())
    distinto = destino / pdfs_anteriores[-1]
    bytes_distinto = distinto.read_bytes()
    distinto.write_bytes(_pdf(902))
    assert drive_pdfs.reconciliar(raiz, str(destino)) == 0
    assert distinto.read_bytes() == _pdf(902)  # caminho igual, bytes de terceiro
    distinto.write_bytes(bytes_distinto)
    for _ in range(2):
        assert drive_pdfs.reconciliar(raiz, str(destino)) == 0
    assert not any((destino / p).exists() for p in pdfs_anteriores)
    assert arquivo_escritorio.is_file()
    arquivo_escritorio.unlink()
    obs, ruins = _visto_no_drive(destino)
    assert not ruins and obs == _esperado(n for n in depois if n not in canceladas)


@pytest.mark.parametrize("mudanca", [
    "mesmo nome", "todos cancelados", "arquivo do escritório", "falha antes de copiar", "confirmação perdida",
    "falha na segunda parte", "nome ainda livre",
])
@pytest.mark.usefixtures("agrupado_nfe_atf_ligado")  # PO-78-23: ramo condicional
def test_reconciliacao_danfe_do_atf(raiz, render, tmp_path, monkeypatch, mudanca):
    destino = tmp_path / "drive"
    multipartes = mudanca == "falha na segunda parte"
    anteriores = list(range(1, 52)) if multipartes else [1]
    with abrir_empresa(raiz, CTX) as empresa:
        _rodar(empresa, anteriores)
        mes = _mes(empresa)
        originais = {p.relative_to(raiz): p.read_bytes() for p in sorted(_pdfs(empresa).glob("*.pdf"))}
    relativo = next(iter(originais))
    antigo = destino / relativo
    antigo.parent.mkdir(parents=True)
    bytes_anteriores = originais[relativo]
    if mudanca != "nome ainda livre":
        for caminho, dados in originais.items():
            (destino / caminho).write_bytes(dados if mudanca != "arquivo do escritório" else _pdf(900))
    escritorio = antigo.parent / "Material do escritório.pdf"
    escritorio.write_bytes(_pdf(901))

    for _ in range(2):
        with abrir_empresa(raiz, CTX) as empresa:
            novos = anteriores if mudanca == "todos cancelados" else anteriores + [anteriores[-1] + 1]
            _rodar(empresa, novos, cancelar=[_ordem(anteriores)[-1]], cstat_cancelamento="135")

    exclusoes = tmp_path / "exclusoes.txt"
    drive_pdfs.escrever_exclusoes_copia(raiz, exclusoes)
    caminhos_protegidos = set(exclusoes.read_text(encoding="utf-8").splitlines())
    assert caminhos_protegidos == (
        set() if mudanca == "todos cancelados" else {f"/{caminho.as_posix()}" for caminho in originais}
    )
    falhar = mudanca in ("falha antes de copiar", "confirmação perdida") or multipartes

    def rclone(comando, *args):
        caminho = Path(args[-1])
        if comando == "lsjson":
            return json.dumps([{"Name": p.name, "Hashes": {"MD5": hashlib.md5(p.read_bytes()).hexdigest()}}
                               for p in caminho.glob("*") if p.is_file()])
        if comando == "deletefile":
            caminho.unlink()
            return
        assert comando in ("moveto", "copyto") and "--immutable" in args
        assert not caminho.exists(), f"sobrescrita de {caminho}"
        caminho.parent.mkdir(parents=True, exist_ok=True)
        origem = Path(args[-2])
        if comando == "moveto":
            origem.rename(caminho)
        else:
            if falhar and (mudanca == "falha antes de copiar" or "parte 2 de" in caminho.name and multipartes):
                raise OSError("falha antes de gravar o substituto")
            shutil.copyfile(origem, caminho)
            if falhar and mudanca == "confirmação perdida":
                raise OSError("confirmação do substituto perdida")

    monkeypatch.setattr(drive_pdfs, "_rclone", rclone)
    if mudanca == "todos cancelados":
        monkeypatch.setattr(entrega_drive, "rclone", rclone)
        publicador = entrega_drive.EntregaDrive(raiz, str(destino))
        anexos = {a.relative_to(raiz).as_posix(): entrega_drive.assinatura(a) for a in mes.glob("*.xml")}
        campos = {"status": "concluido", "detalhes": {"nfe_saida": {"situacao": "concluido"}}}
        publicador.registrar({"id": str(uuid4()), "tentativa_id": str(uuid4())}, campos, {"nfe_saida": anexos})
        mensagens = []

        def atualizar(_, resultado):
            mensagens.append(dict(resultado))
            return True

        assert drive_pdfs.reconciliar(raiz, str(destino)) == 0
        assert antigo.read_bytes() == bytes_anteriores  # falta o evento remoto
        publicador.processar(atualizar)
        assert mensagens[-1]["mensagem"] == entrega_drive.AGUARDANDO_DANFE
        assert "status" not in mensagens[-1] and antigo.exists()
    else:
        pasta_remota = destino / mes.relative_to(raiz)
        for anexo in mes.glob("*.xml"):
            shutil.copyfile(anexo, pasta_remota / anexo.name)
    if falhar:
        assert drive_pdfs.reconciliar(raiz, str(destino)) == 1
        if mudanca == "falha antes de copiar":
            assert antigo.read_bytes() == bytes_anteriores
        elif multipartes:
            assert len(originais) == 2
            assert antigo.read_bytes() == (raiz / relativo).read_bytes() != bytes_anteriores
            assert not (destino / next(reversed(originais))).exists()
            assert {p.read_bytes() for p in (destino / "_diagnostico").rglob("*.pdf")} == set(originais.values())
        else:
            assert antigo.read_bytes() == (raiz / relativo).read_bytes()
            (reservado,) = (destino / "_diagnostico").rglob("*.pdf")
            assert reservado.read_bytes() == bytes_anteriores
        falhar = False
    for _ in range(2):
        assert drive_pdfs.reconciliar(raiz, str(destino)) == 0
    if mudanca == "todos cancelados":
        assert not antigo.exists()
        publicador.processar(atualizar)
        assert mensagens[-1]["status"] == "concluido"
    elif mudanca == "arquivo do escritório":
        assert antigo.read_bytes() == _pdf(900)
    else:
        for caminho, dados in originais.items():
            assert (destino / caminho).read_bytes() == (raiz / caminho).read_bytes() != dados
    assert escritorio.read_bytes() == _pdf(901)
    assert not list((destino / "_diagnostico").rglob("*.pdf"))


@pytest.mark.usefixtures("agrupado_nfe_atf_ligado")  # PO-78-23: ramo condicional
def test_rv78_08_estado_auxiliar_e_temporarios_nao_chegam_ao_destino_mas_o_aviso_chega(raiz, pasta, render, tmp_path):
    """RV78-08 (P2): conjunto.json (registro interno) não é documento fiscal nem entregável; '.v2-*' também não. O
    'aviso do sistema.txt' É entregável e precisa chegar (controle contra 'excluir todo .txt')."""
    destino = tmp_path / "drive"
    _rodar(pasta, [1, 2, 3])
    _rodar(pasta, [1, 2, 3, 4])  # gera aviso de nota tardia
    (_pdfs(pasta) / ".v2-residuo.pdf").write_bytes(b"%PDF-parcial")
    _sincronizar(raiz, destino)
    levados = sorted(p.relative_to(destino).as_posix() for p in destino.rglob("*") if p.is_file())
    assert not [n for n in levados if n.endswith(arquivos.CONJUNTO_PDF)], "conjunto.json foi entregue: " + str([n for n in levados if "conjunto" in n])
    assert not [n for n in levados if "/.v2-" in n or n.startswith(".v2-")], "temporário '.v2-*' foi entregue"
    assert any(n.endswith(arquivos.AVISO_DO_SISTEMA) for n in levados), "aviso do sistema.txt deixou de ser entregue"


def test_rv78_07_drive_sh_mantem_exclusao_do_diagnostico_e_nao_apaga_por_idade():
    """Controle estático do contrato atual de servidor/drive.sh (para a correção não perder o que já vale)."""
    sub, op = _comando_drive()
    assert "_diagnostico/**" in op.get("--exclude", [])
    assert "--min-age" in op
