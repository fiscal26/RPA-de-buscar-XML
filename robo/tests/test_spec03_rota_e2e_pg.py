"""Spec 03, passo 4, ponta a ponta: a fila de entrega e o portal reais, o banco real e um Drive de mentira. O banco diz se o
pedido sai pela entrega antiga ou pela pasta nova. Dados fictícios."""
from __future__ import annotations

import json
from datetime import date

import pytest

import arquivos
import entrega_drive
import nfe as motor
import publicador_monitor
import robo_xml
import rotas_drive
from armazenamento import ContextoArmazenamento, abrir_empresa, criar_subpasta_validada, pasta_da_competencia
from drive_de_mentira import DriveDeMentira
from publicador_pasta import Pendente, PublicadorPasta
from test_spec02_entrega_e2e_pg import A, _agendar, amb, pg, pytestmark  # noqa: F401
from test_spec03_publicador_pg import CNPJ, IE, OUTRO, zipar
from util import chave, nfe


class Cena:
    def __init__(self, amb):  # noqa: F811
        self.amb, self.drive = amb, DriveDeMentira()
        self.base = f"pasta/Arquivos por empresa v2/portal/org_{A}--Contábil"
        self.drive.pastas(self.base)
        amb.publicador.pasta = PublicadorPasta(amb.raiz, "gdrive:pasta", self.drive, amb.portal)
        amb.sql(f"insert into xml_pastas_entrega(org_id,ie,codigo,apelido) values('{A}','{IE}','7','Padaria')")
        self.robo = robo_xml.Robo.__new__(robo_xml.Robo)
        self.robo.portal, self.robo.entrega_drive, self.robo.em_curso, self.robo.tarefas_atuais = amb.portal, amb.publicador, {}, []

    def rota(self, *valores):
        for v in valores:
            self.amb.sql(f"""update organizacoes set drive_rotas='{{"sefaz_pb":"{v}"}}'""")

    def coletar(self, status="concluido", situacao="concluido", meses_atras=0, entrega=True, mensagem="", **servicos):
        """Reserva a tarefa e termina a coleta pelo caminho real do robô. `servicos`: serviço -> [(nome, bytes)]."""
        _agendar(self.amb, meses_atras)
        t = json.loads(self.amb.sql("select row_to_json(r)::text from xml_atf_reservar_lote('r1', '', 15) r"))
        self.mes = t["data_inicio"][:7]
        ctx = ContextoArmazenamento("portal", A, "sefaz_pb", "ie", IE, "Padaria", "15", "Contábil")
        gravados = {}
        with abrir_empresa(self.amb.raiz, ctx) as empresa:
            for servico, arqs in servicos.items():
                pasta = pasta_da_competencia(empresa, self.mes)
                if servico not in ("nfe_saida", "nfe_entrada"):
                    pasta = criar_subpasta_validada(pasta, arquivos.TIPOS[servico])
                for nome, dados in arqs:
                    (pasta / nome).write_bytes(dados)
                    gravados.setdefault(servico, {})[(pasta / nome).relative_to(self.amb.raiz).as_posix()] = entrega_drive.assinatura(pasta / nome)
        detalhes = {s: {"situacao": situacao, "mensagem": mensagem or f"{situacao} {s}", "importacao_xml": {"x": 1}} for s in servicos}
        r = robo_xml.Resultado(status, mensagem or "fim", 1, detalhes, "", gravados=gravados,
                               entrega={s: a for s, a in gravados.items() if s == "nfe_saida"} if entrega else {})
        assert self.robo._finalizar(t, r)
        return t

    def passada(self):
        self.amb.publicador._espera.clear()
        self.amb.publicador.processar(self.amb.portal.atualizar_tarefa_reservada, motivo=self.amb.portal.motivo_recusa, banco=self.amb.portal)

    def tarefa(self, t):
        return json.loads(self.amb.sql(f"select row_to_json(t)::text from xml_tarefas t where id='{t['id']}'"))

    def vista(self):
        base = f"{self.base}/Empresas/7-Padaria/{self.mes[5:]}{self.mes[:4]}/"
        return {c.removeprefix(base): d for c, [d] in self.drive.arvore().items() if c.startswith(base)}

    def nota(self, n, **k):
        return nfe(CNPJ, OUTRO, n, data=f"{self.hoje()}-01", **k)

    @staticmethod
    def hoje():
        return f"{date.today():%Y-%m}"

    def fila(self):
        return [p.name for p in (*self.amb.publicador.fila.glob("*.json"), *self.amb.publicador.registradas.glob("*.json"))]


@pytest.fixture
def cena(amb):  # noqa: F811
    return Cena(amb)


def test_rota_nova_entrega_tudo_na_pasta_e_fecha_a_tarefa(cena):
    cena.rota("preparando", "nova")
    z = zipar(cena.nota(1))
    t = cena.coletar(nfe_saida=[("a.zip", z)], certidao=[("Certidão.pdf", b"%PDF-c")])
    assert cena.tarefa(t)["status"] == "entregando" and "importacao_xml" not in cena.tarefa(t)["detalhes"]["nfe_saida"]
    cena.passada()
    assert cena.vista() == {"a.zip": z, "Documentos/Certidão.pdf": b"%PDF-c"}
    fim = cena.tarefa(t)
    assert (fim["status"], fim["detalhes"]["certidao"]["mensagem"], cena.fila()) == ("concluido", "concluido certidao", [])
    assert not cena.amb.drive.exists(), "nada pela entrega antiga"


def test_servico_com_erro_e_so_documentos_tambem_entregam(cena):
    cena.rota("preparando", "nova")
    t = cena.coletar("erro", "erro", entrega=False, certidao=[("Certidão.pdf", b"%PDF-c")])
    cena.passada()
    assert cena.vista() == {"Documentos/Certidão.pdf": b"%PDF-c"}
    assert (cena.tarefa(t)["status"], cena.tarefa(t)["detalhes"]["certidao"]["situacao"]) == ("erro", "erro")


def test_arquivo_que_nao_abre_fica_so_na_vps(cena):
    cena.rota("preparando", "nova")
    z = zipar(cena.nota(1))
    t = cena.coletar(nfe_saida=[("a.zip", z), ("ruim.zip", z[:-30])])
    cena.passada()
    assert cena.tarefa(t)["status"] == "concluido" and set(cena.vista()) == {"a.zip", "Aviso do Sistema.txt"}
    assert cena.amb.sql("select string_agg(estado, ',' order by caminho) from xml_entregas") == "confirmada,so_na_vps"


def test_sem_rota_segue_a_entrega_antiga_so_com_o_servico_concluido(cena):
    z = zipar(cena.nota(1))
    t = cena.coletar(nfe_saida=[("a.zip", z)], certidao=[("Certidão.pdf", b"%PDF-c")])
    assert cena.tarefa(t)["detalhes"]["nfe_saida"]["importacao_xml"] == {"x": 1}
    cena.passada()
    assert cena.tarefa(t)["status"] == "concluido" and cena.drive.arvore() == {}
    assert [p.name for p in cena.amb.drive.rglob("*") if p.is_file()] == ["a.zip"]
    # e um pedido sem XML nem entra na fila de entrega
    t = cena.coletar(entrega=False, meses_atras=1, certidao=[("Certidão.pdf", b"%PDF-c")])
    assert (cena.tarefa(t)["status"], cena.fila()) == ("concluido", [])


def test_pausada_e_preparando_esperam_e_a_volta_termina(cena):
    cena.rota("preparando")
    t = cena.coletar(nfe_saida=[("a.zip", zipar(cena.nota(1)))], certidao=[("Certidão.pdf", b"%PDF-c")])
    cena.passada()
    assert (cena.tarefa(t)["mensagem"], cena.drive.arvore(), cena.amb.drive.exists()) == (entrega_drive.PAUSADA, {}, False)
    cena.rota("nova", "pausada")
    cena.amb.sql("update xml_tarefas set mensagem=''")
    cena.passada()
    assert (cena.tarefa(t)["mensagem"], cena.tarefa(t)["status"], cena.drive.arvore()) == (entrega_drive.PAUSADA, "entregando", {})
    cena.rota("nova")
    cena.passada()
    assert cena.tarefa(t)["status"] == "concluido" and set(cena.vista()) == {"a.zip", "Documentos/Certidão.pdf"}


def test_pedido_registrado_antes_da_troca_vai_inteiro_para_a_pasta_nova(cena):
    t = cena.coletar(nfe_saida=[("a.zip", zipar(cena.nota(1)))])
    caminho, = cena.amb.publicador.registradas.glob("*.json")
    pedido = json.loads(caminho.read_text())
    pedido["confirmados"] = list(pedido["arquivos"]["nfe_saida"])
    caminho.write_text(json.dumps(pedido))
    cena.rota("preparando", "nova")
    cena.passada()
    assert set(cena.vista()) == {"a.zip"} and cena.tarefa(t)["status"] == "concluido"


@pytest.mark.parametrize("quebra, mensagem", [("sem_pasta", entrega_drive.SEM_PASTA),
                                              ("drive", entrega_drive.FALHA), ("defeito", entrega_drive.INESPERADA)])
def test_o_que_impede_a_entrega_aparece_na_tarefa_e_depois_ela_termina(cena, monkeypatch, quebra, mensagem):
    cena.rota("preparando", "nova")
    t = cena.coletar(nfe_saida=[("a.zip", zipar(cena.nota(1)))])
    with monkeypatch.context() as m:
        if quebra == "sem_pasta":
            cena.amb.sql("delete from xml_pastas_entrega")
        else:
            def falhar(*a):
                raise OSError("fora do ar") if quebra == "drive" else RuntimeError("defeito")
            m.setattr(cena.drive, "criar", falhar)
        cena.passada()
        assert (cena.tarefa(t)["status"], cena.tarefa(t)["mensagem"]) == ("entregando", mensagem)
        assert cena.amb.publicador._espera, "espera cada vez mais, sem insistir a cada 15 segundos"
    cena.amb.sql(f"insert into xml_pastas_entrega(org_id,ie,codigo,apelido) values('{A}','{IE}','7','Padaria') on conflict do nothing")
    cena.passada()
    assert cena.tarefa(t)["status"] == "concluido" and set(cena.vista()) == {"a.zip"}


def test_cancelado_antes_do_envio_nao_vai_e_sai_da_fila(cena):
    cena.rota("preparando", "nova")
    t = cena.coletar(nfe_saida=[("a.zip", zipar(cena.nota(1)))])
    cena.amb.sql("select xml_cancelar_agendamento(id) from xml_agendamentos")
    cena.passada()
    assert (cena.tarefa(t)["status"], cena.drive.arvore(), cena.fila()) == ("cancelado", {}, [])


def test_suspenso_espera_e_volta_na_reativacao(cena):
    cena.rota("preparando", "nova")
    t = cena.coletar(nfe_saida=[("a.zip", zipar(cena.nota(1)))])
    cena.amb.sql("update organizacoes set ativo=false")
    cena.passada()
    assert cena.drive.arvore() == {} and len(cena.fila()) == 1
    cena.amb.sql("update organizacoes set ativo=true")
    cena.passada()
    assert cena.tarefa(t)["status"] == "concluido" and set(cena.vista()) == {"a.zip"}


def test_resposta_do_encerramento_perdida_nao_prende_o_pedido(cena):
    cena.rota("preparando", "nova")
    t = cena.coletar(nfe_saida=[("a.zip", zipar(cena.nota(1)))])
    real, perdida = cena.amb.portal.entrega_encerrar, []

    def perder(*a):
        real(*a)
        perdida.append(1)
        raise OSError("resposta perdida")
    cena.amb.portal.entrega_encerrar = perder
    cena.passada()
    assert perdida and cena.tarefa(t)["status"] == "concluido" and cena.fila() == [] and set(cena.vista()) == {"a.zip"}


def test_escolha_da_lotivisse_e_aplicada_na_passada_mesmo_sem_pedido(cena):
    cena.rota("preparando", "nova")
    cena.coletar(nfe_saida=[("a.zip", zipar(cena.nota(1)))])
    cena.passada()
    cena.amb.sql("update xml_tarefas set concluido_em = now() - interval '2 days'; update xml_agendamentos set criado_em = now() - interval '2 days'")
    cena.coletar(nfe_saida=[("b.zip", zipar(cena.nota(1, valor=999.0)))])
    cena.passada()
    assert "Aviso do Sistema.txt" in cena.vista()
    cena.amb.sql("select xml_pasta_escolher_versao(pasta_id, competencia, item, versoes->1->>'versao', array(select v->>'versao' from jsonb_array_elements(versoes) v)) from xml_pasta_conferencias")
    cena.passada()
    [unico] = cena.vista().values()
    assert b"999.00" in unico


def test_a_entrega_pela_pasta_nao_segura_a_trava_da_publicacao(cena):
    """A coleta reorganiza pastas com essa trava. O envio, que pode demorar, não a segura."""
    cena.rota("preparando", "nova")
    t = cena.coletar(nfe_saida=[("a.zip", zipar(cena.nota(1)))])
    with entrega_drive.trava_publicacao(cena.amb.raiz):
        cena.passada()
    assert cena.tarefa(t)["status"] == "concluido"


def test_encerramento_recusado_e_pasta_ocupada_tentam_de_novo_logo(cena, monkeypatch):
    cena.rota("preparando", "nova")
    t = cena.coletar(nfe_saida=[("a.zip", zipar(cena.nota(1)))])
    with monkeypatch.context() as m:
        m.setattr(cena.amb.portal, "entrega_encerrar", lambda *a: False)
        cena.passada()
    assert (cena.tarefa(t)["mensagem"], len(cena.fila())) == (entrega_drive.OCUPADA, 1)
    reserva = cena.amb.sql(f"select xml_publicador_reservar('{A}')")
    for _ in range(3):
        cena.amb.publicador._espera = {n: (falhas, 0.0) for n, (falhas, _) in cena.amb.publicador._espera.items()}
        cena.amb.publicador.processar(cena.amb.portal.atualizar_tarefa_reservada, motivo=cena.amb.portal.motivo_recusa, banco=cena.amb.portal)
    [(falhas, _)] = cena.amb.publicador._espera.values()
    assert (cena.tarefa(t)["mensagem"], falhas) == (entrega_drive.OCUPADA, 0)
    cena.amb.sql(f"select xml_publicador_soltar('{A}', '{reserva}')")
    cena.passada()
    assert (cena.tarefa(t)["status"], cena.fila()) == ("concluido", [])


def test_pedido_de_outro_destino_nao_vai_para_a_pasta(cena):
    cena.rota("preparando", "nova")
    t = cena.coletar(nfe_saida=[("a.zip", zipar(cena.nota(1)))])
    caminho, = cena.amb.publicador.registradas.glob("*.json")
    caminho.write_text(json.dumps({**json.loads(caminho.read_text()), "destino": "gdrive:outra", "envio_comecou": True}))
    cena.passada()
    assert (cena.tarefa(t)["mensagem"], cena.drive.arvore(), len(cena.fila())) == (entrega_drive.DESTINO_MUDOU, {}, 1)


def test_banco_antigo_sem_as_funcoes_novas_segue_como_antes(cena):
    cena.amb.sql("drop function xml_entrega_rota(uuid,uuid); drop function xml_pastas_pendentes()")
    assert (cena.amb.portal.entrega_rota({"id": A, "tentativa_id": A}), cena.amb.portal.pastas_pendentes()) == ("", [])


# ------------------------------------------------------------------------------------------------ achados da revisão C
def _dias_depois(cena):
    cena.amb.sql("update xml_tarefas set concluido_em = now() - interval '2 days'; update xml_agendamentos set criado_em = now() - interval '2 days'")


def _entregas(cena):
    return json.loads(cena.amb.sql("select coalesce(json_object_agg(reverse(split_part(reverse(caminho), '/', 1)) || ' ' || left(md5, 4), estado), '{}') from xml_entregas"))


PERDIDO = "Um arquivo coletado se perdeu antes de chegar ao Drive. Peça esta competência de novo."


def _some(cena, nome):
    [a] = cena.amb.raiz.rglob(nome)
    a.unlink()


def test_arquivo_que_sumiu_da_vps_nao_segura_os_outros_e_encerra_o_pedido(cena):
    cena.rota("preparando", "nova")
    t = cena.coletar(nfe_saida=[("a.zip", zipar(cena.nota(1))), ("b.zip", zipar(cena.nota(2)))], certidao=[("Certidão.pdf", b"%PDF-c")])
    _some(cena, "b.zip")
    cena.passada()
    assert set(cena.vista()) == {"a.zip", "Documentos/Certidão.pdf"}
    fim = cena.tarefa(t)
    assert (fim["status"], fim["mensagem"], sorted(_entregas(cena).values()), cena.fila()) == (
        "erro", PERDIDO, ["cancelada", "confirmada", "confirmada"], []), "nada fica tentando para sempre"
    assert (fim["detalhes"]["nfe_saida"]["situacao"], fim["detalhes"]["nfe_saida"]["mensagem"]) == ("erro", PERDIDO)
    # o que o escritório apagar depois da entrega não volta sozinho
    cena.drive.f[cena.drive.achar("a.zip")]["lixeira"] = True
    cena.passada()
    assert set(cena.vista()) == {"Documentos/Certidão.pdf"}
    # o que a mensagem pede funciona, e a pasta não diz que faltou nota
    _dias_depois(cena)
    novo = cena.coletar(nfe_saida=[("a.zip", zipar(cena.nota(1))), ("b.zip", zipar(cena.nota(2), cena.nota(3)))])
    cena.passada()
    assert (cena.tarefa(novo)["status"], cena.fila()) == ("concluido", [])
    assert set(cena.vista()) == {"a.zip", "b.zip", "Documentos/Certidão.pdf"}


def test_pedido_que_so_tinha_o_arquivo_sumido_tambem_solta_a_fila(cena):
    cena.rota("preparando", "nova")
    t = cena.coletar(nfe_saida=[("a.zip", zipar(cena.nota(1)))])
    _some(cena, "a.zip")
    cena.passada()
    assert (cena.tarefa(t)["status"], list(_entregas(cena).values()), cena.fila()) == ("erro", ["cancelada"], [])
    _dias_depois(cena)
    novo = cena.coletar(nfe_saida=[("b.zip", zipar(cena.nota(1)))])
    cena.passada()
    assert (cena.tarefa(novo)["status"], set(cena.vista())) == ("concluido", {"b.zip"})


def test_sumiu_e_o_pedido_seguinte_foi_cancelado_a_competencia_segue_livre(cena):
    """R1 da revisão: o pedido antigo ficava tentando para sempre e ninguém conseguia coletar a competência."""
    cena.rota("preparando", "nova")
    cena.coletar(nfe_saida=[("a.zip", zipar(cena.nota(1))), ("b.zip", zipar(cena.nota(2)))])
    _some(cena, "b.zip")
    cena.passada()
    _dias_depois(cena)
    outro = cena.coletar(nfe_saida=[("a.zip", zipar(cena.nota(1))), ("b.zip", zipar(cena.nota(2), cena.nota(3)))])
    cena.amb.sql(f"select xml_cancelar_agendamento(agendamento_id) from xml_tarefas where id='{outro['id']}'")
    cena.passada()
    assert (cena.tarefa(outro)["status"], cena.fila()) == ("cancelado", [])
    assert "pendente" not in _entregas(cena).values() and "conflito" not in _entregas(cena).values()
    _dias_depois(cena)
    novo = cena.coletar(nfe_saida=[("b.zip", zipar(cena.nota(2), cena.nota(3)))])
    cena.passada()
    assert cena.tarefa(novo)["status"] == "concluido"


@pytest.mark.parametrize("fim", ["cancelado", "excluido"])
def test_nota_ja_entregue_antes_entra_na_primeira_pasta_mesmo_com_o_ultimo_pedido_cancelado(cena, fim):
    nome = f"NF-e Saida {cena.hoje()}.zip"
    cena.coletar(nfe_saida=[(nome, zipar(cena.nota(1)))])
    cena.passada()
    cena.amb.sql("update xml_entregas set confirmada_em = now() - interval '3 hours'")
    _dias_depois(cena)
    cena.coletar(nfe_saida=[(nome, zipar(cena.nota(1)))])
    cena.amb.sql("select xml_cancelar_agendamento(id) from xml_agendamentos" if fim == "cancelado" else "delete from xml_agendamentos")
    assert list(_entregas(cena).values()) == ["cancelada"]
    cena.rota("preparando", "nova")
    _dias_depois(cena)
    cena.coletar(entrega=False, certidao=[("Certidão.pdf", b"%PDF-c")])
    cena.passada()
    assert set(cena.vista()) == {nome, "Documentos/Certidão.pdf"}


def test_arquivo_de_agendamento_excluido_que_nunca_foi_entregue_nao_entra(cena):
    cena.coletar(nfe_saida=[(f"NF-e Saida {cena.hoje()}.zip", zipar(cena.nota(1)))])
    cena.amb.sql("delete from xml_agendamentos")
    cena.rota("preparando", "nova")
    cena.coletar(entrega=False, certidao=[("Certidão.pdf", b"%PDF-c")])
    cena.passada()
    assert set(cena.vista()) == {"Documentos/Certidão.pdf"}


def test_documento_refeito_antes_do_encerramento_nao_e_dado_como_entregue(cena):
    cena.rota("preparando", "nova")
    a = cena.coletar(entrega=False, certidao=[("X.xlsx", b"C1")])
    real, novo = cena.amb.portal.entrega_encerrar, []

    def outro_registra_antes(*k):
        if not novo:
            _dias_depois(cena)
            novo.append(cena.coletar(entrega=False, certidao=[("X.xlsx", b"C2")]))
        return real(*k)
    cena.amb.portal.entrega_encerrar = outro_registra_antes
    [arquivo] = cena.amb.publicador.registradas.glob("*.json")
    cena.amb.publicador._entregar_na_pasta(arquivo, json.loads(arquivo.read_text()), cena.amb.portal)
    assert cena.vista() == {"Documentos/X.xlsx": b"C1"} and cena.tarefa(a)["status"] == "entregando"
    assert "confirmada" not in _entregas(cena).values(), "o conteúdo novo ainda não está na pasta"
    cena.passada()
    assert cena.vista() == {"Documentos/X.xlsx": b"C2"}
    assert (cena.tarefa(a)["status"], cena.tarefa(novo[0])["status"], cena.fila()) == ("concluido", "concluido", [])


@pytest.mark.parametrize("rota", ["", "nova"])
def test_falha_ao_perguntar_a_rota_nao_perde_o_resultado_da_coleta(cena, monkeypatch, rota):
    if rota:
        cena.rota("preparando", "nova")
    real, falhas = cena.amb.portal.entrega_rota, [1]

    def cai_uma_vez(*a):
        if falhas:
            falhas.pop()
            raise RuntimeError("POST /rest/v1/rpc/xml_entrega_rota -> 503")
        return real(*a)
    monkeypatch.setattr(cena.amb.portal, "entrega_rota", cai_uma_vez)
    t = cena.coletar(entrega=False, certidao=[("Certidão.pdf", b"%PDF-c")])
    cena.passada()
    assert (cena.tarefa(t)["status"], cena.tarefa(t)["detalhes"]["certidao"]["situacao"], cena.fila()) == ("concluido", "concluido", [])
    assert not cena.amb.drive.exists(), "sem rota, o documento segue pela cópia periódica, como antes"
    assert set(cena.vista()) == ({"Documentos/Certidão.pdf"} if rota else set())


def test_na_rota_nova_o_erro_de_divergencia_aponta_para_o_portal(cena):
    """O aviso na raiz da empresa só existe na entrega antiga."""
    texto = f"XMLs divergentes em 1 chave(s). {arquivos.ONDE_CONFERIR}"
    cena.rota("preparando", "nova")
    t = cena.coletar("erro", "erro", mensagem=texto, nfe_saida=[("a.zip", zipar(cena.nota(1)))])
    cena.passada()
    fim = cena.tarefa(t)
    assert fim["mensagem"] == fim["detalhes"]["nfe_saida"]["mensagem"] == f"XMLs divergentes em 1 chave(s). {arquivos.ONDE_CONFERIR_NO_PORTAL}"


# ------------------------------------------------------------------------------------------------ 7c: os monitores na mesma rotina de envio
@pytest.fixture
def com_monitor(cena):
    mes = cena.hoje()
    cena.mes = mes

    def baixar(n):
        """O monitor baixa a nota `n`, recebida pela empresa."""
        c, xml = chave(OUTRO, mes[2:4] + mes[5:7], numero=n), nfe(OUTRO, CNPJ, n, data=f"{mes}-01")
        cena.amb.sql(f"""insert into xml_nfe_notas(org_id,chave,cnpj,situacao,numero,serie,valor,encontrada_em,completa)
            values('{A}','{c}','{CNPJ}','autorizada','{n}','1',100,now(),true)""")
        motor.salvar_nota(cena.amb.raiz, ContextoArmazenamento("portal", A, "nfe_recebidas", "cnpj", CNPJ, "Padaria", "15", "Contábil"),
                          motor.ler_nota(xml), xml, pdf=False)
        return c, xml
    cena.baixar = baixar
    cena.amb.sql(f"""update xml_empresas set cnpj='{CNPJ}' where org_id='{A}'; set session_replication_role=replica;
        update organizacoes set drive_rotas='{{"sefaz_pb":"nova","nfe_recebidas":"nova"}}', drive_rotas_desde='{{"sefaz_pb":"{mes}-01T00:00:00Z","nfe_recebidas":"{mes}-01T00:00:00Z"}}'; set session_replication_role=origin""")
    cena.chave, cena.recebida = baixar(1)
    rotas_drive.gravar(cena.amb.raiz, ({A, f"{A}/nfe_recebidas"}, {A}))
    return cena


def test_a_nota_do_monitor_vai_na_mesma_passada_depois_do_que_foi_pedido(com_monitor):
    c, z = com_monitor, zipar(com_monitor.nota(2))
    c.coletar(nfe_saida=[("a.zip", z)])
    c.passada()
    assert c.vista() == {"a.zip": z, f"{c.chave}.xml": c.recebida}
    ordem = [nome for nome, _, _ in c.amb.inter.chamadas]
    assert ordem.index("xml_entrega_encerrar") < ordem.index("xml_monitor_meses")


def test_pedido_que_chega_no_meio_interrompe_o_monitor(com_monitor, monkeypatch):
    c = com_monitor
    original = publicador_monitor.EntregaMonitor._abrir
    monkeypatch.setattr(publicador_monitor.EntregaMonitor, "_abrir",
                        lambda self, *a: (c.coletar(nfe_saida=[("a.zip", b"PK")]), original(self, *a))[1])
    c.passada()
    assert not c.drive.arvore(), "chegou um pedido: o monitor espera"
    monkeypatch.setattr(publicador_monitor.EntregaMonitor, "_abrir", original)
    c.passada()
    assert f"{c.chave}.xml" in c.vista()


def test_sem_rota_de_monitor_nada_muda_e_o_defeito_dele_nao_para_a_entrega(com_monitor, monkeypatch, caplog):
    c = com_monitor
    monkeypatch.setattr(publicador_monitor.EntregaMonitor, "passada", lambda *a: 1 / 0)
    c.passada()
    assert "Notas dos monitores não entregues agora" in caplog.text and not c.drive.arvore()
    rotas_drive.gravar(c.amb.raiz, ({A}, {A}))
    caplog.clear()
    c.passada()
    assert not caplog.records and not c.drive.arvore()


def test_pedido_grande_que_ainda_nao_terminou_tem_a_vez_antes_do_monitor(com_monitor, monkeypatch):
    c = com_monitor
    c.coletar(nfe_saida=[("a.zip", zipar(c.nota(2)))])
    entregar = c.amb.publicador.pasta.entregar

    def continua(*a, **k):
        raise Pendente("ocupado", "A pasta tem muitos arquivos e continua na próxima passada.")
    monkeypatch.setattr(c.amb.publicador.pasta, "entregar", continua)
    original = publicador_monitor.EntregaMonitor.passada

    def demora(self, orgs):  # o que veio antes do monitor levou mais que a espera do pedido
        for nome, (falhas, _) in list(c.amb.publicador._espera.items()):
            c.amb.publicador._espera[nome] = falhas, 0.0
        original(self, orgs)
    monkeypatch.setattr(publicador_monitor.EntregaMonitor, "passada", demora)
    c.passada()
    assert not c.drive.arvore(), "a vez é do pedido que já começou"
    monkeypatch.setattr(publicador_monitor.EntregaMonitor, "passada", original)
    c.passada()
    assert set(c.vista()) == {f"{c.chave}.xml"}, "enquanto ele espera a vez dele, o monitor trabalha"
    monkeypatch.setattr(c.amb.publicador.pasta, "entregar", entregar)
    c.passada()
    assert set(c.vista()) == {"a.zip", f"{c.chave}.xml"}
    outra, _ = c.baixar(3)
    c.amb.publicador.monitor._ver_em.clear()  # passou o intervalo dele
    c.passada()
    assert set(c.vista()) == {"a.zip", f"{c.chave}.xml", f"{outra}.xml"}, "o pedido que já terminou não segura o monitor"


def test_pedido_em_pausa_nao_tem_a_vez_antes_do_monitor(com_monitor):
    c = com_monitor
    t = c.coletar(nfe_saida=[("a.zip", zipar(c.nota(2)))])
    caminho, = c.amb.publicador.registradas.glob("*.json")
    for aviso in (entrega_drive.OCUPADA, entrega_drive.PAUSADA):
        c.amb.publicador._adiar(caminho, t, aviso, c.amb.portal)
    c.amb.publicador._espera[caminho.name] = 0, 0.0  # a espera dele acabou durante a passada
    c.amb.publicador._monitores(c.amb.portal)
    assert set(c.vista()) == {f"{c.chave}.xml"}
