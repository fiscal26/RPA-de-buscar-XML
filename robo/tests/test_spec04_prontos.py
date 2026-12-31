"""Spec 04, item 11 (P07): quais serviços podem ir à pasta antes do fim do pedido. Dados fictícios."""
from datetime import date

import pytest

import arquivos
from armazenamento import ContextoArmazenamento
from atf_pb import Envio, Recolha
from robo_xml import Executor, Trabalho
from test_conferencia_xml import CNPJ, ORG, _lote
from util import IE_EMPRESA
from xml_completo import nfe

OUTRA = nfe(numero=1, valor=150, itens=1)


def _prontos(raiz, monkeypatch, *, muda=None, incerta=False, versoes=(), falta=False):
    contexto = ContextoArmazenamento("portal", ORG, "sefaz_pb", "ie", IE_EMPRESA, "Empresa fictícia", "7")
    t = Trabalho(IE_EMPRESA, "Empresa fictícia", "teste", "fictícia", ["nfe_saida", "nfe_entrada"], date(2026, 11, 1), date(2026, 11, 30), CNPJ, contexto=contexto)
    executor = Executor({"pastas": {"destino": str(raiz)}, "atf": {"leituras_mensagens": 1}})
    executor.confirmar_entrega_drive = True
    k, outra = (t.ie, "nfe_saida"), (t.ie, "nfe_entrada")
    recolha = Recolha(respostas={} if falta else {k: _lote(nfe(numero=1, valor=100, itens=1), *versoes)}, incertas={k} if incerta else set())
    destinos = executor._salvar_recolha([t], [arquivos.Alvo(t.ie, CNPJ, t.tipos)], recolha, salvar_empresas=False)
    certo = executor._salvar_originais
    monkeypatch.setattr(executor, "_salvar_originais", lambda *a, **c: certo(*a, **c) | (muda or {}))
    r = executor._resultado(t, {x: Envio(*x) for x in (k, outra)}, destinos, recolha, {outra, *([k] if falta else [])}, final=False)
    assert r.pendente
    return r.prontos, r.detalhes["nfe_saida"]["situacao"]


@pytest.mark.parametrize("caso, esperado", [
    ({}, ({"nfe_saida"}, "concluido")),
    ({"muda": {"pdf_pendente": ["1"]}}, ({"nfe_saida"}, "erro")),  # o XML está completo e não espera o PDF
    ({"muda": {"pdf_pendente": ["1"], "ilegiveis": ["x.xml"]}}, (set(), "erro")),
    ({"muda": {"pdf_pendente": ["1"]}, "incerta": True}, (set(), "erro")),
    ({"muda": {"pdf_pendente": ["1"]}, "versoes": (OUTRA,)}, (set(), "erro")),
    ({"muda": {"ilegiveis": ["x.xml"]}}, (set(), "erro")),
    ({"incerta": True}, (set(), "erro")),
    ({"falta": True}, (set(), "aguardando")),
])
def test_so_o_servico_com_os_xml_completos_esta_pronto(tmp_path, monkeypatch, caso, esperado):
    assert _prontos(tmp_path, monkeypatch, **caso) == esperado
