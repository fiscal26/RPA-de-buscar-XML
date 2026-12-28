"""Spec 03, passo 5: o que o robô faz com o nome da pasta e com a versão escolhidos no portal. Banco real, Drive de mentira e
dados fictícios."""
from __future__ import annotations

import hashlib
import json
import time
from collections import Counter
from datetime import date
from pathlib import Path

import pytest

import arquivos
import entrega_drive
import robo_xml
import selecao
from armazenamento import ContextoArmazenamento, abrir_empresa
from publicador_pasta import Pendente
from test_spec02_entrega_pg_real import Sessao
from test_spec03_publicador_pg import (A, CNPJ, IE, MES, TRES, UM_DOIS, amb, lab, nota, pg, pytestmark, vistas,  # noqa: F401
                                       zipar)
from util import evento

OUTRA = zipar(nota(1, valor=999.0))


def ctx():
    return ContextoArmazenamento("portal", A, "sefaz_pb", "ie", IE, "Padaria", "7", "Contábil")


def coletar(lab, *arqs, conferir=(), tipo="nfe_saida"):  # noqa: F811
    """A coleta de verdade, com a consulta das escolhas ao banco. Devolve o resultado e o pedido como vai à entrega."""
    ano, mes = map(int, MES.split("-"))
    t = robo_xml.Trabalho(IE, "Padaria", "", "", [tipo], date(ano, mes, 1), date(ano, mes, 28), CNPJ, contexto=ctx(),
                          conferencias_decididas=lambda: lab.rpc("xml_conferencias_decididas", p_org=A, p_ie=IE, p_competencia=f"{MES}-01"))
    robo = robo_xml.Executor.__new__(robo_xml.Executor)
    robo.cfg = {"pastas": {"destino": str(lab.raiz)}}
    robo._pasta_empresa = lambda t: abrir_empresa(lab.raiz, ctx())
    r = robo._salvar_originais(t, tipo, list(arqs), versoes_a_conferir=conferir)
    return r, [(tipo, c, md5) for c, md5 in t.gravados.get(tipo, {}).items()]


def entregar(lab, pedido):  # noqa: F811
    return lab.robo.entregar(lab.tarefa, MES, pedido)


def conferencias(lab):  # noqa: F811
    return json.loads(lab.sql("select coalesce(json_object_agg(item, json_build_object('vale', vale, 'aplicada', aplicada, 'versoes', versoes)), '{}') from xml_pasta_conferencias"))


def escolher(lab, item, versao):  # noqa: F811
    assert lab.sql(f"select xml_pasta_escolher_versao((select id from xml_pastas_entrega),'{MES}-01','{item}','{versao}', {vistas(item)})") == "t"


def versao_de(c, trecho):
    """A versão que tem este valor em algum dos campos que diferem."""
    return next(v["versao"] for v in c["versoes"] if any(trecho in x for x in v["campos"].values()))


def test_pasta_com_nome_corrigido_continua_a_mesma_antes_e_depois_de_renomear_no_drive(lab):  # noqa: F811
    lab.entregar(UM_DOIS)
    ids = set(json.loads(lab.sql("select json_agg(drive_id) from xml_pastas_drive")))
    lab.sql(f"""insert into auth.users(id) values('{A}') on conflict do nothing;
        insert into xml_empresas(org_id,ie,codigo,nome) values('{A}','{IE}','7','Padaria') on conflict do nothing""")
    assert lab.sql(f"select xml_pasta_nomear('{A}','{IE}','8','Pão','7-Padaria')") == "ok"
    lab.entregar(TRES)
    assert lab.notas() == Counter("123"), "ainda na pasta de nome antigo, que ninguém renomeou no Drive"
    assert set(json.loads(lab.sql("select json_agg(drive_id) from xml_pastas_drive"))) == ids, "nenhuma pasta nova"
    [antiga] = [f for f in lab.real.f.values() if f["pasta"] and f["nome"] == "7-Padaria"]
    antiga["nome"] = "8-Pão"  # a pessoa renomeou no Drive
    lab.entregar(("c.zip", zipar(nota(4))))
    caminho = lab.acervo("Fatura.pdf", b"%PDF-x").relative_to(lab.raiz).as_posix()
    lab.robo.entregar(lab.tarefa, "2026-10", [("faturas", caminho, hashlib.md5(b"%PDF-x").hexdigest())])  # outro mês
    assert Counter(arquivos.ler_xml(x).chave[25:34].lstrip("0") for k, [d] in lab.real.arvore().items() if k.endswith(".zip")
                   for _, x in arquivos.extrair(d, k)) == Counter("1234"), "cada nota uma vez, na pasta renomeada"
    assert {k.split("/Empresas/")[1].split("/")[0] for k in lab.real.arvore() if "/Empresas/" in k} == {"8-Pão"}


def test_versao_que_veio_em_pedido_cancelado_chega_ao_portal_e_a_escolha_encerra_a_divergencia(lab):  # noqa: F811
    r, [(_, caminho, md5)] = coletar(lab, ("b.zip", OUTRA))
    lab.sql(f"insert into xml_entregas(org_id,ie,competencia,servico,caminho,md5,estado,motivo) values('{A}','{IE}','{MES}-01','nfe_saida','{caminho}','{md5}','cancelada','pedido_cancelado')")
    lab.entregar(TRES)
    r, pedido = coletar(lab, UM_DOIS)
    assert r["conferencia_xml"]["quantidade"] == 1 and sum("Conferir XML" in c for _, c, _ in pedido) == 2
    estados = entregar(lab, pedido)
    assert {e["estado"] for c, e in estados.items() if "Conferir XML" in c} == {"so_na_vps"}
    [(item, c)] = conferencias(lab).items()
    assert len(c["versoes"]) == 2 and "1" not in lab.notas(), "duas versões de uma nota nova: nenhuma vai sem a escolha"
    assert "23" == "".join(sorted(lab.notas())), "o resto do pedido foi entregue"
    escolher(lab, item, versao_de(c, "999.00"))
    lab.robo.retomar()
    assert lab.notas() == Counter("123") and any(b"999.00" in d for d in lab.visivel().values())
    r, pedido = coletar(lab, UM_DOIS)
    assert r["conferencia_xml"] is None and (r["notas"], r["valor"]) == (2, 999.0 + 100), "a coleta conta a escolhida; b.zip não tem o nome que ela dá"
    entregar(lab, pedido)
    assert lab.notas() == Counter("123") and any(b"999.00" in d for d in lab.visivel().values())


def test_respostas_em_conflito_sem_arquivo_novo_abrem_a_conferencia(lab):  # noqa: F811
    lab.entregar(UM_DOIS)
    r, pedido = coletar(lab, conferir=[("a.zip", UM_DOIS[1]), ("b.zip", OUTRA)])
    assert pedido and all("Conferir XML" in c for _, c, _ in pedido)
    entregar(lab, pedido)
    [(item, c)] = conferencias(lab).items()
    assert len(c["versoes"]) == 2 and lab.visivel() == {"a.zip": UM_DOIS[1]}, "a entregue continua, e só uma vez"
    assert lab.sql("select ausentes from xml_pasta_meses") == "{}", "as cópias não dizem que as outras notas faltaram"
    entregar(lab, pedido)
    assert conferencias(lab) == {item: c}
    escolher(lab, item, versao_de(c, "999.00"))
    lab.robo.retomar()
    r, pedido = coletar(lab, conferir=[("a.zip", UM_DOIS[1]), ("b.zip", OUTRA)])
    assert r["conferencia_xml"] is None and (r["notas"], r["valor"]) == (1, 999.0), "a escolha vale mesmo sem arquivo novo"
    assert r["importaveis"] == {}, "a escolhida que só está em Conferir XML não é importável"


@pytest.mark.parametrize("antes, conferir, depois", [
    ([], [("a.zip", UM_DOIS[1]), ("b.zip", OUTRA)], []),                       # só respostas em conflito
    ([UM_DOIS, ("e.zip", OUTRA)], [], []),                                     # conferência antiga e consulta sem arquivo
    ([], [("a.zip", UM_DOIS[1]), ("b.zip", OUTRA)], [TRES]),                   # dois serviços, o primeiro só com cópias
])
def test_primeiro_pedido_so_com_copias_leva_o_que_o_mes_ja_tinha(lab, antes, conferir, depois):  # noqa: F811
    lab.acervo("NF-e Saida 2026-09.zip", zipar(nota(5), nota(6)))
    if antes:
        coletar(lab, *antes)
    _, pedido = coletar(lab, conferir=conferir)
    assert pedido and all("Conferir XML" in c for _, c, _ in pedido)
    if depois:
        pedido += coletar(lab, *depois, tipo="nfe_entrada")[1]
    entregar(lab, pedido)
    assert lab.notas() >= Counter("56"), "o que já estava guardado não pode ficar para trás"
    assert len(conferencias(lab)) == 1


def test_copia_que_nao_diverge_da_pasta_nao_abre_conferencia_nem_e_publicada(lab):  # noqa: F811
    lab.entregar(UM_DOIS)
    with abrir_empresa(lab.raiz, ctx()) as empresa:
        pasta = empresa / "Conferir XML" / MES / "x"
        pasta.mkdir(parents=True)
        (pasta / "Versão 1.xml").write_bytes(nota(1))
        (pasta / "Versão 2.xml").write_bytes(nota(9))
    pedido = [("nfe_saida", p.relative_to(lab.raiz).as_posix(), hashlib.md5(p.read_bytes()).hexdigest()) for p in sorted(pasta.iterdir())]
    assert {e["estado"] for e in entregar(lab, pedido).values()} == {"so_na_vps"}
    assert conferencias(lab) == {} and lab.visivel() == {"a.zip": UM_DOIS[1]}


def test_uma_copia_so_que_diverge_da_pasta_abre_a_conferencia(lab):  # noqa: F811
    """A outra cópia se perdeu na VPS: a divergência é com o que já foi entregue."""
    lab.entregar(UM_DOIS)
    _, pedido = coletar(lab, conferir=[("a.zip", UM_DOIS[1]), ("b.zip", OUTRA)])
    next(lab.raiz / c for _, c, _ in pedido if b"999.00" not in (lab.raiz / c).read_bytes()).unlink()
    estados = entregar(lab, pedido)
    assert {e["estado"] for e in estados.values()} == {"so_na_vps"}
    [c] = conferencias(lab).values()
    assert len(c["versoes"]) == 2 and lab.visivel() == {"a.zip": UM_DOIS[1]}


def test_a_tela_recebe_so_os_campos_que_diferem(lab):  # noqa: F811
    lab.entregar(UM_DOIS)
    lab.entregar(("e.zip", OUTRA))
    [c] = conferencias(lab).values()
    a, b = (v["campos"] for v in c["versoes"])
    assert a.keys() == b.keys() and all(a[k] != b[k] for k in a) and "999.00" in b.values()
    assert not any("xNome" in k for k in a)
    # o original de uma delas se perde: a comparação já feita continua na tela
    next(lab.raiz.rglob("e.zip")).unlink()
    entregue = conferencias(lab)
    lab.entregar(("h.zip", zipar(nota(1, valor=999.0), nota(3))))
    assert [v["campos"] for v in conferencias(lab).popitem()[1]["versoes"]] == [v["campos"] for v in entregue.popitem()[1]["versoes"]] == [a, b]


def test_original_da_escolhida_sumiu_a_conferencia_reabre_e_a_outra_escolha_segue(lab):  # noqa: F811
    lab.entregar(UM_DOIS)
    lab.entregar(("e.zip", OUTRA), ("f.zip", zipar(nota(2, valor=888.0))))
    c = conferencias(lab)
    um = next(i for i, x in c.items() if any("999.00" in v["campos"].values() for v in x["versoes"]))
    dois = next(i for i in c if i != um)
    escolher(lab, um, versao_de(c[um], "999.00"))
    escolher(lab, dois, versao_de(c[dois], "888.00"))
    [arquivo] = lab.raiz.rglob("e.zip")
    arquivo.unlink()
    lab.robo.retomar()
    agora = conferencias(lab)
    assert (agora[um]["vale"], agora[dois]["aplicada"]) == (None, True)
    assert [bool(v.get("indisponivel")) for v in agora[um]["versoes"]] == [False, True]
    assert lab.notas() == Counter("12") and any(b"888.00" in d for d in lab.visivel().values())
    # a mesma versão chega de novo, em outro arquivo: volta a poder ser escolhida
    lab.entregar(("g.zip", zipar(nota(1, valor=999.0), nota(3))))
    v = next(v for v in conferencias(lab)[um]["versoes"] if v["versao"] == versao_de(c[um], "999.00"))
    assert not v.get("indisponivel") and v["caminho"].endswith("g.zip")
    escolher(lab, um, v["versao"])
    lab.robo.retomar()
    assert lab.notas() == Counter("123") and any(b"999.00" in d for d in lab.visivel().values())


def test_versao_perdida_volta_a_lista_sem_reabrir_a_que_ja_foi_resolvida(lab):  # noqa: F811
    lab.entregar(UM_DOIS)
    lab.entregar(("e.zip", OUTRA))
    [(item, c)] = conferencias(lab).items()
    nova, da_pasta = versao_de(c, "999.00"), versao_de(c, "100.00")
    escolher(lab, item, nova)
    next(lab.raiz.rglob("e.zip")).unlink()
    lab.robo.retomar()
    escolher(lab, item, da_pasta)
    lab.robo.retomar()
    lab.entregar(("g.zip", zipar(nota(1, valor=999.0), nota(3))))
    agora = conferencias(lab)[item]
    v = next(v for v in agora["versoes"] if v["versao"] == nova)
    assert (agora["vale"], agora["aplicada"]) == (da_pasta, True), "a escolha feita continua"
    assert "indisponivel" not in v and v["caminho"].endswith("g.zip") and v["campos"]
    escolher(lab, item, nova)
    lab.robo.retomar()
    assert lab.notas() == Counter("123") and any(b"999.00" in d for d in lab.visivel().values())


def test_escolher_a_que_ja_esta_na_pasta_nao_precisa_do_original(lab):  # noqa: F811
    lab.entregar(UM_DOIS)
    lab.entregar(("e.zip", zipar(nota(2), nota(3))))  # a 3 vai solta: o ZIP inteiro repetiria a 2
    lab.entregar(("f.zip", zipar(nota(3, valor=777.0))))
    antes = lab.visivel()
    [(item, c)] = conferencias(lab).items()
    next(lab.raiz.rglob("e.zip")).unlink()
    escolher(lab, item, versao_de(c, "100.00"))
    lab.robo.retomar()
    [c] = conferencias(lab).values()
    assert c["aplicada"] and not any(v.get("indisponivel") for v in c["versoes"]) and lab.visivel() == antes


def test_escolha_feita_durante_o_recalculo_nao_e_dada_por_aplicada_sem_ter_entrado(lab):  # noqa: F811
    lab.entregar(UM_DOIS)
    lab.entregar(("e.zip", OUTRA), ("f.zip", zipar(nota(2, valor=888.0))))
    c = conferencias(lab)
    um = next(i for i, x in c.items() if any("999.00" in v["campos"].values() for v in x["versoes"]))
    dois = next(i for i in c if i != um)
    escolher(lab, um, versao_de(c[um], "999.00"))
    lab.antes["xml_pasta_decidir"] = lambda: escolher(lab, dois, versao_de(c[dois], "888.00"))
    lab.robo.retomar()
    lab.robo.retomar()
    texto = b"".join(lab.visivel().values())
    assert all(x["aplicada"] for x in conferencias(lab).values()) and b"999.00" in texto and b"888.00" in texto


@pytest.mark.parametrize("escolhida,contadas", [("101", 0), ("100", 1)])
def test_a_coleta_nao_conta_a_escolhida_que_esta_cancelada(lab, escolhida, contadas):  # noqa: F811
    """A autorizada, A' autorizada e A' cancelada no acervo: a escolha decide pela mesma regra da pasta."""
    lab.entregar(("a.zip", zipar(nota(1))))
    lab.entregar(("b.zip", zipar(nota(1, valor=999.0, status="101"))))
    [(item, c)] = conferencias(lab).items()
    escolher(lab, item, next(v["versao"] for v in c["versoes"] if v["situacao"] == escolhida))
    lab.robo.retomar()
    r, _ = coletar(lab, ("a.zip", zipar(nota(1))), ("b.zip", zipar(nota(1, valor=999.0, status="101"))))
    assert (r["conferencia_xml"], r["notas"]) == (None, contadas)
    if escolhida == "100":
        r, _ = coletar(lab, ("ev.xml", evento(CNPJ, item[5:])))
        assert (r["conferencia_xml"], r["notas"]) == (None, 0), "o evento de cancelamento vale para a escolhida"
    if escolhida == "101":
        r, _ = coletar(lab, ("c.zip", zipar(nota(1, valor=999.0))))
        assert (r["conferencia_xml"], r["notas"]) == (None, 0), "a mesma nota sem o cancelamento não volta a valer"


def test_versao_nunca_vista_ou_banco_mudo_continuam_divergentes(lab):  # noqa: F811
    r, pedido = coletar(lab, UM_DOIS, ("e.zip", OUTRA))
    entregar(lab, pedido)
    [(item, c)] = conferencias(lab).items()
    escolher(lab, item, versao_de(c, "999.00"))
    lab.robo.retomar()
    assert coletar(lab, UM_DOIS)[0]["conferencia_xml"] is None
    lab.antes["xml_conferencias_decididas"] = lambda: (_ for _ in ()).throw(ConnectionError())
    assert coletar(lab, UM_DOIS)[0]["conferencia_xml"]["quantidade"] == 1
    r, pedido = coletar(lab, ("h.zip", zipar(nota(1, valor=777.0))))
    assert r["conferencia_xml"]["quantidade"] == 1
    entregar(lab, pedido)
    nova = conferencias(lab)[item]
    assert nova["vale"] is None and len(nova["versoes"]) == 3, "a que ninguém viu reabre a conferência"
    assert all(v["campos"] for v in nova["versoes"])


def test_vigente_exige_a_escolhida_no_acervo():
    a, b = nota(1), nota(1, valor=999.0)
    ia, ib = (selecao._item(x, arquivos.ler_xml(x)) for x in (a, b))
    c = selecao.Conferencia((ia, ib), ib)
    lidas = {x: arquivos.ler_xml(x) for x in (a, b)}
    assert selecao.vigente(lidas, c)[1] == b
    assert selecao.vigente({a: lidas[a]}, c) is None
    assert selecao.vigente(lidas, selecao.Conferencia((ia, ib))) is None


def test_vigente_a_escolhida_que_volta_cancelada_vale_cancelada():
    a, b, a_cancelada = nota(1), nota(1, valor=999.0), nota(1, status="101")
    ia, ib = (selecao._item(x, arquivos.ler_xml(x)) for x in (a, b))
    lidas = {x: arquivos.ler_xml(x) for x in (a, b, a_cancelada)}
    assert selecao.vigente(lidas, selecao.Conferencia((ia, ib), ia))[1] == a_cancelada


def com_itens(x, valores):
    itens = "".join(f'<det nItem="{i}"><prod><vProd>{v}</vProd></prod></det>' for i, v in enumerate(valores, 1))
    return x.replace(b"<total>", itens.encode() + b"<total>")


def test_diferencas_dizem_de_qual_item_e_param_em_trinta():
    assert selecao.diferencas([com_itens(nota(1), ("10.00", "20.00")), com_itens(nota(1), ("10.00", "25.00"))]) == [
        {"det[2]/prod/vProd": "20.00"}, {"det[2]/prod/vProd": "25.00"}]
    muitas = selecao.diferencas([com_itens(nota(1), [f"{i + k}.00" for i in range(40)]) for k in (0, 1)])
    assert [len(c) for c in muitas] == [30, 30]


def ao_mesmo_tempo(lab, primeira, segunda):  # noqa: F811
    """`segunda` começa em outra conexão com `primeira` feita e ainda não gravada. Devolve as duas respostas."""
    s1, s2 = Sessao(lab.sock, lab.banco), Sessao(lab.sock, lab.banco)
    try:
        s1.enviar("begin")
        s1.ler()
        s1.enviar(primeira)
        r1 = s1.ler()
        s2.enviar(segunda)
        fim = time.time() + 20
        while lab.sql("select count(*) from pg_stat_activity where datname = current_database() and wait_event_type = 'Lock'") != "1":
            assert time.time() < fim, "a segunda não esperou a primeira"
            time.sleep(0.05)
        s1.enviar("commit")
        s1.ler()
        return r1, s2.ler()
    finally:
        s1.fechar()
        s2.fechar()


def test_duas_pessoas_confirmam_a_mesma_pasta_e_a_segunda_sabe_que_mudou(lab):  # noqa: F811
    lab.sql(f"""delete from xml_pastas_entrega; delete from xml_empresas;
        insert into xml_empresas(org_id,ie,codigo,nome) values('{A}','{IE}','7','Padaria'),('{A}','160100011','8','Mercado')""")
    nomear = lambda ie, codigo, apelido: f"select xml_pasta_nomear('{A}','{ie}','{codigo}','{apelido}','')"  # noqa: E731
    assert ao_mesmo_tempo(lab, nomear(IE, "7", "Padaria"), nomear(IE, "7", "Padaria Nova")) == ("ok", "mudou")
    lab.sql("delete from xml_pastas_entrega")
    assert ao_mesmo_tempo(lab, nomear(IE, "A1", "Padaria"), nomear("160100011", "a1", "Mercado")) == ("ok", "codigo_repetido")


def test_escolha_ao_mesmo_tempo_que_outra_escolha_ou_versao_nova_e_recusada(lab):  # noqa: F811
    lab.entregar(UM_DOIS)
    lab.entregar(("e.zip", OUTRA))
    [(item, c)] = conferencias(lab).items()
    a, b = (v["versao"] for v in c["versoes"])
    pasta = lab.sql("select id from xml_pastas_entrega")
    escolha = lambda v: f"select xml_pasta_escolher_versao('{pasta}','{MES}-01','{item}','{v}','{{{a},{b}}}','')"  # noqa: E731
    assert ao_mesmo_tempo(lab, escolha(a), escolha(b)) == ("t", "f")
    assert conferencias(lab)[item]["vale"] == a, "a escolha da primeira pessoa não é trocada sem ninguém ver"
    lab.sql("update xml_pasta_conferencias set vale = null")
    reserva = lab.sql(f"select xml_publicador_reservar('{A}')")
    chegou = f"""select xml_publicador_travar('{A}','{reserva}');
        update xml_pasta_conferencias set versoes = versoes || '[{{"versao":"nova"}}]'"""
    assert ao_mesmo_tempo(lab, chegou, escolha(a)) == ("t", "f")
    assert conferencias(lab)[item]["vale"] is None


def test_sem_pasta_a_espera_nao_cresce_alem_de_cinco_minutos(tmp_path, monkeypatch):
    p = entrega_drive.EntregaDrive(tmp_path, "gdrive:x")
    monkeypatch.setattr(entrega_drive.time, "monotonic", lambda: 0.0)

    class Banco:
        entrega_anotar = staticmethod(lambda *a: True)
    for aviso, teto in ((entrega_drive.SEM_PASTA, 300), (entrega_drive.FALHA, 3600)):
        for _ in range(12):
            p._adiar(Path("x.json"), {"id": "t"}, aviso, Banco)
        assert p._espera.pop("x.json")[1] == teto


def test_empresa_sem_pasta_para_antes_de_mexer_no_drive(lab):  # noqa: F811
    lab.sql("delete from xml_pastas_entrega")
    with pytest.raises(Pendente) as e:
        lab.entregar(UM_DOIS)
    assert e.value.motivo == "sem_pasta" and "criar" not in lab.vigia.nomes and "criar_pasta" not in lab.vigia.nomes
