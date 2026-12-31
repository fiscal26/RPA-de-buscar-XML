"""Troca da pasta de PDFs do ATF, recuperação e avisos (PR 78, RV78-01/02/03/05/08).

Complementa test_rv78_integridade.py (oráculos do revisor independente) com o que é próprio do desenho adotado:
- a pasta <tipo>/PDF só é trocada inteira, já verificada (rascunho em <tipo>/_diagnostico/novo/PDF);
- o registro do conjunto, os rascunhos e a pasta anterior ficam em <tipo>/_diagnostico, fora do que vai ao Drive;
- PDF danificado sai da entrega, é refeito dos XML e avisado (aviso do sistema + resultado da rodada);
- uma execução que caiu deixa sobra que a seguinte recolhe, sem apagar o que não é do robô.
Reaproveita os insumos sintéticos do módulo do revisor (cada nota tem um PDF de uma página com largura própria).
"""
from __future__ import annotations

import os
import shutil
from pathlib import Path

import pytest

import arquivos
import pdf_fiscal
from test_rv78_integridade import (BASE_CTE, BASE_NFE, COMP, CTX, EMPRESA, IE_EMPRESA, NOME, OUTRA, _avisos, _chave,  # noqa: F401
                                   _coerente, _envelhecer, _esperado, _mes, _observado, _originais, _pasta_tipo, _pdf,
                                   _pdfs, _rodar, _sincronizar, _visto_no_drive, pasta, quedas, raiz, render)  # fixtures
from util import cte


def _estado(pasta) -> Path:
    return _pasta_tipo(pasta) / arquivos.PASTA_ESTADO


@pytest.mark.usefixtures("agrupado_nfe_atf_ligado")  # PO-78-23: ramo condicional
def test_registro_rascunho_e_pasta_anterior_ficam_fora_da_entrega(pasta, render):
    _rodar(pasta, [1, 2, 3])
    assert (_estado(pasta) / arquivos.CONJUNTO_PDF).is_file()
    assert not (_pdfs(pasta) / arquivos.CONJUNTO_PDF).exists()
    _rodar(pasta, [1, 2, 3, 4])
    assert sorted(p.name for p in _pdfs(pasta).iterdir()) == [f"{NOME} - parte 1 de 1.pdf"]
    assert not (_estado(pasta) / "novo").exists() and not (_estado(pasta) / "antigo").exists()


@pytest.mark.usefixtures("agrupado_nfe_atf_ligado")  # PO-78-23: ramo condicional
def test_queda_na_segunda_troca_devolve_o_conjunto_anterior(pasta, render, monkeypatch):
    """Falha ao pôr a pasta nova no lugar: a anterior volta inteira e nenhuma sobra fica."""
    _rodar(pasta, [1, 2, 3])
    falhou = []
    renomear = os.rename

    def rename(origem, destino, *a, **k):
        d = Path(destino)
        if d.name == arquivos.PASTA_PDF and d.parent.name != "antigo" and not falhou:
            falhou.append(1)  # só a primeira vez: a devolução da pasta anterior precisa funcionar
            raise OSError("troca interrompida")
        return renomear(origem, destino, *a, **k)

    with monkeypatch.context() as falha:  # não desfaz o renderizador sintético da fixture
        falha.setattr(os, "rename", rename)
        with pytest.raises(OSError):
            _rodar(pasta, [1, 2, 3, 4])
    assert falhou
    _coerente(pasta, [[1, 2, 3]])
    assert not (_estado(pasta) / "novo").exists() and not (_estado(pasta) / "antigo").exists()
    _rodar(pasta, [1, 2, 3, 4])
    _coerente(pasta, [[1, 2, 3, 4]])


@pytest.mark.usefixtures("agrupado_nfe_atf_ligado")  # PO-78-23: ramo condicional
def test_queda_dura_entre_as_duas_trocas_e_recolhida_na_proxima_execucao(pasta, render):
    """O processo morreu depois de tirar a pasta de PDFs do lugar e antes de pôr a nova: a próxima devolve a anterior
    sem renderizar de novo e o escritório não fica sem PDF."""
    _rodar(pasta, [1, 2, 3])
    antiga = _estado(pasta) / "antigo"
    antiga.mkdir()
    _pdfs(pasta).rename(antiga / arquivos.PASTA_PDF)
    (_estado(pasta) / "novo" / arquivos.PASTA_PDF).mkdir(parents=True)
    assert not _pdfs(pasta).exists()
    render.chamadas.clear()
    _rodar(pasta, [1, 2, 3])
    _coerente(pasta, [[1, 2, 3]])
    assert render.chamadas == []
    assert not (_estado(pasta) / "novo").exists() and not (_estado(pasta) / "antigo").exists()


@pytest.mark.usefixtures("agrupado_nfe_atf_ligado")  # PO-78-23: ramo condicional
def test_arquivo_alheio_na_pasta_de_pdfs_atravessa_a_troca(pasta, render):
    _rodar(pasta, [1, 2])
    (_pdfs(pasta) / "anotacao do escritorio.txt").write_text("minha", encoding="utf-8")
    (_pdfs(pasta) / "separados").mkdir()
    (_pdfs(pasta) / "separados" / "x.pdf").write_bytes(b"x")
    _rodar(pasta, [1, 2, 3])
    assert (_pdfs(pasta) / "anotacao do escritorio.txt").read_text(encoding="utf-8") == "minha"
    assert (_pdfs(pasta) / "separados" / "x.pdf").read_bytes() == b"x"
    _coerente(pasta, [[1, 2, 3]])


@pytest.mark.usefixtures("agrupado_nfe_atf_ligado")  # PO-78-23: ramo condicional
def test_avulso_legado_de_nota_sem_pdf_fica_e_o_das_demais_sai(pasta, render):
    """O conjunto substitui os PDFs avulsos das versões anteriores, menos o de nota que não conseguiu entrar nele."""
    _rodar(pasta, [1, 2])
    (_pdfs(pasta) / f"{_chave(1)}.pdf").write_bytes(_pdf(BASE_NFE + 1))
    (_pdfs(pasta) / f"{_chave(2)}.pdf").write_bytes(_pdf(BASE_NFE + 2))
    render.falhar = {2}
    _rodar(pasta, [1, 2, 3])
    nomes = {p.name for p in _pdfs(pasta).iterdir()}
    assert f"{_chave(2)}.pdf" in nomes and f"{_chave(1)}.pdf" not in nomes
    assert _chave(2) in _avisos(pasta)


@pytest.mark.usefixtures("agrupado_nfe_atf_ligado")  # PO-78-23: ramo condicional
def test_temporarios_orfaos_sao_recolhidos(pasta, render):
    _rodar(pasta, [1, 2])
    (_pdfs(pasta) / ".v2-a.pdf").write_bytes(b"%PDF-parcial")
    (_pasta_tipo(pasta) / ".v2-b.txt").write_text("parcial", encoding="utf-8")
    (_estado(pasta) / ".v2-c.json").write_text("{", encoding="utf-8")
    (_mes(pasta) / "NF-e Saida - R$ 20,00" / ".v2-d.pdf").write_bytes(b"x")
    _rodar(pasta, [1, 2, 3])
    assert not list(Path(pasta).rglob(".v2-*"))


@pytest.mark.usefixtures("agrupado_nfe_atf_ligado")  # PO-78-23: ramo condicional
@pytest.mark.parametrize("dano", ["zero", "outra_nota"])
def test_parte_danificada_e_refeita_avisada_e_informada_na_rodada(pasta, render, dano):
    _rodar(pasta, list(range(1, 52)), valores={51: 0.0})  # 51 notas: duas partes
    parte = _pdfs(pasta) / f"{NOME} - parte 2 de 2.pdf"
    parte.write_bytes(b"" if dano == "zero" else _pdf(BASE_NFE + 999))
    r = _rodar(pasta, list(range(1, 52)), valores={51: 0.0})
    _coerente(pasta, [list(range(1, 52))])
    assert r["pdfs"] == 2 and r["pdf_pendente"] == []
    assert r["pdf_refeitos"] and "parte 2 de 2" in r["pdf_refeitos"][0]
    aviso = _avisos(pasta)
    assert "foram refeitos a partir dos XML" in aviso and "parte 2 de 2.pdf" in aviso
    # repetição: nada novo, o aviso e o registro do ocorrido continuam, e o refeito não é anunciado de novo
    r = _rodar(pasta, list(range(1, 52)), valores={51: 0.0})
    assert r["pdfs"] == 0 and r["pdf_refeitos"] == [] and "parte 2 de 2.pdf" in _avisos(pasta)


@pytest.mark.usefixtures("agrupado_nfe_atf_ligado")  # PO-78-23: ramo condicional
def test_as_duas_partes_danificadas_e_uma_nota_tardia_viram_um_conjunto_so(pasta, render):
    antigo = list(range(2, 62))
    _rodar(pasta, antigo, valores={1: 0.0})
    for n in (1, 2):
        (_pdfs(pasta) / f"{NOME} - parte {n} de 2.pdf").write_bytes(b"lixo")
    novo = list(range(1, 62))
    r = _rodar(pasta, novo, valores={1: 0.0})
    _coerente(pasta, [novo])
    assert len(r["pdf_refeitos"]) == 2
    aviso = _avisos(pasta)
    assert aviso.count(_chave(1)) == 1  # a nota tardia continua listada uma vez


@pytest.mark.usefixtures("agrupado_nfe_atf_ligado")  # PO-78-23: ramo condicional
def test_registro_sem_hash_das_versoes_anteriores_confere_pelas_chaves_no_texto(raiz, tmp_path_factory, monkeypatch):
    """Registro gravado antes desta correção (em PDF/, sem partes_sha256): vale se as partes abrem e citam as chaves."""
    from test_conferencia_xml import _lote, _rodada
    from xml_completo import nfe  # DANFE real: o renderizador sintético do módulo do revisor não entra aqui
    monkeypatch.undo()
    monkeypatch.setattr(arquivos.drive_pdfs, "AGRUPADO_NFE_ATF", True)  # PO-78-23: o undo também desfaria o ramo condicional
    raiz = tmp_path_factory.mktemp("legado")
    _, empresa = _rodada(raiz, _lote(nfe(numero=1, valor=10, itens=1), nfe(numero=2, valor=20, itens=1)))
    (parte,) = (empresa / "112026").rglob("*parte 1 de 1.pdf")
    registro = parte.parent.parent / arquivos.PASTA_ESTADO / arquivos.CONJUNTO_PDF
    import json
    dados = json.loads(registro.read_text(encoding="utf-8"))
    dados.pop("partes_sha256")
    dados.pop("refeitos")
    (parte.parent / arquivos.CONJUNTO_PDF).write_text(json.dumps(dados), encoding="utf-8")  # onde as versões anteriores o guardavam
    registro.unlink()
    antes = parte.read_bytes()
    chamadas = []
    gerar = pdf_fiscal.gerar
    monkeypatch.setattr(pdf_fiscal, "gerar", lambda xml, modelo, *a, **k: chamadas.append(1) or gerar(xml, modelo, *a, **k))
    r, _ = _rodada(raiz, _lote(nfe(numero=1, valor=10, itens=1), nfe(numero=2, valor=20, itens=1)))
    assert chamadas == [] and parte.read_bytes() == antes  # nada foi refeito
    # com a parte trocada por um PDF que abre mas é de outra nota, o registro sem hash também reprova
    parte.write_bytes(_pdf(300))
    _rodada(raiz, _lote(nfe(numero=1, valor=10, itens=1), nfe(numero=2, valor=20, itens=1)))
    assert chamadas and parte.read_bytes() != _pdf(300)


# --------------------------------------------------------------------------------------------- CT-e individual
def _cte(pasta, n=4):
    xml = cte(OUTRA, EMPRESA, n, ie_dest=IE_EMPRESA)
    alvo = arquivos.Alvo(IE_EMPRESA, EMPRESA, ["cte_dest"])
    return lambda: arquivos.salvar_originais([("c.xml", xml)], pasta, alvo, "cte_dest", COMP)


def test_cte_danificado_e_refeito_com_aviso_e_registro_de_hash(pasta, render):
    rodar = _cte(pasta)
    r = rodar()
    assert r["pdf_pendente"] == [] and r["pdf_refeitos"] == []
    tipo = _pasta_tipo(pasta, "CT-e Destinatario")
    (arquivo,) = [p for p in (tipo / arquivos.PASTA_PDF).iterdir()]
    assert (tipo / arquivos.PASTA_ESTADO / arquivos.INDIVIDUAIS_PDF).is_file()
    arquivo.write_bytes(b"")
    r = rodar()
    assert r["pdf_refeitos"] and arquivo.name in r["pdf_refeitos"][0]
    assert arquivo.stat().st_size > 0
    assert "foram refeitos" in (tipo / arquivos.AVISO_DO_SISTEMA).read_text(encoding="utf-8-sig")
    assert rodar()["pdf_refeitos"] == []  # estável


def test_cte_danificado_que_nao_da_para_refazer_sai_da_entrega_e_e_avisado(pasta, render):
    rodar = _cte(pasta)
    rodar()
    tipo = _pasta_tipo(pasta, "CT-e Destinatario")
    (arquivo,) = [p for p in (tipo / arquivos.PASTA_PDF).iterdir()]
    arquivo.write_bytes(b"lixo")
    render.falhar = {4}
    r = rodar()
    assert not arquivo.exists()
    assert len(r["pdf_pendente"]) == 1 and r["pdf_refeitos"] == [] and arquivo.name in r["pdf_retirados"][0]  # só saiu: não foi refeito
    texto = (tipo / arquivos.AVISO_DO_SISTEMA).read_text(encoding="utf-8-sig")
    assert "Não foi possível gerar o PDF destes CT-e" in texto
    render.falhar = set()  # renderizador de volta: o PDF volta e o aviso de falha some
    r = rodar()
    assert arquivo.exists() and r["pdf_pendente"] == []
    assert "Não foi possível gerar" not in (tipo / arquivos.AVISO_DO_SISTEMA).read_text(encoding="utf-8-sig")


# --------------------------------------------------------------------------------------------- condições combinadas
@pytest.mark.usefixtures("agrupado_nfe_atf_ligado")  # PO-78-23: ramo condicional
def test_queda_na_troca_nao_chega_misturada_ao_destino(raiz, pasta, render, quedas, tmp_path):
    """Queda ao publicar o conjunto novo e cópia ao Drive no meio: o destino tem o conjunto anterior inteiro; depois da
    retomada, o novo inteiro (o total não muda, então a pasta e os nomes das partes são os mesmos)."""
    antigo, novo = list(range(2, 62)), list(range(1, 62))
    destino = tmp_path / "drive"
    _rodar(pasta, antigo, valores={1: 0.0})
    q = quedas(parte=2)
    with pytest.raises(OSError):
        _rodar(pasta, novo, valores={1: 0.0})
    assert q.disparou
    _sincronizar(raiz, destino)
    assert _visto_no_drive(destino)[0] == _esperado(antigo)
    q.desfazer()
    _rodar(pasta, novo, valores={1: 0.0})
    _sincronizar(raiz, destino)
    obs, ruins = _visto_no_drive(destino)
    assert not ruins and obs == _esperado(novo)
    assert not [p for p in destino.rglob("*") if p.is_file() and (p.name.startswith(".v2-") or p.name == arquivos.CONJUNTO_PDF)]


@pytest.mark.usefixtures("agrupado_nfe_atf_ligado")  # PO-78-23: ramo condicional
def test_cancelamento_com_parte_danificada_e_registro_perdido(pasta, render):
    """Condições juntas: nota cancelada, parte danificada e registro apagado. Fica só o conjunto das ativas, legível."""
    _rodar(pasta, [1, 2, 3, 4])
    (_estado(pasta) / arquivos.CONJUNTO_PDF).unlink()
    (_pdfs(pasta) / f"{NOME} - parte 1 de 1.pdf").write_bytes(b"lixo")
    r = _rodar(pasta, [1, 2, 3, 4], cancelar=[4])
    _coerente(pasta, [[1, 2, 3]])
    assert r["pdf_refeitos"]


@pytest.mark.usefixtures("agrupado_nfe_atf_ligado")  # PO-78-23: ramo condicional
def test_originais_nao_mudam_em_nenhum_dos_fluxos_de_recuperacao(pasta, render):
    _rodar(pasta, [1, 2, 3])
    originais = _originais(pasta)
    (_pdfs(pasta) / f"{NOME} - parte 1 de 1.pdf").write_bytes(b"")
    render.falhar_todas = True
    _rodar(pasta, [1, 2, 3])
    render.falhar_todas = False
    _rodar(pasta, [1, 2, 3, 4])
    _rodar(pasta, [1, 2, 3, 4], cancelar=[1, 2, 3, 4])
    assert all(_originais(pasta).get(n) == h for n, h in originais.items())


@pytest.mark.usefixtures("agrupado_nfe_atf_ligado")  # PO-78-23: ramo condicional
def test_queda_ao_gravar_o_registro_proposto_mantem_o_conjunto_anterior_e_converge(pasta, render, quedas):
    """RV78C-01: o registro do conjunto novo é gravado ANTES da troca da pasta. Se a execução cai nessa gravação, a pasta
    ainda é a anterior (íntegra, sem falso aviso de dano); a rodada seguinte refaz o conjunto sem nada refeito."""
    from test_rv78_integridade import _rodar, _coerente, _avisos
    _rodar(pasta, [2, 3, 4])
    with pytest.MonkeyPatch.context() as mp:
        derrubar = {"vez": 0}
        original = os.replace

        def gancho(origem, destino, *a, **k):
            if Path(destino).name == arquivos.PROXIMO_PDF:
                derrubar["vez"] += 1
                raise OSError("queda simulada no registro proposto")
            return original(origem, destino, *a, **k)
        mp.setattr(os, "replace", gancho)
        with pytest.raises(OSError):
            _rodar(pasta, [1, 2, 3, 4])
    assert derrubar["vez"] == 1
    _coerente(pasta, [[2, 3, 4]])
    res = _rodar(pasta, [1, 2, 3, 4])
    _coerente(pasta, [[1, 2, 3, 4]])
    assert res["pdf_refeitos"] == [] and "danificados" not in _avisos(pasta)
