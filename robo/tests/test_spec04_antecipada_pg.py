"""Spec 04, item 11 (P07): o serviço pronto vai para a pasta enquanto o pedido espera os outros. Banco real, Drive de mentira, dados fictícios."""
from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

import arquivos
import aviso_pasta
import entrega_drive
import robo_xml
from armazenamento import ContextoArmazenamento, abrir_empresa, pasta_da_competencia
from publicador_pasta import Pendente
from test_spec02_entrega_e2e_pg import A, _agendar, amb, pg, pytestmark  # noqa: F401
from test_spec03_publicador_pg import CNPJ, IE, OUTRO, zipar
from test_spec03_rota_e2e_pg import Cena
from util import cte, nfe


class Espera(Cena):
    """Um pedido de NF-e de saída e de entrada: a de saída chegou, e a de entrada ficou para a última leitura da caixa."""

    def reservar(self):
        self.amb.sql("update xml_agendamentos set criado_em = criado_em - interval '1 hour'; "
                     "update xml_tarefas set concluido_em = concluido_em - interval '1 hour'")  # não é o mesmo pedido repetido em seguida
        _agendar(self.amb, 0)
        t = json.loads(self.amb.sql("select row_to_json(r)::text from xml_atf_reservar_lote('r1', '', 15) r"))
        self.mes, self.t = t["data_inicio"][:7], t
        self.robo.aguardando = {}
        self.trabalho = SimpleNamespace(parcial={}, parada_decidida=False, suspenso=False, reserva_perdida=False)
        return t

    def gravar(self, servico, *arqs):
        with abrir_empresa(self.amb.raiz, ContextoArmazenamento("portal", A, "sefaz_pb", "ie", IE, "Padaria", "15", "Contábil")) as empresa:
            pasta, g = pasta_da_competencia(empresa, self.mes), {}
            for nome, dados in arqs:
                destino = (empresa if nome.startswith("Conferir") else pasta) / nome
                destino.parent.mkdir(parents=True, exist_ok=True)
                destino.write_bytes(dados)
                g[destino.relative_to(self.amb.raiz).as_posix()] = entrega_drive.assinatura(destino)
        return {servico: g}

    def pendente(self, gravados, prontos=("nfe_saida",)):
        detalhes = {"nfe_saida": {"situacao": "concluido", "mensagem": "1 nota(s)"}, "nfe_entrada": {"situacao": "aguardando", "mensagem": "aguardando"}}
        self.robo._registrar_resultado(self.t, self.trabalho, robo_xml.Resultado(
            "erro", "espera", 1, detalhes, "", pendente=True, gravados=gravados, prontos=set(prontos)))

    def fim(self, gravados, erro=()):
        detalhes = {s: {"situacao": "erro" if s in erro else "concluido", "mensagem": s} for s in gravados}
        assert self.robo._finalizar(self.t, robo_xml.Resultado("erro" if erro else "concluido", "fim", 1, detalhes, "", gravados=gravados,
                                                              entrega={s: a for s, a in gravados.items() if s not in erro}))
        self.passada()

    def situacao(self, servico="nfe_saida"):
        d = self.tarefa(self.t)["detalhes"][servico]
        return d["situacao"], d["mensagem"]

    def pasta(self):
        return {c: d for c, d in self.vista().items() if c != aviso_pasta.NOME}


@pytest.fixture
def cena(amb):  # noqa: F811
    c = Espera(amb)
    c.rota("preparando", "nova")
    c.reservar()
    return c


@pytest.fixture
def saida(cena):
    cena.z = zipar(cena.nota(1))
    return cena.gravar("nfe_saida", ("a.zip", cena.z))


def test_o_pronto_chega_antes_do_fim_e_o_fim_entrega_o_resto(cena, saida):
    cena.pendente(saida)
    assert cena.situacao() == ("aguardando_drive", "1 nota(s)") and cena.trabalho.parcial["nfe_saida"]["situacao"] == "concluido"
    cena.passada()
    assert cena.pasta() == {"a.zip": cena.z} and cena.situacao() == ("concluido", "1 nota(s)")
    assert (cena.tarefa(cena.t)["status"], cena.situacao("nfe_entrada")[0]) == ("processando", "aguardando")
    assert cena.amb.sql("select count(*) from xml_entregas") == "0" and not cena.fila(), "nada é registrado antes do fim"
    entrada = zipar(cena.nota(1), cena.nota(2))
    cena.fim(saida | cena.gravar("nfe_entrada", ("b.zip", entrada)))
    assert cena.tarefa(cena.t)["status"] == "concluido" and cena.amb.publicador.antecipadas == {}
    assert cena.amb.sql("select string_agg(estado, ',') from xml_entregas") == "confirmada,confirmada"


@pytest.mark.parametrize("antecipa", [False, True])
def test_a_pasta_final_e_a_mesma_com_e_sem_antecipacao(cena, saida, antecipa):
    if antecipa:
        cena.pendente(saida)
        cena.passada()
        assert "a.zip" in cena.pasta()
    b = zipar(cena.nota(1), cena.nota(2))
    cena.fim(saida | cena.gravar("nfe_entrada", ("b.zip", b)))
    assert set(cena.pasta().values()) == {b}


def test_o_que_o_escritorio_ja_tirou_nao_volta_no_fim_mas_volta_em_pedido_novo(cena, saida):
    cena.pendente(saida)
    cena.passada()
    cena.drive.lixeira(cena.drive.achar("a.zip"))
    cena.fim(saida)
    assert cena.pasta() == {} and cena.tarefa(cena.t)["status"] == "concluido"
    cena.reservar()
    cena.fim(saida)
    assert cena.pasta() == {"a.zip": cena.z}


@pytest.mark.parametrize("nome", ["NF-e Entrada.zip", "NF-e Saida (2).zip"])
def test_com_mais_arquivos_do_mes_no_servidor_a_primeira_entrega_espera_o_fim(cena, saida, nome):
    """O outro pode ser de serviço que ainda não terminou, ou estar em conferência; e sem ele a pasta começaria incompleta."""
    tipo, resto = nome[:12].strip(" ("), nome[12 if "Entrada" in nome else 10:]
    mais = cena.gravar("nfe_entrada", (f"{tipo} {cena.mes}{resto}", zipar(cena.nota(2))))
    cena.pendente(saida)
    cena.passada()
    assert cena.vista() == {} and cena.amb.publicador.antecipadas == {} and cena.situacao()[0] == "aguardando_drive"
    cena.fim(saida | mais)
    assert len(cena.pasta()) == 2 and cena.tarefa(cena.t)["status"] == "concluido"


def test_mes_ja_entregue_antecipa_mesmo_com_outros_arquivos_no_servidor(cena, saida):
    cena.fim(saida)
    cena.reservar()
    cena.gravar("nfe_entrada", ("b.zip", zipar(cena.nota(2))))
    novo = cena.gravar("nfe_saida", ("c.zip", zipar(cena.nota(3))))
    cena.pendente(novo)
    cena.passada()
    assert set(cena.pasta()) == {"a.zip", "c.zip"}, "a entrada ainda não terminou"


@pytest.mark.parametrize("caso", ["suspenso", "cancelado", "vencida", "outra tentativa", "excluído", "antiga", "preparando", "mudou a rota"])
def test_sem_direito_de_coletar_nada_entra(cena, saida, caso):
    if caso in ("antiga", "preparando"):
        cena.amb.sql(f"""alter table organizacoes disable trigger xml_drive_rota_mudar;
            update organizacoes set drive_rotas={'null' if caso == 'antiga' else "'{" + '"sefaz_pb":"preparando"' + "}'"}""")
    cena.pendente(saida)
    assert bool(cena.amb.publicador.antecipadas) == (caso not in ("antiga", "preparando"))
    cena.amb.sql({"suspenso": "update organizacoes set ativo=false",
                  "cancelado": f"select xml_cancelar_agendamento('{cena.tarefa(cena.t)['agendamento_id']}')",
                  "vencida": "set session_replication_role=replica; update xml_tarefas set reserva_ate=now() - interval '1 minute'",
                  "outra tentativa": "set session_replication_role=replica; update xml_tarefas set tentativa_id=gen_random_uuid()",
                  "excluído": "delete from xml_agendamentos",
                  "mudou a rota": "alter table organizacoes disable trigger xml_drive_rota_mudar; update organizacoes set drive_rotas=null"}.get(caso, "select 1"))
    cena.passada()
    assert cena.vista() == {} and cena.amb.sql("select count(*) from xml_publicacoes") == "0"
    if caso not in ("vencida",):
        assert cena.amb.publicador.antecipadas == {}, "não insiste"


def test_cancelado_depois_de_entregue_fica_o_que_chegou(cena, saida):
    cena.pendente(saida)
    cena.passada()
    cena.amb.sql(f"select xml_cancelar_agendamento('{cena.tarefa(cena.t)['agendamento_id']}')")
    cena.passada()
    assert cena.pasta() == {"a.zip": cena.z}


@pytest.mark.parametrize("defeito", ["sumiu", "mudou", "ilegível"])
def test_arquivo_com_problema_deixa_tudo_para_o_fim(cena, saida, defeito):
    mais = cena.gravar("nfe_saida", ("z.zip", b"PK\x03\x04lixo" if defeito == "ilegível" else zipar(cena.nota(2))))
    juntos = {"nfe_saida": saida["nfe_saida"] | mais["nfe_saida"]}
    [z] = cena.amb.raiz.rglob("z.zip")
    if defeito == "sumiu":
        z.unlink()
    elif defeito == "mudou":
        z.write_bytes(zipar(cena.nota(3)))
    cena.pendente(juntos)
    cena.passada()
    assert cena.vista() == {} and cena.amb.sql("select count(*) from xml_publicacoes") == "0" and cena.amb.publicador.antecipadas == {}


@pytest.mark.parametrize("onde", ["xml_pasta_decidir", "criar", "xml_publicacao_confirmar", "xml_entrega_antecipada"])
@pytest.mark.parametrize("reinicia", [False, True])
def test_queda_em_qualquer_ponto_nao_duplica_nem_perde(cena, saida, monkeypatch, onde, reinicia):
    cena.pendente(saida)
    alvo, nome = (cena.drive, "criar") if onde == "criar" else (cena.amb.portal, "rpc")
    certo, caiu = getattr(alvo, nome), []

    def chamar(*a, **k):
        r = certo(*a, **k)  # fez, e a resposta se perdeu
        if not caiu and (onde == "criar" or a[0] == onde):
            caiu.append(1)
            raise OSError("rede")
        return r
    monkeypatch.setattr(alvo, nome, chamar)
    cena.passada()
    assert caiu
    if reinicia:
        cena.amb.publicador.antecipadas.clear()
        cena.amb.sql("update xml_publicadores set ate = now() - interval '1 minute'")
    cena.passada()
    assert cena.pasta() == {"a.zip": cena.z}
    assert cena.amb.sql("select count(*) from xml_publicacoes where estado='publicada' and nome='a.zip'") == "1"
    cena.fim(saida)
    assert cena.pasta() == {"a.zip": cena.z} and cena.tarefa(cena.t)["status"] == "concluido"


def test_empresa_sem_pasta_diz_o_que_fazer_uma_vez_e_nao_vira_falha(cena, saida):
    cena.amb.sql("delete from xml_pastas_entrega")
    cena.pendente(saida)
    cena.passada()
    assert cena.situacao() == ("aguardando_drive", entrega_drive.SEM_PASTA)
    assert cena.amb.sql("select count(*) from xml_tarefas where entrega_falha is not null") == "0"
    cena.amb.sql(f"insert into xml_pastas_entrega(org_id,ie,codigo,apelido) values('{A}','{IE}','7','Padaria')")
    cena.drive.criar, certo = lambda *a: (_ for _ in ()).throw(OSError("rede")), cena.drive.criar
    cena.passada()
    assert cena.situacao() == ("aguardando_drive", "1 nota(s)"), "a pasta já existe: o que falta agora não é mais isso"
    cena.drive.criar = certo
    cena.passada()
    assert cena.situacao() == ("concluido", "1 nota(s)") and cena.pasta() == {"a.zip": cena.z}
    assert "mensagem_da_coleta" not in cena.tarefa(cena.t)["detalhes"]["nfe_saida"]


def test_uma_por_passada_e_depois_de_quem_terminou(cena, monkeypatch):
    ordem, e = [], cena.amb.publicador
    e.antecipadas = {str(i): {"tarefa": {"id": str(i), "tentativa_id": str(i), "data_inicio": "2026-09-01"}, "arquivos": {"x": {}}, "aviso": None} for i in range(3)}
    pasta = SimpleNamespace(conferir_destino=lambda: None, retomar=lambda: ordem.append("retomar"),
                            entregar=lambda t, *a, **k: (_ for _ in ()).throw(Pendente("ocupado")) if t["id"] == "0" else ordem.append(t["id"]))
    monkeypatch.setattr(e, "_pasta", lambda banco: pasta)
    banco = SimpleNamespace(entrega_rota=lambda t: "nova", entrega_antecipada=lambda *a: True)
    monkeypatch.setattr(e, "_entregar_na_pasta", lambda caminho, *a: ordem.append("registrada"))
    (e.registradas / "00000000-0000-4000-8000-000000000001.json").write_text(json.dumps({"tarefa": {}, "destino": e.destino}))
    for _ in range(4):
        e.processar(None, motivo=lambda t: None, banco=banco)
    assert ordem == ["registrada", "retomar", "registrada", "1", "retomar", "registrada", "2", "retomar", "registrada", "retomar"]
    assert list(e.antecipadas) == ["0"], "quem falhou espera a vez dele sem prender os outros"


def test_portal_que_recusa_o_resultado_parcial_nao_antecipa(cena, saida, monkeypatch):
    monkeypatch.setattr(cena.amb.portal, "atualizar_tarefa_reservada", lambda *a: False)
    cena.trabalho.perder_reserva = lambda: None
    cena.pendente(saida)
    assert cena.amb.publicador.antecipadas == {}


def test_o_fim_da_coleta_tira_da_fila_a_antecipacao_que_nao_saiu(cena, saida):
    cena.pendente(saida)
    detalhes = {"nfe_saida": {"situacao": "concluido", "mensagem": "x"}}
    assert cena.robo._finalizar(cena.t, robo_xml.Resultado("concluido", "fim", 1, detalhes, "", gravados=saida, entrega=saida))
    assert cena.amb.publicador.antecipadas == {}, "a entrega registrada leva tudo"


def test_a_reserva_que_vence_entre_a_conferencia_e_a_decisao_e_barrada_no_banco(cena, saida, monkeypatch):
    """O robô viu a reserva valendo; quem decide é o banco, na mesma transação."""
    cena.pendente(saida)
    monkeypatch.setattr(cena.amb.portal, "entrega_rota", lambda t: "nova")
    monkeypatch.setattr(cena.amb.portal, "motivo_recusa", lambda t: None)
    cena.amb.sql("set session_replication_role=replica; update xml_tarefas set reserva_ate=clock_timestamp() - interval '1 second'")
    cena.passada()
    assert cena.pasta() == {} and cena.amb.sql("select count(*) from xml_publicacoes") == "0"


def test_o_aviso_so_muda_o_servico_que_espera_o_drive(cena, saida):
    cena.pendente(saida)
    antes = cena.tarefa(cena.t)["detalhes"]
    assert cena.amb.portal.entrega_antecipada(cena.t, ["nfe_entrada", "cte"]) is True
    assert cena.tarefa(cena.t)["detalhes"] == antes, "a entrada ainda é aguardada, e o CT-e nem foi pedido"
    assert cena.amb.portal.entrega_antecipada({**cena.t, "tentativa_id": A}, ["nfe_saida"]) is False
    assert cena.tarefa(cena.t)["detalhes"] == antes


def test_antecipacao_que_termina_depois_do_fim_da_coleta_nao_muda_a_tela(cena, saida):
    """Quem diz "Concluído" depois do registro é a entrega confirmada, e não a antecipação atrasada."""
    cena.pendente(saida)
    detalhes = {"nfe_saida": {"situacao": "concluido", "mensagem": "x"}}
    assert cena.robo._finalizar(cena.t, robo_xml.Resultado("concluido", "fim", 1, detalhes, "", gravados=saida, entrega=saida))
    cena.amb.publicador._pasta = lambda banco: (_ for _ in ()).throw(OSError("rede"))
    cena.passada()
    antes = cena.tarefa(cena.t)
    assert (antes["status"], antes["detalhes"]["nfe_saida"]["situacao"]) == ("entregando", "aguardando_drive")
    assert cena.amb.portal.entrega_antecipada(cena.t, ["nfe_saida"]) is False
    assert cena.tarefa(cena.t)["detalhes"] == antes["detalhes"]


def test_fim_da_coleta_no_meio_da_antecipacao_nao_derruba_a_passada(cena, saida, monkeypatch):
    cena.pendente(saida)
    certo, retomou = cena.amb.portal.rpc, []

    class Lista(dict):
        def get(self, chave, *padrao):
            achado = dict.get(self, chave, *padrao)
            self.clear()  # a outra thread registra o pedido inteiro bem aqui
            return achado
    cena.amb.publicador.antecipadas = Lista(cena.amb.publicador.antecipadas)
    monkeypatch.setattr(cena.amb.portal, "rpc", lambda f, **k: (retomou.append(1) if f == "xml_pastas_pendentes" else None, certo(f, **k))[1])
    monkeypatch.setattr(cena.amb.publicador.pasta, "retomar", lambda: retomou.append(1))
    cena.passada()
    assert retomou, "o resto da passada segue"


@pytest.mark.parametrize("situacao", ["concluido", "erro"])  # erro: o XML está completo e só falta o PDF
def test_a_tela_nao_oferece_a_selecao_da_entrega_antiga_durante_a_coleta(cena, saida, situacao):
    detalhes = {"nfe_saida": {"situacao": situacao, "mensagem": "x", "importacao_xml": {"a": 1}}, "cte_rem": {"situacao": "aguardando", "mensagem": ""}}
    cena.robo._registrar_resultado(cena.t, cena.trabalho, robo_xml.Resultado("erro", "e", 1, detalhes, "", pendente=True, gravados=saida, prontos={"nfe_saida"}))
    assert "importacao_xml" not in cena.tarefa(cena.t)["detalhes"]["nfe_saida"]
    assert "importacao_xml" in cena.trabalho.parcial["nfe_saida"], "a suspensão usa o resultado original"


def test_documento_que_o_escritorio_ja_tirou_tambem_nao_volta_no_fim(cena, monkeypatch):
    monkeypatch.setattr(arquivos, "GERAR_PDF", True)
    x = cte(OUTRO, OUTRO, 1, valor=80.0, cnpj_rem=CNPJ, data=f"{cena.mes}-01")
    pdf = f"{arquivos.ler_xml(x).chave}.pdf"
    g = cena.gravar("cte_rem", (f"CT-e Remetente {cena.mes}.zip", zipar(x)), (f"CT-e Remetente/PDF/{pdf}", b"%PDF-1"))
    detalhes = {"cte_rem": {"situacao": "concluido", "mensagem": "x"}, "nfe_entrada": {"situacao": "aguardando", "mensagem": ""}}
    cena.robo._registrar_resultado(cena.t, cena.trabalho, robo_xml.Resultado("erro", "e", 1, detalhes, "", pendente=True, gravados=g, prontos={"cte_rem"}))
    cena.passada()
    assert len(cena.pasta()) == 2
    for nome in list(cena.pasta()):
        cena.drive.lixeira(cena.drive.achar(nome.split("/")[-1]))
    cena.fim(g)
    assert cena.pasta() == {} and cena.tarefa(cena.t)["status"] == "concluido"


@pytest.mark.parametrize("muda", [False, True])
def test_aviso_que_o_escritorio_ja_tirou_so_volta_com_novidade(cena, muda):
    de_fora = nfe(OUTRO, OUTRO, 50, data=f"{cena.mes}-01")
    g = cena.gravar("nfe_saida", (f"NF-e Saida {cena.mes}.zip", zipar(cena.nota(1), de_fora)))
    cena.pendente(g)
    cena.passada()
    assert aviso_pasta.NOME in cena.vista()
    cena.drive.lixeira(cena.drive.achar(aviso_pasta.NOME))
    mais = cena.gravar("nfe_entrada", (f"NF-e Entrada {cena.mes}.zip", zipar(cena.nota(2), *([de_fora] if muda else []))))
    cena.fim(g | mais)
    assert (aviso_pasta.NOME in cena.vista()) is muda and cena.tarefa(cena.t)["status"] == "concluido"


@pytest.mark.parametrize("registrado", [False, True])
@pytest.mark.parametrize("so_no_aviso", [False, True])
@pytest.mark.parametrize("no_mes", [True, False])
def test_primeira_entrega_do_mes_leva_a_duvida_que_um_pedido_cancelado_deixou(cena, registrado, so_no_aviso, no_mes):
    """A versão 1 veio numa entrega antiga (ou no mesmo pedido, quando `no_mes` é falso). A 2, num pedido depois cancelado."""
    x, y = cena.nota(1), cena.nota(1, valor=999.0)
    chave, tipo = arquivos.ler_xml(x).chave, arquivos.TIPOS["nfe_entrada"]
    antiga = cena.gravar("nfe_entrada", (f"NF-e Entrada {cena.mes}.zip", zipar(x, cena.nota(2))))
    [z] = cena.amb.raiz.rglob("NF-e Entrada*.zip")
    g = cena.gravar("nfe_entrada", (f"NF-e Entrada {cena.mes} (2).zip", zipar(y)),
                    *((f"Conferir XML/{z.parent.name}/{chave}/Versão {i}.xml", d) for i, d in enumerate((x, y), 1)))
    if so_no_aviso:
        (z.parents[1] / arquivos.AVISO_CONFERENCIA_XML).write_text(f"Competência {cena.mes} · {tipo} · chave {chave}\n", encoding="utf-8-sig")
    else:
        arquivos._gravar_registro(z.parent, f"conferencia-xml - {tipo}.json", {"chaves": [chave]})
    if not no_mes:
        g["nfe_entrada"] |= antiga["nfe_entrada"]
    if registrado:
        assert cena.robo._finalizar(cena.t, robo_xml.Resultado("erro", "fim", 1, {"nfe_entrada": {"situacao": "erro", "mensagem": "x"}}, "", gravados=g, entrega={}))
    cena.amb.sql(f"select xml_cancelar_agendamento('{cena.tarefa(cena.t)['agendamento_id']}')")
    cena.passada()
    cena.reservar()
    cena.fim(cena.gravar("nfe_saida", ("a.zip", zipar(cena.nota(3)))))
    na_pasta = [n for d in cena.pasta().values() for _, n in arquivos.extrair(d, "x")]
    assert x not in na_pasta and y not in na_pasta and cena.nota(3) in na_pasta
    duvida = no_mes or not registrado  # tudo de um pedido cancelado: a nota não está no mês, e não há o que perguntar
    assert cena.amb.sql("select coalesce(string_agg(item, ','), '') from xml_pasta_conferencias") == (f"nota:{chave}" if duvida else "")
