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
    assert "mudou | nfse | 11/2026" in saida and "10/2026" not in saida
    assert banco.tudo() == antes
    assert banco.sql("select has_function_privilege('anon', oid, 'execute') from pg_proc where proname='xml_nfe_concluir'") == "f"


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


@pytest.mark.parametrize("defeito", ["cortada", "de outra coisa", "vazia"])
def test_copia_ruim_e_recusada_antes_de_mexer(banco, defeito):
    copia = banco.copiar()
    antes = banco.tudo()
    copia.write_bytes({"cortada": copia.read_bytes()[:-4000], "de outra coisa": b"PK outro arquivo", "vazia": b""}[defeito])
    codigo, saida = banco.rodar("voltar", copia)
    assert codigo == 1 and "ERRO" in saida, saida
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
