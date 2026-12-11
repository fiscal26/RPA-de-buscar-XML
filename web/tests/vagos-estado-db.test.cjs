const { test } = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const { PGlite } = require("@electric-sql/pglite");
const { pgcrypto } = require("@electric-sql/pglite/contrib/pgcrypto");

const schema = fs.readFileSync(path.join(__dirname, "../supabase/schema.sql"), "utf8");
const mig = fs.readFileSync(path.join(__dirname, "../supabase/migrations/20261211140000_vagos_estado.sql"), "utf8");
assert.ok(schema.replace(/\r\n/g, "\n").includes(mig.replace(/\r\n/g, "\n")), "schema.sql precisa conter a migração");
const org = "00000000-0000-4000-8000-000000000001";
const ID = "00000000-0000-4000-8000-0000000000a1";
const auth = `create schema auth; create table auth.users(id uuid primary key);
  create role anon; create role authenticated; create role service_role bypassrls;
  create function auth.uid() returns uuid language sql stable as $$select null::uuid$$;`;
const k = (n) => String(n).padStart(44, "0");

test("o estado dos vagos vai para o robô e volta do robô, e o vago antigo (sem estado) continua valendo", async () => {
  const db = new PGlite({ extensions: { pgcrypto } });
  try {
    await db.exec(auth); await db.exec(schema); await db.exec(mig); // reaplicável
    await db.exec(`insert into organizacoes(id,nome) values('${org}','A');
      insert into xml_nfse_certificados(org_id,cnpj,nome,pfx_cifrado,senha_cifrada) values ('${org}','11222333000100','M','v2:p','v1:s');
      insert into xml_nfce_monitor(id,org_id,cnpj,nome,uf,cuf,xml_referencia,proxima_consulta)
        values ('${ID}','${org}','11222333000181','Loja','RN','24','<x/>', now() - interval '1 minute');
      insert into xml_nfce_series(monitor_id,serie,chave_referencia,vagos) values ('${ID}','001','${k(1)}','{2579}');`);
    const l = (await db.query("select series from xml_nfce_pegar_monitor('r', 1)")).rows[0];
    assert.deepEqual(l.series[0].vagos, [2579]);
    assert.deepEqual(l.series[0].vagos_estado, {}, "vago anterior à regra chega sem registro");
    const t = (await db.query("select tentativa_id from xml_nfce_monitor")).rows[0].tentativa_id;
    const estado = { 2579: { visto: "2026-12-10", ultima: "2026-12-11" } };
    await db.query("select xml_nfce_concluir($1,$2,$3,'[]','ok','',0,false)",
      [ID, t, JSON.stringify([{ serie: "001", maior_numero: 2583, menor_consultado: 2551, vagos: [2579], vagos_estado: estado }])]);
    const s = (await db.query("select vagos, vagos_estado from xml_nfce_series")).rows[0];
    assert.deepEqual(s.vagos, [2579]);
    assert.deepEqual(s.vagos_estado, estado);
    // um robô antigo, que não manda vagos_estado, não apaga o que está gravado
    await db.exec("update xml_nfce_monitor set status='fila', proxima_consulta = now() - interval '1 minute'");
    const t2 = (await db.query("select tentativa_id from xml_nfce_pegar_monitor('r', 1)")).rows[0].tentativa_id;
    await db.query("select xml_nfce_concluir($1,$2,$3,'[]','ok','',0,false)",
      [ID, t2, JSON.stringify([{ serie: "001", maior_numero: 2584, vagos: [2579] }])]);
    assert.deepEqual((await db.query("select vagos_estado from xml_nfce_series")).rows[0].vagos_estado, estado);
  } finally { await db.close(); }
});
