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
const migMarca = fs.readFileSync(path.join(__dirname, "../supabase/migrations/20261222100000_confirmacao_da_suspensao_conferida.sql"), "utf8");
for (const m of [mig, migMarca]) {
  assert.ok(schema.replace(/\r\n/g, "\n").includes(m.replace(/\r\n/g, "\n")), "schema.sql precisa conter a migração");
}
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
// como o robô: lê a marca de cada suspensão, confere e devolve as marcas
const marcas = async (db, ids) => Promise.all(ids.map(async (id) =>
  (await db.query("select suspensa_em::text m from organizacoes where id=$1", [id])).rows[0].m));
const confirmar = async (db, ids, lidas) =>
  (await db.query("select xml_confirmar_suspensoes($1::uuid[], $2::timestamptz[]) n", [ids, lidas ?? await marcas(db, ids)])).rows[0].n;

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
      where has_function_privilege(r.oid, 'public.xml_confirmar_suspensoes(uuid[],timestamptz[])', 'execute')
        and r.rolname in ('anon','authenticated','service_role') order by 1`)).rows.map((x) => x.rolname);
    assert.deepEqual(papeis, ["service_role"]);
  } finally { await db.close(); }
});

test("reativado e suspenso de novo entre a conferência e a gravação: a suspensão nova não é confirmada", async () => {
  const db = await banco();
  try {
    await db.exec(`update organizacoes set ativo=false where id='${A}'`);
    const lidas = await marcas(db, [A]);
    await db.exec(`update organizacoes set ativo=true where id='${A}'`);
    await db.exec(`update organizacoes set ativo=false where id='${A}'`);
    assert.equal(await confirmar(db, [A], lidas), 0);
    assert.deepEqual(await estado(db, A), { ativo: false, efetiva: false });
    assert.equal(await confirmar(db, [A]), 1, "a conferência seguinte confirma");
  } finally { await db.close(); }
});

test("migração repetida não perde a confirmação; suspenso de antes dela (sem marca) também é confirmado", async () => {
  const db = await banco();
  try {
    await db.exec(`update organizacoes set ativo=false`);
    await confirmar(db, [A]);
    await db.exec("alter table organizacoes disable trigger organizacoes_suspensao_recomeca");
    await db.exec(`update organizacoes set suspensa_em=null where id='${B}'`);
    await db.exec("alter table organizacoes enable trigger organizacoes_suspensao_recomeca");
    await db.exec(migMarca);
    assert.deepEqual(await estado(db, A), { ativo: false, efetiva: true });
    assert.equal(await confirmar(db, [B], [null]), 1);
  } finally { await db.close(); }
});
