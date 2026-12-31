"""PO-78-39 e 40 pela fila real: agendamento no PostgreSQL, _uma_nfse, Portal Nacional simulado e o que fica no banco e na pasta.
Percurso escrito pelo revisor B na validação da etapa 7a. As consultas REST são traduzidas para SQL aqui; o PostgREST não roda."""
import json
import re
from pathlib import Path

import pytest

import cripto
import nfse
import robo_xml
from test_nfse import C1, C2, C3, DONO, PortalFalso, _pfx, chaves  # noqa: F401
from test_spec02_entrega_pg_real import A, _banco, _psql, pg, pytestmark  # noqa: F401
from test_spec03_nfse_refeito import evento, nota

LOTE = ("xml_nfse_reservar_lote", "xml_pastas_pendentes")


class Resp:
    def __init__(self, codigo, corpo):
        self.status_code, self.text = codigo, corpo

    def json(self):
        return json.loads(self.text)


def _lit(v):
    if v is None:
        return "null"
    t = json.dumps(v) if isinstance(v, (dict, list)) else str(v)
    return "'" + t.replace("'", "''") + "'"


@pytest.fixture
def lab(pg, chaves, tmp_path, monkeypatch):  # noqa: F811
    banco = _banco(pg, 0)
    _, publica = chaves
    pfx = _pfx(f"LOTIVISSE LTDA:{DONO}", "1234")
    _psql(pg, banco, "grant usage on schema public to service_role; grant all on all tables in schema public to service_role;")  # como no Supabase
    _psql(pg, banco, f"""create or replace function public.sou_admin() returns boolean language sql stable as 'select true';
      insert into xml_nfse_empresas(org_id,cnpj,nome,tipos) values('{A}','{DONO}','Prestadora Ficticia',
        '{{nfse_emitidas,nfse_recebidas,nfse_retencoes}}');
      insert into xml_nfse_certificados(org_id,cnpj,pfx_cifrado,senha_cifrada) values('{A}','{DONO}',
        {_lit(cripto.cifrar_arquivo(pfx, publica))},{_lit(cripto.cifrar('1234', publica))});""")
    estado = {"docs": [], "recusar": False, "rpcs": []}
    monkeypatch.setattr(nfse.ClienteADN.__init__, "__defaults__", ("", nfse.ADN, 0, lambda s: None))
    monkeypatch.setattr(nfse, "sessao_com_certificado", lambda _: PortalFalso(estado["docs"]))

    def requisicao(metodo, url, **kw):
        caminho = url.split("/rest/v1/", 1)[1]
        if metodo == "GET":
            p = kw["params"]
            if caminho == "xml_tarefas":
                sql = f"select coalesce(json_agg(json_build_object('org_id',org_id,'ie',ie)),'[]') from xml_tarefas where id='{p['id'][3:]}'"
            elif caminho == "xml_agendamentos":
                assert (p["org_id"], p["origem"], p["xml_tarefas.ie"], p["xml_tarefas.status"]) == (
                    f"eq.{A}", "eq.nfse", f"eq.{DONO}", "in.(concluido,sem_notas,entregando)")
                campos = ",".join(f"'{s}',t.detalhes->'{s}'->'sem_notas'" for s in re.findall(r"(\w+):detalhes->\1->sem_notas", p["select"]))
                sql = (f"select coalesce(json_agg(json_build_object('competencia',a.competencia,'xml_tarefas',json_build_array(json_build_object("
                       f"'iniciado_em',t.iniciado_em,'tipos',t.tipos,{campos})))),'[]') from xml_agendamentos a join xml_tarefas t "
                       f"on t.agendamento_id=a.id where a.org_id='{A}' and a.origem='nfse' and t.ie='{DONO}' and t.status in ('concluido','sem_notas','entregando')")
            elif "and" not in p:
                sql = (f"select coalesce(json_agg(json_build_object('competencia',competencia,'valor',valor,'quantidade',quantidade)),'[]') "
                       f"from xml_mei_nfse_meses where org_id='{p['org_id'][3:]}' and cnpj='{p['cnpj'][3:]}'")
            else:
                a, b = re.fullmatch(r"\(competencia\.gte\.(.+),competencia\.lte\.(.+)\)", p["and"]).groups()
                sql = (f"select coalesce(json_agg(json_build_object('competencia',competencia)),'[]') from xml_mei_nfse_meses "
                       f"where org_id='{p['org_id'][3:]}' and cnpj='{p['cnpj'][3:]}' and competencia between '{a}' and '{b}'")
            return Resp(200, _psql(pg, banco, "set role service_role; " + sql))
        nome = caminho[4:]
        args = kw.get("json") or {}
        estado["rpcs"].append(nome)
        if estado["recusar"] and nome == "xml_atualizar_tarefa_reservada" and "status" in args.get("p_campos", {}):
            _psql(pg, banco, f"update xml_tarefas set tentativa_id=gen_random_uuid() where id='{args['p_tarefa']}'")  # outra tentativa
        lista = ", ".join(f"{k} => {_lit(v)}" for k, v in args.items())
        sql = (f"select coalesce(json_agg(r),'[]') from public.{nome}({lista}) r" if nome in LOTE
               else f"select coalesce(to_json(public.{nome}({lista}))::text,'null')")
        try:
            return Resp(200, _psql(pg, banco, "set role service_role; " + sql))
        except (RuntimeError, AssertionError) as erro:
            return Resp(400, json.dumps({"message": str(erro)}))

    monkeypatch.setattr(robo_xml.requests, "request", requisicao)
    robo = robo_xml.Robo.__new__(robo_xml.Robo)
    robo.cfg = {"pastas": {"destino": str(tmp_path / "destino")}}
    robo.privada, robo.em_curso = chaves[0], {}
    robo.portal = robo_xml.Portal("http://lab.invalid", "falsa")
    robo.portal.avisar_mei = lambda *a, **k: {}

    class L:
        sql = staticmethod(lambda q: _psql(pg, banco, q))
        raiz = Path(robo.cfg["pastas"]["destino"])
        fila = robo

        def pedir(self, mes, docs, recusar=False, agendar=True):
            estado.update(docs=docs, recusar=recusar)
            if agendar:
                _psql(pg, banco, f"""select xml_agendar_pedido('{A}', null, '{mes}-01', '{mes}-01', now(), 'nfse', 'x',
              (select jsonb_agg(jsonb_build_object('id', id, 'tipos', tipos)) from xml_nfse_empresas), null, true)""")
            lote = robo.portal.pegar_lote_nfse("r1", 5)
            assert len(lote) == 1, lote
            robo._uma_nfse(lote[0])
            return json.loads(_psql(pg, banco, f"""select row_to_json(x) from (select t.id, t.org_id, t.agendamento_id, t.ie, t.nome,
              t.status, t.mensagem, t.tipos, t.criado_em, t.concluido_em, t.detalhes from xml_tarefas t
              join xml_agendamentos a on a.id=t.agendamento_id where a.competencia='{mes}-01' order by t.criado_em desc limit 1) x"""))

        def mei(self):
            return _psql(pg, banco, "select string_agg(competencia||'='||valor||'/'||quantidade, ' ' order by competencia) from xml_mei_nfse_meses")

        def lote(self, mes):
            arq = list(self.raiz.rglob(f"{mes[5:]}{mes[:4]}/NFS-e Emitidas {mes[5:]}{mes[:4]}.xml"))
            return re.findall(r'Id="NFS(\d{50})"', arq[0].read_text(encoding="utf-8")) if arq else None

        def aviso(self, mes):
            arq = list(self.raiz.rglob(f"{mes[5:]}{mes[:4]}/Aviso do Sistema.txt"))
            return arq[0].read_text(encoding="utf-8") if arq else ""

        def pendente(self):
            ind = next(self.raiz.rglob("_cache/**/indice.json"))
            return json.loads(ind.read_text(encoding="utf-8")).get("refeitos")

    return L()


def test_cancelamento_com_o_resultado_recusado_e_depois_aceito(lab):
    r = lab.pedir("2026-09", [nota(1, C1, "1", 1000.0), nota(2, C2, "2", 300.0)])
    assert r["status"] == "concluido" and lab.lote("2026-09") == [C1, C2] and lab.mei() == "2026-09-01=1300.00/2"

    r = lab.pedir("2026-10", [evento(3, C1)], recusar=True)
    assert r["status"] == "processando" and lab.mei() == "2026-09-01=1300.00/2" and lab.lote("2026-09") == [C2]
    assert lab.pendente() == {"2026-09": {"sairam": [C1], "entraram": []}} and "saiu a nota 1, cancelada" in lab.aviso("2026-09")

    lab.sql("update xml_tarefas set reserva_ate=now()-interval '1 minute' where status='processando'")
    r = lab.pedir("2026-10", [], agendar=False)
    mensagem = r["detalhes"]["nfse_emitidas"]["mensagem"]
    assert r["status"] == "sem_notas" and "refez 09/2026" in mensagem and "saiu 1 nota" in mensagem
    assert r["detalhes"]["nfse_refeitos"] == {"meses": [{"competencia": "2026-09", "sairam": 1, "entraram": 0}]}
    assert lab.mei() == "2026-09-01=300.00/1 2026-10-01=0.00/0" and lab.pendente() == {}

    r = lab.pedir("2026-11", [])
    assert "nfse_refeitos" not in r["detalhes"] and "refeitos" not in r["detalhes"]["mei_nfse"]
    assert lab.mei().startswith("2026-09-01=300.00/1") and lab.aviso("2026-09").count("saiu a nota 1") == 1


def test_mes_que_saiu_sem_notas_antes_da_atualizacao_recebe_a_atrasada(lab):
    """O índice do servidor nada sabe do pedido antigo: quem sabe é o banco."""
    assert lab.pedir("2026-09", [])["status"] == "sem_notas"
    r = lab.pedir("2026-10", [nota(1, C3, "3", 500.0)])
    assert lab.lote("2026-09") == [C3] and "entrou a nota 3" in lab.aviso("2026-09")
    assert r["detalhes"]["nfse_refeitos"]["meses"] == [{"competencia": "2026-09", "sairam": 0, "entraram": 1}]
    assert lab.mei() == "2026-09-01=500.00/1 2026-10-01=0.00/0"
