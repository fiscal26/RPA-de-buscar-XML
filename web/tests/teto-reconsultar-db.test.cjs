const { test } = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const { PGlite } = require("@electric-sql/pglite");
const { pgcrypto } = require("@electric-sql/pglite/contrib/pgcrypto");

const schema = fs.readFileSync(path.join(__dirname, "../supabase/schema.sql"), "utf8");
const mig = fs.readFileSync(path.join(__dirname, "../supabase/migrations/20261211130000_teto_reconsultar_duas_competencias.sql"), "utf8");
assert.ok(schema.replace(/\r\n/g, "\n").includes(mig.replace(/\r\n/g, "\n")), "schema.sql precisa conter a migração");
const org = "00000000-0000-4000-8000-000000000001";
const ID = "00000000-0000-4000-8000-0000000000a1";
const cnpj = "11222333000181";
const auth = `create schema auth; create table auth.users(id uuid primary key);
  create role anon; create role authenticated; create role service_role bypassrls;
  create function auth.uid() returns uuid language sql stable as $$select null::uuid$$;`;
const k = (n) => String(n).padStart(44, "0");
// início da competência de 2 meses atrás (fuso de Fortaleza), como no banco
const inicio = "(date_trunc('month', now() at time zone 'America/Fortaleza') - interval '2 months') at time zone 'America/Fortaleza'";

async function banco() {
  const db = new PGlite({ extensions: { pgcrypto } });
  await db.exec(auth);
  await db.exec(schema);
  await db.exec(mig); // reaplicável
  await db.exec(`insert into organizacoes(id,nome) values('${org}','A');
    insert into xml_nfse_certificados(org_id,cnpj,nome,pfx_cifrado,senha_cifrada) values ('${org}','11222333000100','M','v2:p','v1:s');
    insert into xml_nfce_monitor(id,org_id,cnpj,nome,uf,cuf,xml_referencia,reconsultar,proxima_consulta)
      values ('${ID}','${org}','${cnpj}','Loja','RN','24','<x/>', true, now() - interval '1 minute');
    insert into xml_nfce_series(monitor_id,serie,chave_referencia) values ('${ID}','001','${k(1)}');
    insert into xml_nfce_notas(org_id,chave,cnpj,serie,numero,emissao,situacao,situacao_em) values
      ('${org}','${k(10)}','${cnpj}','001',10, ${inicio} + interval '1 hour','autorizada', now()),
      ('${org}','${k(11)}','${cnpj}','001',11, ${inicio} - interval '1 hour','autorizada', now()),
      ('${org}','${k(12)}','${cnpj}','001',12, now() - interval '10 days','autorizada', now());`);
  return db;
}

test("Reconsultar vai até o começo da competência de 2 meses atrás (atual + 2 anteriores)", async () => {
  const db = await banco();
  try {
    const l = (await db.query("select situacao from xml_nfce_pegar_monitor('r', 1)")).rows[0];
    const chaves = l.situacao.map((s) => s.chave);
    assert.ok(chaves.includes(k(10)), "nota do 1º dia da competência-limite entra");
    assert.ok(chaves.includes(k(12)), "nota recente entra");
    assert.ok(!chaves.includes(k(11)), "nota de antes da competência-limite não entra");
  } finally { await db.close(); }
});
