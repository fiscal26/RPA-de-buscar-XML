"""Spec 02 / D2: a fila registrada do robô (entregas-v2) contra um banco de papel e um Drive em pasta. Cobre o que os
oráculos do revisor B deixaram como lacuna: conflito não trava os outros arquivos, cancelado sai da fila, suspenso
espera, resposta perdida e registro imediato no fim da coleta."""
import json
from pathlib import Path

import pytest

import entrega_drive
from entrega_drive import EntregaDrive, assinatura

T = {"id": "00000000-0000-4000-8000-0000000000f1", "tentativa_id": "00000000-0000-4000-8000-0000000000e1",
     "org_id": "00000000-0000-4000-8000-0000000000a1", "ie": "160123451", "tipos": ["nfe_saida"]}


class Banco:
    def __init__(self):
        self.chamadas, self.autoriza, self.registra, self.confirma = [], True, True, True

    def entrega_registrar(self, t, campos, lista):
        self.chamadas.append(("registrar", [a["caminho"] for a in lista]))
        return self.registra

    def entrega_rota(self, t):
        return ""  # escritório sem a pasta nova

    def pastas_pendentes(self):
        return []

    def entrega_autorizar(self, t):
        self.chamadas.append(("autorizar",))
        return self.autoriza

    def entrega_confirmar(self, t, caminho, md5):
        self.chamadas.append(("confirmar", caminho, md5))
        return self.confirma and md5 == self.md5[caminho]

    def entrega_anotar(self, t, mensagem, caminho=None):
        self.chamadas.append(("anotar", mensagem, caminho))
        return True

    def de(self, nome):
        return [c[1:] for c in self.chamadas if c[0] == nome]


@pytest.fixture
def amb(tmp_path, monkeypatch):
    raiz, drive, banco = tmp_path / "a", tmp_path / "d", Banco()
    pasta = raiz / "portal" / "e"
    pasta.mkdir(parents=True)
    envios = []

    def listar(remota):
        p = drive / remota.removeprefix("gdrive:p/")
        return {f.name: [assinatura(f)] for f in p.iterdir()} if p.is_dir() else {}

    def rclone(op, *args):
        destino = drive / args[-1].removeprefix("gdrive:p/")
        destino.parent.mkdir(parents=True, exist_ok=True)
        destino.write_bytes(Path(args[-2]).read_bytes())
        envios.append(destino.name)

    monkeypatch.setattr(entrega_drive, "listar_arquivos_remotos", listar)
    monkeypatch.setattr(entrega_drive, "rclone", rclone)
    entrega = EntregaDrive(raiz, "gdrive:p")
    lote = {}
    for i in range(3):
        (pasta / f"n{i}.xml").write_bytes(b"<x>%d</x>" % i)
        lote[f"portal/e/n{i}.xml"] = assinatura(pasta / f"n{i}.xml")
    banco.md5 = lote
    entrega.registrar(T, {"status": "concluido", "mensagem": "", "detalhes": {"nfe_saida": {"situacao": "concluido"}}}, {"nfe_saida": lote})

    class A:
        pass
    a = A()
    a.raiz, a.drive, a.banco, a.entrega, a.envios, a.pasta = raiz, drive, banco, entrega, envios, pasta
    a.passar = lambda motivo=None: (entrega._espera.clear(), entrega.processar(lambda *_: pytest.fail("fluxo antigo"), motivo=motivo, banco=banco))
    a.fila = lambda nome: sorted(p.name for p in (raiz / "_diagnostico" / nome).glob("*.json"))
    return a


def test_conflito_em_um_arquivo_nao_segura_os_outros_nem_repete_o_que_ja_foi(amb):
    (amb.drive / "portal/e").mkdir(parents=True)
    alheio = amb.drive / "portal/e/n0.xml"
    alheio.write_bytes(b"outro conteudo")
    amb.passar()
    assert amb.envios == ["n1.xml", "n2.xml"] and alheio.read_bytes() == b"outro conteudo"
    assert ("portal/e/n0.xml", assinatura(alheio)) in amb.banco.de("confirmar")
    assert amb.banco.de("anotar") == [(entrega_drive.CONFLITO, None)]
    amb.banco.chamadas.clear()
    amb.passar()
    assert len(amb.banco.de("autorizar")) == 1, "só o conflito é conferido de novo"
    alheio.unlink()  # a equipe resolveu no Drive
    amb.passar()
    assert amb.envios[-1] == "n0.xml" and amb.fila("entregas-v2") == []


def test_conflito_espera_cada_vez_mais_em_vez_de_repetir_a_cada_passada(amb):
    (amb.drive / "portal/e").mkdir(parents=True)
    (amb.drive / "portal/e/n0.xml").write_bytes(b"outro")
    amb.passar()
    amb.banco.chamadas.clear()
    amb.entrega.processar(None, banco=amb.banco)  # sem limpar a espera
    assert amb.banco.chamadas == []


@pytest.mark.parametrize("sumiu", ["arquivo", "pasta", "alterado"])
def test_arquivo_local_perdido_vira_conflito_com_aviso_e_nunca_e_confirmado(amb, sumiu):
    alvo = amb.pasta / "n0.xml"
    if sumiu == "alterado":
        alvo.write_bytes(b"<x>adulterado</x>")
    elif sumiu == "arquivo":
        alvo.unlink()
    else:
        amb.pasta.rename(amb.pasta.with_name("renomeada"))
    amb.passar()
    assert (entrega_drive.LOCAL_MUDOU, "portal/e/n0.xml") in amb.banco.de("anotar")
    assert "portal/e/n0.xml" not in [c[0] for c in amb.banco.de("confirmar")]
    assert "n0.xml" not in amb.envios
    assert amb.fila("entregas-v2") == [f"{T['tentativa_id']}.json"]


@pytest.mark.parametrize("motivo, espera, guardado", [("escritorio_inativo", True, False), (None, True, False),
                                                      ("tentativa", False, True), ("cancelada", False, False), ("entregue", False, False)])
def test_sem_autorizacao_nada_sai_e_o_pedido_segue_o_motivo(amb, motivo, espera, guardado):
    amb.banco.autoriza = False
    amb.passar(motivo=lambda t: motivo)
    assert amb.envios == []
    assert bool(amb.fila("entregas-v2")) is espera
    assert bool(amb.fila("entregas-atf/suspensas")) is guardado


def test_drive_fora_do_ar_para_no_primeiro_e_avisa(amb, monkeypatch):
    def fora(*_):
        raise OSError("sem rede")
    monkeypatch.setattr(entrega_drive, "listar_arquivos_remotos", fora)
    amb.passar()
    assert len(amb.banco.de("autorizar")) == 1 and amb.banco.de("anotar") == [(entrega_drive.FALHA, None)]
    assert amb.banco.de("confirmar") == []


def test_tentativa_recusada_no_registro_nao_envia_e_guarda_o_pedido(amb):
    amb.banco.registra = False
    amb.passar(motivo=lambda t: "tentativa")
    assert amb.envios == [] and amb.fila("entregas-atf/suspensas") and not amb.fila("entregas-v2")


def test_fim_da_coleta_registra_na_hora_e_falha_do_banco_nao_perde_o_pedido(amb, monkeypatch):
    import robo_xml
    r = object.__new__(robo_xml.Robo)
    r.em_curso, r.tarefas_atuais, r.entrega_drive, r.portal = {}, [T], amb.entrega, amb.banco
    rel = "portal/e/n0.xml"
    res = robo_xml.Resultado("concluido", "ok", detalhes={"nfe_saida": {"situacao": "concluido"}}, entrega={"nfe_saida": {rel: amb.banco.md5[rel]}})
    assert r._finalizar(T, res) is True
    assert amb.banco.de("registrar") == [([rel],)] and amb.fila("entregas-v2") and not amb.fila("entregas-atf")

    def cair(*_):
        raise RuntimeError("banco fora")
    amb.banco.entrega_registrar = cair
    assert r._finalizar(T, res) is True
    assert amb.fila("entregas-atf") == [f"{T['tentativa_id']}.json"], "fica na fila local e a próxima passada registra"
    assert json.loads((amb.raiz / "_diagnostico/entregas-atf" / amb.fila("entregas-atf")[0]).read_text())["tarefa"]["id"] == T["id"]


def test_registro_recusado_por_suspensao_espera_na_fila_e_segue_depois_da_liberacao(amb):
    amb.banco.registra = False
    amb.passar(motivo=lambda t: "escritorio_inativo")
    assert amb.fila("entregas-atf") and not amb.fila("entregas-atf/suspensas") and amb.envios == []
    amb.banco.registra = True
    amb.passar()
    assert len(amb.envios) == 3 and not amb.fila("entregas-atf") and not amb.fila("entregas-v2")


@pytest.mark.parametrize("motivo, volta", [(None, True), ("tentativa", False), ("escritorio_inativo", False)])
def test_pedido_guardado_por_robo_antigo_volta_na_partida_so_se_a_tarefa_ainda_vale(amb, motivo, volta):
    [pedido] = (amb.raiz / "_diagnostico/entregas-atf").glob("*.json")
    pedido.rename(pedido.parent / "suspensas" / pedido.name)
    amb.passar(motivo=lambda t: motivo)
    assert (len(amb.envios) == 3) is volta
    assert bool(amb.fila("entregas-atf/suspensas")) is not volta
