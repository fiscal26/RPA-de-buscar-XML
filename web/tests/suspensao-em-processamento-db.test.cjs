// PO-78-28 (21/12/2026): "Suspensão em processamento". O escritório suspenso fica em processamento até o robô
// confirmar que a suspensão vale para tudo (xml_confirmar_suspensoes); reativar ou suspender de novo recomeça.
const { test } = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const { PGlite } = require("@electric-sql/pglite");
const { pgcrypto } = require("@electric-sql/pglite/contrib/pgcrypto");

const schema = fs.readFileSync(path.join(__dirname, "../supabase/schema.sql"), "utf8");
const mig = fs.readFileSync(path.join(__dirname, "../supabase/migrations/20261221100000_suspensao_em_processamento.sql"), "utf8");
assert.ok(schema.replace(/\r\n/g, "\n").includes(mig.replace(/\r\n/g, "\n")), "schema.sql precisa conter a migração");
const A = "00000000-0000-4000-8000-0000000000a1";
const B = "00000000-0000-4000-8000-0000000000b1";
const auth = `create schema auth; create table auth.users(id uuid primary key);
  create role anon; create role authenticated; create role service_role bypassrls;
  create function auth.uid() returns uuid language sql stable as $$select null::uuid$$;`;

async function banco() {
  const db = new PGlite({ extensions: { pgcrypto } });
  await db.exec(auth);
  await db.exec(schema);
  await db.exec(`insert into organizacoes(id,nome,ativo) values('${A}','A',true),('${B}','B',true);`);
  return db;
}
const estado = async (db, id) =>
  (await db.query("select ativo, suspensao_efetiva_em is not null as efetiva from organizacoes where id=$1", [id])).rows[0];
const confirmar = async (db, ids) =>
  (await db.query("select xml_confirmar_suspensoes($1::uuid[]) n", [ids])).rows[0].n;

test("suspender deixa em processamento; o robô confirma só o suspenso e não confirmado", async () => {
  const db = await banco();
  try {
    await db.exec(`update organizacoes set ativo=false where id='${A}'`);
    assert.deepEqual(await estado(db, A), { ativo: false, efetiva: false });
    assert.equal(await confirmar(db, [A, B]), 1, "B está ativo: não pode ser marcado");
    assert.deepEqual(await estado(db, A), { ativo: false, efetiva: true });
    assert.deepEqual(await estado(db, B), { ativo: true, efetiva: false });
    assert.equal(await confirmar(db, [A]), 0, "já confirmado: não regrava");
  } finally { await db.close(); }
});

test("reativar limpa a confirmação; nova suspensão volta a ficar em processamento", async () => {
  const db = await banco();
  try {
    await db.exec(`update organizacoes set ativo=false where id='${A}'`);
    await confirmar(db, [A]);
    await db.exec(`update organizacoes set ativo=true where id='${A}'`);
    assert.deepEqual(await estado(db, A), { ativo: true, efetiva: false });
    await db.exec(`update organizacoes set ativo=false where id='${A}'`);
    assert.deepEqual(await estado(db, A), { ativo: false, efetiva: false }, "suspensão nova exige confirmação nova");
  } finally { await db.close(); }
});

test("escritório ativo nunca fica com a suspensão marcada, nem por atualização direta", async () => {
  const db = await banco();
  try {
    await db.exec(`update organizacoes set suspensao_efetiva_em=now() where id='${A}'`);
    assert.deepEqual(await estado(db, A), { ativo: true, efetiva: false });
    await db.exec(`update organizacoes set monitor_hora='09:00' where id='${A}'`);
    assert.deepEqual(await estado(db, A), { ativo: true, efetiva: false });
  } finally { await db.close(); }
});

test("outras alterações do escritório suspenso não desfazem a confirmação", async () => {
  const db = await banco();
  try {
    await db.exec(`update organizacoes set ativo=false where id='${A}'`);
    await confirmar(db, [A]);
    await db.exec(`update organizacoes set nome='A2', ativo=false where id='${A}'`);
    assert.deepEqual(await estado(db, A), { ativo: false, efetiva: true });
  } finally { await db.close(); }
});

test("só o robô (service_role) confirma a suspensão", async () => {
  const db = await banco();
  try {
    const papeis = (await db.query(`select r.rolname from pg_roles r
      where has_function_privilege(r.oid, 'public.xml_confirmar_suspensoes(uuid[])', 'execute')
        and r.rolname in ('anon','authenticated','service_role') order by 1`)).rows.map((x) => x.rolname);
    assert.deepEqual(papeis, ["service_role"]);
  } finally { await db.close(); }
});
