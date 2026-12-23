// Spec 03 (02-F): a migração da rota do Drive roda de novo sem mudar nada, e só a LotiVisse, no banco, muda a rota.
const { test } = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const { PGlite } = require("@electric-sql/pglite");
const { pgcrypto } = require("@electric-sql/pglite/contrib/pgcrypto");

test("rota do Drive: migração repetida preserva a rota; usuário do escritório não a altera", async () => {
  const db = new PGlite({ extensions: { pgcrypto } });
  try {
    const org = "00000000-0000-4000-8000-000000000001", ana = "00000000-0000-4000-8000-0000000000aa";
    await db.exec(`create schema auth; create table auth.users(id uuid primary key);
      create role anon; create role authenticated; create role service_role bypassrls;
      create function auth.uid() returns uuid language sql stable as $$select '${ana}'::uuid$$;`);
    await db.exec(fs.readFileSync(require.resolve("../supabase/schema.sql"), "utf8"));
    await db.exec(`insert into auth.users values('${ana}'); insert into organizacoes(id,nome) values('${org}','A');
      insert into perfis(id,org_id,papel) values('${ana}','${org}','gestor') on conflict (id) do update set org_id=excluded.org_id, papel=excluded.papel;
      update organizacoes set drive_rotas='{"sefaz_pb":"preparando"}'; update organizacoes set drive_rotas='{"sefaz_pb":"nova"}';`);
    const rota = async () => (await db.query("select drive_rotas r from organizacoes")).rows[0].r;
    const migracao = fs.readFileSync(require.resolve("../supabase/migrations/20261224160000_drive_rotas.sql"), "utf8");
    await db.exec(migracao); await db.exec(migracao);
    assert.deepEqual(await rota(), { sefaz_pb: "nova" });
    await db.exec("grant usage on schema auth, public to authenticated; grant select, update on organizacoes to authenticated; set role authenticated");
    assert.equal((await db.query("select 1 from organizacoes")).rows.length, 1, "o usuário vê o próprio escritório");
    await db.query("update organizacoes set drive_rotas='{\"sefaz_pb\":\"pausada\"}'");
    await db.exec("reset role");
    assert.deepEqual(await rota(), { sefaz_pb: "nova" });
    await assert.rejects(db.query("update organizacoes set drive_rotas=null"), /não é permitido/);
  } finally { await db.close(); }
});
