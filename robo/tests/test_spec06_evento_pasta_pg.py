"""Spec 06, R48 na pasta nova: o evento de cancelamento que chega antes da nota aparece com ela, uma vez, na saída e na entrada.
Oráculo: abre os bytes do Drive de mentira e conta cada nota e cada evento. Dados fictícios."""
from collections import Counter

import pytest

import arquivos
from test_spec03_publicador_pg import CNPJ, OUTRO, amb, lab, nota, pg, pytestmark, zipar  # noqa: F401
from util import evento, nfe


def _itens(lab):
    c = Counter()
    for nome, d in lab.visivel().items():
        for _, x in arquivos.extrair(d, nome):
            i = arquivos.ler_xml(x)
            c[("evento" if i.evento else "nota", i.chave[25:34].lstrip("0"))] += 1
    return c


def recebida(n):
    return nfe(OUTRO, CNPJ, n)


@pytest.mark.parametrize("servico, fazer, autor", [("nfe_saida", nota, CNPJ), ("nfe_entrada", recebida, OUTRO)])
def test_evento_antes_da_nota(lab, servico, fazer, autor):
    ev = ("ev.xml", evento(autor, arquivos.ler_xml(fazer(1)).chave))
    lab.entregar(ev, servico=servico)
    antes = _itens(lab)
    assert not [i for i in antes if i[0] == "nota"]
    certo = Counter({("evento", "1"): 1, ("nota", "1"): 1, ("nota", "2"): 1})
    # o pedido da nota leva junto o evento guardado (salvar_originais)
    assert lab.entregar(("n.zip", zipar(fazer(1), fazer(2))), ev, servico=servico) == []
    assert _itens(lab) == certo, lab.visivel().keys()
    assert lab.entregar(("t.zip", zipar(ev[1], fazer(1), fazer(2))), servico=servico) == []  # o mês inteiro de novo
    assert _itens(lab) == certo, lab.visivel().keys()
    assert not [c for c in lab.visivel() if "Conferir" in c or "_diagnostico" in c or c.endswith(".json")]


def test_evento_de_entrada_sozinho_espera_a_nota(lab):
    fora = lab.entregar(("ev.xml", evento(OUTRO, arquivos.ler_xml(recebida(1)).chave)), servico="nfe_entrada")
    assert _itens(lab) == Counter() and lab.pendentes() == "0", fora
