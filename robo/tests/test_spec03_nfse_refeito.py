"""PO-78-39 e PO-78-40: a NFS-e de um mês já entregue mudou (cancelamento ou nota atrasada). O lote e a planilha são refeitos e
o escritório é avisado, mesmo que o pedido seja de outro mês e mesmo que o robô caia no caminho."""
import re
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

    def pedir(self, mes, docs, tipos=TODOS, aceito=True, **campos):
        t = {**tarefa(self.chaves, list(tipos)), "data_inicio": f"{mes}-01", "data_fim": f"{mes}-28", **campos}
        r = robo_xml.executar_nfse(self.cfg, t, self.chaves[0], sessao_falsa=PortalFalso(docs))
        assert r.status in ("concluido", "sem_notas"), r.mensagem
        if aceito:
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


def test_faturamento_de_mes_ja_consultado_vai_so_quando_muda(esc):
    r = esc.pedir("2026-09", SETEMBRO, tipos=["nfse_recebidas"])
    assert r.detalhes["mei_nfse"]["meses"][0]["valor"] == 1300.0 and "refeitos" not in r.detalhes["mei_nfse"]
    r = esc.pedir("2026-10", [evento(3, C1)], tipos=["nfse_recebidas"])  # sem lote de emitidas para refazer
    assert r.detalhes["mei_nfse"]["refeitos"] == [{"competencia": "2026-09-01", "valor": 300.0, "quantidade": 1}]
    assert "nfse_refeitos" not in r.detalhes
    assert "refeitos" not in esc.pedir("2026-10", []).detalhes["mei_nfse"]


def test_acervo_que_perdeu_notas_nao_encolhe_mes_entregue(esc, caplog):
    esc.pedir("2026-09", SETEMBRO)
    cache = area_do_contexto(esc.raiz, "_cache", "portal", ORG, DONO)
    for arq in cache.iterdir():
        arq.unlink()
    esc.pedir("2026-10", [SETEMBRO[0]])
    assert esc.lote("2026-09") == [C1, C2] and not esc.aviso("2026-09") and "não está no acervo" in caplog.text


def test_suspensao_entre_dois_meses_para_e_o_proximo_pedido_termina(esc):
    esc.pedir("2026-08", [nota(1, C3, "3", mes="2026-08")])
    esc.pedir("2026-09", [nota(2, C1, "1"), nota(3, C2, "2")])
    t = {**tarefa(esc.chaves, TODOS), "data_inicio": "2026-10-01", "data_fim": "2026-10-31"}

    def confirmar(*, forcar=False):
        if esc.lote("2026-08") == []:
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
    esc.pedir("2026-10", [evento(3, C1)])
    assert "Dois diretórios" in caplog.text
