"""Spec 06, R60: servidor/banco.sh guarda o banco e o devolve igual, com as permissões, ou não muda nada. PostgreSQL real. Dados fictícios."""
from __future__ import annotations

import os
import subprocess
import time
from pathlib import Path

import pytest

from test_spec02_entrega_e2e_pg import PG, SCHEMA, _psql, pg, pytestmark  # noqa: F401

SCRIPT = Path(__file__).resolve().parents[2] / "servidor" / "banco.sh"
A = "00000000-0000-4000-8000-0000000000a1"
PAPEIS = "anon, authenticated, service_role"


@pytest.fixture
def banco(pg, tmp_path):  # noqa: F811
    """Como no Supabase: o dono não é superusuário, a extensão fica fora do public e o esquema dá tudo a todos por padrão."""
    if _psql(pg, "postgres", "select count(*) from pg_roles where rolname='postgres'") == "0":
        _psql(pg, "postgres", f"create role postgres login createrole bypassrls; grant {PAPEIS} to postgres;")
    nome = f"volta_{time.time_ns()}"
    _psql(pg, "postgres", f"create database {nome} owner postgres")
    padrao = "".join(f"alter default privileges in schema public grant all on {t} to {PAPEIS};" for t in ("tables", "functions", "sequences"))
    _psql(pg, nome, f"""create schema auth; create schema extensions; create extension pgcrypto schema extensions; create table auth.users(id uuid primary key);
      create function auth.uid() returns uuid language sql stable as $$select null::uuid$$; grant usage on schema auth, extensions to postgres, {PAPEIS};
      grant all on auth.users to postgres; alter schema public owner to postgres; {padrao}
      set role postgres; set search_path = public, extensions; {padrao} grant usage on schema public to {PAPEIS};
      {SCHEMA.read_text(encoding='utf-8')}
      insert into organizacoes(id,nome) values('{A}','Esc 1'); insert into xml_agendamentos(org_id,competencia,criado_em) values('{A}','2026-10-01',now()-interval '1 day');""")
    ambiente = {**os.environ, "PATH": f"{PG}:{os.environ['PATH']}", "PGHOST": str(pg), "PGUSER": "postgres", "PGDATABASE": nome, "PGOPTIONS": "",
                "BANCO_PASTA": str(tmp_path / "copias"), "BANCO_CONFIRMADO": "1", "BANCO_ESPERA": "1s"}

    class Banco:
        pasta = tmp_path / "copias"
        env = ambiente

        def rodar(self, *args):
            r = subprocess.run(["bash", str(SCRIPT), *map(str, args)], env=ambiente, capture_output=True, text=True, timeout=120)
            return r.returncode, r.stdout + r.stderr

        def copiar(self):
            codigo, saida = self.rodar("copiar")
            assert codigo == 0, saida
            [arquivo] = self.pasta.iterdir()
            return arquivo

        def tudo(self):
            r = subprocess.run([str(PG / "pg_dump"), "--schema=public"], env=ambiente, capture_output=True, text=True, timeout=120)
            assert r.returncode == 0, r.stderr
            # ao recriar uma regra, o PostgreSQL tira parênteses redundantes de "(a e b) e (c e d)": só nas linhas CHECK, eles não contam
            return sorted(li.replace("(", "").replace(")", "") if li.lstrip().startswith("CONSTRAINT") and " CHECK " in li else li
                          for li in r.stdout.splitlines() if li.strip() and not li.startswith(("--", "\\restrict", "\\unrestrict")))
    b = Banco()
    b.sql = lambda s: _psql(pg, nome, "set role postgres; set search_path = public, extensions; " + s)
    b.dono = lambda s: _psql(pg, nome, s)
    b.preso = lambda: subprocess.Popen([str(PG / "psql"), "-X", "-c", "begin; lock table xml_empresas in access share mode; select pg_sleep(20)"],
                                       env=ambiente, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return b


def _atualizar(b):
    """O que uma atualização e o uso dela mudam: objetos novos, trocados e retirados, e dados."""
    b.sql(f"""create table nova_da_v1(id int); create type tipo_da_v1 as enum ('a'); create function funcao_da_v1() returns int language sql as 'select 1';
      drop function xml_nfe_concluir; alter table organizacoes add column da_v1 text; update organizacoes set nome='mudou';
      grant execute on function xml_rotas_faltando() to anon; insert into xml_agendamentos(org_id,competencia,origem) values('{A}','2026-11-01','nfse');""")


def test_volta_igual_com_dados_e_permissoes_e_diz_o_que_se_perde(banco):
    antes = banco.tudo()
    copia = banco.copiar()
    assert copia.stat().st_mode & 0o077 == 0, "a cópia tem dados fiscais e senhas cifradas: só o dono lê"
    _atualizar(banco)
    assert banco.tudo() != antes
    codigo, saida = banco.rodar("voltar", copia)
    assert codigo == 0, saida
    assert "mudou | pedido nfse 11/2026" in saida and "10/2026" not in saida and "ANTES de religar" not in saida
    assert banco.tudo() == antes
    assert banco.sql("select has_function_privilege('anon', oid, 'execute') from pg_proc where proname='xml_nfe_concluir'") == "f"
    assert len(list(banco.pasta.glob("antes-da-volta-*.copia"))) == 1, "o que se perdeu precisa ter ficado guardado"


def test_falha_no_meio_nao_muda_nada(banco):
    copia = banco.copiar()
    _atualizar(banco)
    v1 = banco.tudo()
    preso = banco.preso()
    try:
        limite = time.monotonic() + 10
        while banco.sql("select count(*) from pg_locks where relation='xml_empresas'::regclass") == "0" and time.monotonic() < limite:
            time.sleep(0.1)
        codigo, saida = banco.rodar("voltar", copia)
    finally:
        preso.kill()
        preso.wait()
    assert codigo == 1 and "continua como estava" in saida, saida
    assert banco.tudo() == v1


def test_falha_no_fim_depois_de_recriar_as_tabelas_nao_muda_nada(banco):
    """Aqui o que havia já foi apagado e as tabelas da cópia já voltaram: falta só a função que as regras de acesso usam."""
    copia = banco.copiar()
    _atualizar(banco)
    banco.dono("drop function auth.uid() cascade")
    v1 = banco.tudo()
    codigo, saida = banco.rodar("voltar", copia)
    assert codigo == 1 and "auth.uid() does not exist" in saida and "continua como estava" in saida, saida
    assert banco.tudo() == v1


def test_contas_e_suspensoes_mudadas_depois_da_copia(banco):
    """Conta apagada não impede a volta. O que a volta desfaz em suspensão e acesso é dito, para refazer antes de religar o robô."""
    u = {n: f"00000000-0000-4000-8000-0000000000b{i}" for i, n in enumerate(("apagada", "desligada", "rebaixada", "nova"))}
    banco.sql("".join(f"insert into auth.users(id) values('{u[n]}'); insert into perfis(id,org_id,email,papel) values('{u[n]}','{A}','{n}@x','gestor');"
                      for n in ("apagada", "desligada", "rebaixada"))
              + f"update xml_agendamentos set criado_por='{u['apagada']}'; insert into organizacoes(id,nome,ativo) values('{A[:-1]}2','Esc 2',false);")
    copia = banco.copiar()
    banco.sql(f"""delete from auth.users where id='{u['apagada']}'; update organizacoes set ativo = not ativo;
      update perfis set ativo=false where id='{u['desligada']}'; update perfis set papel='usuario' where id='{u['rebaixada']}';
      insert into auth.users(id) values('{u['nova']}'); insert into perfis(id,org_id,email) values('{u['nova']}','{A}','nova@x');""")
    codigo, saida = banco.rodar("voltar", copia)
    assert codigo == 0, saida
    refazer = saida.split("ANTES de religar o robô, refaça no portal:\n")[1].splitlines()
    assert [li.strip() for li in refazer] == [
        "escritório Esc 1: SUSPENDA de novo", "escritório Esc 2: reative", "usuário desligada@x: DESATIVE de novo",
        "usuário nova@x: criado depois da cópia. Apague a conta em Supabase > Authentication e cadastre de novo",
        "usuário rebaixada@x: volte o papel para usuario"]
    assert banco.sql("select string_agg(email, ',' order by email) from perfis") == "desligada@x,rebaixada@x"
    assert banco.sql("select count(*) from xml_agendamentos where criado_por is null") == "1"
    assert banco.sql("select bool_and(convalidated) from pg_constraint where confrelid='auth.users'::regclass") == "t"


def test_a_v1_volta_pela_copia_de_seguranca_mesmo_com_conta_apagada_no_intervalo(banco):
    """As chaves da V1 para as contas não existem no banco da versão anterior: elas são lidas da cópia."""
    dono = "00000000-0000-4000-8000-0000000000c1"
    copia = banco.copiar()
    banco.sql(f"""insert into auth.users(id) values('{dono}'); insert into perfis(id,org_id,email) values('{dono}','{A}','dono@x');
      create table so_da_v1(id int, pedida_por uuid references perfis(id) on delete set null); insert into so_da_v1 values(1,'{dono}');""")
    v1 = banco.tudo()
    assert banco.rodar("voltar", copia)[0] == 0 and banco.sql("select to_regclass('so_da_v1') is null") == "t"
    banco.sql(f"delete from auth.users where id='{dono}'")
    [seguranca] = banco.pasta.glob("antes-da-volta-*.copia")
    codigo, saida = banco.rodar("voltar", seguranca)
    assert codigo == 0 and "já é da V1" in saida, saida
    assert banco.sql("select id || coalesce(pedida_por::text, ' sem dono') from so_da_v1") == "1 sem dono"
    assert [li for li in v1 if dono not in li] == [li for li in banco.tudo() if li != "1\t\\N"]


def test_visao_e_tabela_que_dependem_de_contas_nao_impedem_a_volta(banco):
    """Uma visão some junto com a tabela dela; uma tabela com nome anterior a `perfis` só se limpa depois dele."""
    dono = "00000000-0000-4000-8000-0000000000d1"
    banco.sql(f"""insert into auth.users(id) values('{dono}'); insert into perfis(id,org_id,email) values('{dono}','{A}','dono@x');
      create table a_do_perfil(id int, dono uuid not null references perfis(id) on delete cascade); insert into a_do_perfil values(1,'{dono}');
      create view a_visao as select id from xml_agendamentos; create view z_visao as select id from a_visao;""")
    copia = banco.copiar()
    antes = banco.tudo()
    assert banco.rodar("voltar", copia)[0] == 0 and banco.tudo() == antes
    banco.sql(f"delete from auth.users where id='{dono}'")
    codigo, saida = banco.rodar("voltar", copia)
    assert codigo == 0, saida
    assert banco.sql("select count(*) from a_do_perfil") == "0" and banco.sql("select count(*) from z_visao") != ""


def test_gatilho_de_evento_do_supabase_continua(banco):
    banco.dono("""create function public.ligar_rls() returns event_trigger language plpgsql as 'begin end';
      create event trigger ensure_rls on ddl_command_end execute function public.ligar_rls();""")
    copia = banco.copiar()
    _atualizar(banco)
    codigo, saida = banco.rodar("voltar", copia)
    assert codigo == 0, saida
    assert banco.sql("select count(*) from pg_event_trigger where evtname='ensure_rls'") == "1"


def test_copia_cortada_pelo_disco_cheio_nao_e_guardada(banco, tmp_path):
    """O pg_dump já saiu com código 0 deixando o arquivo sem o fim."""
    falso = tmp_path / "outro" / "pg_dump"
    falso.parent.mkdir()
    falso.write_text(f"""#!/bin/sh
{PG}/pg_dump "$@" || exit 1
for a in "$@"; do case "$a" in --file=*) truncate -s -300 "${{a#--file=}}";; esac; done
""")
    falso.chmod(0o755)
    banco.env["PATH"] = f"{falso.parent}:{banco.env['PATH']}"
    codigo, saida = banco.rodar("copiar")
    assert codigo == 1 and "incompleta" in saida and not list(banco.pasta.iterdir()), saida


@pytest.mark.parametrize("defeito", ["cortada", "de outra coisa", "de outro banco", "vazia"])
def test_copia_ruim_e_recusada_antes_de_mexer(banco, defeito):
    copia = banco.copiar()
    antes = banco.tudo()
    outro = subprocess.run([str(PG / "pg_dump"), "--format=custom", "--schema=auth"], env=banco.env, capture_output=True, timeout=60).stdout
    copia.write_bytes({"cortada": copia.read_bytes()[:-300], "de outra coisa": b"PK outro arquivo", "de outro banco": outro, "vazia": b""}[defeito])
    codigo, saida = banco.rodar("voltar", copia)
    motivo = "não achei a cópia" if defeito == "vazia" else "não abre ou não é do portal" if defeito != "cortada" else "cópia"
    assert codigo == 1 and "ERRO" in saida and motivo in saida, saida
    assert banco.tudo() == antes


def test_com_escritorio_na_entrega_nova_nao_volta(banco):
    copia = banco.copiar()
    banco.sql("update organizacoes set drive_rotas='{\"sefaz_pb\":\"preparando\"}'")
    antes = banco.tudo()
    codigo, saida = banco.rodar("voltar", copia)
    assert codigo == 1 and "entrega nova" in saida and banco.tudo() == antes


def test_outro_banco_ou_uso_errado_e_recusado(banco):
    copia = banco.copiar()
    banco.sql("drop table xml_tarefas cascade")
    for args in (("copiar",), ("voltar", copia)):
        codigo, saida = banco.rodar(*args)
        assert codigo == 1 and "não é o banco do portal" in saida
    for args in ((), ("voltar",), ("apagar",)):
        assert banco.rodar(*args)[0] == 1
    assert len(list(banco.pasta.iterdir())) == 1, "sobrou cópia pela metade"


def test_programa_de_outra_versao_e_recusado(banco, tmp_path):
    falso = tmp_path / "outro" / "pg_dump"
    falso.parent.mkdir()
    falso.write_text("#!/bin/sh\necho 'pg_dump (PostgreSQL) 12.4'\n")
    falso.chmod(0o755)
    banco.env["PATH"] = f"{falso.parent}:{banco.env['PATH']}"
    codigo, saida = banco.rodar("copiar")
    assert codigo == 1 and "é o 12. Instale o postgresql-client-" in saida and not banco.pasta.exists()
