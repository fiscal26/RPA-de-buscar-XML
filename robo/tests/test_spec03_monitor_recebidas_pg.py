"""Spec 03, etapa 7c-c: as notas recebidas do monitor na pasta da Domínio, contra o banco real e um Drive de mentira. Dados fictícios."""
from __future__ import annotations

import json
import os
import time
from collections import Counter

import pytest

import nfe as motor
import publicador_monitor
from armazenamento import ContextoArmazenamento
from publicador_monitor import EntregaMonitor
from publicador_pasta import Pendente
from test_spec03_publicador_pg import (A, BASE, CNPJ, IE, MES, OUTRO, Queda, Vigia, _escolher, amb, lab, pg, pytestmark, zipar)  # noqa: F401
from util import chave, evento, nfe

IE_2, TERCEIRO, MES_DB = "160100011", "44555666000181", "2026-09-01"
AVISO = "Aviso do Sistema.txt"


def rec(n, emit=OUTRO, dest=CNPJ, status="100", **k):
    return nfe(emit, dest, n, **k).replace(b"<cStat>100", f"<cStat>{status}".encode())


def ch(n, emit=OUTRO):
    return chave(emit, numero=n)


def cce(n, tipo="110110", retorno="135", seq=1):
    x = evento(OUTRO, ch(n)).replace(b"110111", tipo.encode()).replace(b"</tpEvento>", f"</tpEvento><nSeqEvento>{seq}</nSeqEvento>".encode())
    return x.replace(b"</evento>", f"</evento><retEvento><infEvento><cStat>{retorno}</cStat><chNFe>{ch(n)}</chNFe><tpEvento>{tipo}</tpEvento></infEvento></retEvento>".encode())


class Monitor:
    """O escritório com o monitor das recebidas ligado, o que ele salva e o que registra."""

    def __init__(self, lab):
        self.lab, self.entrega = lab, EntregaMonitor(lab.robo)
        self.ligar({"sefaz_pb": "nova", "nfe_recebidas": "nova"})
        lab.sql(f"insert into xml_empresas(org_id,ie,cnpj,nome) values('{A}','{IE}','{CNPJ}','Padaria') on conflict (org_id,ie) do update set cnpj=excluded.cnpj")

    def ligar(self, rotas, desde="2026-09-05T12:00:00Z"):
        self.lab.sql(f"""set session_replication_role=replica; update organizacoes set drive_rotas='{json.dumps(rotas)}',
            drive_rotas_desde='{json.dumps({o: desde for o in rotas})}' where id='{A}'""")

    def contexto(self, cnpj=CNPJ):
        return ContextoArmazenamento("portal", A, "nfe_recebidas", "cnpj", cnpj, "Padaria", "7", "Contábil")

    def salvar(self, *xmls, cnpj=CNPJ, pdf=False, registrar=True):
        for x in xmls:
            nota = motor.ler_nota(x)
            arq = motor.salvar_nota(self.lab.raiz, self.contexto(cnpj), nota, x, pdf=False)
            if pdf:
                arq.with_suffix(".pdf").write_bytes(b"%PDF " + nota.chave[25:34].encode())
            if registrar:
                self.registrar(nota.chave, cnpj)

    def evento(self, n, dados, tipo="110110"):
        motor.salvar_evento(self.lab.raiz, self.contexto(), ch(n), tipo, dados, "2026-09-15")

    def registrar(self, chave_, cnpj=CNPJ, situacao="autorizada", completa=True):
        self.lab.sql(f"""insert into xml_nfe_notas(org_id,chave,cnpj,situacao,numero,serie,valor,encontrada_em,completa) values('{A}','{chave_}','{cnpj}','{situacao}','{int(chave_[25:34])}','1',100,
            '2026-09-15T12:00:00Z',{completa}) on conflict (org_id,chave) do update set situacao=excluded.situacao, completa=excluded.completa""")

    def cancelar(self, *notas, emit=OUTRO):
        for n in notas:
            self.registrar(ch(n, emit), situacao="cancelada")

    def passar(self, vezes=1):
        for _ in range(vezes):
            self.entrega._ver_em.clear()  # sem esperar os 5 minutos
            self.entrega.passada({A})
        return self

    def novo_robo(self):
        self.entrega = EntregaMonitor(self.lab.robo)
        return self.passar()

    def arvore(self, topo):
        base = f"{BASE}/{topo}/"
        saida = {c.removeprefix(base): d for c, d in self.lab.real.arvore().items() if c.startswith(base)}
        assert all(len(d) == 1 for d in saida.values()), "dois arquivos com o mesmo nome"
        return {c: d[0] for c, d in saida.items()}

    def consulta(self):
        return self.arvore("Consulta Monitor Fiscal/7-Padaria/092026")

    def aviso(self, pasta="7-Padaria"):
        return self.arvore(f"Empresas/{pasta}/092026").get(AVISO, b"").decode("utf-8-sig")

    def pendencias(self):
        return json.loads(self.lab.sql("select coalesce(json_object_agg(motivo, quantidade), '{}') from xml_monitor_pendencias"))

    def anotadas(self):
        return dict(linha.split("|") for linha in self.lab.sql("select item||'|'||destino from xml_monitor_entregas order by 1").splitlines())

    def apagar(self, nome):
        self.lab.real.f[self.lab.real.achar(nome)]["lixeira"] = True


@pytest.fixture
def m(lab):  # noqa: F811
    return Monitor(lab)


def quieto(m):
    """Mais uma passada, até de um robô que acabou de ligar, não mexe em nada."""
    m.passar(2)
    versoes, criados = m.lab.sql("select sum(versao) from xml_pasta_meses"), m.lab.vigia.nomes.count("criar")
    m.passar().novo_robo()
    assert (m.lab.sql("select sum(versao) from xml_pasta_meses"), m.lab.vigia.nomes.count("criar")) == (versoes, criados)


# ------------------------------------------------------------------------------------------------ entrega
def test_notas_novas_vao_para_a_pasta_e_o_danfe_para_a_consulta(m):
    m.salvar(rec(1), rec(2), pdf=True)
    m.evento(1, cce(1))
    m.passar()
    assert m.lab.visivel() == {f"{ch(1)}.xml": rec(1), f"{ch(2)}.xml": rec(2), f"{ch(1)}-110110-1.xml": cce(1)}
    assert m.consulta() == {f"{ch(1)}.pdf": b"%PDF 000000001", f"{ch(2)}.pdf": b"%PDF 000000002"}
    assert m.anotadas() == {f"nota:{ch(1)}": "pasta", f"nota:{ch(2)}": "pasta", f"evento:{ch(1)}:110110:1": "pasta"}
    assert not m.aviso() and m.pendencias() == {}
    quieto(m)
    m.salvar(rec(3))
    m.passar()
    assert m.lab.notas() == Counter("123")


def test_so_a_carta_de_correcao_vai_e_ela_espera_a_nota(m):
    for tipo in ("110111", "210210", "210200"):
        m.evento(1, cce(1, tipo), tipo)
    m.evento(1, cce(1, seq=2), "110110")
    m.evento(9, cce(9))  # evento de nota que a empresa emitiu: nunca haverá a nota aqui
    m.salvar(rec(2))
    m.registrar(ch(1), completa=False)
    m.passar()
    assert list(m.lab.visivel()) == [f"{ch(2)}.xml"] and m.pendencias() == {}
    m.salvar(rec(1))
    m.passar()
    assert sorted(m.lab.visivel()) == sorted([f"{ch(2)}.xml", f"{ch(1)}.xml", f"{ch(1)}-110110-2.xml"])


def test_o_que_o_escritorio_apagou_nao_volta_e_a_versao_nova_do_danfe_troca(m):
    m.salvar(rec(1), rec(2), pdf=True)
    m.passar()
    m.apagar(f"{ch(1)}.xml")
    m.apagar(f"{ch(1)}.pdf")
    m.salvar(rec(3))
    m.passar().novo_robo()
    assert m.lab.notas() == Counter("23") and f"{ch(1)}.pdf" not in m.consulta()
    pdf = next(m.lab.raiz.rglob(f"{ch(2)}.pdf"))
    pdf.unlink()
    pdf.write_bytes(b"%PDF novo")
    m.passar()
    assert m.consulta()[f"{ch(2)}.pdf"] == b"%PDF novo"


def test_so_vai_a_nota_em_que_a_empresa_e_a_destinataria_e_na_pasta_da_inscricao_certa(m):
    m.lab.sql(f"""insert into xml_empresas(org_id,ie,cnpj,nome) values('{A}','{IE_2}','{CNPJ}','Filial');
        insert into xml_pastas_entrega(org_id,ie,codigo,apelido) values('{A}','{IE_2}','8','Filial')""")
    m.salvar(rec(1, dest=TERCEIRO), rec(2, ie_dest=IE), rec(3, ie_dest=IE_2), rec(4))
    m.passar()
    assert m.lab.notas() == Counter("2") and list(m.arvore("Empresas/8-Filial/092026")) == [f"{ch(3)}.xml"]
    assert m.pendencias() == {"monitor_inscricao": 1}
    m.lab.sql(f"update xml_pastas_entrega set monitor_cnpj='{CNPJ}' where ie='{IE_2}'")
    m.passar()
    assert sorted(m.arvore("Empresas/8-Filial/092026")) == [f"{ch(3)}.xml", f"{ch(4)}.xml"] and m.pendencias() == {}


def test_sem_pasta_confirmada_espera_e_diz_e_vai_assim_que_confirmam(m):
    m.lab.sql("delete from xml_pastas_entrega")
    m.salvar(rec(1), rec(2))
    m.passar()
    assert m.pendencias() == {"sem_pasta": 2} and not m.lab.visivel()
    m.lab.sql(f"insert into xml_pastas_entrega(org_id,ie,codigo,apelido) values('{A}','{IE}','7','Padaria')")
    m.passar()
    assert m.lab.notas() == Counter("12") and m.pendencias() == {}


def test_o_que_nao_pode_ir_fica_dito_com_o_motivo(m):
    m.salvar(rec(1), rec(2), rec(3), rec(4))
    next(m.lab.raiz.rglob(f"{ch(1)}.xml")).unlink()
    next(m.lab.raiz.rglob(f"{ch(2)}.xml")).write_bytes(b"<quebrado")
    m.salvar(rec(5), rec(6), registrar=False)
    velho = time.time() - 4 * 86400
    os.utime(next(m.lab.raiz.rglob(f"{ch(5)}.xml")), (velho, velho))
    m.registrar(ch(7), completa=False)
    m.salvar(rec(8), registrar=False)
    m.registrar(ch(8), situacao="denegada")
    m.passar()
    assert m.lab.notas() == Counter("34")
    assert m.pendencias() == {"sem_arquivo": 1, "nao_abre": 1, "fora_da_tabela": 1}, "a 6 acabou de chegar; 7 e 8 não são para ir"
    m.registrar(ch(6))
    m.passar()
    assert m.lab.notas() == Counter("346")


def test_nota_que_entra_na_tabela_so_depois_e_revista_mesmo_sem_mais_nada_mudar(m, monkeypatch):
    m.salvar(rec(1))
    m.salvar(rec(2), registrar=False)
    m.passar(2)
    leituras, buscas = m.lab.vigia.nomes.count("xml_monitor_ler"), m.lab.vigia.nomes.count("xml_monitor_retirar")
    m.passar(3)
    assert m.lab.vigia.nomes.count("xml_monitor_ler") == leituras, "nada mudou: não relê"
    assert m.lab.vigia.nomes.count("xml_monitor_retirar") == buscas, "nem procura cancelada de novo"
    agora = time.monotonic()
    monkeypatch.setattr(publicador_monitor.time, "monotonic", lambda: agora + publicador_monitor.REVER + 1)
    m.passar()
    assert m.lab.vigia.nomes.count("xml_monitor_ler") == leituras + 1


def test_a_rota_fechada_o_escritorio_suspenso_e_o_mes_antigo_nao_entregam(m):
    m.salvar(rec(1))
    for rotas in ({"sefaz_pb": "nova"}, {"sefaz_pb": "nova", "nfe_recebidas": "pausada"}, {"sefaz_pb": "pausada", "nfe_recebidas": "nova"}):
        m.ligar(rotas)
        m.passar()
    m.ligar({"sefaz_pb": "nova", "nfe_recebidas": "nova"}, desde="2026-12-05T12:00:00Z")
    m.passar()
    m.ligar({"sefaz_pb": "nova", "nfe_recebidas": "nova"})
    m.lab.sql(f"update organizacoes set ativo=false where id='{A}'")
    m.passar()
    assert not m.lab.visivel()
    m.lab.sql(f"update organizacoes set ativo=true where id='{A}'")
    m.passar()
    assert m.lab.notas() == Counter("1")


def test_mes_antigo_pedido_no_atf_leva_so_as_da_inscricao_pedida(m):
    m.lab.sql(f"""insert into xml_empresas(org_id,ie,cnpj,nome) values('{A}','{IE_2}','{CNPJ}','Filial');
        insert into xml_pastas_entrega(org_id,ie,codigo,apelido) values('{A}','{IE_2}','8','Filial')""")
    m.ligar({"sefaz_pb": "nova", "nfe_recebidas": "nova"}, desde="2026-12-05T12:00:00Z")
    m.salvar(rec(1, ie_dest=IE), rec(2, ie_dest=IE_2), rec(3))
    m.lab.sql("update xml_agendamentos set competencia='2026-09-01'")
    m.lab.sql(f"update xml_tarefas set status='concluido', concluido_em='2026-12-06T12:00:00Z', tipos='{{nfe_entrada}}' where id='{m.lab.tarefa['id']}'")
    m.passar()
    assert m.lab.notas() == Counter("1") and not m.arvore("Empresas/8-Filial/092026")
    assert m.pendencias() == {}, "o que não foi pedido não é pendência"


# ------------------------------------------------------------------------------------------------ junto com o ATF
def test_zip_do_atf_cobre_as_soltas_e_o_que_ele_ja_tem_so_se_anota(m):
    m.salvar(rec(1), rec(2))
    m.passar()
    assert m.lab.entregar(("a.zip", zipar(rec(1), rec(2), rec(3))), servico="nfe_entrada") == []
    assert list(m.lab.visivel()) == ["a.zip"]
    m.salvar(rec(3), rec(4))
    versao = int(m.lab.sql("select versao from xml_pasta_meses where competencia='2026-09-01'"))
    m.passar()
    assert sorted(m.lab.visivel()) == sorted(["a.zip", f"{ch(4)}.xml"]) and len(m.anotadas()) == 4
    assert int(m.lab.sql("select versao from xml_pasta_meses where competencia='2026-09-01'")) == versao + 1, "a 3 só foi anotada"
    quieto(m)


def test_zip_apagado_pelo_escritorio_nao_volta_em_pedacos(m):
    sem_protocolo = rec(1).replace(b"<cStat>100</cStat>", b"")
    m.lab.entregar(("a.zip", zipar(sem_protocolo, rec(2))), servico="nfe_entrada")
    m.apagar("a.zip")
    m.salvar(rec(1), rec(3))
    m.passar()
    assert m.lab.notas() == Counter("3")


def test_versao_melhor_desfaz_o_zip_que_esta_la(m):
    m.lab.entregar(("a.zip", zipar(rec(1).replace(b"<cStat>100</cStat>", b""), rec(2))), servico="nfe_entrada")
    m.salvar(rec(1))
    m.passar()
    assert m.lab.notas() == Counter("12") and m.lab.visivel()[f"{ch(1)}.xml"] == rec(1)
    quieto(m)


def test_zip_perdido_segura_so_a_nota_que_o_desfaria(m):
    m.lab.entregar(("a.zip", zipar(rec(1).replace(b"<cStat>100</cStat>", b""), rec(2))), servico="nfe_entrada")
    next(m.lab.raiz.rglob("a.zip")).unlink()
    m.lab.real.f[m.lab.real.achar("a.zip")]["dados"] = b"alterado pelo escritorio"
    m.salvar(rec(1), rec(3))
    m.passar()
    assert sorted(m.lab.visivel()) == sorted(["a.zip", f"{ch(3)}.xml"])
    assert m.pendencias() == {"zip_perdido": 1} and ch(1) in m.aviso() and f"nota:{ch(1)}" not in m.anotadas()
    m.salvar(rec(4))
    m.passar()
    assert ch(1) in m.aviso(), "outro lote não apaga o aviso"


def test_nota_presa_em_zip_perdido_continua_no_aviso_quando_o_lote_seguinte_e_de_outras(m, monkeypatch):
    monkeypatch.setattr(publicador_monitor, "LOTE", 1)
    m.lab.entregar(("a.zip", zipar(rec(1).replace(b"<cStat>100</cStat>", b""), rec(2))), servico="nfe_entrada")
    next(m.lab.raiz.rglob("a.zip")).unlink()
    m.lab.real.f[m.lab.real.achar("a.zip")]["dados"] = b"alterado pelo escritorio"
    m.salvar(rec(1), rec(3), rec(4))
    m.passar()
    assert {f"{ch(3)}.xml", f"{ch(4)}.xml"} < set(m.lab.visivel()) and ch(1) in m.aviso()


def test_duas_versoes_abrem_conferencia_e_a_escolhida_entra(m):
    m.lab.entregar(("a.zip", zipar(rec(1))), servico="nfe_entrada")
    m.salvar(rec(1, valor=300.0), rec(2))
    m.passar()
    assert m.lab.notas() == Counter("12") and "DUAS VERSÕES" in m.aviso()
    quieto(m)
    _escolher(m.lab, 1, ch(1))
    m.lab.robo.retomar()
    assert m.lab.notas() == Counter("12") and any(b"300.00" in d for d in m.lab.visivel().values()) and not m.aviso()
    quieto(m)


def test_nota_em_conferencia_e_fora_da_pasta_nao_entra_pelo_monitor(m):
    m.lab.entregar(("a.zip", zipar(rec(1), rec(1, valor=300.0), rec(2))), servico="nfe_entrada")
    assert m.lab.notas() == Counter("2")
    m.salvar(rec(1))
    m.evento(1, cce(1))
    m.passar()
    assert m.lab.notas() == Counter("2") and m.anotadas() == {f"nota:{ch(1)}": "conferencia"}
    assert not any("110110" in n for n in m.lab.visivel()), "a carta de correção espera a nota dela"
    quieto(m)
    _escolher(m.lab, 0, ch(1))
    m.lab.robo.retomar()
    m.entrega._feitos.clear()  # passou a hora de rever o que esperava
    m.passar()
    assert m.lab.notas() == Counter("12") and f"{ch(1)}-110110-1.xml" in m.lab.visivel()


def test_acervo_do_atf_ainda_nao_levado_vai_com_o_primeiro_pedido(m):
    m.lab.acervo("NF-e Entrada 2026-09.zip", zipar(rec(5)), "NF-e Entrada")
    m.salvar(rec(1))
    m.passar()
    assert m.lab.notas() == Counter("1") and m.lab.sql("select acervo_atf from xml_pasta_meses where competencia='2026-09-01'") == "f"
    m.lab.entregar(("b.zip", zipar(rec(2))), servico="nfe_entrada")
    assert m.lab.notas()["1"] == m.lab.notas()["2"] == 1


# ------------------------------------------------------------------------------------------------ canceladas (PO-78-43 e 49)
def test_cancelada_sai_com_aviso_e_vai_para_canceladas(m):
    m.salvar(rec(1), rec(2), pdf=True)
    m.evento(1, cce(1))
    m.passar()
    m.evento(1, cce(1, "110111", "155"), "110111")
    m.cancelar(1)
    m.passar()
    assert list(m.lab.visivel()) == [f"{ch(2)}.xml"]
    assert m.consulta() == {f"{ch(2)}.pdf": b"%PDF 000000002", f"Canceladas/{ch(1)}.xml": rec(1), f"Canceladas/{ch(1)}.pdf": b"%PDF 000000001",
                            f"Canceladas/{ch(1)}-110111-1.xml": cce(1, "110111", "155")}
    assert f"número 1, série 1, R$ 100,00, chave {ch(1)}" in m.aviso() and "RECEBIDAS POR ESTA EMPRESA" in m.aviso()
    assert "baixar" not in m.lab.vigia.nomes, "o servidor tem o XML"
    quieto(m)


def test_cancelada_antes_de_ir_nao_vai_nem_avisa(m):
    m.salvar(rec(1), rec(2))
    m.cancelar(1)
    m.passar()
    assert m.lab.notas() == Counter("2") and not m.aviso() and not m.consulta()


def test_cancelada_sai_da_pasta_do_emitente_e_o_aviso_diz_que_ela_emitiu(m):
    """PO-78-49. A nota chegou à pasta pelo ATF; quem soube do cancelamento foi o monitor de quem comprou."""
    m.lab.entregar((f"{ch(1, CNPJ)}.xml", rec(1, CNPJ, TERCEIRO)), ("b.xml", rec(2, CNPJ, TERCEIRO)))
    m.registrar(ch(1, CNPJ), TERCEIRO, "cancelada")
    m.passar()
    assert m.lab.notas() == Counter("2") and "EMITIDAS POR ESTA EMPRESA" in m.aviso() and ch(1, CNPJ) in m.aviso()
    assert list(m.consulta()) == [f"Canceladas/{ch(1, CNPJ)}.xml"], "o XML saiu do que o ATF mandou"
    quieto(m)


def test_zip_ja_entregue_com_cancelada_fica_e_so_avisa(m):
    m.lab.entregar(("a.zip", zipar(rec(1), rec(2))), servico="nfe_entrada")
    m.cancelar(1)
    m.passar()
    assert m.lab.notas() == Counter("12") and "DENTRO DE UM ZIP" in m.aviso() and list(m.consulta()) == [f"Canceladas/{ch(1)}.xml"]
    quieto(m)
    # desfeito por outro motivo, ela não acompanha as demais, e o aviso muda sozinho
    m.lab.entregar(("b.zip", zipar(rec(2, status="101"))), servico="nfe_entrada")
    assert m.lab.notas() == Counter("2") and "DENTRO DE UM ZIP" not in m.aviso() and "RECEBIDAS POR ESTA EMPRESA" in m.aviso()


def test_zip_novo_do_atf_com_cancelada_entra_desmontado(m):
    m.cancelar(1)
    [fora] = m.lab.entregar(("a.zip", zipar(rec(1), cce(1), rec(2), rec(3))), servico="nfe_entrada")
    assert fora.endswith("a.zip")
    assert sorted(m.lab.visivel()) == sorted([f"{ch(2)}.xml", f"{ch(3)}.xml"]) and ch(1) in m.aviso()
    assert "NÃO SÃO DESTA PASTA" not in m.aviso() and "NÃO VIERAM" not in m.aviso()
    m.passar()
    assert list(m.consulta()) == [f"Canceladas/{ch(1)}.xml"]


def test_zip_apagado_e_pedido_de_novo_volta_sem_a_cancelada(m):
    a = ("a.zip", zipar(rec(1), rec(2), rec(3)))
    m.lab.entregar(a, servico="nfe_entrada")
    m.apagar("a.zip")
    m.cancelar(1)
    m.lab.entregar(a, servico="nfe_entrada")
    assert m.lab.notas() == Counter("23")
    # pedido que traz só uma delas: o original volta, desmontado e sem a cancelada
    for n in (2, 3):
        m.apagar(f"{ch(n)}.xml")
    m.lab.entregar(("b.zip", zipar(rec(2), rec(4))), servico="nfe_entrada")
    assert m.lab.notas()["2"] == 1 and "1" not in m.lab.notas()


def test_zip_apagado_volta_do_original_sem_a_cancelada_quando_o_pedido_so_traz_parte(m):
    m.lab.entregar(("a.zip", zipar(rec(1), rec(2), rec(3))), servico="nfe_entrada")
    m.apagar("a.zip")
    m.cancelar(1)
    m.lab.entregar(("b.zip", zipar(rec(2))), servico="nfe_entrada")
    assert m.lab.notas() == Counter("23")


def test_zip_apagado_e_perdido_no_servidor_nao_faz_falta_quando_so_a_cancelada_nao_veio(m):
    m.lab.entregar(("a.zip", zipar(rec(1), rec(2), rec(3))), servico="nfe_entrada")
    m.apagar("a.zip")
    next(m.lab.raiz.rglob("a.zip")).unlink()
    m.cancelar(1)
    assert m.lab.entregar(("b.zip", zipar(rec(2), rec(3))), servico="nfe_entrada") == []
    assert list(m.lab.visivel()) == ["b.zip"]


def test_escolha_de_nota_que_foi_cancelada_nao_fica_tentando_para_sempre(m):
    m.lab.entregar(("a.xml", rec(1)), ("b.xml", rec(1, valor=300.0)), servico="nfe_entrada")
    m.lab.sql(f"update xml_pasta_conferencias set vale=versoes->1->>'versao' where item='nota:{ch(1)}'")
    m.cancelar(1)
    m.lab.robo.retomar()
    assert not m.lab.notas() and m.lab.sql("select aplicada from xml_pasta_conferencias") == "t"
    assert ch(1) in m.aviso() and "DUAS VERSÕES" not in m.aviso()


def test_xml_que_ja_diz_cancelada_fica_com_os_eventos_dela(m):
    m.lab.entregar(("a.xml", rec(1, status="101")), ("e.xml", cce(1, "110111")), servico="nfe_entrada")
    m.cancelar(1)
    m.passar()
    assert sorted(m.lab.visivel()) == ["a.xml", "e.xml"] and not m.aviso()
    m.salvar(rec(2))
    m.passar()
    assert sorted(m.lab.visivel()) == sorted(["a.xml", "e.xml", f"{ch(2)}.xml"]) and not m.aviso(), "nem quando a pasta muda por outra nota"
    quieto(m)


def test_cancelada_com_duas_versoes_sai_e_o_aviso_deixa_de_pedir_a_escolha(m):
    m.lab.entregar(("a.xml", rec(1)), servico="nfe_entrada")
    m.lab.entregar(("b.xml", rec(1, valor=300.0)), servico="nfe_entrada")
    assert "DUAS VERSÕES" in m.aviso()
    m.cancelar(1)
    m.passar()
    assert not m.lab.notas() and ch(1) in m.aviso() and "DUAS VERSÕES" not in m.aviso()
    quieto(m)


def test_cancelada_que_veio_no_pedido_nao_conta_como_nota_que_deixou_de_vir(m):
    m.lab.entregar(("a.zip", zipar(rec(1), rec(2))), servico="nfe_entrada")
    m.cancelar(1)
    m.lab.entregar(("b.zip", zipar(rec(1), rec(2), rec(3))), servico="nfe_entrada")
    assert m.lab.notas() == Counter("123") and m.lab.sql("select ausentes from xml_pasta_meses where competencia='2026-09-01'") == "{}"


def test_cancelada_do_zip_que_nao_existe_mais_no_servidor_nao_segura_as_outras(m):
    m.lab.entregar(("a.zip", zipar(rec(1), rec(2).replace(b"<cStat>100</cStat>", b""))), servico="nfe_entrada")
    next(m.lab.raiz.rglob("a.zip")).unlink()
    m.lab.real.f[m.lab.real.achar("a.zip")]["dados"] = b"alterado pelo escritorio"
    m.salvar(rec(2))
    m.cancelar(1)
    m.passar()
    assert f"{ch(2)}.xml" in m.lab.visivel()
    assert m.pendencias() == {} and m.lab.sql("select avisos->'monitor'->>'sem_xml' from xml_pasta_meses where competencia='2026-09-04'") == f'["{ch(1)}"]'
    quieto(m)


def test_nota_que_o_atf_entregou_na_outra_inscricao_sai_e_o_aviso_diz_para_onde(m):
    m.salvar(rec(1), rec(2), pdf=True)
    m.passar()
    m.lab.sql(f"""insert into xml_empresas(org_id,ie,cnpj,nome) values('{A}','{IE_2}','{CNPJ}','Filial');
        insert into xml_pastas_entrega(org_id,ie,codigo,apelido) values('{A}','{IE_2}','8','Filial');
        insert into xml_pasta_meses(pasta_id,competencia,versao) select id,'2026-09-01',1 from xml_pastas_entrega where ie='{IE_2}';
        insert into xml_publicacoes(pasta_id,competencia,nome,servico,origem,caminho,solto,md5,tamanho,itens,drive_id,estado)
          select p.id,'2026-09-01','x.zip','nfe_entrada',a.origem,a.caminho,false,a.md5,a.tamanho,a.itens,'drv-x','publicada' from xml_publicacoes a, xml_pastas_entrega p
           where p.ie='{IE_2}' and a.nome='{ch(1)}.xml'""")
    m.passar()
    assert m.lab.notas() == Counter("2") and f"chave {ch(1)}: pasta 8-Filial" in m.aviso() and list(m.consulta()) == [f"{ch(2)}.pdf"]
    assert "Se já importou nesta empresa, exclua daqui." in m.aviso()
    quieto(m)


# ------------------------------------------------------------------------------------------------ vez, defeito e queda
def test_o_monitor_para_no_meio_quando_chega_um_pedido_e_continua_depois(m, monkeypatch):
    monkeypatch.setattr(publicador_monitor, "LOTE", 2)
    m.salvar(*(rec(n) for n in range(1, 6)))
    m.entrega.ha_pedido = lambda: m.lab.vigia.nomes.count("criar") >= 3
    m.passar()
    assert m.lab.vigia.nomes.count("criar") == 3 and m.lab.pendentes() == "1"
    m.lab.entregar(("a.zip", zipar(rec(9))), servico="nfe_entrada")
    m.entrega.ha_pedido = lambda: False
    m.passar()
    assert m.lab.notas() == Counter("123459")


def test_o_tempo_da_passada_acaba_e_o_escritorio_volta_na_seguinte_depois_dos_outros(m, monkeypatch):
    monkeypatch.setattr(publicador_monitor, "PASSADA", -1)
    m.salvar(rec(1))
    m.entrega.passada({A})
    assert not m.lab.visivel()
    monkeypatch.setattr(publicador_monitor, "PASSADA", 60)
    visto = []
    monkeypatch.setattr(m.entrega, "_escritorio", lambda org, reserva: visto.append(org))
    outro = "00000000-0000-4000-8000-0000000000b2"
    m.entrega._ver_em = {A: time.monotonic() - 1, outro: time.monotonic() - 50}
    monkeypatch.setattr(m.entrega.p, "_reserva", _sempre)
    m.entrega.passada({A, outro})
    assert visto == [outro, A]
    m.entrega.passada({A, outro})
    assert visto == [outro, A], "nada a fazer: só daqui a 5 minutos"


class _sempre:
    def __init__(self, org):
        pass

    def __enter__(self):
        return "r"

    def __exit__(self, *a):
        return False


def test_um_item_ruim_nao_barra_os_outros_e_espera_cada_vez_mais(m, monkeypatch):
    m.salvar(*(rec(n) for n in range(1, 8)))
    ruim, original = f"nota:{ch(3)}", m.lab.robo.calcular

    def calcular(mes, lidos, *a, **k):
        if any(ruim in lido.itens for lido, _ in lidos):
            raise RuntimeError("defeito")
        return original(mes, lidos, *a, **k)
    monkeypatch.setattr(m.lab.robo, "calcular", calcular)
    m.passar()
    assert m.lab.notas() == Counter("124567") and m.pendencias() == {"recusada": 1}
    tentativas = m.entrega._recusados[A, ruim]
    m.entrega._feitos.clear()
    m.passar()
    assert m.entrega._recusados[A, ruim] == tentativas and m.pendencias() == {"recusada": 1}, "ainda não é hora de tentar de novo"
    monkeypatch.setattr(m.lab.robo, "calcular", original)
    m.novo_robo()
    assert m.lab.notas() == Counter("1234567") and m.pendencias() == {}


def test_banco_fora_do_ar_nao_poe_a_culpa_nas_notas(m, monkeypatch):
    m.salvar(rec(1), rec(2))
    rpc, fora = m.lab.rpc, []

    def caiu(funcao, **k):
        if funcao == "xml_pasta_decidir_monitor":
            fora.append(1)
        if fora and funcao != "xml_publicador_soltar":
            raise RuntimeError("POST -> 503")
        return rpc(funcao, **k)
    monkeypatch.setattr(m.lab, "rpc", caiu)
    m.passar()
    assert fora == [1] and not m.entrega._recusados
    monkeypatch.setattr(m.lab, "rpc", rpc)
    m.passar()
    assert m.lab.notas() == Counter("12") and m.pendencias() == {}


def test_o_defeito_de_um_mes_nao_para_os_outros(m):
    m.salvar(rec(1))
    m.salvar(rec(2, data="2026-10-15"))
    pasta = next(m.lab.raiz.rglob("102026"))
    (pasta.parent / "2026-10").mkdir()  # duas pastas do mesmo mês: o armazenamento recusa
    m.passar()
    assert m.lab.notas() == Counter("1") and m.pendencias() == {"falhou": 1}
    (pasta.parent / "2026-10").rmdir()
    m.passar()
    assert m.lab.notas() == Counter("1") and m.pendencias() == {} and len(m.anotadas()) == 2


def test_mes_que_falha_antes_de_comecar_nao_apaga_o_que_ja_estava_dito(m):
    m.salvar(rec(1), rec(2))
    next(m.lab.raiz.rglob(f"{ch(2)}.xml")).unlink()
    m.passar()
    pasta = next(m.lab.raiz.rglob("092026"))
    (pasta.parent / "2026-09").mkdir()
    m.novo_robo()
    assert m.pendencias() == {"sem_arquivo": 1, "falhou": 1}


def test_nota_cancelada_no_meio_do_calculo_nao_entra(m):
    m.salvar(rec(1), rec(2))
    m.lab.antes["xml_pasta_decidir_monitor"] = lambda: m.cancelar(1)
    m.passar(2)
    assert m.lab.notas() == Counter("2") and m.pendencias() == {}


@pytest.mark.parametrize("depois", [False, True], ids=["antes", "depois"])
def test_queda_em_qualquer_chamada_chega_ao_mesmo_resultado(m, depois):
    m.salvar(rec(1), rec(2), pdf=True)
    m.passar()
    cai = 0
    m.salvar(rec(3), pdf=True)
    m.cancelar(1)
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
    assert set(m.lab.visivel()) == {f"{ch(2)}.xml", f"{ch(3)}.xml"}
    assert set(m.consulta()) == {f"{ch(2)}.pdf", f"{ch(3)}.pdf", f"Canceladas/{ch(1)}.xml", f"Canceladas/{ch(1)}.pdf"}
    assert ch(1) in m.aviso() and m.lab.pendentes() == "0" and cai > 10


def test_escritorio_ocupado_por_outro_robo_espera(m):
    m.salvar(rec(1))
    with m.lab.robo._reserva(A):
        m.passar()
        assert not m.lab.visivel()
        with pytest.raises(Pendente):
            m.lab.robo._reserva(A).__enter__()


# ------------------------------------------------------------------------------------------------ condições da revisão C da 7c-c
def test_defeito_na_retirada_de_um_mes_nao_para_a_entrega_do_escritorio(m, monkeypatch):
    rpc = m.lab.rpc

    def caiu(funcao, **k):
        if funcao in quebra:
            raise RuntimeError("canceling statement due to statement timeout")
        return rpc(funcao, **k)
    monkeypatch.setattr(m.lab, "rpc", caiu)
    m.salvar(rec(1))
    quebra = {"xml_monitor_retirar"}
    m.passar()
    m.salvar(rec(2))
    m.passar()
    assert m.lab.notas() == Counter("12")
    assert m.pendencias() == {"falhou": 1}
    quebra = {"xml_monitor_retirar_meses"}
    m.salvar(rec(3))
    m.passar()
    assert m.lab.notas() == Counter("123")


def test_nota_baixada_por_outra_empresa_do_escritorio_chega_a_quem_comprou(m):
    m.salvar(rec(1), rec(2, dest="99888777000166"), cnpj=TERCEIRO, pdf=True)  # a transportadora baixou; quem comprou só viu o resumo
    for n in (1, 2):
        m.registrar(ch(n), CNPJ)
    m.passar()
    assert m.lab.visivel() == {f"{ch(1)}.xml": rec(1)} and m.consulta() == {f"{ch(1)}.pdf": b"%PDF 000000001"}
    assert m.pendencias() == {}, "a 2 tem arquivo, e não é de nenhuma das duas"
    quieto(m)


def test_defeito_no_drive_no_fim_do_mes_nao_esconde_o_que_nao_foi(m, monkeypatch):
    m.salvar(rec(1), rec(2), rec(3), pdf=True)
    next(m.lab.raiz.rglob(f"{ch(2)}.xml")).unlink()
    original = m.entrega._consulta
    monkeypatch.setattr(m.entrega, "_consulta", lambda *a, **k: 1 / 0)
    m.passar()
    assert m.lab.notas() == Counter("13") and m.pendencias() == {"sem_arquivo": 1, "falhou": 1}, "as que entraram não contam"
    m.passar(2)
    assert m.pendencias() == {"sem_arquivo": 1, "falhou": 1}
    monkeypatch.setattr(m.entrega, "_consulta", original)
    m.passar()
    assert m.pendencias() == {"sem_arquivo": 1} and sorted(m.consulta()) == [f"{ch(1)}.pdf", f"{ch(3)}.pdf"]


def test_a_vez_acaba_no_meio_da_carga_e_o_que_nao_vai_ja_esta_dito(m, monkeypatch):
    m.salvar(rec(1), rec(2), rec(3))
    m.passar()
    m.lab.sql(f"insert into xml_monitor_pendencias(org_id,origem,cnpj,competencia,motivo,quantidade) values('{A}','nfe_recebidas','{CNPJ}','{MES_DB}','recusada',1)")
    m.entrega = EntregaMonitor(m.lab.robo)  # outro robô: não sabe o que já estava dito
    m.salvar(rec(4), rec(5))
    next(m.lab.raiz.rglob(f"{ch(5)}.xml")).unlink()
    m.entrega.ha_pedido = lambda: "novos_ids" in m.lab.vigia.nomes[inicio:]
    inicio = len(m.lab.vigia.nomes)
    m.passar()
    assert m.lab.pendentes() == "1" and m.pendencias() == {"recusada": 1, "sem_arquivo": 1}, "parou no meio: o que ainda não reconferiu continua dito"
    m.entrega.ha_pedido = lambda: False
    m.passar()
    assert m.lab.notas() == Counter("1234") and m.pendencias() == {"sem_arquivo": 1}


def _zip_perdido(m):
    m.lab.entregar(("a.zip", zipar(rec(1).replace(b"<cStat>100</cStat>", b""), rec(2))), servico="nfe_entrada")
    next(m.lab.raiz.rglob("a.zip")).unlink()
    m.lab.real.f[m.lab.real.achar("a.zip")]["dados"] = b"alterado pelo escritorio"
    m.salvar(rec(1))
    m.passar()
    assert "VERSÃO MAIS NOVA" in m.aviso()


def test_nota_presa_sai_do_aviso_quando_a_versao_nova_chega_por_outro_caminho(m):
    _zip_perdido(m)
    m.apagar("a.zip")
    m.lab.entregar(("b.zip", zipar(rec(1), rec(2))), servico="nfe_entrada")
    assert m.lab.notas() == Counter("12") and not m.aviso()
    m.entrega._feitos.clear()
    m.passar()
    assert m.pendencias() == {} and not m.aviso()
    quieto(m)


def test_nota_presa_sai_do_aviso_quando_o_escritorio_apaga_o_zip(m):
    _zip_perdido(m)
    m.apagar("a.zip")
    m.entrega._feitos.clear()
    m.passar()
    assert not m.lab.visivel() and not m.aviso() and m.pendencias() == {}, "ele importou e apagou: não há versão a esperar"
    quieto(m)


def test_nota_presa_que_foi_cancelada_so_aparece_como_cancelada(m):
    _zip_perdido(m)
    m.cancelar(1)
    m.passar()
    assert "VERSÃO MAIS NOVA" not in m.aviso() and "DENTRO DE UM ZIP" in m.aviso() and m.aviso().count(ch(1)) == 1
    quieto(m)


def test_carta_de_correcao_vai_com_a_nota_que_so_o_atf_trouxe(m, monkeypatch):
    m.registrar(ch(1), completa=False)
    m.registrar(ch(3), completa=False)
    for n in (1, 2, 3):
        m.evento(n, cce(n))
    m.passar()
    assert not m.lab.visivel()
    m.lab.entregar(("a.zip", zipar(rec(1), rec(2))), servico="nfe_entrada")
    agora = time.monotonic()
    monkeypatch.setattr(publicador_monitor.time, "monotonic", lambda: agora + publicador_monitor.REVER + 1)
    m.passar()
    assert sorted(m.lab.visivel()) == sorted(["a.zip", f"{ch(1)}-110110-1.xml", f"{ch(2)}-110110-1.xml"]) and m.pendencias() == {}
    quieto(m)


def test_carta_de_correcao_de_nota_que_a_propria_empresa_emitiu_nao_vai_pelas_recebidas(m):
    m.registrar(ch(9))
    m.lab.entregar(("a.zip", zipar(rec(1, CNPJ, TERCEIRO))), servico="nfe_saida")
    m.evento(1, cce(1).replace(ch(1).encode(), ch(1, CNPJ).encode()))
    arq = next(m.lab.raiz.rglob(f"{ch(1)}-110110-1.xml"))
    arq.rename(arq.with_name(f"{ch(1, CNPJ)}-110110-1.xml"))
    m.passar()
    assert list(m.lab.visivel()) == ["a.zip"]


def test_rota_pausada_no_meio_do_lote_nao_poe_a_culpa_nas_notas(m):
    m.salvar(rec(1), rec(2))
    m.lab.antes["xml_pasta_decidir_monitor"] = lambda: m.ligar({"sefaz_pb": "nova", "nfe_recebidas": "pausada"})
    m.passar()
    assert not m.lab.visivel() and not m.entrega._recusados and m.pendencias() == {}
    m.ligar({"sefaz_pb": "nova", "nfe_recebidas": "nova"})
    m.passar()
    assert m.lab.notas() == Counter("12")


def test_o_aviso_diz_emitida_ou_recebida_pelo_servico_e_nao_pelo_cnpj_da_chave(m):
    """Cadastro sem CNPJ, e transferência entre duas inscrições do mesmo CNPJ."""
    m.lab.entregar((f"{ch(1, CNPJ)}.xml", rec(1, CNPJ, TERCEIRO)))
    m.lab.entregar((f"{ch(2, CNPJ)}.xml", rec(2, CNPJ, CNPJ)), servico="nfe_entrada")
    m.lab.sql(f"update xml_empresas set cnpj='' where ie='{IE}'")
    for n in (1, 2):
        m.registrar(ch(n, CNPJ), TERCEIRO, "cancelada")
    m.passar(2)
    emitidas, recebidas = m.aviso().split("CANCELADAS RECEBIDAS")
    assert ch(1, CNPJ) in emitidas and ch(2, CNPJ) in recebidas and m.aviso().count("chave ") == 2
    m.salvar(rec(3), rec(3, valor=300.0))
    m.cancelar(3)
    m.lab.entregar(("c.zip", zipar(rec(3), rec(4))), servico="nfe_entrada")
    assert ch(1, CNPJ) in m.aviso().split("CANCELADAS RECEBIDAS")[0] and ch(3) in m.aviso(), "o aviso refeito não esquece quem emitiu"
    m.passar(2)
    quieto(m)


def test_o_que_chega_depois_a_canceladas_entra_e_o_que_faltava_e_procurado_de_novo(m):
    m.salvar(rec(1), rec(2))
    m.passar()
    caminho = next(m.lab.raiz.rglob(f"{ch(1)}.xml"))
    caminho.unlink()
    id_ = m.lab.real.achar(f"{ch(1)}.xml")
    m.lab.antes["baixar"] = lambda: m.lab.real.f.pop(id_)  # sumiu do Drive também
    m.cancelar(1)
    m.passar()
    m.lab.antes.clear()
    assert not any("Canceladas" in c for c in m.consulta()) and ch(1) in m.aviso()
    m.salvar(rec(1), registrar=False)
    m.evento(1, cce(1, "110111"), "110111")
    m.passar()
    assert sorted(m.consulta()) == [f"Canceladas/{ch(1)}-110111-1.xml", f"Canceladas/{ch(1)}.xml"]
    assert m.lab.sql("select avisos from xml_pasta_meses where competencia='2026-09-04'") == "{}"
    m.evento(1, cce(1, "110111", seq=2), "110111")
    quieto(m)


def test_xml_da_cancelada_que_so_existe_no_drive_e_guardado_antes_de_sair_da_pasta(m):
    m.salvar(rec(1), rec(2))
    m.passar()
    next(m.lab.raiz.rglob(f"{ch(1)}.xml")).unlink()
    m.cancelar(1)
    m.passar()
    assert m.lab.notas() == Counter("2") and m.consulta() == {f"Canceladas/{ch(1)}.xml": rec(1)}
    quieto(m)


def test_nota_em_duas_versoes_fora_da_pasta_e_cancelada_deixa_de_pedir_a_escolha(m):
    m.lab.entregar(("a.zip", zipar(rec(1), rec(1, valor=300.0), rec(2))), servico="nfe_entrada")
    assert "DUAS VERSÕES" in m.aviso() and m.lab.notas() == Counter("2")
    m.registrar(ch(1), situacao="cancelada")
    m.passar()
    assert "DUAS VERSÕES" not in m.aviso() and "RECEBIDAS POR ESTA EMPRESA" in m.aviso() and ch(1) in m.aviso()
    quieto(m)


def test_o_aviso_da_o_caminho_inteiro_das_canceladas(m):
    m.salvar(rec(1))
    m.passar()
    m.cancelar(1)
    m.passar()
    assert "Consulta Monitor Fiscal/7-Padaria/092026/Canceladas" in m.aviso()


# ------------------------------------------------------------------------------------------------ o que o B pediu na validação da 7c-c
def test_cancelamento_homologado_fora_do_prazo_na_pasta_nao_segura_a_nota(m):
    """O 155 é do evento: o XML da nota ainda diz autorizada, e a Domínio a importaria como válida."""
    m.lab.entregar((f"{ch(1)}.xml", rec(1)), ("ev.xml", cce(1, "110111", "155")), ("b.xml", rec(2)), servico="nfe_entrada")
    m.registrar(ch(1), situacao="cancelada")
    m.passar()
    assert m.lab.notas() == Counter("2") and ch(1) in m.aviso() and "ev.xml" not in m.lab.visivel()


@pytest.mark.parametrize("status", ["100", "101"])
def test_zip_do_atf_com_a_cancelada_em_duas_versoes_vai_sem_nenhuma_delas(m, status):
    m.registrar(ch(1), situacao="cancelada")
    m.lab.entregar(("a.zip", zipar(rec(1), rec(1, valor=300.0, status=status), rec(2))), servico="nfe_entrada")
    assert m.lab.notas() == Counter("2") and "a.zip" not in m.lab.visivel()
    assert "DUAS VERSÕES" not in m.aviso() and "RECEBIDAS POR ESTA EMPRESA" in m.aviso()


def test_retirada_que_falhou_e_tentada_de_novo_mesmo_sem_nada_mudar(m, monkeypatch):
    m.salvar(rec(1), rec(2))
    m.passar()
    m.cancelar(1)
    original = m.entrega._retirar
    monkeypatch.setattr(m.entrega, "_retirar", lambda *a: 1 / 0)
    m.passar(2)
    assert m.lab.notas() == Counter("12") and m.lab.sql("select origem||cnpj||motivo||exemplos::text from xml_monitor_pendencias") == f"retiradafalhou{{{IE}}}"
    monkeypatch.setattr(m.entrega, "_retirar", original)
    m.passar()
    assert m.lab.notas() == Counter("2") and m.pendencias() == {}


def test_arquivo_com_outra_nota_dentro_nao_vai(m):
    m.salvar(rec(1), rec(2))
    next(m.lab.raiz.rglob(f"{ch(1)}.xml")).write_bytes(rec(3))
    m.passar()
    assert m.lab.notas() == Counter("2") and m.pendencias() == {"nao_abre": 1}


def test_xml_de_outro_escritorio_nunca_e_usado(m):
    """A mesma nota nos dois escritórios: comprador num, transportadora no outro."""
    outro = ContextoArmazenamento("portal", "00000000-0000-4000-8000-0000000000b2", "nfe_recebidas", "cnpj", TERCEIRO, "Outra", "9", "Outro escritório")
    for n in (1, 2):
        motor.salvar_nota(m.lab.raiz, outro, motor.ler_nota(rec(n)), rec(n), pdf=False)
    m.registrar(ch(1))
    m.lab.entregar((f"{ch(2)}.xml", rec(2)), servico="nfe_entrada")
    [arq] = [a for a in m.lab.raiz.rglob(f"{ch(2)}.xml") if "sefaz_pb" in str(a)]
    arq.unlink()
    id_ = m.lab.real.achar(f"{ch(2)}.xml")
    m.lab.antes["baixar"] = lambda: m.lab.real.f.pop(id_)
    m.registrar(ch(2), situacao="cancelada")
    m.passar(2)
    assert not m.lab.visivel() and not m.consulta() and m.pendencias() == {"sem_arquivo": 1} and ch(2) in m.aviso()


def test_carta_de_correcao_de_cancelada_que_ficou_num_zip_nao_vai(m):
    m.lab.entregar(("a.zip", zipar(rec(1), rec(2))), servico="nfe_entrada")
    m.registrar(ch(1), situacao="cancelada")
    m.registrar(ch(2))
    m.evento(1, cce(1))
    m.passar(2)
    assert list(m.lab.visivel()) == ["a.zip"] and "recusada" not in m.pendencias()


def _so_no_drive(m, *notas):
    """O servidor perdeu o original (a retenção de 60 dias, por exemplo)."""
    for n in notas:
        for a in list(m.lab.raiz.rglob(f"{ch(n)}.xml")):
            a.unlink()


def _cortar_depois_da_decisao(m):
    """Chega um pedido do escritório assim que a pasta muda."""
    m.entrega.ha_pedido = lambda: "xml_pasta_decidir_monitor" in m.lab.vigia.nomes[antes:]
    antes = len(m.lab.vigia.nomes)
    m.passar()
    assert "xml_pasta_decidir_monitor" in m.lab.vigia.nomes[antes:]
    m.entrega.ha_pedido = lambda: False


def test_cancelada_que_so_existia_no_drive_vai_para_canceladas_mesmo_com_corte(m):
    m.salvar(rec(1), rec(2))
    m.passar()
    _so_no_drive(m, 1)
    m.cancelar(1)
    _cortar_depois_da_decisao(m)
    assert not m.consulta()
    m.novo_robo()
    assert m.lab.notas() == Counter("2") and m.consulta() == {f"Canceladas/{ch(1)}.xml": rec(1)}
    quieto(m)


def test_cancelada_que_o_pedido_do_atf_tirou_e_que_so_existia_no_drive_vai_para_canceladas(m):
    m.salvar(rec(1), rec(2))
    m.passar()
    _so_no_drive(m, 1)
    m.cancelar(1)
    m.lab.entregar((f"{ch(3)}.xml", rec(3)), servico="nfe_entrada")
    assert m.lab.notas() == Counter("23")
    m.passar()
    assert m.consulta() == {f"Canceladas/{ch(1)}.xml": rec(1)}


def test_o_drive_que_nao_entrega_a_copia_nao_segura_a_cancelada_na_pasta(m, monkeypatch):
    m.salvar(rec(1), rec(2), rec(3))
    m.passar()
    _so_no_drive(m, 1)
    m.cancelar(1, 2)

    def recusa(_):
        raise OSError("GET: o Drive respondeu 403.")
    with monkeypatch.context() as c:
        c.setattr(m.lab.real, "baixar", recusa)
        m.passar(2)
    assert m.lab.notas() == Counter("3") and list(m.consulta()) == [f"Canceladas/{ch(2)}.xml"] and m.pendencias() == {"falhou": 1} and ch(1) in m.aviso()
    m.passar()
    assert sorted(m.consulta()) == [f"Canceladas/{ch(1)}.xml", f"Canceladas/{ch(2)}.xml"] and m.pendencias() == {}
    quieto(m)


def test_copia_mexida_pelo_escritorio_nao_passa_por_original(m):
    m.salvar(rec(1), rec(2))
    m.passar()
    _so_no_drive(m, 1)
    m.lab.real.atualizar(m.lab.real.achar(f"{ch(1)}.xml"), b"<mexido/>")
    m.cancelar(1)
    m.passar(2)
    assert not m.consulta() and ch(1) in m.aviso()
    baixou = m.lab.vigia.nomes.count("baixar")
    m.evento(1, cce(1, "110111"), "110111")
    m.lab.entregar((f"{ch(3)}.xml", rec(3)), servico="nfe_entrada")
    m.passar(2)
    assert list(m.consulta()) == [f"Canceladas/{ch(1)}-110111-1.xml"] and m.lab.vigia.nomes.count("baixar") == baixou, "no Drive se procura uma vez"


def test_danfe_baixado_por_outra_empresa_nao_se_perde_se_a_passada_para_no_meio(m):
    m.salvar(rec(1), cnpj=TERCEIRO, pdf=True)
    m.registrar(ch(1), CNPJ)
    _cortar_depois_da_decisao(m)
    assert m.anotadas() and not m.consulta()
    m.novo_robo()
    assert m.consulta() == {f"{ch(1)}.pdf": b"%PDF 000000001"}
    m.apagar(f"{ch(1)}.xml")
    next(m.lab.raiz.rglob(f"{ch(1)}.xml")).write_bytes(rec(1, valor=300.0))
    quieto(m)
    assert not m.lab.visivel(), "o XML da outra empresa não traz de volta o que o escritório apagou"


def test_cancelada_que_o_atf_mandou_em_duas_versoes_vai_para_canceladas(m):
    m.registrar(ch(1), situacao="cancelada")
    m.lab.entregar(("a.zip", zipar(rec(1), rec(1, valor=300.0), rec(2))), servico="nfe_entrada")
    m.passar(2)
    assert m.lab.notas() == Counter("2") and m.consulta() == {f"Canceladas/{ch(1)}.xml": rec(1)}
    quieto(m)


def test_o_aviso_da_cancelada_diz_o_que_fazer_na_emitida_e_na_recebida(m):
    """PO-78-50."""
    m.lab.entregar((f"{ch(1, CNPJ)}.xml", rec(1, CNPJ, TERCEIRO)))
    m.lab.entregar((f"{ch(2)}.xml", rec(2)), servico="nfe_entrada")
    m.registrar(ch(1, CNPJ), TERCEIRO, "cancelada")
    m.cancelar(2)
    m.passar(2)
    emitidas, recebidas = m.aviso().split("NOTAS CANCELADAS RECEBIDAS")
    assert "Lance a nota como cancelada, sem valores. Se já importou, corrija o lançamento." in emitidas
    assert "Não importe. Se já importou, exclua o lançamento da entrada e o crédito do imposto." in recebidas
