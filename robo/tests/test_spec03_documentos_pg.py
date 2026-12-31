"""Spec 03, passo 4: documentos, PDF de CT-e, Dossiê MEI, aviso e a primeira entrega do mês, contra o banco real e um Drive
de mentira. Dados fictícios."""
from __future__ import annotations

import hashlib
import io
from collections import Counter
from datetime import date
from pathlib import Path

import pytest
from pypdf import PdfReader, PdfWriter

import arquivos
import pdf_fiscal
import publicador_pasta
from armazenamento import ContextoArmazenamento, abrir_empresa, criar_subpasta_validada
from publicador_pasta import Pendente
from test_spec03_publicador_pg import (A, BASE, CNPJ, IE, MES, OUTRO, PASTA, Queda, Vigia, _escolher, amb, fora_da_pasta,  # noqa: F401
                                       lab, nota, pg, pytestmark, zipar)
from util import chave, cte, evento_cte

AVISO = "Aviso do Sistema.txt"


def um_cte(n, valor=80.0, status="100"):
    return cte(OUTRO, OUTRO, n, valor=valor, cnpj_rem=CNPJ).replace(b"<cStat>100", f"<cStat>{status}".encode()), chave(OUTRO, modelo="57", numero=n)


def tudo(lab):
    base = f"{BASE}/Empresas/7-Padaria/"
    arvore = {c.removeprefix(base): d for c, d in lab.real.arvore().items() if c.startswith(base)}
    assert all(len(d) == 1 for d in arvore.values()), "dois arquivos com o mesmo nome"
    return {c: d[0] for c, d in arvore.items()}


def registro(lab, servico, caminho):
    return servico, caminho.relative_to(lab.raiz).as_posix(), hashlib.md5(caminho.read_bytes()).hexdigest()


def documento(lab, nome, dados, servico="certidao"):
    return registro(lab, servico, lab.acervo(nome, dados, arquivos.TIPOS[servico]))


def dacte(lab, chave_, dados, pasta="CT-e Remetente"):
    lab.acervo("x", b"", pasta).unlink()
    return registro(lab, "cte_rem", lab.acervo(f"{chave_}.pdf", dados, f"{pasta}/PDF"))


def planilha(lab, dados, ano=2026):
    with abrir_empresa(lab.raiz, ContextoArmazenamento("portal", A, "sefaz_pb", "ie", IE, "Padaria", "7", "Contábil")) as empresa:
        arquivo = criar_subpasta_validada(empresa, "Dossiê MEI") / f"Faturamento MEI {ano}.xlsx"
        arquivo.write_bytes(dados)
    return registro(lab, "mei", arquivo)


def entregar(lab, *recebidos):
    return fora_da_pasta(lab.robo.entregar(lab.tarefa, MES, list(recebidos)))


def aviso(lab):
    return tudo(lab).get(f"092026/{AVISO}", b"").decode("utf-8-sig")


# ------------------------------------------------------------------------------------------------ documentos
def test_documento_vai_para_a_subpasta_e_repetir_nao_cria_outro(lab):  # noqa: F811
    pedido = (*lab.pedido(("a.zip", zipar(nota(1)))), documento(lab, "Certidão 2026-09.pdf", b"%PDF-1"))
    assert entregar(lab, *pedido) == []
    esperado = {"092026/a.zip": zipar(nota(1)), "092026/Documentos/Certidão 2026-09.pdf": b"%PDF-1"}
    assert tudo(lab) == esperado
    criados = lab.vigia.nomes.count("criar")
    assert entregar(lab, *pedido) == [] and tudo(lab) == esperado and lab.vigia.nomes.count("criar") == criados


def test_documento_regravado_depois_do_pedido_entra_como_esta_e_troca_no_lugar(lab):  # noqa: F811
    d = documento(lab, "Certidão 2026-09.pdf", b"%PDF-1")
    entregar(lab, d)
    id_ = lab.real.achar("Certidão 2026-09.pdf")
    documento(lab, "Certidão 2026-09.pdf", b"%PDF-2")
    assert entregar(lab, d) == []
    assert tudo(lab) == {"092026/Documentos/Certidão 2026-09.pdf": b"%PDF-2"} and lab.real.achar("Certidão 2026-09.pdf") == id_


def test_documento_apagado_volta_quando_pedem_de_novo_e_o_alterado_nao_e_tocado(lab):  # noqa: F811
    a, b = documento(lab, "A.pdf", b"%PDF-a"), documento(lab, "B.pdf", b"%PDF-b")
    entregar(lab, a, b)
    lab.real.f[lab.real.achar("A.pdf")]["lixeira"] = True
    lab.real.f[lab.real.achar("B.pdf")]["dados"] = b"anotado pelo escritorio"
    entregar(lab, a, b)
    assert tudo(lab) == {"092026/Documentos/A.pdf": b"%PDF-a", "092026/Documentos/B.pdf": b"anotado pelo escritorio"}


def test_o_que_sumiu_do_acervo_nao_segura_o_resto_nem_vira_nota_que_deixou_de_vir(lab):  # noqa: F811
    entregar(lab, *lab.pedido(("a.zip", zipar(nota(1), nota(2)))))
    d, e = documento(lab, "A.pdf", b"%PDF-a"), documento(lab, "B.pdf", b"%PDF-b")
    [n, m] = lab.pedido(("b.zip", zipar(nota(3))), ("c.zip", zipar(nota(2), nota(1))))
    (lab.raiz / d[1]).unlink()
    (lab.raiz / m[1]).unlink()
    situacoes = {c: a["estado"] for c, a in lab.robo.entregar(lab.tarefa, MES, [d, e, n, m]).items()}
    assert situacoes == {d[1]: "ausente", e[1]: "confirmada", n[1]: "confirmada", m[1]: "ausente"}
    assert lab.notas() == Counter("123") and "092026/Documentos/B.pdf" in tudo(lab) and not aviso(lab)


def test_arquivo_que_nao_abre_nao_vira_nota_que_deixou_de_vir(lab):  # noqa: F811
    entregar(lab, *lab.pedido(("a.zip", zipar(nota(1), nota(2)))))
    entregar(lab, *lab.pedido(("b.zip", zipar(nota(1))), ("c.zip", zipar(nota(2))[:-30])))
    assert "Não foi possível abrir" in aviso(lab) and lab.sql("select ausentes from xml_pasta_meses") == "{}"


# ------------------------------------------------------------------------------------------------ PDF de CT-e
def test_dacte_acompanha_a_versao_do_cte(lab):  # noqa: F811
    x, ch = um_cte(1)
    pdf = f"092026/PDF CT-e/{ch}.pdf"
    zip1 = lab.pedido(("c.zip", zipar(x)), servico="cte_rem")
    assert entregar(lab, *zip1, dacte(lab, ch, b"%PDF-1")) == []
    assert tudo(lab) == {"092026/c.zip": zipar(x), pdf: b"%PDF-1"}
    # cancelado: o PDF de um CT-e autorizado não pode ficar
    cancelado = um_cte(1, status="101")[0]
    entregar(lab, *lab.pedido(("d.zip", zipar(cancelado)), servico="cte_rem"))
    assert pdf not in tudo(lab) and b"<cStat>101" in next(iter(tudo(lab).values()))


def test_dacte_sai_com_o_evento_de_cancelamento(lab):  # noqa: F811
    x, ch = um_cte(1)
    entregar(lab, *lab.pedido(("c.zip", zipar(x)), servico="cte_rem"), dacte(lab, ch, b"%PDF-1"))
    entregar(lab, *lab.pedido(("e.zip", zipar(evento_cte(OUTRO, ch))), servico="cte_rem"))
    assert sorted(tudo(lab)) == ["092026/c.zip", "092026/e.zip"]


def test_cte_em_conferencia_perde_o_dacte_e_o_do_pedido_nao_entra(lab):  # noqa: F811
    x, ch = um_cte(1)
    entregar(lab, *lab.pedido(("c.zip", zipar(x)), servico="cte_rem"), dacte(lab, ch, b"%PDF-1"))
    fora = entregar(lab, *lab.pedido(("d.zip", zipar(um_cte(1, valor=99.0)[0])), servico="cte_rem"), dacte(lab, ch, b"%PDF-2"))
    assert sorted(n.rsplit("/", 1)[1] for n in fora) == [f"{ch}.pdf", "d.zip"]
    assert sorted(tudo(lab)) == [f"092026/{AVISO}", "092026/c.zip"] and ch in aviso(lab)


def test_dacte_refeito_em_pasta_renomeada_e_achado_pelo_nome_e_o_que_nao_existe_mais_nao_prende(lab):  # noqa: F811
    (x, ch), (y, outra) = um_cte(1), um_cte(2)
    d, sumiu = dacte(lab, ch, b"%PDF-1"), dacte(lab, outra, b"%PDF-2")
    for c in (d, sumiu):
        (lab.raiz / c[1]).unlink()
    dacte(lab, ch, b"%PDF-refeito", "CT-e Remetente - R$ 160,00")
    assert entregar(lab, *lab.pedido(("c.zip", zipar(x, y)), servico="cte_rem"), d, sumiu) == [sumiu[1]]
    assert tudo(lab)[f"092026/PDF CT-e/{ch}.pdf"] == b"%PDF-refeito"
    assert outra in aviso(lab) and ch not in aviso(lab)


# ------------------------------------------------------------------------------------------------ Dossiê MEI
def test_dossie_mei_e_um_por_ano_e_nao_mexe_no_mes(lab):  # noqa: F811
    assert entregar(lab, planilha(lab, b"jan-set")) == []
    id_ = lab.real.achar("Faturamento MEI 2026.xlsx")
    entregar(lab, planilha(lab, b"jan-out"), documento(lab, "A.pdf", b"%PDF-a"))
    assert tudo(lab) == {"Dossiê MEI/Faturamento MEI 2026.xlsx": b"jan-out", "092026/Documentos/A.pdf": b"%PDF-a"}
    assert lab.real.achar("Faturamento MEI 2026.xlsx") == id_
    assert lab.sql("select string_agg(competencia::text, ',' order by competencia) from xml_pasta_meses") == "2026-09-01,2026-12-31"


def test_retomada_termina_o_ano_do_mei(lab):  # noqa: F811
    pedido = planilha(lab, b"jan-set")
    lab.antes["criar"] = lambda: lab.sql("update organizacoes set ativo=false")
    with pytest.raises(Pendente):
        entregar(lab, pedido)
    lab.sql("update organizacoes set ativo=true")
    lab.robo.retomar()
    assert tudo(lab) == {"Dossiê MEI/Faturamento MEI 2026.xlsx": b"jan-set"} and lab.pendentes() == "0"


# ------------------------------------------------------------------------------------------------ aviso
def test_aviso_diz_o_que_ha_e_sai_quando_nao_ha_mais(lab):  # noqa: F811
    assert aviso(lab) == ""
    ruim = zipar(nota(1), nota(2))[:-30]
    fora = lab.pedido(("ruim.zip", ruim), ("b.zip", zipar(nota(3), nota(4, valor=1.0).replace(CNPJ.encode(), OUTRO.encode()))))
    assert len(entregar(lab, *fora)) == 2
    texto = aviso(lab)
    assert "ruim.zip" in texto and "b.zip" in texto and "7-Padaria" in texto and "09/2026" in texto
    assert OUTRO not in texto, "não identifica a outra empresa"
    id_ = lab.real.achar(AVISO)
    assert entregar(lab, *fora) and lab.real.achar(AVISO) == id_, "nada mudou"
    assert entregar(lab, *lab.pedido(("c.zip", zipar(nota(1), nota(2), nota(3))))) == []
    assert aviso(lab) == "" and lab.notas() == Counter("123")


def test_aviso_de_um_servico_nao_apaga_o_do_outro(lab):  # noqa: F811
    entregar(lab, *lab.pedido(("ruim.zip", zipar(nota(1))[:-30])))
    x, ch = um_cte(1)
    entregar(lab, *lab.pedido(("c.zip", zipar(x)), servico="cte_rem"), dacte(lab, ch, b"%PDF-1"))
    assert "ruim.zip" in aviso(lab)


def test_aviso_da_conferencia_some_quando_a_lotivisse_escolhe(lab):  # noqa: F811
    lab.entregar(("a.zip", zipar(nota(1))))
    lab.entregar(("e.zip", zipar(nota(1, valor=999.0), nota(2, valor=5.0), nota(2, valor=6.0))))
    texto = aviso(lab)
    assert texto.count("- chave") == 2 and "999" not in texto
    for n in lab.sql("select item from xml_pasta_conferencias").split("\n"):
        lab.sql(f"select xml_pasta_escolher_versao(pasta_id, competencia, item, versoes->0->>'versao', array(select v->>'versao' from jsonb_array_elements(versoes) v)) from xml_pasta_conferencias where item='{n}'")
    lab.robo.retomar()
    assert aviso(lab) == "" and lab.notas() == Counter("12")


def test_aviso_conta_as_notas_que_nao_vieram(lab):  # noqa: F811
    lab.entregar(("a.zip", zipar(nota(1), nota(2), nota(3))))
    lab.entregar(("b.zip", zipar(nota(1))))
    assert "NF-e Saida: 2" in aviso(lab) and lab.notas() == Counter("123")
    lab.entregar(("a.zip", zipar(nota(1), nota(2), nota(3))))
    assert aviso(lab) == ""


def test_aviso_apagado_volta_e_o_texto_sobrevive_a_perda_dos_bytes_separados(lab):  # noqa: F811
    fora = lab.pedido(("ruim.zip", zipar(nota(1))[:-30]))
    entregar(lab, *fora)
    texto = aviso(lab)
    lab.real.f[lab.real.achar(AVISO)]["lixeira"] = True

    def perder():
        for p in lab.separados():
            p.unlink()
    lab.antes["xml_publicacao_autorizar"] = lambda: lab.sql("update organizacoes set ativo=false")
    with pytest.raises(Pendente):
        entregar(lab, *fora)
    assert lab.separados()
    perder()
    lab.sql("update organizacoes set ativo=true")
    lab.robo.retomar()
    assert aviso(lab) == texto


# ------------------------------------------------------------------------------------------------ primeira vez do mês
def test_primeira_entrega_leva_o_que_o_acervo_ja_tinha(lab):  # noqa: F811
    lab.acervo("NF-e Saida 2026-09.zip", zipar(nota(1), nota(2)))
    lab.acervo("NF-e Saida 2026-09 (2).zip", zipar(nota(1, status="101")))
    lab.acervo("NF-e Entrada 2026-09.zip", b"PK\x03\x04 quebrado")
    lab.acervo("anotacoes.zip", zipar(nota(9)))
    documento(lab, "Certidão de Débitos 2026-09.pdf", b"%PDF-c")
    x, ch = um_cte(1)
    lab.acervo("CT-e Remetente 2026-09.zip", zipar(x))
    dacte(lab, ch, b"%PDF-1")
    novo = documento(lab, "Faturas 2026-09.pdf", b"%PDF-f", "faturas")
    assert entregar(lab, novo) == [], "o que o pedido não trouxe só gera aviso"
    assert lab.notas() == Counter({"1": 2, "2": 1}), "o CT-e 1 e as NF-e 1 e 2"
    assert any(b"<cStat>101" in d for n, d in tudo(lab).items() if n.endswith((".xml", ".zip")))
    assert {n for n in tudo(lab) if n.endswith((".pdf", ".txt"))} == {
        "092026/Documentos/Certidão de Débitos 2026-09.pdf", "092026/Documentos/Faturas 2026-09.pdf",
        f"092026/PDF CT-e/{ch}.pdf", f"092026/{AVISO}"}
    assert "NF-e Entrada 2026-09.zip" in aviso(lab)
    lab.acervo("NF-e Saida 2026-09 (3).zip", zipar(nota(5)))
    entregar(lab, novo)
    assert "5" not in lab.notas(), "depois da primeira vez, só o que cada pedido traz"


def test_mes_aberto_por_um_monitor_ainda_leva_o_acervo_do_atf(lab):  # noqa: F811
    """7c-3: a versão da pasta já não é 0, e as notas coletadas antes nunca mais entrariam."""
    lab.acervo("NF-e Saida 2026-09.zip", zipar(nota(1)))
    lab.sql(f"""insert into xml_pasta_meses(pasta_id,competencia,versao) select id,'2026-09-01',4 from xml_pastas_entrega where org_id='{A}'""")
    novo = documento(lab, "Faturas 2026-09.pdf", b"%PDF-f", "faturas")
    entregar(lab, novo)
    assert lab.notas() == Counter("1")
    assert lab.sql("select acervo_atf from xml_pasta_meses") == "t"
    lab.acervo("NF-e Saida 2026-09 (2).zip", zipar(nota(5)))
    entregar(lab, novo)
    assert lab.notas() == Counter("1"), "só da primeira vez"


@pytest.mark.parametrize("pedido_igual_antes", [False, True])
def test_acervo_de_carona_nao_devolve_o_que_o_escritorio_tirou(lab, pedido_igual_antes):  # noqa: F811
    """PO-78-29: só o pedido daquela nota a devolve. O monitor abriu o mês, e o ZIP do ATF com ela já estava no servidor."""
    so_a_1 = ("NF-e Saida 2026-09.zip", zipar(nota(1)))
    lab.entregar(so_a_1)
    lab.sql("update xml_pasta_meses set acervo_atf=false")
    if pedido_igual_antes:  # não muda nada na pasta, mas o acervo passa a constar como levado
        lab.entregar(so_a_1)
        assert lab.sql("select acervo_atf from xml_pasta_meses") == "t"
    [f] = [i for i, f in lab.real.f.items() if f["nome"] == so_a_1[0]]
    lab.real.f[f]["lixeira"] = True
    lab.acervo("NF-e Saida 2026-09 (2).zip", zipar(nota(1), nota(2)))
    entregar(lab, documento(lab, "Faturas 2026-09.pdf", b"%PDF-f", "faturas"))
    assert lab.notas() == Counter("" if pedido_igual_antes else "2"), "a 2 nunca tinha ido, e vai sem a 1"
    lab.entregar(so_a_1)
    assert lab.notas() == Counter("1" if pedido_igual_antes else "12"), "pedida de novo, volta"


@pytest.mark.parametrize("entregue,no_acervo,pedido,volta,confere", [
    (nota(1), nota(1, 300), None, "", True),                          # outra versão no acervo: avisa, sem devolver a que saiu
    (nota(1, status="101"), nota(1), None, "", False),                  # o acervo tem uma versão pior: não devolve
    (nota(1), nota(1, status="101"), None, "1", False),               # o acervo tem a cancelada: é novidade, e vai
    (nota(1), nota(1, 300), nota(1), "1", True),                      # pedida de novo, e o acervo diverge: as duas coisas
])
def test_acervo_de_carona_com_outra_versao_da_nota_que_saiu(lab, entregue, no_acervo, pedido, volta, confere):  # noqa: F811
    lab.entregar(("NF-e Saida 2026-09.zip", zipar(entregue)))
    lab.sql("update xml_pasta_meses set acervo_atf=false")
    for f in lab.real.f.values():
        f["lixeira"] = f["lixeira"] or f["nome"] == "NF-e Saida 2026-09.zip"
    lab.acervo("NF-e Saida 2026-09 (2).zip", zipar(no_acervo))
    if pedido:
        lab.entregar(("NF-e Saida 2026-09 (3).zip", zipar(pedido)))
    else:
        entregar(lab, documento(lab, "Faturas 2026-09.pdf", b"%PDF-f", "faturas"))
    assert (lab.notas(), lab.sql("select count(*) from xml_pasta_conferencias") == "1") == (Counter(volta), confere)


def test_zip_do_acervo_de_carona_cobre_a_nota_solta_que_continua_na_pasta(lab):  # noqa: F811
    """Só o que o escritório tirou da pasta é que não volta: a nota que ainda está lá não desmonta o ZIP."""
    lab.entregar(("b.xml", nota(1)))
    lab.sql("update xml_pasta_meses set acervo_atf=false")
    lab.acervo("NF-e Saida 2026-09.zip", zipar(nota(1), nota(2)))
    entregar(lab, documento(lab, "Faturas 2026-09.pdf", b"%PDF-f", "faturas"))
    assert [n for n in lab.visivel() if "Documentos" not in n] == ["NF-e Saida 2026-09.zip"]


@pytest.mark.parametrize("lido,falta", [({"versao": 0}, True), ({"versao": 3}, False), ({"versao": 3, "acervo_atf": False}, True), ({"versao": 3, "acervo_atf": True}, False)])
def test_no_banco_sem_a_marca_do_acervo_vale_a_versao(lido, falta):
    m = object.__new__(publicador_pasta._Mes)
    m.d = lido
    assert (m.sem_acervo_do_atf() if callable(m.sem_acervo_do_atf) else m.sem_acervo_do_atf) is falta


def test_pedido_repetido_sem_novidade_nao_grava_outra_decisao(lab):  # noqa: F811
    lab.entregar(("ruim.zip", b"PK quebrado"))
    versao = lab.sql("select versao from xml_pasta_meses")
    lab.entregar(("ruim.zip", b"PK quebrado"))
    assert lab.sql("select versao from xml_pasta_meses") == versao


def test_primeira_entrega_nao_leva_o_que_so_veio_em_pedido_cancelado(lab):  # noqa: F811
    for nome, n, estado, motivo in (("NF-e Saida 2026-09.zip", 1, "cancelada", "pedido_cancelado"),
                                    ("NF-e Saida 2026-09 (2).zip", 2, "cancelada", "substituida")):
        _, caminho, md5 = registro(lab, "nfe_saida", lab.acervo(nome, zipar(nota(n))))
        lab.sql(f"""insert into xml_entregas(org_id,ie,competencia,servico,caminho,md5,estado,motivo)
            values('{A}','{IE}','2026-09-01','nfe_saida','{caminho}','{md5}','{estado}','{motivo}')""")
    entregar(lab, documento(lab, "Faturas 2026-09.pdf", b"%PDF-f", "faturas"))
    assert lab.notas() == Counter("2")
    # pedido de novo, ele entra
    entregar(lab, registro(lab, "nfe_saida", lab.acervo("NF-e Saida 2026-09.zip", zipar(nota(1)))))
    assert lab.notas() == Counter("12")


def test_primeira_entrega_nao_leva_arquivo_que_nao_e_do_robo_nem_repete_o_do_pedido(lab):  # noqa: F811
    documento(lab, "rascunho.pdf", b"%PDF-r")
    x, ch = um_cte(1)
    lab.acervo("CT-e Remetente 2026-09.zip", zipar(x))
    dacte(lab, ch, b"%PDF-1")
    lab.acervo("copia.pdf", b"%PDF-2", "CT-e Remetente/PDF")
    ruim = lab.acervo("NF-e Saida 2026-09.zip", zipar(nota(1))[:-30])
    entregar(lab, registro(lab, "nfe_saida", ruim))
    assert sorted(tudo(lab)) == [f"092026/{AVISO}", "092026/CT-e Remetente 2026-09.zip", f"092026/PDF CT-e/{ch}.pdf"]
    assert lab.sql("select avisos->'nfe_saida' from xml_pasta_meses") == '{"ilegiveis": ["NF-e Saida 2026-09.zip"]}'


# ------------------------------------------------------------------------------------------------ o que ficou só na VPS
def test_versao_fora_da_pasta_nunca_conta_como_entregue(lab):  # noqa: F811
    """O arquivo dado como entregue é apagado da VPS 60 dias depois."""
    outra = nota(1, valor=999.0)
    lab.entregar(("a.zip", zipar(nota(1))))
    b, c = lab.pedido(("b.zip", zipar(outra)))[0], lab.pedido(("c.zip", zipar(outra, nota(2))))[0]
    assert entregar(lab, b) == [b[1]]
    assert entregar(lab, c) == [c[1]], "a mesma versão, em outro arquivo"
    lab.sql("select xml_pasta_escolher_versao(pasta_id, competencia, item, versoes->0->>'versao', array(select v->>'versao' from jsonb_array_elements(versoes) v)) from xml_pasta_conferencias")
    lab.robo.retomar()
    assert sorted(entregar(lab, b, c)) == sorted([b[1], c[1]]), "a que a LotiVisse não escolheu"
    assert entregar(lab, *lab.pedido(("a.zip", zipar(nota(1))))) == [] and lab.notas() == Counter("12")
    duas, = lab.pedido(("d.zip", zipar(nota(3), nota(3, valor=7.0))))
    assert entregar(lab, duas) == [duas[1]], "as duas versões no mesmo arquivo"


def test_versao_superada_por_outra_melhor_conta_como_entregue(lab):  # noqa: F811
    lab.entregar(("a.zip", zipar(nota(1, status="101"))))
    assert entregar(lab, *lab.pedido(("b.zip", zipar(nota(1))))) == [], "a pasta já tem a nota cancelada, que vale mais"


# ------------------------------------------------------------------------------------------------ PDF de CT-e e aviso
def test_dacte_de_cte_cancelado_no_mesmo_pedido_nao_entra_nem_faz_falta(lab):  # noqa: F811
    x, ch = um_cte(1, status="101")
    d = dacte(lab, ch, b"%PDF-1")
    assert entregar(lab, *lab.pedido(("c.zip", zipar(x)), servico="cte_rem"), d) == [d[1]]
    assert list(tudo(lab)) == ["092026/c.zip"]


def test_dacte_de_versao_anterior_do_cte_sai_e_o_aviso_diz(lab, monkeypatch):  # noqa: F811
    x, ch = um_cte(1)
    entregar(lab, *lab.pedido(("c.zip", zipar(x.replace(b"<cStat>", b"<dhRecbto>2026-09-15T10:00:00-03:00</dhRecbto><cStat>"))),
                              servico="cte_rem"), dacte(lab, ch, b"%PDF-1"))
    novo = zipar(x.replace(b"<cStat>100", b"<dhRecbto>2026-09-16T10:00:00-03:00</dhRecbto><cStat>150"))
    pedido = lab.pedido(("d.zip", novo), servico="cte_rem")
    entregar(lab, *pedido)
    assert sorted(tudo(lab)) == [f"092026/{AVISO}", "092026/c.zip"] and ch in aviso(lab)
    # sem geração de PDF, o aviso não tem mais por que existir, e só ele sai
    monkeypatch.setattr(arquivos, "GERAR_PDF", False)
    entregar(lab, *pedido)
    assert tudo(lab) == {"092026/c.zip": novo}


RESPOSTA = b"</infEvento></eventoCTe><retEventoCTe><infEvento><cStat>135</cStat><chCTe>%s</chCTe><tpEvento>110111</tpEvento></infEvento></retEventoCTe>"


@pytest.mark.parametrize("ev, sai", [(lambda e, ch: e, True),
                                     (lambda e, ch: e.replace(b"</infEvento></eventoCTe>", RESPOSTA % ch.encode()), True),
                                     (lambda e, ch: e.replace(b"110111", b"110110"), False)],
                         ids=["sem_resposta", "com_resposta", "carta_de_correcao"])
def test_so_o_cancelamento_tira_o_dacte(lab, ev, sai):  # noqa: F811
    x, ch = um_cte(1)
    entregar(lab, *lab.pedido(("c.zip", zipar(x)), servico="cte_rem"), dacte(lab, ch, b"%PDF-1"))
    entregar(lab, *lab.pedido(("e.zip", zipar(ev(evento_cte(OUTRO, ch), ch))), servico="cte_rem"))
    assert (f"092026/PDF CT-e/{ch}.pdf" not in tudo(lab)) is sai


def test_o_que_ha_para_avisar_e_guardado_mesmo_que_o_texto_nao_mude(lab):  # noqa: F811
    ruim, estado = zipar(nota(1))[:-30], lambda: lab.sql("select avisos from xml_pasta_meses")
    lab.entregar(("b.zip", zipar(nota(1))))
    entregar(lab, *lab.pedido(("x.zip", ruim)), *lab.pedido(("x.zip", ruim), servico="nfe_entrada"))
    lab.entregar(("b.zip", zipar(nota(1))))
    assert "x.zip" in aviso(lab) and estado() == '{"nfe_entrada": {"ilegiveis": ["x.zip"]}}'
    entregar(lab, *lab.pedido(("c.zip", zipar(nota(2, valor=3.0))), servico="nfe_entrada"))
    assert estado() == "{}" and "x.zip" not in aviso(lab)


# ------------------------------------------------------------------------------------------------ queda
@pytest.mark.parametrize("depois", [False, True], ids=["antes", "depois"])
def test_queda_com_documentos_em_qualquer_chamada(lab, depois):  # noqa: F811
    x, ch = um_cte(1)
    entregar(lab, *lab.pedido(("c.zip", zipar(x)), servico="cte_rem"), dacte(lab, ch, b"%PDF-1"), documento(lab, "A.pdf", b"%PDF-a"))
    mudanca = (*lab.pedido(("d.zip", zipar(um_cte(1, valor=99.0)[0])), servico="cte_rem"), documento(lab, "A.pdf", b"%PDF-b"),
               planilha(lab, b"ano"))
    k = 0
    while True:  # uma queda por vez, cada uma mais adiante, no mesmo banco: o resultado final não muda
        k += 3
        lab.vigia = Vigia()
        lab.vigia.cai, lab.vigia.depois = k, depois
        try:
            entregar(lab, *mudanca)
        except Queda:
            lab.vigia = Vigia()
            lab.sql("update xml_publicadores set ate = now() - interval '1 minute'")
            continue
        break
    assert k > 9 and lab.pendentes() == "0"
    assert sorted(tudo(lab)) == [f"092026/{AVISO}", "092026/Documentos/A.pdf", "092026/c.zip", "Dossiê MEI/Faturamento MEI 2026.xlsx"]
    assert tudo(lab)["092026/Documentos/A.pdf"] == b"%PDF-b"


# ------------------------------------------------------------------------------------------------ PDF depois da conferência
@pytest.fixture
def pdf_do_xml(monkeypatch):
    """A coleta e o publicador geram o PDF, que diz de qual versão saiu."""
    feitos = []

    def gerar(dados, modelo):
        feitos.append(modelo)
        w = PdfWriter()
        w.add_blank_page(100, 100)
        w.add_metadata({"/Valor": "99.00" if b"99.00" in dados else "outro"})
        saida = io.BytesIO()
        w.write(saida)
        return saida.getvalue()
    monkeypatch.setattr(arquivos, "GERAR_PDF", True)
    monkeypatch.setattr(pdf_fiscal, "gerar", gerar)
    return feitos


def _pedido_como_a_coleta(lab, *brutos):  # noqa: F811
    """O que o robô grava e registra: com versões divergentes, a coleta retira o PDF e não sabe qual vale."""
    contexto = ContextoArmazenamento("portal", A, "sefaz_pb", "ie", IE, "Padaria", "7", "Contábil")
    with abrir_empresa(lab.raiz, contexto) as empresa:
        r = arquivos.salvar_originais([(f"{n}.zip", b) for n, b in enumerate(brutos)], empresa, arquivos.Alvo(IE, CNPJ, ["cte_rem"]),
                                      "cte_rem", MES, periodo=(date(2026, 9, 1), date(2026, 9, 30)))
        pdfs = [Path(r["pasta"]) / "PDF" / n for n in r["pdfs_cte_entrega"]]
        return [registro(lab, "cte_rem", Path(p)) for p in [*r["guardados"], *(p for p in pdfs if p.is_file())]]


def _valor(lab, ch):  # noqa: F811
    pdf = tudo(lab).get(f"092026/PDF CT-e/{ch}.pdf")
    return pdf and PdfReader(io.BytesIO(pdf)).metadata["/Valor"]


@pytest.mark.parametrize("vale, valor", [(0, "outro"), (1, "99.00")])
def test_escolhida_a_versao_do_cte_o_pdf_dela_volta(lab, pdf_do_xml, vale, valor):  # noqa: F811
    (x, ch), (y, _) = um_cte(1), um_cte(1, valor=99.0)
    entregar(lab, *_pedido_como_a_coleta(lab, zipar(x)))
    assert _valor(lab, ch) == "outro"
    entregar(lab, *_pedido_como_a_coleta(lab, zipar(y)))
    assert _valor(lab, ch) is None
    lab.sql(f"select xml_pasta_escolher_versao(pasta_id, competencia, item, versoes->{vale}->>'versao', array(select v->>'versao' from jsonb_array_elements(versoes) v)) from xml_pasta_conferencias")
    lab.robo.retomar()
    assert _valor(lab, ch) == valor and not aviso(lab)
    # pedidos seguintes: o PDF continua sendo o da versão que vale, sem gerar de novo nem trocar o arquivo
    id_ = lab.real.achar(f"{ch}.pdf")
    for bruto in (x, y):
        pedido = _pedido_como_a_coleta(lab, zipar(bruto))
        pdf_do_xml.clear()
        entregar(lab, *pedido)
        assert (_valor(lab, ch), lab.real.achar(f"{ch}.pdf"), pdf_do_xml) == (valor, id_, [])
    # apagado pelo escritório: o próximo pedido o devolve
    lab.real.f[id_]["lixeira"] = True
    entregar(lab, *_pedido_como_a_coleta(lab, zipar(x)))
    assert _valor(lab, ch) == valor


def test_escolha_trocada_troca_o_pdf(lab, pdf_do_xml):  # noqa: F811
    (x, ch), (y, _) = um_cte(1), um_cte(1, valor=99.0)
    entregar(lab, *lab.pedido(("a.zip", zipar(x)), servico="cte_rem"))
    entregar(lab, *lab.pedido(("b.zip", zipar(y)), servico="cte_rem"))
    for vale, valor in ((0, "outro"), (1, "99.00")):
        lab.sql(f"select xml_pasta_escolher_versao(pasta_id, competencia, item, versoes->{vale}->>'versao', array(select v->>'versao' from jsonb_array_elements(versoes) v)) from xml_pasta_conferencias")
        lab.robo.retomar()
        assert _valor(lab, ch) == valor


def test_com_o_pdf_desligado_a_escolha_nao_gera_pdf(lab, pdf_do_xml, monkeypatch):  # noqa: F811
    monkeypatch.setattr(arquivos, "GERAR_PDF", False)
    (x, _), (y, _) = um_cte(1), um_cte(1, valor=99.0)
    entregar(lab, *lab.pedido(("a.zip", zipar(x)), servico="cte_rem"))
    entregar(lab, *lab.pedido(("b.zip", zipar(y)), servico="cte_rem"))
    lab.sql("select xml_pasta_escolher_versao(pasta_id, competencia, item, versoes->0->>'versao', array(select v->>'versao' from jsonb_array_elements(versoes) v)) from xml_pasta_conferencias")
    lab.robo.retomar()
    assert pdf_do_xml == [] and set(tudo(lab)) == {"092026/a.zip"}


def test_acervo_que_muda_durante_a_primeira_leitura_e_lido_de_novo(lab, monkeypatch):  # noqa: F811
    antigo = lab.pedido(("NF-e Saida 2026-09.zip", zipar(nota(1))))[0]
    novo = lab.pedido(("NF-e Saida 2026-09 (2).zip", zipar(nota(2))))
    monkeypatch.setattr(lab.robo, "_acervo_do_mes", lambda *a: [(*antigo[:2], "0" * 32)])
    with pytest.raises(Pendente) as erro:
        entregar(lab, *novo)
    assert erro.value.motivo == "ocupado" and tudo(lab) == {}
    monkeypatch.undo()
    entregar(lab, *novo)
    assert lab.notas() == Counter("12")


def test_pdf_da_versao_que_nao_vale_nao_entra(lab, pdf_do_xml):  # noqa: F811
    (x, ch), (y, _) = um_cte(1), um_cte(1, valor=99.0)
    entregar(lab, *lab.pedido(("a.zip", zipar(x)), servico="cte_rem"))
    entregar(lab, *lab.pedido(("b.zip", zipar(y)), servico="cte_rem"))
    lab.sql("select xml_pasta_escolher_versao(pasta_id, competencia, item, versoes->0->>'versao', array(select v->>'versao' from jsonb_array_elements(versoes) v)) from xml_pasta_conferencias")
    lab.robo.retomar()
    d = dacte(lab, ch, pdf_fiscal.gerar(b"99.00", "57"))
    assert entregar(lab, *lab.pedido(("b.zip", zipar(y)), servico="cte_rem"), d) == sorted([d[1], *[p[1] for p in lab.pedido(("b.zip", zipar(y)), servico="cte_rem")]])
    assert _valor(lab, ch) == "outro"


@pytest.mark.parametrize("defeito", ["original", "biblioteca"])
def test_sem_como_gerar_o_pdf_o_aviso_diz_e_o_proximo_pedido_tenta_de_novo(lab, pdf_do_xml, monkeypatch, defeito):  # noqa: F811
    (x, ch), (y, _) = um_cte(1), um_cte(1, valor=99.0)
    entregar(lab, *lab.pedido(("a.zip", zipar(x, um_cte(2)[0])), servico="cte_rem"))
    entregar(lab, *lab.pedido(("b.zip", zipar(y)), servico="cte_rem"))
    lab.sql("select xml_pasta_escolher_versao(pasta_id, competencia, item, versoes->0->>'versao', array(select v->>'versao' from jsonb_array_elements(versoes) v)) from xml_pasta_conferencias")
    with monkeypatch.context() as m:
        if defeito == "biblioteca":
            m.setattr(pdf_fiscal, "gerar", lambda *a: None)
        else:
            m.setattr(lab.robo, "_original", lambda *a: (_ for _ in ()).throw(Pendente("original_ausente")))
        lab.robo.retomar()
        assert lab.sql("select aplicada from xml_pasta_conferencias") == "t", "sem PDF, a escolha vale do mesmo jeito"
        assert _valor(lab, ch) is None and ch in aviso(lab)
        entregar(lab, dacte(lab, ch, b"%PDF-de-qual-versao"))
        assert _valor(lab, ch) is None and "092026/PDF CT-e/" not in "".join(tudo(lab)), "não dá para saber de qual versão ele é"
    entregar(lab, *lab.pedido(("c.zip", zipar(x)), servico="cte_rem"))
    assert _valor(lab, ch) == "outro" and ch not in aviso(lab)
