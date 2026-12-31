"""Cenários da revisão humana de 11/12/2026 (PR 78, commit e410d07) que nenhum teste cobria exatamente. Dados fictícios."""
import json
from collections import Counter
from datetime import date
from io import BytesIO
from pathlib import Path
from zipfile import ZipFile

import pytest

import arquivos
import nfce
import nfe_emitidas
import pdf_fiscal
import test_nfce as tn
import test_nfe_emitidas as te
from test_rv78_integridade import (BASE_NFE, CTX, EMPRESA, Renderizador, _avisos, _chave, _lote, _observado, _pasta_tipo,  # noqa: F401
                                   _pdfs, _rodar, nfe_xml, pasta, raiz, render)
from util import IE_EMPRESA, chave, cte, evento_cte

EMITENTE = "22334455000199"
agrupado = pytest.mark.usefixtures("agrupado_nfe_atf_ligado")  # PO-78-23: ramo desligado na V1


def _zip(*xmls):
    buffer = BytesIO()
    with ZipFile(buffer, "w") as z:
        for n, xml in enumerate(xmls):
            z.writestr(f"{n}.xml", xml)
    return buffer.getvalue()


def _entregues(pasta_, tipo="*.pdf"):
    return [p for p in Path(pasta_).rglob(tipo) if "_diagnostico" not in p.parts]


# ------------------------------------------------------------------ cancelamento no acervo antigo: CT-e e evento que chega depois
@pytest.mark.parametrize("evento_depois", [False, True])
@pytest.mark.parametrize("na_raiz", [False, True])
def test_cte_cancelado_no_acervo_antigo_nao_volta_ao_total_nem_ao_pdf(tmp_path_factory, monkeypatch, evento_depois, na_raiz):
    monkeypatch.setattr(pdf_fiscal, "gerar", Renderizador())
    empresa, nome = tmp_path_factory.mktemp("legado"), arquivos.TIPOS["cte_dest"]
    antiga = empresa / "092026" if na_raiz else empresa / "092026" / f"{nome} - R$ 50,00"
    antiga.mkdir(parents=True)
    um, dois = (cte(EMITENTE, EMPRESA, n, ie_dest=IE_EMPRESA, valor=v) for n, v in ((1, 50), (2, 70)))
    cancelamento = evento_cte(EMITENTE, chave(EMITENTE, "2609", "57", 1))
    legado = _zip(um) if evento_depois else _zip(um, cancelamento)
    (antiga / f"{nome} 2026-09.zip").write_bytes(legado)
    lotes = [("novo.zip", _zip(um, dois)), *([("evento.zip", _zip(cancelamento))] if evento_depois else [])]
    for _ in range(2):
        r = arquivos.salvar_originais(lotes, empresa, arquivos.Alvo(IE_EMPRESA, EMPRESA, ["cte_dest"]), "cte_dest", "2026-09",
                                      periodo=(date(2026, 9, 1), date(2026, 9, 30)))
        assert (r["notas"], r["valor"]) == (1, 70.0)
        assert {p.stem for p in _entregues(empresa)} == {chave(EMITENTE, "2609", "57", 2)}
        assert any(z.read_bytes() == legado for z in empresa.rglob("*.zip")), "o ZIP antigo precisa continuar igual"


# ------------------------------------------------------------------ composição exata do DANFE agrupado
def _pdf_com_chaves(*numeros):
    from fpdf import FPDF
    pdf = FPDF()
    pdf.set_font("Helvetica", size=8)
    for n in numeros:
        pdf.add_page()
        c = _chave(n)
        pdf.cell(0, 5, " ".join(c[i:i + 4] for i in range(0, 44, 4)) if n % 2 else c)  # impressa em grupos ou corrida
    return bytes(pdf.output())


def _registro_antigo(pasta_):
    """Registro das versões anteriores: dentro de PDF/, sem hash das partes nem dos XML."""
    atual = _pasta_tipo(pasta_) / arquivos.PASTA_ESTADO / arquivos.CONJUNTO_PDF
    dados = {k: v for k, v in json.loads(atual.read_text(encoding="utf-8")).items() if k not in ("partes_sha256", "xml_sha256")}
    atual.unlink()
    (_pdfs(pasta_) / arquivos.CONJUNTO_PDF).write_text(json.dumps(dados), encoding="utf-8")


@agrupado
@pytest.mark.parametrize(("no_pdf", "vale"), [((1,), True), ((1, 2), False), ((1, 3), False), ((2,), False)])
def test_pdf_antigo_so_vale_com_exatamente_as_notas_do_conjunto(pasta, render, no_pdf, vale):
    _rodar(pasta, [1])
    _registro_antigo(pasta)
    next(_pdfs(pasta).glob("*.pdf")).write_bytes(_pdf_com_chaves(*no_pdf))
    render.falhar_todas = True
    r = _rodar(pasta, [1])
    assert bool(_entregues(pasta)) == vale and r["pdf_pendente"] == ([] if vale else [_chave(1)])
    assert r["pdf_refeitos"] == [] and "foram refeitos" not in _avisos(Path(pasta))


@agrupado
def test_sem_registro_cancelamento_e_falha_total_nao_deixam_a_cancelada_na_entrega(pasta, render):
    _rodar(pasta, [1, 2, 3])
    (_pasta_tipo(pasta) / arquivos.PASTA_ESTADO / arquivos.CONJUNTO_PDF).unlink()
    antigo = next(_pdfs(pasta).glob("*.pdf")).read_bytes()
    render.falhar_todas = True
    r = _rodar(pasta, [1, 2, 3], cancelar=[3])
    assert not _entregues(pasta) and sorted(r["pdf_pendente"]) == [_chave(1), _chave(2)]
    assert all(_chave(n) in _avisos(Path(pasta)) for n in (1, 2))
    assert any(p.read_bytes() == antigo for p in Path(pasta).rglob("*.pdf")), "o PDF sai da entrega, mas não é apagado"
    render.falhar_todas = False
    r = _rodar(pasta, [1, 2, 3], cancelar=[3])
    assert r["pdf_pendente"] == [] and _observado(pasta) == (Counter({BASE_NFE + 1: 1, BASE_NFE + 2: 1}), [])


@agrupado
def test_sem_registro_e_falha_total_a_parte_que_so_traz_notas_validas_fica(pasta, render):
    _rodar(pasta, [1, 2])
    (_pasta_tipo(pasta) / arquivos.PASTA_ESTADO / arquivos.CONJUNTO_PDF).unlink()
    parte = next(_pdfs(pasta).glob("*.pdf"))
    parte.write_bytes(_pdf_com_chaves(1, 2))
    render.falhar_todas = True
    r = _rodar(pasta, [1, 2, 3])
    assert len(_entregues(pasta)) == 1 and r["pdf_pendente"] == [_chave(3)]


@agrupado
@pytest.mark.parametrize("numero_antes", ["", "1234 "])
def test_nota_a_mais_e_vista_mesmo_com_outro_numero_ao_lado_da_chave(numero_antes):
    from fpdf import FPDF
    pdf = FPDF()
    pdf.set_font("Helvetica", size=8)
    pdf.add_page()
    for n in (1, 2):
        pdf.cell(0, 5, numero_antes + " ".join(_chave(n)[i:i + 4] for i in range(0, 44, 4)), new_x="LMARGIN", new_y="NEXT")
    dados = bytes(pdf.output())
    assert arquivos._confere_chaves(dados, [_chave(1), _chave(2)]) and not arquivos._confere_chaves(dados, [_chave(1)])
    citada = b"<NFe><infCpl>Devolucao da NF-e " + " ".join(_chave(2)[i:i + 4] for i in range(0, 44, 4)).encode() + b"</infCpl></NFe>"
    assert arquivos._confere_chaves(dados, [_chave(1)], [citada]), "a nota de devolução cita a original"
    assert not arquivos._confere_chaves(dados, [_chave(1)], [citada], {_chave(2)}), "a citada foi cancelada: pode ser a página dela"


@agrupado
def test_sem_registro_com_falha_parcial_e_xml_em_conferencia_a_cancelada_tambem_sai(pasta, render):
    _rodar(pasta, [1, 2, 3])
    (_pasta_tipo(pasta) / arquivos.PASTA_ESTADO / arquivos.CONJUNTO_PDF).unlink()
    render.falhar = {1}
    nfes = [(arquivos.ler_xml(d), d) for d in (nfe_xml(1), nfe_xml(2))]
    relatorio = {"sem_pdf": [], "refeitos": [], "retirados": []}
    arquivos._conjunto_de_nfe(nfes, _pdfs(pasta), arquivos.TIPOS["nfe_saida"], conflito=True, relatorio=relatorio)
    assert relatorio["sem_pdf"] == [_chave(1)] and _observado(pasta) == (Counter({BASE_NFE + 2: 1}), [])


@agrupado
@pytest.mark.parametrize("parcial", [False, True])
def test_nota_que_cita_a_cancelada_nao_a_segura_na_entrega(pasta, render, parcial):
    """"Substitui a NF-e cancelada tal": a citação não prova que a página da cancelada não está no PDF antigo."""
    parte = _pdfs(pasta) / f"{arquivos.TIPOS['nfe_saida']} - parte 1 de 1.pdf"
    parte.parent.mkdir(parents=True)
    parte.write_bytes(_pdf_com_chaves(1, 2, 3))
    cita = nfe_xml(1).replace(b"</infNFe>", f"<infAdic><infCpl>SUBSTITUI {_chave(3)}</infCpl></infAdic></infNFe>".encode())
    nfes = [(arquivos.ler_xml(d), d) for d in (cita, nfe_xml(2))]
    assert _chave(3).encode() in cita
    render.falhar_todas, render.falhar = not parcial, {1}
    relatorio = {"sem_pdf": [], "refeitos": [], "retirados": []}
    arquivos._conjunto_de_nfe(nfes, _pdfs(pasta), arquivos.TIPOS["nfe_saida"], conflito=True, relatorio=relatorio, outras_chaves={_chave(3)})
    assert sorted(relatorio["sem_pdf"]) == ([_chave(1)] if parcial else [_chave(1), _chave(2)])
    assert _observado(pasta)[0] == (Counter({BASE_NFE + 2: 1}) if parcial else Counter())


@agrupado
def test_agrupado_danificado_que_volta_consta_como_refeito(pasta, render):
    _rodar(pasta, [1, 2])
    parte = next(_pdfs(pasta).glob("*.pdf"))
    parte.write_bytes(b"danificado")
    render.falhar_todas = True
    for vez in (1, 2):
        r = _rodar(pasta, [1, 2])
        assert r["pdf_refeitos"] == [] and len(r["pdf_retirados"]) == (1 if vez == 1 else 0)
        assert "saíram desta pasta" in _avisos(Path(pasta))
    render.falhar_todas = False
    r = _rodar(pasta, [1, 2])
    assert len(r["pdf_refeitos"]) == 1 and "Refeito em" in _avisos(Path(pasta)) and "saíram desta pasta" not in _avisos(Path(pasta))
    assert _rodar(pasta, [1, 2])["pdf_refeitos"] == []


# ------------------------------------------------------------------ arquivo do escritório com o nome do registro
@agrupado
@pytest.mark.parametrize("registro_do_robo", [True, False])
def test_conjunto_json_do_escritorio_fica_quando_todas_as_notas_sao_canceladas(pasta, render, registro_do_robo):
    _rodar(pasta, [1, 2])
    particular = b'{"anotacao": "do escritorio"}'
    (_pdfs(pasta) / arquivos.CONJUNTO_PDF).write_bytes(particular)
    if not registro_do_robo:
        (_pasta_tipo(pasta) / arquivos.PASTA_ESTADO / arquivos.CONJUNTO_PDF).unlink()
    for _ in range(2):
        _rodar(pasta, [1, 2], cancelar=[1, 2])
        assert [p.read_bytes() for p in _entregues(pasta, arquivos.CONJUNTO_PDF)] == [particular]
        assert not _entregues(pasta)


@agrupado
def test_registro_antigo_do_robo_continua_saindo_da_entrega(pasta, render):
    _rodar(pasta, [1, 2])
    _registro_antigo(pasta)
    _rodar(pasta, [1, 2], cancelar=[1, 2])
    assert not _entregues(pasta) and not _entregues(pasta, arquivos.CONJUNTO_PDF)


# ------------------------------------------------------------------ PDF danificado que não pôde ser refeito
def _rodada_cte(raiz_, com_drive):
    """Do anexo ao resultado, pelo mesmo caminho da rodada real."""
    from atf_pb import Envio, Recolha
    from robo_xml import Executor, Trabalho
    t = Trabalho(IE_EMPRESA, "Empresa fictícia", "teste", "fictícia", ["cte_dest"], date(2026, 9, 1), date(2026, 9, 30), EMPRESA, contexto=CTX)
    ex = Executor({"pastas": {"destino": str(raiz_)}, "atf": {"leituras_mensagens": 1}})
    ex.confirmar_entrega_drive = com_drive
    k = (t.ie, "cte_dest")
    recolha = Recolha(respostas={k: _lote(cte(EMITENTE, EMPRESA, 1, ie_dest=IE_EMPRESA))})
    destinos = ex._salvar_recolha([t], [arquivos.Alvo(t.ie, EMPRESA, t.tipos)], recolha, salvar_empresas=False)
    r = ex._resultado(t, {k: Envio(*k)}, destinos, recolha, set())
    return r, raiz_ / r.pasta


@pytest.mark.parametrize(("com_drive", "status"), [(True, "erro"), (False, "concluido")])  # sem Drive, o robô só promete o XML
def test_cte_danificado_sem_refazer_nao_e_anunciado_como_refeito_e_a_retomada_avisa(raiz, render, com_drive, status):
    r, empresa = _rodada_cte(raiz, com_drive)
    assert r.status == "concluido" and "pdf" not in r.detalhes["cte_dest"]
    (pdf,) = _entregues(empresa)
    pdf.write_bytes(b"danificado")
    render.falhar_todas = True
    for vez in (1, 2):  # na segunda, o arquivo já não está lá: continua faltando, sem novo "retirado"
        r, _ = _rodada_cte(raiz, com_drive)
        assert not _entregues(empresa) and r.status == status
        assert r.detalhes["cte_dest"]["pdf"] == {"pendentes": 1, "chaves": [pdf.stem], "refeitos": []}
        assert "PDF de 1 nota(s) ainda não foi gerado" in r.mensagem and "refeito" not in r.mensagem
        assert ("retirado(s) da pasta" in r.mensagem) == (vez == 1)
        aviso = _avisos(empresa)
        assert "refeitos a partir" not in aviso and "Refeito em" not in aviso and f"- {pdf.name}\n" in aviso and "saíram desta pasta" in aviso
    render.falhar_todas = False
    r, _ = _rodada_cte(raiz, com_drive)
    assert r.status == "concluido" and _entregues(empresa) == [pdf] and "1 PDF(s) danificado(s) refeito(s)" in r.mensagem
    assert r.detalhes["cte_dest"]["pdf"] == {"pendentes": 0, "chaves": [], "refeitos": r.detalhes["cte_dest"]["pdf"]["refeitos"]}
    assert "Refeito em" in _avisos(empresa) and "saíram desta pasta" not in _avisos(empresa)
    r, _ = _rodada_cte(raiz, com_drive)
    assert "pdf" not in r.detalhes["cte_dest"], "o refeito é anunciado uma vez"


@pytest.mark.parametrize("separador", ["", " ", ".", "&#160;"])
@pytest.mark.parametrize("falha", [False, True])
def test_dacte_complementar_que_cita_outro_cte_nao_e_danificado(tmp_path, monkeypatch, falha, separador):
    """DACTE real da biblioteca, sem registro: a chave do CT-e original aparece na observação."""
    import xml_completo
    original = xml_completo.chave("57", 99)
    citacao = separador.join(original[i:i + 4] for i in range(0, 44, 4))
    xml = xml_completo.cte(1)
    citando = xml.replace(b"</ide>", f"</ide><compl><ObsCont xCampo='obs'><xTexto>COMPLEMENTAR AO CT-E {citacao}</xTexto></ObsCont></compl>".encode(), 1)
    info, valido = arquivos.ler_xml(citando), pdf_fiscal.gerar(citando, "57")
    assert original in arquivos._chaves_no_texto(valido)[0].replace(".", ""), "a observação precisa sair impressa"
    arquivo = tmp_path / "092026" / "CT-e" / arquivos.PASTA_PDF / f"{info.chave}.pdf"
    arquivo.parent.mkdir(parents=True)
    arquivo.write_bytes(valido)
    monkeypatch.setattr(pdf_fiscal, "gerar", lambda *a, **k: None if falha else _pdf_com_chaves(1))
    relatorio = {"sem_pdf": [], "refeitos": [], "retirados": []}
    arquivos._pdfs_individuais([(info, citando)], arquivo.parent, relatorio)
    assert arquivo.read_bytes() == valido and relatorio == {"sem_pdf": [], "refeitos": [], "retirados": []}
    if separador in ("", " "):  # sem a citação no XML, a chave a mais é de outro documento
        arquivos._pdfs_individuais([(info, xml)], arquivo.parent, relatorio)
        assert not arquivo.exists() if falha else arquivo.read_bytes() != valido


# ------------------------------------------------------------------ monitores
def test_ultima_consulta_do_vago_no_dia_2_acontece_mesmo_com_a_cota_curta():
    """A cota acaba nas notas novas. As rodadas seguintes do próprio dia 2 chegam ao número, e a nota que apareceu entra."""
    notas = {n: {"chave": tn.chave(n, "2611" if n < 14 else "2612")} for n in range(10, 40)}
    s = nfce.EstadoSerie("001", tn.chave(13, "2611"), maior_numero=13, menor_consultado=1, vagos=[12], conhecidos={10, 11, 13},
                         vagos_estado={"12": {"visto": "2026-11-30", "ultima": "2026-12-01"}})
    for rodada in range(1, 13):
        try:
            nfce.descobrir(tn._cliente(tn.SvrsFalsa(notas), limite=5), s, historico=5, tolerancia=3, hoje=date(2026, 12, 2))
        except nfce.Pausa:
            assert not s.vagos_estado.get("12", {}).get("encerrado"), "encerrado sem a última consulta"
        s.conhecidos |= set(s.achadas)
        s.maior_numero = max(s.conhecidos)
        if 12 in s.conhecidos:
            break
    assert 12 in s.conhecidos and rodada > 1, "a primeira rodada precisa ter acabado na cota"


class _Muda:
    """A SEFAZ responde 999 só para uma nota; as outras têm resposta."""

    def __init__(self, svrs, nota):
        self.svrs, self.nota = svrs, nota

    def __getattr__(self, nome):
        return getattr(self.svrs, nome)

    def post(self, url, data, headers, timeout):
        r = self.svrs.post(url, data, headers, timeout)
        return tn.Resposta(tn._ret("999", "Rejeicao: erro nao catalogado", self.nota)) if self.nota in data.decode() else r


@pytest.mark.parametrize("monitor", ["nfce", "emitidas"])
@pytest.mark.parametrize("pendente", [False, True])
def test_reconsultar_so_termina_quando_a_sefaz_respondeu_sobre_todas(tmp_path, monitor, pendente):
    if monitor == "nfce":
        chaves = [tn.chave(n) for n in range(2570, 2582)]
        svrs = _Muda(tn.SvrsFalsa({n: {"chave": tn.chave(n)} for n in range(2570, 2582)}), chaves[5])
        empresa = tn._reconsulta({c: False for c in chaves}) | {"reconsultar": True, "danfe": False}
        rodar = lambda s, e: nfce.monitorar(tn._cliente(s), e, tmp_path, {"historico": 0, "tolerancia": 0})  # noqa: E731
    else:
        chaves = [te.chave(n) for n in range(6989, 6999)]
        svrs = _Muda(te.SvrsFalsa({n: {"chave": te.chave(n)} for n in range(6989, 6999)}), chaves[5])
        empresa = te._empresa(reconsultar=True, baixar_xml=False, conhecidos={"001": [*range(6989, 6999)]},
                              situacao=[{"chave": c, "pendente": False} for c in chaves])
        rodar = lambda s, e: nfe_emitidas.monitorar(te._cliente(s), e, tmp_path, {"historico": 0, "tolerancia": 0}, portal=None)  # noqa: E731
    for x in empresa["situacao"]:
        x["pendente"] = pendente and x["chave"] == chaves[5]
    r = rodar(svrs, empresa)
    conferidas = {c for c, n in r.notas.items() if n.situacao_consultada}
    assert r.status == "ok" and set(chaves) - conferidas == {chaves[5]}
    # a pendente volta sozinha em seis horas, com ou sem pedido
    assert (r.reconsultado, r.espera_minutos) == (pendente, 0)
    assert ("a SEFAZ não respondeu sobre 1 nota(s)" in r.mensagem) == (not pendente) and "999" not in r.mensagem
    # a consulta seguinte traz do banco só a que faltou; com resposta, o pedido termina
    r = rodar(svrs.svrs, empresa | {"situacao": [{"chave": chaves[5], "pendente": False}]})
    assert r.reconsultado and r.notas[chaves[5]].situacao_consultada and "não respondeu" not in r.mensagem
