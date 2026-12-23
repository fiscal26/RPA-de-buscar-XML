const { test } = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const { PGlite } = require("@electric-sql/pglite");
const { pgcrypto } = require("@electric-sql/pglite/contrib/pgcrypto");

const schema = fs.readFileSync(path.join(__dirname, "../supabase/schema.sql"), "utf8");
const mig = fs.readFileSync(path.join(__dirname, "../supabase/migrations/20261217120000_monitores_nao_reservam_escritorio_inativo.sql"), "utf8");
assert.ok(schema.replace(/\r\n/g, "\n").includes(mig.replace(/\r\n/g, "\n")), "schema.sql precisa conter a migração");
const A = "00000000-0000-4000-8000-0000000000a1"; // ativo
const B = "00000000-0000-4000-8000-0000000000b1"; // inativo (suspenso)
const auth = `create schema auth; create table auth.users(id uuid primary key);
  create role anon; create role authenticated; create role service_role bypassrls;
  create function auth.uid() returns uuid language sql stable as $$select null::uuid$$;`;

async function banco() {
  const db = new PGlite({ extensions: { pgcrypto } });
  await db.exec(auth);
  await db.exec(schema);
  await db.exec(`insert into organizacoes(id,nome,ativo) values('${A}','Ativo',true),('${B}','Suspenso',false);
    insert into xml_nfse_certificados(org_id,cnpj,nome,pfx_cifrado,senha_cifrada) values
      ('${A}','11222333000100','M','v2:p','v1:s'),('${B}','44555666000100','M','v2:p','v1:s');`);
  return db;
}
const antes = "now() - interval '1 minute'";

test("R27: NFC-e, NF-e emitidas e NF-e recebidas não reservam empresa de escritório inativo", async () => {
  const db = await banco();
  try {
    await db.exec(`insert into xml_nfce_monitor(org_id,cnpj,nome,uf,cuf,xml_referencia,proxima_consulta) values
        ('${A}','11222333000181','A','RN','24','<x/>',${antes}),('${B}','44555666000181','B','RN','24','<x/>',${antes});
      insert into xml_nfce_series(monitor_id,serie,chave_referencia) select id,'001',lpad('1',44,'0') from xml_nfce_monitor;
      insert into xml_nfe_emit_monitor(org_id,cnpj,nome,uf,cuf,proxima_consulta) values
        ('${A}','11222333000181','A','RN','24',${antes}),('${B}','44555666000181','B','RN','24',${antes});
      insert into xml_nfe_emit_series(monitor_id,serie,chave_referencia) select id,'001',lpad('1',44,'0') from xml_nfe_emit_monitor;
      insert into xml_nfe_monitor(org_id,cnpj,nome,proxima_consulta) values
        ('${A}','11222333000181','A',${antes}),('${B}','44555666000181','B',${antes});`);
    for (const f of ["xml_nfce_pegar_monitor", "xml_nfe_emit_pegar_monitor", "xml_nfe_pegar_monitor"]) {
      const r = (await db.query(`select cnpj, org_nome from ${f}('r', 20)`)).rows;
      assert.deepEqual(r.map((x) => x.org_nome), ["Ativo"], `${f} só pode reservar o escritório ativo`);
    }
    const p = (await db.query("select count(*)::int n from xml_nfce_monitor where org_id=$1 and status='processando'", [B])).rows[0].n;
    assert.equal(p, 0);
  } finally { await db.close(); }
});
