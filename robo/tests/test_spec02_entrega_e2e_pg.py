"""Spec 02 / D2 ponta a ponta, revisor B: o robô real (EntregaDrive e os métodos de Portal) contra o schema em
PostgreSQL real, por um intermediário HTTP mínimo (POST /rest/v1/rpc/<função> -> select função(...) via psql), e o
Drive numa pasta local (rclone, remoto alias). Sem portal fictício: as respostas são as das funções do banco.
Cenários: coleta concluída, suspensão no meio do lote, liberação, conflito no Drive e cancelamento.
Pulado sem /var/tmp/lvlab/pg17. Dados fictícios."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from armazenamento import ContextoArmazenamento, abrir_empresa, criar_subpasta_validada, pasta_da_competencia
from entrega_drive import EntregaDrive, assinatura

PG = Path("/var/tmp/lvlab/pg17/bin")
RCLONE = Path("/usr/bin/rclone")
SCHEMA = Path(__file__).resolve().parents[2] / "web" / "supabase" / "schema.sql"
pytestmark = pytest.mark.skipif(not ((PG / "postgres").is_file() and RCLONE.is_file()), reason="PostgreSQL de laboratório ou rclone ausente")
A = "00000000-0000-4000-8000-0000000000a1"
ADMIN = "00000000-0000-4000-8000-00000000ad01"


def _como_nobody(cmd):
    return subprocess.run(["setpriv", "--reuid=nobody", "--regid=nogroup", "--clear-groups", *cmd],
                          capture_output=True, text=True, timeout=120)


@pytest.fixture(scope="module")
def pg():
    base = Path(tempfile.mkdtemp(prefix="lve2e-", dir=os.environ.get("TMPDIR", "/tmp")))
    dados, sock = base / "dados", base / "sock"
    sock.mkdir()
    for p in (base, sock):
        shutil.chown(p, "nobody", "nogroup")
    assert _como_nobody([str(PG / "initdb"), "-D", str(dados), "-U", "lab", "-A", "trust"]).returncode == 0
    r = _como_nobody([str(PG / "pg_ctl"), "-D", str(dados), "-l", str(base / "log"), "-w", "start",
                      "-o", f"-k {sock} -c listen_addresses=''"])
    assert r.returncode == 0, r.stderr
    try:
        _psql(sock, "postgres", "create role anon; create role authenticated; create role service_role bypassrls;")
        yield sock
    finally:
        _como_nobody([str(PG / "pg_ctl"), "-D", str(dados), "-m", "immediate", "stop"])
        shutil.rmtree(base, ignore_errors=True)


def _psql(sock, banco, sql: str) -> str:
    r = subprocess.run([str(PG / "psql"), "-X", "-q", "-At", "-v", "ON_ERROR_STOP=1", "-h", str(sock), "-U", "lab", "-d", banco],
                       input=sql, capture_output=True, text=True, timeout=300)
    if r.returncode:
        raise RuntimeError(r.stderr[-1500:])
    return r.stdout.strip()


def _lit(v) -> str:
    if v is None:
        return "null"
    texto = json.dumps(v) if isinstance(v, (dict, list)) else str(v)
    return "'" + texto.replace("'", "''") + "'"


DE_LINHAS = ("xml_pastas_pendentes", "xml_atf_reservar_lote")  # funções que devolvem linhas


class Intermediario:
    """PostgREST mínimo: só RPC, argumentos nomeados, resposta to_json do resultado. `depois` roda SQL depois de uma
    chamada (para suspender o escritório no meio do lote)."""

    def __init__(self, sock, banco, papel: str = ""):
        como = f"set role {papel}; " if papel else ""  # sem papel, o dono do banco
        self.chamadas: list[tuple[str, dict, object]] = []
        self.depois: dict[str, str] = {}
        inter = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_POST(self):
                nome = self.path.rsplit("/", 1)[-1]
                args = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
                # o PostgREST converte a lista de textos no text[] da função
                lista = ", ".join(f"{k} => " + (f"array(select jsonb_array_elements_text({_lit(v)}))" if k == "p_servicos" else _lit(v)) for k, v in args.items())
                try:
                    saida = _psql(sock, banco, como + (f"select coalesce(json_agg(r), '[]') from public.{nome}({lista}) r" if nome in DE_LINHAS
                                  else f"select coalesce(to_json(public.{nome}({lista}))::text, 'null')"))
                    codigo, corpo = 200, saida.encode()
                except RuntimeError as erro:
                    codigo = 404 if "does not exist" in str(erro) else 400
                    corpo = json.dumps({"message": str(erro)}).encode()
                inter.chamadas.append((nome, args, json.loads(corpo) if codigo == 200 else codigo))
                if codigo == 200 and nome in inter.depois:
                    _psql(sock, banco, inter.depois.pop(nome))
                self.send_response(codigo)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(corpo)))
                self.end_headers()
                self.wfile.write(corpo)

        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.srv.server_address[1]}"


_n = [0]


@pytest.fixture
def amb(pg, tmp_path_factory, monkeypatch):
    import robo_xml
    _n[0] += 1
    banco = f"e2e_{_n[0]}"
    _psql(pg, "postgres", f"create database {banco}")
    _psql(pg, banco, f"""create schema auth; create table auth.users(id uuid primary key);
      create function auth.uid() returns uuid language sql stable as $$select '{ADMIN}'::uuid$$;
      {SCHEMA.read_text(encoding='utf-8')}
      insert into organizacoes(id,nome) values('{A}','Esc 1');
      insert into auth.users values('{ADMIN}');
      insert into perfis(id,org_id,nome,email,papel,ativo) values('{ADMIN}','{A}','Adm','adm@ficticio.test','admin',true)
        on conflict (id) do update set papel='admin', ativo=true;
      insert into xml_acessos(org_id,login,senha_cifrada) values('{A}','login1','v1:x');
      insert into xml_empresas(org_id,ie,cnpj,nome,acesso_id,tipos)
        select '{A}','160100003','11222333000181','Emp 1',id,array['nfe_saida'] from xml_acessos where org_id='{A}';""")
    base = tmp_path_factory.mktemp("e2e")
    raiz, drive = base / "arquivos", base / "drive"
    raiz.mkdir()
    drive.mkdir()
    conf = base / "rclone.conf"
    conf.write_text(f"[gdrive]\ntype = alias\nremote = {drive}\n", encoding="utf-8")
    monkeypatch.setenv("RCLONE_CONFIG", str(conf))
    for var in ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy", "ALL_PROXY", "all_proxy"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("NO_PROXY", "127.0.0.1")
    inter = Intermediario(pg, banco)

    class Amb:
        pass

    a = Amb()
    a.sql = lambda s: _psql(pg, banco, s)
    a.inter, a.raiz, a.drive = inter, raiz, drive / "pasta"
    a.portal = robo_xml.Portal(inter.url, "sb_ficticia", timeout=30)
    a.publicador = EntregaDrive(raiz, "gdrive:pasta")
    yield a
    inter.srv.shutdown()


def _agendar(amb, meses_atras: int):
    amb.sql(f"""select xml_agendar_periodo('{A}'::uuid, null, (date_trunc('month', now()) - interval '{meses_atras} month')::date,
      (date_trunc('month', now()) - interval '{meses_atras} month')::date, now(), 'sefaz', 'x',
      (select jsonb_agg(jsonb_build_object('id', id, 'tipos', array['nfe_saida'])) from xml_empresas where org_id='{A}'), null)""")


def _coleta(amb, meses_atras: int = 0, n: int = 1, levar: bool = True, conteudo: bytes = b"") -> tuple[dict, list[str]]:
    """Agenda, reserva pelo banco e registra os documentos como no fim da coleta."""
    _agendar(amb, meses_atras)
    linha = json.loads(amb.sql("select row_to_json(r)::text from xml_atf_reservar_lote('r1', '', 15) r"))
    tarefa = {k: linha[k] for k in ("id", "tentativa_id", "org_id", "ie", "cnpj", "tipos", "data_inicio", "data_fim")}
    ctx = ContextoArmazenamento("portal", A, "sefaz_pb", "ie", tarefa["ie"], "Padaria", "15", "Contábil")
    with abrir_empresa(amb.raiz, ctx) as empresa:
        pasta = criar_subpasta_validada(pasta_da_competencia(empresa, linha["data_inicio"][:7]), "NF-e Saida")
    rels = {}
    for i in range(n):
        arq = pasta / f"n{i}.xml"
        arq.write_bytes(conteudo or f"<nfe>{linha['data_inicio']} {i}</nfe>".encode())
        rels[arq.relative_to(amb.raiz).as_posix()] = assinatura(arq)
    campos = {"status": "concluido", "mensagem": "Coleta concluída.", "qtd_xml": n,
              "detalhes": {"nfe_saida": {"situacao": "concluido", "arquivos": n}}}
    amb.publicador.registrar(tarefa, campos, {"nfe_saida": rels})
    amb.campos = campos
    if levar:
        assert amb.publicador.levar_ao_banco(f"{tarefa['tentativa_id']}.json", amb.portal)
    return tarefa, list(rels)


def _passada(amb):
    amb.publicador._espera.clear()  # sem a espera crescente entre as passadas do teste
    amb.publicador.processar(amb.portal.atualizar_tarefa_reservada, motivo=amb.portal.motivo_recusa, banco=amb.portal)


def _status(amb, t):
    return amb.sql(f"select status from xml_tarefas where id='{t['id']}'")


def _estados(amb):
    return amb.sql("select string_agg(estado, ',' order by caminho) from xml_entregas")


def test_coleta_concluida_entrega_e_fecha(amb):
    t, [rel] = _coleta(amb)
    assert _status(amb, t) == "entregando"
    _passada(amb)
    assert (amb.drive / rel).read_bytes() == (amb.raiz / rel).read_bytes()
    assert (_status(amb, t), _estados(amb)) == ("concluido", "confirmada")
    assert not list((amb.raiz / "_diagnostico" / "entregas-v2").glob("*.json"))
    nomes = [c[0] for c in amb.inter.chamadas]
    assert {"xml_entrega_registrar", "xml_entrega_autorizar", "xml_entrega_confirmar"} <= set(nomes), nomes


def test_suspensao_no_meio_do_lote_e_liberacao(amb):
    t, rels = _coleta(amb, n=2)
    _agendar(amb, 1)
    em_coleta = json.loads(amb.sql("select row_to_json(r)::text from xml_atf_reservar_lote('r1', '', 1) r"))
    _agendar(amb, 2)
    assert amb.sql("select count(*) from xml_tarefas where status='pendente'") == "1"
    amb.inter.depois["xml_entrega_confirmar"] = f"update organizacoes set ativo=false where id='{A}'"
    _passada(amb)
    enviados = [r for r in rels if (amb.drive / r).is_file()]
    assert len(enviados) == 1, enviados
    assert ("xml_entrega_autorizar", False) in [(c[0], c[2]) for c in amb.inter.chamadas], "o banco recusou o segundo"
    assert _status(amb, t) == "entregando"
    st = (amb.drive / enviados[0]).stat()
    _passada(amb)  # ainda suspenso: nada sai
    assert len([r for r in rels if (amb.drive / r).is_file()]) == 1
    amb.sql(f"update organizacoes set ativo=true where id='{A}'")
    _passada(amb)
    # PO-78-38: a coleta em andamento e a que estava na fila foram canceladas; liberado, só um pedido novo coleta de novo
    assert amb.sql("select count(*) from xml_tarefas where status='cancelado'") == "2" and _status(amb, em_coleta) == "cancelado"
    assert amb.sql("select count(*) from xml_atf_reservar_lote('r1', '', 15)") == "0"
    assert all((amb.drive / r).is_file() for r in rels)
    assert (amb.drive / enviados[0]).stat().st_mtime_ns == st.st_mtime_ns, "o primeiro foi enviado de novo"
    assert (_status(amb, t), _estados(amb)) == ("concluido", "confirmada,confirmada")


def test_conflito_no_drive_nao_sobrescreve_nem_conclui_e_a_coleta_seguinte_segue(amb):
    t, [rel] = _coleta(amb, meses_atras=1)
    (amb.drive / rel).parent.mkdir(parents=True)
    (amb.drive / rel).write_bytes(b"<nfe>outro conteudo</nfe>")
    _passada(amb)
    assert (amb.drive / rel).read_bytes() == b"<nfe>outro conteudo</nfe>"
    assert (_status(amb, t), _estados(amb)) == ("entregando", "conflito")
    t2, _ = _coleta(amb, meses_atras=0)  # a outra competência não espera o conflito
    assert _status(amb, t2) == "entregando"


def test_cancelamento_em_entregando_nada_sai(amb):
    t, [rel] = _coleta(amb)
    ag = amb.sql(f"select agendamento_id from xml_tarefas where id='{t['id']}'")
    assert amb.sql(f"select xml_cancelar_agendamento('{ag}')") == "1"
    _passada(amb)
    assert not (amb.drive / rel).exists()
    assert (_status(amb, t), _estados(amb)) == ("cancelado", "cancelada")
    assert not list((amb.raiz / "_diagnostico" / "entregas-v2").glob("*.json")), "o pedido cancelado sai da fila"
    _passada(amb)
    assert not (amb.drive / rel).exists()


def test_registro_com_resposta_perdida_e_escritorio_suspenso_depois_entrega_na_liberacao(amb):
    t, [rel] = _coleta(amb, levar=False)
    lista = [{"servico": "nfe_saida", "caminho": rel, "md5": assinatura(amb.raiz / rel), "tamanho": (amb.raiz / rel).stat().st_size}]
    assert amb.portal.entrega_registrar(t, amb.campos, lista) is True  # o banco gravou; a resposta "se perdeu"
    amb.sql(f"update organizacoes set ativo=false where id='{A}'")
    _passada(amb)  # o robô repete o registro com o escritório suspenso
    assert not (amb.drive / rel).exists()
    assert list((amb.raiz / "_diagnostico" / "entregas-v2").glob("*.json")), "o pedido segue registrado, esperando"
    assert _status(amb, t) == "entregando"
    amb.sql(f"update organizacoes set ativo=true where id='{A}'")
    _passada(amb)
    assert (amb.drive / rel).read_bytes() == (amb.raiz / rel).read_bytes()
    assert (_status(amb, t), _estados(amb)) == ("concluido", "confirmada")


def test_observacao_separa_cancelado_e_derivado_sem_registro_sem_publicar(amb):
    from observar_entregas import observar

    t, [rel] = _coleta(amb)
    ag = amb.sql(f"select agendamento_id from xml_tarefas where id='{t['id']}'")
    assert amb.sql(f"select xml_cancelar_agendamento('{ag}')") == "1"
    _passada(amb)
    derivado = (amb.raiz / rel).with_suffix(".pdf")
    derivado.write_bytes(b"%PDF-1.4")
    registros = json.loads(amb.sql("select json_agg(e)::text from xml_entregas e"))
    resultado = observar(amb.raiz, A, registros)
    assert resultado["cancelados_em_disco"] == [rel]
    assert derivado.relative_to(amb.raiz).as_posix() in resultado["sem_registro"]
    assert not (amb.drive / rel).exists() and not (amb.drive / rel).with_suffix(".pdf").exists()
