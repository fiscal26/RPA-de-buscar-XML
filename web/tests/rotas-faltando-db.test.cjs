// Spec 04, item 2: a liberação da V1 exige que nenhum escritório ativo dependa da entrega sem confirmação. Dados fictícios.
const { test, before, after, beforeEach } = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const { PGlite } = require("@electric-sql/pglite");
const { pgcrypto } = require("@electric-sql/pglite/contrib/pgcrypto");

const A = "00000000-0000-4000-8000-0000000000a1", CNPJ = "11222333000181";
let db;
before(async () => {
  db = new PGlite({ extensions: { pgcrypto } });
  await db.exec(`create schema auth; create table auth.users(id uuid primary key); create role anon; create role authenticated;
    create role service_role bypassrls; create function auth.uid() returns uuid language sql stable as $$select null::uuid$$;`);
  await db.exec(fs.readFileSync(require.resolve("../supabase/schema.sql"), "utf8"));
});
after(() => db.close());
beforeEach(() => db.exec(`delete from organizacoes; insert into organizacoes(id,nome) values('${A}','A')`));

const faltam = async () => {
  await db.exec("set role service_role");
  try { return (await db.query("select rota, situacao from xml_rotas_faltando()")).rows.map((r) => `${r.rota}:${r.situacao}`); } finally { await db.exec("reset role"); }
};
const rotas = async (...passos) => { for (const p of passos) await db.query("update organizacoes set drive_rotas=$1", [JSON.stringify(p)]); };
const ATF = `insert into xml_empresas(org_id,ie,cnpj,nome) values('${A}','160100003','${CNPJ}','x')`;
const NFSE = `insert into xml_nfse_empresas(org_id,cnpj,nome) values('${A}','${CNPJ}','x')`;
const monitor = (t, ativo = true) => `insert into ${t}(org_id,cnpj,ativo) values('${A}','${CNPJ}',${ativo})`;

test("o schema traz as migrações, e a que vale é a última", () => {
  const schema = fs.readFileSync(require.resolve("../supabase/schema.sql"), "utf8");
  const [antiga, nova] = ["20261231110000_rotas_faltando", "20261231170000_monitores_abrir"].map((m) => schema.indexOf(fs.readFileSync(require.resolve(`../supabase/migrations/${m}.sql`), "utf8")));
  assert.ok(antiga > 0 && nova > antiga);
});

test("cada escritório ativo aparece com as rotas de que precisa, até elas estarem ligadas", async () => {
  assert.deepEqual(await faltam(), [], "sem empresa não há o que entregar");
  await db.exec(ATF);
  assert.deepEqual(await faltam(), ["sefaz_pb:antiga"]);
  await db.exec(NFSE);
  assert.deepEqual(await faltam(), ["sefaz_pb:antiga", "nfse_nacional:antiga"]);
  await rotas({ sefaz_pb: "preparando" }, { sefaz_pb: "nova", nfse_nacional: "preparando" });
  assert.deepEqual(await faltam(), ["nfse_nacional:preparando"]);
  await rotas({ sefaz_pb: "nova", nfse_nacional: "nova" });
  assert.deepEqual(await faltam(), []);
  await rotas({ sefaz_pb: "nova", nfse_nacional: "pausada" });
  assert.deepEqual(await faltam(), ["nfse_nacional:pausada"], "pausada também não entrega");
  await db.exec("update organizacoes set ativo=false");
  assert.deepEqual(await faltam(), []);
});

test("só NFS-e, ou só um monitor ativo, também precisa da rota do ATF, e cada monitor ativo segura a liberação até a rota dele estar ligada", async () => {
  await db.exec(NFSE);
  assert.deepEqual(await faltam(), ["sefaz_pb:antiga", "nfse_nacional:antiga"]);
  for (const [t, rota] of [["xml_nfe_monitor", "nfe_recebidas"], ["xml_nfe_emit_monitor", "nfe_emitidas"], ["xml_nfce_monitor", "nfce_monitor"]]) {
    await db.exec(`delete from xml_nfse_empresas; delete from ${t}; ${monitor(t, false)}`);
    assert.deepEqual(await faltam(), [], t);
    await db.exec(`delete from ${t}; ${monitor(t)}`);
    assert.deepEqual(await faltam(), ["sefaz_pb:antiga", `${rota}:antiga`], t);
    await rotas({ sefaz_pb: "preparando" }, { sefaz_pb: "nova" });
    assert.deepEqual(await faltam(), [`${rota}:antiga`], t);
    await rotas({ sefaz_pb: "nova", [rota]: "preparando" });
    assert.deepEqual(await faltam(), [`${rota}:preparando`], t);
    await rotas({ sefaz_pb: "nova", [rota]: "nova" });
    assert.deepEqual(await faltam(), [], t);
    await db.exec(`delete from ${t}; alter table organizacoes disable trigger user; update organizacoes set drive_rotas=null; alter table organizacoes enable trigger user`);
  }
});

test("ninguém do portal consulta", async () => {
  for (const papel of ["anon", "authenticated"]) {
    await db.exec(`set role ${papel}`);
    try { await assert.rejects(db.query("select * from xml_rotas_faltando()"), (e) => e.code === "42501"); } finally { await db.exec("reset role"); }
  }
});

test("abrir a rota dos monitores não liga nenhuma e não roda antes da migração das telas", async () => {
  await db.exec(`${ATF}; ${monitor("xml_nfe_monitor")}; ${monitor("xml_nfce_monitor")}`);
  const abrir = fs.readFileSync(require.resolve("../supabase/migrations/20261231170000_monitores_abrir.sql"), "utf8");
  await db.exec(abrir);  // rodar de novo não muda nada
  assert.deepEqual(await faltam(), ["sefaz_pb:antiga", "nfe_recebidas:antiga", "nfce_monitor:antiga"], "uma linha por monitor, na ordem de ligar");
  assert.equal((await db.query("select drive_rotas from organizacoes")).rows[0].drive_rotas, null);
  await db.exec("alter function xml_monitor_entrega(uuid,text,text) rename to guardada");
  try { await assert.rejects(db.exec(abrir), /Rode antes a migração 20261231160000/); } finally { await db.exec("rollback; alter function guardada(uuid,text,text) rename to xml_monitor_entrega"); }
});
