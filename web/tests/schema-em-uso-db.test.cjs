// Ativação da V1: rodar o schema.sql inteiro num banco em uso parava no meio e deixava a entrega de todos na versão antiga. Dados fictícios.
const { test, before, after, beforeEach } = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const { PGlite } = require("@electric-sql/pglite");
const { pgcrypto } = require("@electric-sql/pglite/contrib/pgcrypto");

const A = "00000000-0000-4000-8000-0000000000a1", SCHEMA = fs.readFileSync(require.resolve("../supabase/schema.sql"), "utf8");
let db;
before(async () => {
  db = new PGlite({ extensions: { pgcrypto } });
  await db.exec(`create schema auth; create table auth.users(id uuid primary key); create role anon; create role authenticated;
    create role service_role bypassrls; create function auth.uid() returns uuid language sql stable as $$select null::uuid$$;`);
  await db.exec(SCHEMA);
});
after(() => db.close());
beforeEach(() => db.exec(`delete from organizacoes; insert into organizacoes(id,nome) values('${A}','A')`));

const funcoes = async () => (await db.query("select md5(string_agg(oid::regprocedure::text||prosrc, '|' order by oid::regprocedure::text)) m from pg_proc where pronamespace='public'::regnamespace")).rows[0].m;
const deNovo = async () => { try { await db.exec(SCHEMA); return ""; } catch (e) { await db.exec("rollback").catch(() => {}); return e.message; } };
const rotas = async (...passos) => { for (const p of passos) await db.query("update organizacoes set drive_rotas=$1", [JSON.stringify(p)]); };

const suspender = () => db.exec("update organizacoes set ativo=false");

for (const [nome, passos, suspenso] of [
  ["ATF em preparo", [{ sefaz_pb: "preparando" }]],
  ["NFS-e", [{ sefaz_pb: "preparando" }, { sefaz_pb: "nova", nfse_nacional: "preparando" }]],
  ["monitor", [{ sefaz_pb: "preparando" }, { sefaz_pb: "nova", nfce_monitor: "preparando" }]],
  ["só a NFS-e, sem ATF", [{ nfse_nacional: "preparando" }]],
  ["escritório suspenso", [{ sefaz_pb: "preparando" }, { sefaz_pb: "nova", nfse_nacional: "preparando" }], true],
]) test(`com rota ligada (${nome}), o schema inteiro é recusado e nada muda`, async () => {
  await rotas(...passos);
  if (suspenso) await suspender();
  const antes = await funcoes();
  assert.match(await deNovo(), /entrega nova.*só as migrações novas.*Nada foi alterado/s);
  assert.equal(await funcoes(), antes);
});

for (const suspenso of [false, true]) test(`com pedido em entrega${suspenso ? " de escritório suspenso" : ""}, o schema inteiro é recusado e nada muda`, async () => {
  if (suspenso) await suspender();
  await db.exec(`with a as (insert into xml_agendamentos(org_id,competencia) values('${A}','2026-11-01') returning id)
    insert into xml_tarefas(agendamento_id,org_id,ie,tipos,status) select id,'${A}','160100003',array['nfe_entrada'],'entregando' from a`);
  const antes = await funcoes();
  assert.match(await deNovo(), /pedido.*entrega.*Nada foi alterado/s);
  assert.equal(await funcoes(), antes);
});

test("sem rota nem pedido em entrega, pode ser repetido, e o banco fica igual", async () => {
  const antes = await funcoes();
  assert.equal(await deNovo(), "");
  assert.equal(await funcoes(), antes);
});
