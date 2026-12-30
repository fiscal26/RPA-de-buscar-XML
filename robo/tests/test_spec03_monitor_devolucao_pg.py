"""Spec 03, etapa 7c-e: "Entregar este mês" (PO-78-45). O que o escritório apagou volta uma vez, contra o banco real e um Drive de mentira. Dados fictícios."""
from __future__ import annotations

import json
from collections import Counter

import pytest

import publicador_monitor
from publicador_monitor import EntregaMonitor
from test_spec03_monitor_emitidas_pg import Emissor, c, nota
from test_spec03_monitor_recebidas_pg import (AVISO, CNPJ, IE, IE_2, Monitor, _so_no_drive, amb, cce, ch, lab, pg, pytestmark, quieto, rec)  # noqa: F401
from test_spec03_publicador_pg import A, Queda, Vigia, zipar


@pytest.fixture
def m(lab):  # noqa: F811
    return Monitor(lab)


def pedir(m, mes="2026-09-01", origem="nfe_recebidas"):
    return m.lab.sql(f"insert into xml_monitor_pedidos(org_id,origem,cnpj,competencia) values('{A}','{origem}','{CNPJ}','{mes}') returning id").splitlines()[0]


def resultado(m):
    """Do último pedido: (desfecho, entregues, pendentes, no ATF, não voltaram)."""
    return tuple(json.loads(m.lab.sql("select json_build_array(desfecho,entregues,pendentes,no_atf,nao_voltaram) from xml_monitor_pedidos order by criado_em desc limit 1")))


def quantos(m, nome):
    return m.lab.vigia.nomes.count(nome)


def test_o_apagado_volta_uma_vez_com_o_danfe_e_a_carta(m):
    m.salvar(rec(1), rec(2), pdf=True)
    m.evento(1, cce(1))
    m.passar(2)
    antes, consulta = m.lab.visivel(), m.consulta()
    assert len(antes) == 3 and len(consulta) == 2
    for nome in antes.keys() | consulta.keys():
        m.apagar(nome)
    m.passar(2)
    assert not m.lab.visivel() and not m.consulta(), "sem pedir, nada volta"
    pedir(m)
    m.passar()
    assert (m.lab.visivel(), m.consulta()) == (antes, consulta) and resultado(m) == ("atendido", 2, 0, 0, 0)
    quieto(m)
    m.apagar(f"{ch(1)}.xml")
    m.passar(2)
    assert f"{ch(1)}.xml" not in m.lab.visivel(), "o pedido já terminou"


def test_o_que_chegou_depois_do_pedido_e_o_escritorio_tirou_nao_volta_por_ele(m, monkeypatch):
    m.salvar(rec(1))
    m.passar()
    m.apagar(f"{ch(1)}.xml")
    pedir(m)
    m.salvar(rec(2))
    falha = [OSError("o Drive caiu")]
    original = EntregaMonitor._fechar
    monkeypatch.setattr(EntregaMonitor, "_fechar", lambda self, *a: (_ for _ in ()).throw(falha.pop()) if falha else original(self, *a))
    m.passar()
    assert m.lab.notas() == Counter("12") and resultado(m)[0] == ""
    m.apagar(f"{ch(1)}.xml")
    m.apagar(f"{ch(2)}.xml")
    m.novo_robo()
    assert not m.lab.visivel() and resultado(m) == ("atendido", 2, 0, 0, 0)


def test_movido_ou_renomeado_continua_entregue_e_a_cancelada_nao_volta(m):
    m.salvar(rec(1), rec(2), rec(3), pdf=True)
    m.passar()
    drive = m.lab.real
    movida = drive.f[drive.achar(f"{ch(1)}.xml")]
    movida["pai"] = drive.f[movida["pai"]]["pai"]
    drive.f[drive.achar(f"{ch(2)}.xml")]["nome"] = "importada.xml"
    m.apagar(f"{ch(3)}.xml")
    m.cancelar(3)
    criados = quantos(m, "criar")
    pedir(m)
    m.passar()
    assert set(m.lab.visivel()) == {"importada.xml"} and resultado(m) == ("atendido", 0, 0, 0, 0)
    assert set(m.consulta()) == {f"{ch(1)}.pdf", f"{ch(2)}.pdf", f"Canceladas/{ch(3)}.xml", f"Canceladas/{ch(3)}.pdf"} and quantos(m, "criar") - criados <= 3
    m.apagar(f"{ch(3)}.xml")
    pedir(m)
    m.passar()
    assert f"Canceladas/{ch(3)}.xml" in m.consulta(), "a cópia da cancelada também volta para a consulta"
    quieto(m)


def test_a_pasta_do_mes_apagada_inteira_volta(m):
    m.salvar(rec(1), rec(2))
    m.passar()
    drive = m.lab.real
    drive.f[drive.f[drive.achar(f"{ch(1)}.xml")]["pai"]]["lixeira"] = True
    pedir(m)
    m.passar()
    assert m.lab.notas() == Counter("12") and resultado(m) == ("atendido", 2, 0, 0, 0)
    quieto(m)


def test_nota_que_esta_num_zip_do_atf_apagado_so_se_conta(m):
    m.salvar(rec(1), rec(2), rec(3))
    m.lab.entregar(("a.zip", zipar(rec(1), rec(2), rec(9))), servico="nfe_entrada")
    m.passar()
    m.apagar("a.zip")
    m.apagar(f"{ch(3)}.xml")
    pedir(m)
    m.passar()
    assert set(m.lab.visivel()) == {f"{ch(3)}.xml"} and resultado(m) == ("atendido", 1, 0, 2, 0), "a 9 não é do monitor"
    quieto(m)


def test_o_pedido_termina_mesmo_sem_nota_e_conta_o_que_ficou_pendente(m):
    pedir(m, "2026-03-01")
    m.passar()
    assert resultado(m) == ("atendido", 0, 0, 0, 0)
    m.salvar(rec(1))
    m.registrar(ch(2))
    m.passar()
    assert m.pendencias() == {"sem_arquivo": 1}
    pedir(m)
    m.passar()
    assert resultado(m) == ("atendido", 0, 1, 0, 0) and m.pendencias() == {"sem_arquivo": 1}


def test_o_arquivo_que_o_servidor_perdeu_volta_da_lixeira_e_sem_ela_se_diz(m):
    m.salvar(rec(1), rec(2), rec(3))
    m.passar()
    drive = m.lab.real
    for n in (1, 2, 3):
        m.apagar(f"{ch(n)}.xml")
    _so_no_drive(m, 1, 2)
    for i in [i for i, f in drive.f.items() if f["nome"] == f"{ch(2)}.xml"]:
        del drive.f[i]  # a lixeira do Drive é esvaziada depois de 30 dias
    pedir(m)
    m.passar()
    assert m.lab.notas() == Counter("13") and resultado(m) == ("atendido", 2, 0, 0, 1)
    quieto(m)


def test_a_nfce_montada_de_novo_volta_com_o_que_o_monitor_tem_hoje(lab):  # noqa: F811
    e = Emissor(lab)
    e.gravar("nfce_monitor", nota("nfce_monitor", 1))
    e.passar()
    nome = f"{c('nfce_monitor', 1)}.xml"
    outra = nota("nfce_monitor", 1).replace(b"<verAplic>", b"<!-- montada de novo --><verAplic>")
    e.gravar("nfce_monitor", outra)
    e.passar()
    assert e.lab.visivel() == {nome: nota("nfce_monitor", 1)}, "a mesma nota: não troca o arquivo"
    e.apagar(nome)
    for i in [i for i, f in e.lab.real.f.items() if f["nome"] == nome]:
        del e.lab.real.f[i]
    pedir(e, origem="nfce_monitor")
    e.passar()
    assert e.lab.visivel() == {nome: outra} and resultado(e) == ("atendido", 1, 0, 0, 0)
    quieto(e)


def test_cada_monitor_devolve_so_o_que_e_dele(lab):  # noqa: F811
    e = Emissor(lab)
    for origem in ("nfe_emitidas", "nfce_monitor"):
        e.gravar(origem, nota(origem, 1), pdf=True)
    e.salvar(rec(1), pdf=True)
    e.passar()
    for nome in {*e.lab.visivel(), *e.consulta()}:
        e.apagar(nome)
    pedir(e, origem="nfe_emitidas")
    e.passar()
    do_pedido = c("nfe_emitidas", 1)
    assert set(e.lab.visivel()) == {f"{do_pedido}.xml"} and set(e.consulta()) == {f"{do_pedido}.pdf"}


def test_o_aviso_apagado_volta_com_o_pedido(m):
    m.salvar(rec(1), rec(2))
    m.passar()
    m.cancelar(1)
    m.passar()
    assert (texto := m.aviso())
    m.apagar(AVISO)
    pedir(m)
    m.passar()
    assert m.aviso() == texto
    quieto(m)


def test_nota_anotada_que_nao_esta_em_pasta_nenhuma_vai_com_o_pedido(m):
    m.salvar(rec(1), rec(2))
    m.passar()
    m.apagar(f"{ch(1)}.xml")
    m.lab.sql(f"update xml_publicacoes set estado='retirada' where nome='{ch(1)}.xml'")
    m.novo_robo()
    assert m.lab.notas() == Counter("2")
    pedir(m)
    m.passar()
    assert m.lab.notas() == Counter("12") and resultado(m) == ("atendido", 1, 0, 0, 0)


def test_a_conferencia_e_em_partes_e_nao_recomeca(m, monkeypatch):
    monkeypatch.setattr(publicador_monitor, "LOTE", 2)
    m.salvar(*(rec(n) for n in range(1, 10)))
    m.passar()
    drive = m.lab.real
    ids = [drive.achar(f"{ch(n)}.xml") for n in range(1, 10)]
    for i in ids[:8]:
        drive.f[i]["pai"] = drive.f[drive.f[i]["pai"]]["pai"]  # movidos
    m.apagar(f"{ch(9)}.xml")
    pedir(m)
    vistos = Counter()
    ver = drive.ver
    monkeypatch.setattr(drive, "ver", lambda id_: vistos.update([id_] * (id_ in ids)) or ver(id_))
    passadas = 0
    while resultado(m)[0] == "":
        antes = quantos(m, "xml_monitor_pedido_andar")
        m.entrega = EntregaMonitor(m.lab.robo)  # nem o robô que acabou de ligar recomeça
        m.entrega.ha_pedido = lambda antes=antes: quantos(m, "xml_monitor_pedido_andar") > antes
        m.passar()
        passadas += 1
        assert passadas < 12
    assert passadas >= 5 and m.lab.notas() == Counter("9") and max(vistos[i] for i in ids[:8]) == 1
    assert resultado(m) == ("atendido", 1, 0, 0, 0)


def test_um_arquivo_que_o_banco_recusa_nao_segura_os_outros(m, monkeypatch):
    m.salvar(rec(1), rec(2), rec(3))
    m.passar()
    for n in (1, 2, 3):
        m.apagar(f"{ch(n)}.xml")
    pedir(m)
    calcular = m.lab.robo.calcular
    ruim = m.lab.sql(f"select id from xml_publicacoes where nome='{ch(2)}.xml'")

    def falhar(mes, lidos, *a, **k):
        if ruim in k.get("voltam", ()):
            raise ValueError("defeito")
        return calcular(mes, lidos, *a, **k)
    monkeypatch.setattr(m.lab.robo, "calcular", falhar)
    m.passar()
    assert m.lab.notas() == Counter("13") and resultado(m) == ("atendido", 2, 0, 0, 1)


def test_a_falha_segura_o_pedido_por_um_dia_e_depois_ele_termina(m, monkeypatch):
    m.salvar(rec(1))
    m.passar()
    m.lab.sql("update xml_publicacoes set publicada_em = now() - interval '2 days'")
    m.apagar(f"{ch(1)}.xml")
    id_ = pedir(m)
    monkeypatch.setattr(EntregaMonitor, "_devolver", lambda self, *a: (_ for _ in ()).throw(OSError("o Drive caiu")))
    m.passar(2)
    assert resultado(m)[0] == "" and m.pendencias() == {"falhou": 1}
    m.lab.sql(f"update xml_monitor_pedidos set criado_em = now() - interval '25 hours' where id='{id_}'")
    m.passar()
    assert resultado(m) == ("atendido", 0, 1, 0, 0)
    id_ = pedir(m)
    m.lab.sql(f"update xml_monitor_pedidos set criado_em = now() - interval '25 hours' where id='{id_}'")
    monkeypatch.setattr(EntregaMonitor, "_mes", lambda self, *a: (_ for _ in ()).throw(ValueError("defeito")))
    m.passar()
    assert m.lab.sql("select count(*) from xml_monitor_pedidos where encerrado_em is null") == "0"


def test_com_duas_inscricoes_entrega_a_que_tem_pasta_e_conta_a_outra(m):
    m.lab.sql(f"insert into xml_empresas(org_id,ie,cnpj,nome) values('{A}','{IE_2}','{CNPJ}','Filial') on conflict do nothing")
    m.salvar(rec(1, ie_dest=IE), rec(2, ie_dest=IE_2))
    m.passar()
    m.apagar(f"{ch(1)}.xml")
    pedir(m)
    m.passar()
    assert m.lab.notas() == Counter("1") and resultado(m) == ("atendido", 1, 1, 0, 0) and m.pendencias() == {"sem_pasta": 1}


@pytest.mark.parametrize("depois", [False, True])
def test_queda_em_qualquer_chamada_da_devolucao_chega_ao_mesmo_resultado(m, depois):
    m.salvar(rec(1), rec(2), rec(3), pdf=True)
    m.lab.entregar(("a.zip", zipar(rec(3))), servico="nfe_entrada")
    m.passar()
    m.apagar(f"{ch(1)}.xml")
    m.apagar(f"{ch(1)}.pdf")
    m.apagar("a.zip")
    pedir(m)
    cai = 0
    while True:
        cai += 1
        m.lab.vigia = vigia = Vigia()
        vigia.cai, vigia.depois = cai, depois
        try:
            m.novo_robo()
        except Queda:
            m.lab.vigia = Vigia()
            m.lab.sql("delete from xml_publicadores")
            continue
        break
    m.lab.vigia = Vigia()
    m.novo_robo()
    assert set(m.lab.visivel()) == {f"{ch(1)}.xml", f"{ch(2)}.xml"} and {f"{ch(1)}.pdf", f"{ch(2)}.pdf"} <= set(m.consulta())
    assert resultado(m) == ("atendido", 1, 0, 1, 0) and m.lab.pendentes() == "0" and cai > 10
