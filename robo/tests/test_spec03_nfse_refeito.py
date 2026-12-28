"""PO-78-39 e PO-78-40: a NFS-e de um mês já entregue mudou (cancelamento ou nota atrasada). O lote e a planilha são refeitos e
o escritório é avisado, mesmo que o pedido seja de outro mês e mesmo que o robô caia no caminho."""
import json
import os
import re
import time
from datetime import datetime
from pathlib import Path

import pytest
from openpyxl import load_workbook

import nfse
import robo_xml
from armazenamento import ArmazenamentoOcupado, area_do_contexto
from test_nfse import C1, C2, C3, CLIENTE, DONO, ORG, PortalFalso, chaves, evento_xml, nota_xml, tarefa  # noqa: F401
from test_nfse_contexto import cfg  # noqa: F401

TODOS = ["nfse_emitidas", "nfse_recebidas", "nfse_retencoes"]
AVISO = "Aviso do Sistema.txt"


def nota(nsu, chave, numero, valor=100.0, mes="2026-09", recebida=False):
    partes = (CLIENTE, DONO) if recebida else (DONO, CLIENTE)
    xml = nota_xml(chave, numero, *partes, "Cliente", valor)
    assert b"2026-09" in xml
    return nsu, "NFSE", chave, xml.replace(b"2026-09", mes.encode())


def evento(nsu, chave, codigo="e101101", substituta=""):
    xml = evento_xml(chave, codigo)
    if substituta:
        xml = xml.replace(b"</xDesc>", f"</xDesc><chSubstituta>{substituta}</chSubstituta>".encode())
    return nsu, "EVENTO", chave, xml


class Escritorio:
    def __init__(self, cfg, chaves):
        self.cfg, self.chaves, self.raiz = cfg, chaves, Path(cfg["pastas"]["destino"])
        self.faturamento, self.sem_notas = {}, {}  # o que o banco guarda

    def historico(self):
        return nfse.Historico(dict(self.faturamento), {m: dict(v) for m, v in self.sem_notas.items()})

    def pedir(self, mes, docs, tipos=TODOS, aceito=True, status=("concluido", "sem_notas"), em=datetime(2026, 12, 1), **campos):
        t = {**tarefa(self.chaves, list(tipos)), "data_inicio": f"{mes}-01", "data_fim": f"{mes}-28", "historico": self.historico(), **campos}
        r = robo_xml.executar_nfse(self.cfg, t, self.chaves[0], sessao_falsa=PortalFalso(docs))
        assert r.status in status, r.mensagem
        if aceito and r.status != "erro":
            mei = r.detalhes["mei_nfse"]
            for m in [*mei["meses"], *(x for x in mei.get("refeitos", []) if x["competencia"][:7] in self.faturamento)]:
                self.faturamento[m["competencia"][:7]] = (m["valor"], m["quantidade"])
            for servico in tipos:
                if r.detalhes.get(servico, {}).get("sem_notas"):
                    self.sem_notas.setdefault(mes, {})[servico] = em
            robo_xml.confirmar_nfse(self.cfg, t, r)
        return r

    def arquivo(self, mes, nome):
        achados = list(self.raiz.rglob(f"{mes[5:]}{mes[:4]}/{nome}"))
        assert len(achados) <= 1
        return achados[0] if achados else None

    def lote(self, mes, sub="NFS-e Emitidas"):
        arq = self.arquivo(mes, f"{sub} {mes[5:]}{mes[:4]}.xml")
        return None if arq is None else re.findall(r'Id="NFS(\d{50})"', arq.read_text(encoding="utf-8"))

    def planilha(self, mes):
        arq = self.arquivo(mes, f"Retenções NFS-e {mes}.xlsx")
        if arq is None:
            return None
        wb = load_workbook(arq)
        return [linha[18] for aba in ("Emitidas", "Recebidas") for linha in wb[aba].iter_rows(min_row=2, values_only=True) if linha[18]]

    def aviso(self, mes):
        arq = self.arquivo(mes, AVISO)
        return arq.read_text(encoding="utf-8") if arq else ""

    def retrato(self):
        return {p.relative_to(self.raiz).as_posix(): (p.read_bytes(), p.stat().st_mtime_ns)
                for p in self.raiz.rglob("*") if p.is_file() and "_cache" not in p.parts}


@pytest.fixture
def esc(cfg, chaves):  # noqa: F811
    return Escritorio(cfg, chaves)


def perder_do_acervo(esc, chave):
    arq = area_do_contexto(esc.raiz, "_cache", "portal", ORG, DONO) / "indice.json"
    dados = json.loads(arq.read_text(encoding="utf-8"))
    perdidos = {nsu: info for nsu, info in dados["documentos"].items() if info["chave"] == chave}
    assert perdidos
    arq.write_text(json.dumps({**dados, "documentos": {k: v for k, v in dados["documentos"].items() if k not in perdidos}}), encoding="utf-8")

    def devolver():
        agora = json.loads(arq.read_text(encoding="utf-8"))
        arq.write_text(json.dumps({**agora, "documentos": {**agora["documentos"], **perdidos}}), encoding="utf-8")
    return devolver


def entregue_com_o_mes_aberto(esc):
    durante = datetime(2026, 9, 15).timestamp()
    for arq in esc.arquivo("2026-09", "NFS-e Emitidas 092026.xml").parent.iterdir():
        os.utime(arq, (durante, durante))


SETEMBRO = [nota(1, C1, "1", 1000.0), nota(2, C2, "2", 300.0)]


def test_cancelamento_que_chega_no_pedido_de_outro_mes_refaz_e_avisa(esc):
    esc.pedir("2026-09", SETEMBRO)
    r = esc.pedir("2026-10", [evento(3, C1)])
    assert esc.lote("2026-09") == [C2] and esc.planilha("2026-09") == [C2]
    aviso = esc.aviso("2026-09")
    assert "NFS-e Emitidas: saiu a nota 1, cancelada" in aviso and C1 in aviso and C2 not in aviso
    assert "09/2026" in aviso and "já importou" in aviso
    # a tela mostra a mensagem do serviço, mesmo sem nenhuma nota no mês pedido
    assert r.status == "sem_notas" and "09/2026" in r.detalhes["nfse_emitidas"]["mensagem"] and "saiu 1 nota" in r.detalhes["nfse_emitidas"]["mensagem"]
    assert r.detalhes["nfse_refeitos"] == {"meses": [{"competencia": "2026-09", "sairam": 1, "entraram": 0}]}
    assert esc.lote("2026-10") is None and not esc.aviso("2026-10")
    # avisado uma vez: o pedido seguinte não repete
    assert "nfse_refeitos" not in esc.pedir("2026-10", []).detalhes
    assert esc.aviso("2026-09") == aviso


def test_nota_atrasada_refaz_e_avisa(esc):
    esc.pedir("2026-09", SETEMBRO)
    r = esc.pedir("2026-10", [nota(3, C3, "3", recebida=True)], tipos=["nfse_retencoes"])
    assert esc.lote("2026-09", "NFS-e Recebidas") == [C3] and sorted(esc.planilha("2026-09")) == [C1, C2, C3]
    assert "NFS-e Recebidas: entrou a nota 3" in esc.aviso("2026-09")
    assert "entrou 1 nota" in r.detalhes["nfse_retencoes"]["mensagem"]


def test_mes_que_saiu_sem_notas_recebe_a_atrasada(esc):
    r = esc.pedir("2026-09", [], tipos=["nfse_emitidas"])
    assert r.status == "sem_notas" and esc.lote("2026-09") is None
    esc.pedir("2026-10", [nota(1, C1, "1"), nota(2, C2, "2", recebida=True)])
    assert esc.lote("2026-09") == [C1] and "entrou a nota 1" in esc.aviso("2026-09")
    # o que não foi pedido naquele mês continua sem existir
    assert esc.lote("2026-09", "NFS-e Recebidas") is None and esc.planilha("2026-09") is None and "nota 2" not in esc.aviso("2026-09")


def test_mes_nunca_pedido_nao_nasce(esc):
    esc.pedir("2026-10", [nota(1, C1, "1", mes="2026-08")])
    assert esc.lote("2026-08") is None and not esc.aviso("2026-08")


def test_mes_pedido_de_novo_tambem_avisa(esc):
    esc.pedir("2026-09", SETEMBRO)
    r = esc.pedir("2026-09", [evento(3, C1)])
    assert esc.lote("2026-09") == [C2] and "saiu a nota 1" in esc.aviso("2026-09")
    assert r.detalhes["nfse_emitidas"]["mensagem"].startswith("1 nota(s)") and "09/2026" in r.detalhes["nfse_emitidas"]["mensagem"]


def test_so_refaz_o_que_existe(esc):
    esc.pedir("2026-09", SETEMBRO, tipos=["nfse_emitidas"])
    esc.pedir("2026-10", [evento(3, C1)], tipos=["nfse_recebidas", "nfse_retencoes"])
    assert esc.lote("2026-09") == [C2] and esc.planilha("2026-09") is None and esc.lote("2026-09", "NFS-e Recebidas") is None


def test_sem_mudanca_nenhum_arquivo_e_regravado(esc):
    esc.pedir("2026-09", SETEMBRO, tipos=[*TODOS, "nfse_pdf"])
    antes = esc.retrato()
    assert len(antes) >= 6
    for mes in ("2026-09", "2026-10"):
        esc.pedir(mes, [], tipos=[*TODOS, "nfse_pdf"])
    assert esc.retrato() == antes


def test_nota_repetida_conta_uma_vez(esc):
    esc.pedir("2026-09", [*SETEMBRO, (3, *SETEMBRO[0][1:])])
    assert esc.lote("2026-09") == [C1, C2] and esc.planilha("2026-09") == [C1, C2]
    r = esc.pedir("2026-09", [])
    assert r.qtd_xml == 2 and "nfse_refeitos" not in r.detalhes


def test_mes_que_ficou_sem_notas_diz_para_nao_importar(esc):
    esc.pedir("2026-09", SETEMBRO[:1])
    esc.pedir("2026-10", [evento(2, C1)])
    assert esc.lote("2026-09") == [] and "ficou sem nenhuma nota" in esc.aviso("2026-09")


def test_substituida_diz_qual_nota_ficou_no_lugar(esc):
    esc.pedir("2026-09", SETEMBRO)
    esc.pedir("2026-10", [nota(3, C3, "3", mes="2026-08"), evento(4, C1, "e105102", C3)])
    aviso = esc.aviso("2026-09")
    assert "saiu a nota 1, substituída pela nota 3 de 08/2026" in aviso and "peça 08/2026" in aviso


def test_avisos_se_acumulam(esc):
    esc.pedir("2026-09", SETEMBRO)
    esc.pedir("2026-10", [evento(3, C1)])
    primeiro = esc.aviso("2026-09")
    esc.pedir("2026-10", [evento(4, C2)])
    assert esc.aviso("2026-09").startswith(primeiro.rstrip()) and "saiu a nota 2" in esc.aviso("2026-09")


class Queda(RuntimeError):
    pass


@pytest.mark.parametrize("onde", ["antes", AVISO, "Retenções", "NFS-e Emitidas 09"])
def test_queda_em_qualquer_ponto_termina_no_pedido_seguinte(esc, monkeypatch, onde):
    """O NSU já avançou: o evento não chega de novo."""
    esc.pedir("2026-09", SETEMBRO)
    original = nfse.publicar_arquivo

    def cai(caminho, escrever):
        if onde == "antes" and "_cache" not in caminho.parts or caminho.name.startswith(onde):
            raise Queda
        original(caminho, escrever)

    monkeypatch.setattr(nfse, "publicar_arquivo", cai)
    with pytest.raises(Queda):
        esc.pedir("2026-10", [evento(3, C1)])
    # o lote só muda depois do aviso e da planilha: enquanto está velho, o próximo pedido percebe
    assert esc.lote("2026-09") == [C1, C2]
    monkeypatch.setattr(nfse, "publicar_arquivo", original)
    r = esc.pedir("2026-11", [])
    assert esc.lote("2026-09") == [C2] and esc.planilha("2026-09") == [C2]
    assert esc.aviso("2026-09").count("saiu a nota 1") == 1
    assert r.detalhes["nfse_refeitos"]["meses"][0]["sairam"] == 1


def test_resultado_recusado_pelo_banco_e_repetido(esc):
    """Reserva perdida depois de refazer: a mensagem e o faturamento não chegaram ao portal."""
    esc.pedir("2026-09", SETEMBRO)
    esc.pedir("2026-10", [evento(3, C1)], aceito=False)
    r = esc.pedir("2026-11", [], aceito=False)
    assert r.detalhes["nfse_refeitos"]["meses"] == [{"competencia": "2026-09", "sairam": 1, "entraram": 0}]
    assert {"competencia": "2026-09-01", "valor": 300.0, "quantidade": 1} in r.detalhes["mei_nfse"]["refeitos"]


def test_confirmar_nao_esquece_o_que_mudou_depois_do_envio(esc):
    esc.pedir("2026-09", SETEMBRO)
    t = {**tarefa(esc.chaves, TODOS), "data_inicio": "2026-10-01"}
    antigo = esc.pedir("2026-10", [evento(3, C1)], aceito=False)
    esc.pedir("2026-10", [evento(4, C2)], aceito=False)
    robo_xml.confirmar_nfse(esc.cfg, t, antigo)
    assert esc.pedir("2026-10", []).detalhes["nfse_refeitos"]["meses"] == [{"competencia": "2026-09", "sairam": 2, "entraram": 0}]


def test_hora_do_aviso_e_a_de_brasilia(esc, monkeypatch):
    monkeypatch.setenv("TZ", "UTC")
    time.tzset()
    try:
        esc.pedir("2026-09", SETEMBRO)
        antes = datetime.now(nfse._BRASILIA)
        esc.pedir("2026-10", [evento(3, C1)])
    finally:
        monkeypatch.undo()
        time.tzset()
    escrita = datetime.strptime(re.search(r"Em (.+)", esc.aviso("2026-09"))[1], "%d/%m/%Y, às %H:%M")
    assert abs((escrita - antes.replace(tzinfo=None)).total_seconds()) < 120


def test_confirmar_com_a_pasta_ocupada_so_repete_a_mensagem(esc, monkeypatch):
    esc.pedir("2026-09", SETEMBRO)
    abrir = nfse.abrir_empresa
    t = tarefa(esc.chaves, TODOS)
    r = esc.pedir("2026-10", [evento(3, C1)], aceito=False)

    def ocupada(*a):
        raise ArmazenamentoOcupado("em uso")

    monkeypatch.setattr(nfse, "abrir_empresa", ocupada)
    robo_xml.confirmar_nfse(esc.cfg, t, r)
    monkeypatch.setattr(nfse, "abrir_empresa", abrir)
    assert "nfse_refeitos" in esc.pedir("2026-10", []).detalhes


def test_faturamento_registrado_e_comparado_com_o_banco(esc):
    """Volta de versão, banco sem a migração ou resultado recusado: enquanto o banco estiver diferente, a correção vai de novo."""
    esc.pedir("2026-09", SETEMBRO)
    esc.pedir("2026-10", [])
    esc.faturamento["2026-09"] = (300.0, 1)  # gravado por outra versão do robô
    assert esc.pedir("2026-10", []).detalhes["mei_nfse"]["refeitos"] == [{"competencia": "2026-09-01", "valor": 1300.0, "quantidade": 2}]
    assert "refeitos" not in esc.pedir("2026-10", []).detalhes["mei_nfse"]


def test_faturamento_de_mes_ja_consultado_vai_so_quando_muda(esc):
    r = esc.pedir("2026-09", SETEMBRO, tipos=["nfse_recebidas"])
    assert r.detalhes["mei_nfse"]["meses"][0]["valor"] == 1300.0 and "refeitos" not in r.detalhes["mei_nfse"]
    r = esc.pedir("2026-10", [evento(3, C1)], tipos=["nfse_recebidas"])  # sem lote de emitidas para refazer
    assert r.detalhes["mei_nfse"]["refeitos"] == [{"competencia": "2026-09-01", "valor": 300.0, "quantidade": 1}]
    assert "nfse_refeitos" not in r.detalhes
    assert "refeitos" not in esc.pedir("2026-10", []).detalhes["mei_nfse"]


@pytest.mark.parametrize("mes", ["2026-09", "2026-10"])
def test_acervo_que_perdeu_notas_nao_encolhe_mes_entregue(esc, caplog, mes):
    esc.pedir("2026-09", SETEMBRO)
    esc.pedir("2026-08", [])
    antes = {k: v for k, v in esc.retrato().items() if "NFS-e Emitidas/" not in k}
    cache = area_do_contexto(esc.raiz, "_cache", "portal", ORG, DONO)
    for arq in cache.iterdir():
        arq.unlink()
    r = esc.pedir(mes, [SETEMBRO[0]], status=["erro"] if mes == "2026-09" else ["sem_notas"])
    assert {k: v for k, v in esc.retrato().items() if "NFS-e Emitidas/" not in k} == antes and "não está no acervo" in caplog.text
    if mes == "2026-09":  # o mês pedido para com o motivo, em vez de sair menor
        assert "não devolveu 1 nota(s)" in r.detalhes["nfse_emitidas"]["mensagem"] and "09/2026" in r.mensagem
    else:  # o outro pedido segue; a LotiVisse fica sabendo e o faturamento não encolhe
        assert r.detalhes["nfse_nao_refeitos"] == {"meses": ["2026-09"]} and "refeitos" not in r.detalhes["mei_nfse"]


@pytest.mark.parametrize("tipos", [["nfse_emitidas"], ["nfse_recebidas"], TODOS])
def test_nota_perdida_em_um_servico_nao_deixa_o_mes_pedido_mudar_calado(esc, tipos):
    """Falta uma recebida e a nota 1 foi cancelada: nada do mês muda, nem o faturamento, mesmo pedindo um serviço só."""
    esc.pedir("2026-09", [*SETEMBRO, nota(3, C3, "3", recebida=True)])
    devolver, antes = perder_do_acervo(esc, C3), esc.retrato()
    r = esc.pedir("2026-09", [evento(4, C1)], tipos=tipos, status=("erro",))
    assert "não devolveu 1 nota(s)" in r.mensagem and "mei_nfse" not in r.detalhes and esc.retrato() == antes
    devolver()  # o acervo voltou completo: o cancelamento é aplicado e avisado
    esc.pedir("2026-09", [], tipos=tipos)
    assert esc.lote("2026-09") == [C2] and "saiu a nota 1" in esc.aviso("2026-09")


def test_mes_aberto_refaz_tambem_o_servico_que_nao_foi_pedido(esc):
    esc.pedir("2026-09", SETEMBRO[:1], tipos=["nfse_emitidas", "nfse_retencoes"])
    entregue_com_o_mes_aberto(esc)
    r = esc.pedir("2026-09", [SETEMBRO[1]], tipos=["nfse_recebidas"])
    assert esc.lote("2026-09") == [C1, C2] and esc.planilha("2026-09") == [C1, C2]
    assert not esc.aviso("2026-09") and "nfse_refeitos" not in r.detalhes


def test_dado_corrigido_avisa_mesmo_com_o_mes_aberto_e_diz_qual_nota(esc):
    esc.pedir("2026-09", SETEMBRO)
    entregue_com_o_mes_aberto(esc)
    esc.pedir("2026-09", [nota(3, C1, "1", 5000.0)])
    assert f"a nota 1 teve dados atualizados. Chave {C1}" in esc.aviso("2026-09") and C2 not in esc.aviso("2026-09")
    esc.pedir("2026-10", [nota(4, C2, "2", 900.0)])
    assert f"a nota 2 teve dados atualizados. Chave {C2}" in esc.aviso("2026-09")
    esc.pedir("2026-10", [nota(5, C2, "2", 950.0)])  # a mesma frase, em outra mudança
    assert esc.aviso("2026-09").count("a nota 2 teve dados atualizados") == 2


def test_mes_anterior_do_mei_com_nota_perdida_nao_derruba_o_pedido(esc):
    agosto = nota(1, C3, "3", 700.0, mes="2026-08")
    esc.pedir("2026-08", [agosto, nota(2, C1, "1", 1000.0)])
    del esc.faturamento["2026-08"]  # nunca registrado
    perder_do_acervo(esc, C3)
    lote = esc.lote("2026-08")
    r = esc.pedir("2026-09", [], mei=True)
    assert r.status == "concluido" and esc.lote("2026-09") == [C1] and esc.lote("2026-08") == lote == [C3]
    assert r.detalhes["nfse_nao_refeitos"] == {"meses": ["2026-08"]}
    assert "2026-08-01" not in [m["competencia"] for m in r.detalhes["mei_nfse"]["meses"]]


def test_mes_aberto_pedido_de_novo_nao_avisa_nota_nova_mas_avisa_a_que_saiu(esc):
    esc.pedir("2026-09", SETEMBRO[:1])
    esc.pedir("2026-08", [], em=datetime(2026, 8, 20))
    durante = datetime(2026, 9, 15).timestamp()
    for arq in esc.arquivo("2026-09", "NFS-e Emitidas 092026.xml").parent.iterdir():
        os.utime(arq, (durante, durante))
    r = esc.pedir("2026-09", SETEMBRO[1:])
    assert esc.lote("2026-09") == [C1, C2] == esc.planilha("2026-09") and "nfse_refeitos" not in r.detalhes and not esc.aviso("2026-09")
    r = esc.pedir("2026-08", [nota(3, C3, "3", mes="2026-08")])
    assert esc.lote("2026-08") == [C3] and "nfse_refeitos" not in r.detalhes
    for arq in esc.arquivo("2026-09", "NFS-e Emitidas 092026.xml").parent.iterdir():
        os.utime(arq, (durante, durante))
    esc.pedir("2026-09", [evento(4, C1)])  # nota que sai avisa sempre
    assert "saiu a nota 1" in esc.aviso("2026-09")


def test_mes_aberto_que_muda_no_pedido_de_outro_mes_avisa(esc):
    esc.pedir("2026-09", SETEMBRO[:1])
    durante = datetime(2026, 9, 15).timestamp()
    for arq in esc.arquivo("2026-09", "NFS-e Emitidas 092026.xml").parent.iterdir():
        os.utime(arq, (durante, durante))
    esc.pedir("2026-10", SETEMBRO[1:])
    assert "entrou a nota 2" in esc.aviso("2026-09")


def test_so_a_planilha_mudou_e_o_aviso_nao_fala_de_lote(esc):
    esc.pedir("2026-09", SETEMBRO, tipos=["nfse_emitidas", "nfse_retencoes"])
    esc.pedir("2026-10", [nota(3, C3, "3", recebida=True)])
    aviso = esc.aviso("2026-09")
    assert "Arquivos refeitos: Retenções NFS-e 2026-09.xlsx.\n" in aviso and "Recebidas 092026.xml" not in aviso


def test_lote_que_sumiu_do_servidor_nao_vira_nota_nova(esc):
    esc.pedir("2026-09", SETEMBRO)
    esc.arquivo("2026-09", "NFS-e Emitidas 092026.xml").unlink()
    r = esc.pedir("2026-10", [])
    assert "nfse_refeitos" not in r.detalhes and not esc.aviso("2026-09")


def test_dado_corrigido_da_mesma_nota_chega_ao_lote_e_a_planilha(esc):
    esc.pedir("2026-09", SETEMBRO)
    esc.pedir("2026-10", [nota(3, C1, "1", 5000.0)])
    wb = load_workbook(esc.arquivo("2026-09", "Retenções NFS-e 2026-09.xlsx"))
    assert [linha[6] for linha in wb["Emitidas"].iter_rows(min_row=2, max_row=3, values_only=True)] == [5000.0, 300.0]
    assert b"5000.00" in esc.arquivo("2026-09", "NFS-e Emitidas 092026.xml").read_bytes()
    assert f"a nota 1 teve dados atualizados. Chave {C1}" in esc.aviso("2026-09")


def test_historico_vem_do_banco_pelo_escritorio_e_vale_o_pedido_mais_recente(monkeypatch):
    chamadas = []

    def requisicao(metodo, caminho, *, params):
        chamadas.append((metodo, params))
        linha = {"nfse_emitidas": None, "nfse_recebidas": None, "nfse_retencoes": None, "tipos": TODOS}
        dados = [{"competencia": "2025-12-01", "valor": 10, "quantidade": 1}] if "mei" in caminho else [
            {"competencia": "2026-09-01", "xml_tarefas": [{**linha, "concluido_em": "2026-10-05T12:00:00+00:00", "nfse_recebidas": True}]},
            {"competencia": "2026-09-01", "xml_tarefas": [{**linha, "concluido_em": "2026-10-01T12:00:00+00:00", "nfse_emitidas": True, "nfse_recebidas": True}]},
            {"competencia": "2026-08-01", "xml_tarefas": [{**linha, "concluido_em": None, "nfse_emitidas": True}]}]
        return type("R", (), {"json": lambda self: dados})()

    portal = robo_xml.Portal("https://example.test", "sb_secret_teste")
    monkeypatch.setattr(portal, "_r", requisicao)
    h = portal.historico_nfse(DONO, org_id=ORG)
    assert h.receitas == {"2025-12": (10.0, 1)}
    assert {m: list(v) for m, v in h.sem_notas.items()} == {"2026-09": ["nfse_recebidas"]}
    assert all(p["org_id"] == f"eq.{ORG}" for _, p in chamadas) and chamadas[0][1]["cnpj"] == chamadas[1][1]["xml_tarefas.ie"] == f"eq.{DONO}"


def test_suspensao_entre_dois_meses_para_e_o_proximo_pedido_termina(esc):
    esc.pedir("2026-08", [nota(1, C3, "3", mes="2026-08")])
    esc.pedir("2026-09", [nota(2, C1, "1"), nota(3, C2, "2")])
    t = {**tarefa(esc.chaves, TODOS), "data_inicio": "2026-10-01", "data_fim": "2026-10-31"}

    def confirmar(*, forcar=False):
        if forcar and esc.lote("2026-08") == []:  # sem forçar, o robô só pergunta ao banco a cada 30 segundos
            raise robo_xml.ReservaTarefaPerdida

    with pytest.raises(robo_xml.ReservaTarefaPerdida):
        robo_xml.executar_nfse(esc.cfg, t, esc.chaves[0], sessao_falsa=PortalFalso([evento(4, C3), evento(5, C1)]), confirmar_reserva=confirmar)
    assert esc.lote("2026-08") == [] and esc.lote("2026-09") == [C1, C2] and not esc.aviso("2026-09")
    r = esc.pedir("2026-10", [])
    assert esc.lote("2026-09") == [C2]
    assert [m["competencia"] for m in r.detalhes["nfse_refeitos"]["meses"]] == ["2026-08", "2026-09"]


def test_muitos_meses_cabem_na_mensagem(esc):
    chave = lambda i: f"2507507{900 + i:043d}"  # noqa: E731
    meses = [f"2026-{m:02d}" for m in range(1, 9)]
    for i, mes in enumerate(meses, 1):
        esc.pedir(mes, [nota(i, chave(i), str(i), mes=mes)])
    r = esc.pedir("2026-10", [evento(20 + i, chave(i)) for i in range(1, 9)])
    texto = r.detalhes["nfse_emitidas"]["mensagem"]
    assert "8 meses" in texto and len(texto) < 300 and len(r.detalhes["nfse_refeitos"]["meses"]) == 8


def test_mes_com_duas_pastas_nao_derruba_o_pedido_de_outro(esc, caplog):
    esc.pedir("2026-09", SETEMBRO)
    (esc.arquivo("2026-09", "NFS-e Emitidas 092026.xml").parent.parent / "2026-09").mkdir()
    r = esc.pedir("2026-10", [evento(3, C1)])
    assert "Dois diretórios" in caplog.text and r.detalhes["nfse_nao_refeitos"] == {"meses": ["2026-09"]}
