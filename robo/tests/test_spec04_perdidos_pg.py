"""Spec 04, itens 9 e 10: o que fazer quando o original se perdeu. Banco real e Drive de mentira. Dados fictícios."""
from __future__ import annotations

import json
from collections import Counter

import pytest

import arquivos
import pdf_fiscal
from publicador_pasta import Pendente
from test_spec03_documentos_pg import AVISO, entregar, um_cte
from test_spec03_publicador_pg import (DUAS_E_NOVA_1, OUTRO, UM_DOIS, Queda, amb, lab, nfe, nota, pg,  # noqa: F401
                                       pytestmark, zipar)

NAO_ENTROU = "NOTAS COM VERSÃO MAIS NOVA QUE AINDA NÃO ENTROU"
CHAVE_1 = arquivos.ler_xml(nota(1)).chave


def aviso(lab):  # noqa: F811
    """Como em test_spec03_documentos_pg, sem exigir nomes únicos: a cópia que o escritório alterou fica ao lado da nova."""
    return "".join(d.decode("utf-8-sig") for c, ds in lab.real.arvore().items() for d in ds if c.endswith(AVISO))


def _escolher(lab, n):  # noqa: F811
    lab.sql(f"select xml_pasta_escolher_versao(pasta_id, competencia, item, versoes->{n}->>'versao', array(select v->>'versao' from jsonb_array_elements(versoes) v)) "
            "from xml_pasta_conferencias")


def _na_pasta(lab):  # noqa: F811
    return [d for ds in lab.real.arvore().values() for d in ds]


@pytest.fixture
def preso(lab):  # noqa: F811
    """O ZIP com as notas 1 e 2 foi entregue; o original se perdeu no servidor e o escritório alterou a cópia do Drive."""
    lab.entregar(UM_DOIS)
    [a.unlink() for a in lab.raiz.rglob("a.zip")]
    lab.real.f[lab.real.achar("a.zip")]["dados"] = b"alterado pelo escritorio"
    return lab


def _estado(lab):  # noqa: F811
    return lab.sql("select string_agg(nome || ':' || estado, ' ' order by nome) from xml_publicacoes where nome not like 'Aviso%'")


# ---------------------------------------------------------------- item 9: ZIP que não pode ser desfeito
@pytest.mark.parametrize("de_outra_empresa", [(), (nfe(OUTRO, OUTRO, 50),)])
def test_so_a_nota_que_desfaria_o_zip_espera_e_o_resto_do_pedido_segue(preso, de_outra_empresa):
    """Mesmo quando o arquivo novo sairia inteiro: ele traz a versão que não pode entrar."""
    [fora] = preso.entregar(("d.zip", zipar(nota(1, status="101"), nota(7), *de_outra_empresa)))
    assert fora.endswith("d.zip"), "a versão nova da nota só existe neste arquivo"
    assert _estado(preso).count("publicada") == 2 and "a.zip:publicada" in _estado(preso)
    [solta] = [d for n, d in preso.visivel().items() if n.endswith(".xml")]
    assert solta == nota(7)
    texto = aviso(preso)
    assert NAO_ENTROU in texto and CHAVE_1 in texto.split(NAO_ENTROU)[1] and texto.count("- chave") == 1
    assert (preso.pendentes(), preso.separados()) == ("0", [])


def test_o_mes_pedido_de_novo_traz_tudo_e_o_aviso_sai(preso):
    preso.entregar(DUAS_E_NOVA_1)
    mes = zipar(nota(1, status="101"), nota(2))
    assert preso.entregar(("mes.zip", mes)) == []
    assert NAO_ENTROU not in aviso(preso)
    assert _na_pasta(preso).count(mes) == 1 and b"alterado pelo escritorio" in _na_pasta(preso), "o que o escritório alterou fica como está"
    assert preso.sql("select count(*) from xml_publicacoes where estado='publicada'") == "1"


def test_nota_igual_que_veio_no_pedido_serve_no_lugar_da_que_estava_no_zip(preso):
    preso.entregar(("d.zip", zipar(nota(1, status="101"), nota(2), nfe(OUTRO, OUTRO, 50))))
    soltas = Counter(d for n, d in preso.visivel().items() if n.endswith(".xml"))
    assert soltas == Counter([nota(1, status="101"), nota(2)]) and NAO_ENTROU not in aviso(preso)


def test_nota_igual_pode_vir_em_outro_arquivo_do_mesmo_pedido(preso):
    preso.entregar(DUAS_E_NOVA_1, ("e.zip", zipar(nota(2), nfe(OUTRO, OUTRO, 51))))
    assert Counter(d for n, d in preso.visivel().items() if n.endswith(".xml")) == Counter([nota(1, status="101"), nota(2)])


def test_nota_igual_guardada_no_servidor_por_outro_pedido_serve(preso):
    preso.acervo("corrompido.zip", b"PK\x03\x04lixo")
    preso.acervo("outro.zip", zipar(nota(2)))
    preso.entregar(DUAS_E_NOVA_1)
    assert Counter(d for n, d in preso.visivel().items() if n.endswith(".xml")) == Counter([nota(1, status="101"), nota(2)])


def test_nota_diferente_no_servidor_nao_serve(preso):
    preso.acervo("outro.zip", zipar(nota(2, valor=5.0)))
    preso.entregar(DUAS_E_NOVA_1)
    assert NAO_ENTROU in aviso(preso) and preso.visivel() == {"a.zip": b"alterado pelo escritorio"}


def test_com_a_copia_do_drive_intacta_o_zip_e_desfeito(lab):  # noqa: F811
    lab.entregar(UM_DOIS)
    [a.unlink() for a in lab.raiz.rglob("a.zip")]
    lab.entregar(DUAS_E_NOVA_1)
    assert set(lab.visivel().values()) == {nota(1, status="101"), nota(2)} and NAO_ENTROU not in aviso(lab)


def test_drive_fora_do_ar_nao_e_zip_perdido(preso, monkeypatch):
    monkeypatch.setattr(preso.real, "baixar", lambda i: (_ for _ in ()).throw(OSError("rede")))
    with pytest.raises(OSError, match="rede"):
        preso.entregar(DUAS_E_NOVA_1)
    assert NAO_ENTROU not in aviso(preso)


def test_escolha_que_desfaria_o_zip_volta_a_esperar_e_o_mes_pedido_de_novo_a_devolve(lab):  # noqa: F811
    lab.entregar(UM_DOIS)
    lab.entregar(("e.zip", zipar(nota(1, valor=999.0))))
    [a.unlink() for a in lab.raiz.rglob("a.zip")]
    lab.real.f[lab.real.achar("a.zip")]["dados"] = b"alterado"
    _escolher(lab, 1)
    lab.robo.retomar()
    vale, versoes = lab.sql("select coalesce(vale, '-') || ' ' || versoes::text from xml_pasta_conferencias").split(" ", 1)
    assert vale == "-" and [bool(v.get("indisponivel")) for v in json.loads(versoes)] == [False, True]
    assert "a.zip:publicada" in _estado(lab) and lab.pendentes() == "0"
    n = lab.vigia.n
    lab.robo.retomar()
    assert lab.vigia.n == n + 1, "não insiste a cada passada"
    lab.entregar(("mes.zip", zipar(nota(1, valor=999.0), nota(2))))
    assert not any(v.get("indisponivel") for v in json.loads(lab.sql("select versoes::text from xml_pasta_conferencias")))
    _escolher(lab, 1)
    lab.robo.retomar()
    assert lab.sql("select aplicada from xml_pasta_conferencias") == "t" and nota(1, valor=999.0) in [x for d in _na_pasta(lab) for _, x in arquivos.extrair(d, "x")]


# ---------------------------------------------------------------- item 10: PDF perdido depois de separado
@pytest.fixture
def cte_escolhido(lab, monkeypatch):  # noqa: F811
    """Queda logo depois da decisão que gerou o PDF, com os bytes separados perdidos."""
    monkeypatch.setattr(arquivos, "GERAR_PDF", True)
    gerados = []

    def gerar(xml, modelo):
        gerados.append(xml)
        return b"%%PDF-%d" % len(gerados)
    monkeypatch.setattr(pdf_fiscal, "gerar", gerar)
    (x, lab.ch), (y, _) = um_cte(1), um_cte(1, valor=99.0)
    entregar(lab, *lab.pedido(("c.zip", zipar(x)), servico="cte_rem"))
    entregar(lab, *lab.pedido(("d.zip", zipar(y)), servico="cte_rem"))
    _escolher(lab, 1)
    lab.antes["criar"] = lambda: (_ for _ in ()).throw(OSError("rede"))
    lab.antes["atualizar"] = lab.antes["criar"]
    lab.robo.retomar()
    lab.antes.clear()
    assert lab.sql("select count(*) from xml_publicacoes where estado='criar' and nome like '%.pdf'") == "1"
    [p.unlink() for p in lab.separados()]
    lab.gerados = gerados
    return lab


def _pdfs(lab):  # noqa: F811
    return [d for ds in lab.real.arvore().values() for d in ds if d.startswith(b"%PDF")]


def test_pdf_perdido_e_gerado_de_novo_e_o_banco_espera_o_novo(cte_escolhido):
    lab, antes = cte_escolhido, len(cte_escolhido.gerados)  # noqa: F811
    lab.robo.retomar()
    assert _pdfs(lab) == [b"%%PDF-%d" % (antes + 1)] and b"99.00" in lab.gerados[-1]
    assert (lab.pendentes(), lab.separados()) == ("0", [])
    assert lab.sql("select origem = itens->0->>'conteudo' and tamanho = 6 from xml_publicacoes where nome like '%.pdf' and estado='publicada'") == "t"


@pytest.mark.parametrize("depois", [False, True])
def test_queda_na_troca_do_pdf_nao_deixa_dois(cte_escolhido, depois):
    lab = cte_escolhido  # noqa: F811
    lab.vigia.depois, original = depois, lab.vigia.chamar

    def chamar(nome, funcao):
        if nome == "xml_publicacao_pdf_refeito":
            lab.vigia.cai = lab.vigia.n + 1
        return original(nome, funcao)
    lab.vigia.chamar = chamar
    with pytest.raises(Queda):
        lab.robo.retomar()
    lab.vigia.chamar, lab.vigia.morto, lab.vigia.cai = original, False, 0
    lab.sql("update xml_publicadores set ate = now() - interval '1 minute'")
    lab.robo.retomar()
    assert len(_pdfs(lab)) == 1 and lab.pendentes() == "0"


def test_pdf_refeito_que_chegou_ao_drive_sem_resposta_nao_e_feito_de_novo(cte_escolhido):
    """Outro PDF teria outros bytes: o que já chegou pareceria alterado pelo escritório, e ficariam dois."""
    lab, feitos = cte_escolhido, len(cte_escolhido.gerados)  # noqa: F811
    lab.vigia.depois, original = True, lab.vigia.chamar

    def chamar(nome, funcao):
        if nome in ("criar", "atualizar"):
            lab.vigia.cai = lab.vigia.n + 1
        return original(nome, funcao)
    lab.vigia.chamar = chamar
    with pytest.raises(Queda):
        lab.robo.retomar()
    lab.vigia.chamar, lab.vigia.morto, lab.vigia.cai = original, False, 0
    lab.sql("update xml_publicadores set ate = now() - interval '1 minute'")
    lab.robo.retomar()
    assert _pdfs(lab) == [b"%%PDF-%d" % (feitos + 1)] and len(lab.gerados) == feitos + 1 and lab.pendentes() == "0"


@pytest.mark.parametrize("chega_depois", [False, True])
def test_pdf_refeito_que_o_drive_demora_a_mostrar_nao_vira_dois(cte_escolhido, monkeypatch, chega_depois):
    """A resposta do envio se perde e o arquivo ainda não aparece, ou só chega depois: a passada seguinte manda o mesmo PDF."""
    lab, criar, ver, atrasados = cte_escolhido, cte_escolhido.real.criar, cte_escolhido.real.ver, []  # noqa: F811

    def perder(*a):
        if not a[3].startswith(b"%PDF"):
            return criar(*a)
        monkeypatch.setattr(lab.real, "criar", criar)
        atrasados.append(a)
        if not chega_depois:
            criar(*a)
        raise OSError("a resposta se perdeu")
    monkeypatch.setattr(lab.real, "criar", perder)
    lab.robo.retomar()
    [envio] = atrasados
    if chega_depois:
        lab.antes["criar"] = lambda: criar(*envio)
    else:
        monkeypatch.setattr(lab.real, "ver", lambda i: None if i == envio[0] and atrasados and [atrasados.pop()] else ver(i))
    for _ in range(3):
        lab.sql("update xml_publicadores set ate = now() - interval '1 minute'")
        lab.robo.retomar()
    assert _pdfs(lab) == [envio[3]] and lab.pendentes() == "0"


def test_sem_o_xml_o_pdf_sai_da_espera_e_o_aviso_o_conta_como_ausente(cte_escolhido, monkeypatch):
    lab = cte_escolhido  # noqa: F811
    monkeypatch.setattr(lab.robo, "_pdf", lambda *a: None)
    lab.robo.retomar()
    assert lab.pendentes() == "0" and _pdfs(lab) == []
    entregar(lab, *lab.pedido(("e.zip", zipar(um_cte(2)[0])), servico="cte_rem"))
    assert "CT-e SEM PDF" in aviso(lab) and lab.ch in aviso(lab).split("CT-e SEM PDF")[1]


def test_outro_documento_perdido_continua_a_espera(lab):  # noqa: F811
    from test_spec03_documentos_pg import documento
    lab.antes["criar"] = lambda: (_ for _ in ()).throw(OSError("rede"))
    with pytest.raises(OSError):
        entregar(lab, documento(lab, "Certidão.pdf", b"%PDF-c"))
    [p.unlink() for p in (*lab.separados(), *lab.raiz.rglob("Certidão.pdf"))]
    with pytest.raises(Pendente) as erro:
        entregar(lab, documento(lab, "Outra.pdf", b"%PDF-o"))
    assert erro.value.motivo == "original_ausente", "é o motivo que faz a LotiVisse ser avisada"
    assert lab.sql("select estado from xml_publicacoes where nome='Certidão.pdf'") == "criar"
