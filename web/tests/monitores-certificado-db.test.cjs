const { test } = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const { PGlite } = require("@electric-sql/pglite");
const { pgcrypto } = require("@electric-sql/pglite/contrib/pgcrypto");

const schema = fs.readFileSync(path.join(__dirname, "../supabase/schema.sql"), "utf8");
const mig = fs.readFileSync(path.join(__dirname, "../supabase/migrations/20261211120000_reativar_monitores_ao_trocar_certificado.sql"), "utf8");
assert.ok(schema.replace(/\r\n/g, "\n").includes(mig.replace(/\r\n/g, "\n")), "schema.sql precisa conter a migração");
const org = "00000000-0000-4000-8000-000000000001";
const outra = "00000000-0000-4000-8000-000000000002";
const auth = `create schema auth; create table auth.users(id uuid primary key);
  create role anon; create role authenticated; create role service_role bypassrls;
  create function auth.uid() returns uuid language sql stable as $$select null::uuid$$;`;
const futuro = "now() + interval '300 days'";

async function banco() {
  const db = new PGlite({ extensions: { pgcrypto } });
  await db.exec(auth);
  await db.exec(schema);
  await db.exec(mig); // reaplicável
  await db.exec(`insert into organizacoes(id,nome) values('${org}','A'),('${outra}','B');
    insert into xml_nfce_monitor(org_id,cnpj,status,mensagem) values
      ('${org}','11222333000181','certificado','Envie o certificado novo'),
      ('${org}','99888777000166','certificado','outra raiz'),
      ('${org}','11222333000262','certificado','filial'),
      ('${outra}','11222333000181','certificado','outra organização');
    insert into xml_nfe_emit_monitor(org_id,cnpj,status,mensagem) values ('${org}','11222333000181','certificado','vencido');
    insert into xml_nfe_monitor(org_id,cnpj,status,mensagem,ultima_consulta) values
      ('${org}','11222333000181','certificado','vencido', now());`);
  return db;
}
const estados = async (db, tabela) => (await db.query(`select org_id, cnpj, status, mensagem from ${tabela} order by org_id, cnpj`)).rows;
const certificado = (cnpj, validade, org_id = org) =>
  `insert into xml_nfse_certificados(org_id,cnpj,nome,pfx_cifrado,senha_cifrada,validade)
   values ('${org_id}','${cnpj}','X','v2:novo','v1:senha',${validade})
   on conflict (org_id,cnpj) do update set pfx_cifrado=excluded.pfx_cifrado, senha_cifrada=excluded.senha_cifrada, validade=excluded.validade`;

test("certificado novo volta à fila os monitores parados, só da mesma organização e raiz de CNPJ", async () => {
  const db = await banco();
  await db.exec(certificado("11222333000181", futuro));
  const nfce = await estados(db, "xml_nfce_monitor");
  const por = (cnpj, o = org) => nfce.find(r => r.cnpj === cnpj && r.org_id === o);
  assert.equal(por("11222333000181").status, "fila");
  assert.equal(por("11222333000181").mensagem, "");
  assert.equal(por("11222333000262").status, "fila", "a filial usa o certificado da matriz");
  assert.equal(por("99888777000166").status, "certificado", "outra raiz de CNPJ não é tocada");
  assert.equal(por("11222333000181", outra).status, "certificado", "outra organização não é tocada");
  assert.equal((await estados(db, "xml_nfe_emit_monitor"))[0].status, "fila");
  const recebidas = (await db.query("select status, proxima_consulta > now() as espera from xml_nfe_monitor")).rows[0];
  assert.equal(recebidas.status, "fila");
  assert.equal(recebidas.espera, true, "recebidas: respeita 1 hora entre consultas ao Ambiente Nacional");
});

test("renovar o mesmo certificado (update) também reativa; certificado vencido não reativa", async () => {
  const db = await banco();
  await db.exec(certificado("11222333000181", "now() - interval '1 day'"));
  assert.equal((await estados(db, "xml_nfce_monitor")).filter(r => r.status === "fila").length, 0, "vencido não reativa");
  await db.exec(certificado("11222333000181", futuro)); // renovação: conflito -> update
  assert.equal((await estados(db, "xml_nfce_monitor")).filter(r => r.status === "fila").length, 2);
});

test("não mexe em monitor processando, com erro, ok nem inativo", async () => {
  const db = await banco();
  await db.exec(`update xml_nfce_monitor set status='processando' where cnpj='11222333000181' and org_id='${org}';
    update xml_nfce_monitor set status='erro' where cnpj='11222333000262';
    update xml_nfe_emit_monitor set ativo=false;`);
  await db.exec(certificado("11222333000181", futuro));
  const nfce = await estados(db, "xml_nfce_monitor");
  assert.equal(nfce.find(r => r.cnpj === "11222333000181" && r.org_id === org).status, "processando");
  assert.equal(nfce.find(r => r.cnpj === "11222333000262").status, "erro");
  assert.equal((await estados(db, "xml_nfe_emit_monitor"))[0].status, "certificado");
});

test("só service_role e o dono da tabela executam a função do gatilho", async () => {
  const db = await banco();
  const [p] = (await db.query(`select has_function_privilege('anon','public.xml_monitores_reativar_certificado()','execute') as anon,
    has_function_privilege('authenticated','public.xml_monitores_reativar_certificado()','execute') as web`)).rows;
  assert.deepEqual(p, { anon: false, web: false });
});
