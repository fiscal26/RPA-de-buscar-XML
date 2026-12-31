"""Etapa 7b: com a pasta nova, a coleta grava o lugar de cada arquivo do mês e guarda o que ainda falta entregar."""
import json

import pytest

import entrega_nfse
import nfse
import robo_xml
from armazenamento import area_do_contexto, md5_do_arquivo
from test_nfse import C1, C2, C3, DONO, ORG, PortalFalso, chaves, tarefa  # noqa: F401
from test_nfse_contexto import cfg  # noqa: F401
from test_spec03_nfse_refeito import SETEMBRO, TODOS, Escritorio, evento, nota, perder_do_acervo

COM_PDF = [*TODOS, "nfse_pdf"]
AVISO = "Aviso do Sistema - NFS-e.txt"


@pytest.fixture
def esc(cfg, chaves):  # noqa: F811
    return Escritorio(cfg, chaves)


def pedir(esc, mes, docs, **k):
    return esc.pedir(mes, docs, **{"tipos": COM_PDF, "pela_pasta": True, "aceito": False, **k})


def indice(esc):
    return nfse.Cache(area_do_contexto(esc.raiz, "_cache", "portal", ORG, DONO))


def situacao(esc):
    return {m: (v["situacao"], v["na_pasta"]) for m, v in indice(esc).indice.get("entregas", {}).items()}


def lista(esc, r, mes):
    arquivos, md5 = entrega_nfse.ler_lista(r.nfse_entregas[mes].parent.parent)
    for nome, a in arquivos.items():
        if a["lugar"] != "sai":
            assert a["md5"] == md5_do_arquivo(r.nfse_entregas[mes].parent.parent / nome)
    return {nome: (a["lugar"], a.get("subpasta", a.get("motivo"))) for nome, a in arquivos.items()}


def chegar(esc, r, mes):
    """O que o publicador faz quando a pasta termina."""
    pasta = r.nfse_entregas[mes].parent.parent
    entrega_nfse.entregue(indice(esc), mes, pasta, md5_do_arquivo(r.nfse_entregas[mes]))


def test_cada_arquivo_tem_o_seu_lugar_e_a_cancelada_vai_para_canceladas(esc):
    r = pedir(esc, "2026-09", [*SETEMBRO, nota(3, C3, "3", recebida=True)])
    assert lista(esc, r, "2026-09") == {
        "NFS-e Emitidas 092026.xml": ("mes", ""), "NFS-e Recebidas 092026.xml": ("mes", ""), "Retenções NFS-e 2026-09.xlsx": ("mes", "Documentos"),
        **{f"NFS-e Emitidas/{c}.{e}": ("consulta", "NFS-e Emitidas") for c in (C1, C2) for e in ("xml", "pdf")},
        **{f"NFS-e Recebidas/{C3}.{e}": ("consulta", "NFS-e Recebidas") for e in ("xml", "pdf")}}
    chegar(esc, r, "2026-09")
    r = pedir(esc, "2026-10", [evento(4, C1), evento(5, C3)])
    agora = lista(esc, r, "2026-09")
    assert agora[f"NFS-e Emitidas/{C1}.xml"] == ("consulta", "Canceladas") and agora[f"NFS-e Emitidas/{C1}.pdf"] == ("sai", "cancelada")
    assert agora["NFS-e Recebidas 092026.xml"] == ("sai", "sem_notas") and agora["NFS-e Emitidas 092026.xml"] == ("mes", "")
    assert agora[f"NFS-e Emitidas/{C2}.xml"] == ("consulta", "NFS-e Emitidas") and agora[AVISO] == ("mes", "")
    assert AVISO in r.detalhes["nfse_emitidas"]["mensagem"] and "Canceladas" in esc.arquivo("2026-09", AVISO).read_text(encoding="utf-8")
    assert esc.arquivo("2026-09", "Aviso do Sistema.txt") is None and set(r.nfse_entregas) == {"2026-09"}  # outubro não tem nada


def test_sem_a_pasta_nova_nada_disto_e_gravado(esc):
    r = pedir(esc, "2026-09", SETEMBRO, pela_pasta=False)
    assert not r.nfse_entregas and "entregas" not in indice(esc).indice and not list(esc.raiz.rglob("entrega.json"))


def test_pedido_cancelado_o_proximo_da_empresa_leva_o_que_ja_esteve_na_pasta(esc):
    chegar(esc, pedir(esc, "2026-09", SETEMBRO), "2026-09")
    assert situacao(esc) == {"2026-09": ("entregue", True)}
    pedir(esc, "2026-10", [evento(3, C1), nota(4, C3, "3", mes="2026-10")])  # cancelado pelo usuário antes de chegar à pasta
    assert situacao(esc) == {"2026-09": ("pronta", True), "2026-10": ("pronta", False)}
    r = pedir(esc, "2026-11", [])
    assert set(r.nfse_entregas) == {"2026-09"}  # outubro nunca esteve na pasta e o pedido dele foi cancelado
    assert r.detalhes["nfse_refeitos"]["meses"][0]["sairam"] == 1  # e o aviso se repete até chegar
    chegar(esc, r, "2026-09")
    r = pedir(esc, "2026-11", [])
    assert not r.nfse_entregas and "nfse_refeitos" not in r.detalhes
    assert set(pedir(esc, "2026-10", []).nfse_entregas) == {"2026-10"}


def test_mes_da_pasta_antiga_que_muda_vai_inteiro_e_diz_que_ela_parou(esc):
    esc.pedir("2026-09", SETEMBRO)
    esc.pedir("2026-08", [nota(3, C3, "3", mes="2026-08")])
    r = pedir(esc, "2026-10", [evento(4, C1)])
    assert set(r.nfse_entregas) == {"2026-09"} and lista(esc, r, "2026-09")[f"NFS-e Emitidas/{C2}.xml"][0] == "consulta"
    texto = esc.arquivo("2026-09", AVISO).read_text(encoding="utf-8")
    assert "pasta antiga não é mais atualizada" in texto and "saiu a nota 1" in texto
    r = pedir(esc, "2026-08", [])  # pedido de novo, sem mudança: também diz
    assert "pasta antiga" in esc.arquivo("2026-08", AVISO).read_text(encoding="utf-8")
    pedir(esc, "2026-08", [])
    assert esc.arquivo("2026-08", AVISO).read_text(encoding="utf-8").count("pasta antiga não") == 1


@pytest.mark.parametrize("onde", ["gravar_lista", "aprontar"])
def test_queda_antes_da_lista_termina_na_coleta_seguinte_mesmo_com_o_lote_certo(esc, monkeypatch, onde):
    chegar(esc, pedir(esc, "2026-09", SETEMBRO), "2026-09")
    original, queda = getattr(entrega_nfse, onde), RuntimeError("queda")

    def cair(*a):
        raise queda
    monkeypatch.setattr(entrega_nfse, onde, cair)
    with pytest.raises(RuntimeError):
        pedir(esc, "2026-10", [evento(3, C1)])
    monkeypatch.setattr(entrega_nfse, onde, original)
    assert esc.lote("2026-09") == [C2] and situacao(esc) == {"2026-09": ("mexendo", True)}
    r = pedir(esc, "2026-11", [])
    assert lista(esc, r, "2026-09")[f"NFS-e Emitidas/{C1}.pdf"] == ("sai", "cancelada") and situacao(esc)["2026-09"] == ("pronta", True)


def test_lista_mais_nova_que_a_entregue_continua_devendo(esc):
    r = pedir(esc, "2026-09", SETEMBRO)
    antiga, pasta = md5_do_arquivo(r.nfse_entregas["2026-09"]), r.nfse_entregas["2026-09"].parent.parent
    entrega_nfse.chegando(indice(esc), "2026-09")  # o publicador leu a lista e começou; a coleta de outubro vem no meio
    pedir(esc, "2026-10", [evento(3, C1)])
    entrega_nfse.entregue(indice(esc), "2026-09", pasta, antiga)
    assert situacao(esc) == {"2026-09": ("pronta", True)} and "2026-09" in indice(esc).indice["refeitos"]


def test_arquivo_que_sumiu_do_servidor_nao_vira_retirada(esc):
    chegar(esc, pedir(esc, "2026-09", [*SETEMBRO, nota(3, C3, "3", recebida=True)]), "2026-09")
    for arq in [esc.arquivo("2026-09", "NFS-e Recebidas 092026.xml"), *esc.arquivo("2026-09", f"NFS-e Recebidas/{C3}.xml").parent.iterdir()]:
        arq.unlink()
    r = pedir(esc, "2026-09", [], tipos=["nfse_emitidas"])
    assert not any("Recebidas" in nome for nome in lista(esc, r, "2026-09"))
    assert not any(lugar == "sai" for lugar, _ in lista(esc, r, "2026-09").values())


def test_nota_perdida_no_acervo_nao_muda_a_lista(esc):
    chegar(esc, pedir(esc, "2026-09", SETEMBRO), "2026-09")
    antes = json.loads(esc.arquivo("2026-09", "_diagnostico/entrega.json").read_text(encoding="utf-8"))
    perder_do_acervo(esc, C2)
    assert not pedir(esc, "2026-09", [evento(3, C1)], status=("erro",)).nfse_entregas
    assert json.loads(esc.arquivo("2026-09", "_diagnostico/entrega.json").read_text(encoding="utf-8")) == antes and situacao(esc) == {"2026-09": ("entregue", True)}


def test_retirada_sem_motivo_conhecido_e_recusada(tmp_path):
    with pytest.raises(ValueError, match="sem motivo"):
        entrega_nfse.gravar_lista(tmp_path, {"a.xml": ("sai", "faltou")})


@pytest.mark.parametrize("com_drive, rota, pela_pasta", [(False, "nova", False), (True, "nova", True), (True, "", False)])
def test_so_vai_pela_pasta_se_este_robo_entrega_no_drive(monkeypatch, com_drive, rota, pela_pasta):
    """Sem Drive configurado, o mês ficaria devendo uma entrega que ninguém faria."""
    from types import SimpleNamespace

    import robo_xml

    vistos, perguntas = [], []
    monkeypatch.setattr(robo_xml, "executar_nfse", lambda cfg, t, *a, **k: vistos.append(t["pela_pasta"]) or robo_xml.Resultado("concluido", "ok"))
    portal = SimpleNamespace(atualizar_tarefa_reservada=lambda *a: True, meses_nfse_consultados=lambda *a, **k: [],
                             historico_nfse=lambda *a, **k: None, entrega_rota=lambda t: perguntas.append(1) or rota)
    robo = SimpleNamespace(portal=portal, cfg={}, privada=None, parar=False, _finalizar=lambda t, r: True,
                           entrega_drive=object() if com_drive else None)
    monkeypatch.setattr(robo_xml, "confirmar_nfse", lambda *a: None)
    robo_xml.Robo._uma_nfse(robo, {"id": "t", "tentativa_id": "r", "org_id": "7b245ed0-a8a0-4242-bcf0-24c8eb2895c6", "nome": "Fictícia",
                                   "cnpj": "11222333000181", "data_inicio": "2026-09-01", "tipos": ["nfse_emitidas"]})
    assert vistos == [pela_pasta] and len(perguntas) == com_drive


def test_sem_a_pasta_nova_nada_e_criado_no_servidor(esc):
    esc.pedir("2026-09", SETEMBRO)
    esc.pedir("2026-10", [])
    esc.pedir("2026-09", [])
    assert not [p for p in esc.raiz.rglob("_diagnostico") if "nfse_nacional" in p.parts] and "entregas" not in indice(esc).indice
