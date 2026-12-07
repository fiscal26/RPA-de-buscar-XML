const { test } = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const { PGlite } = require("@electric-sql/pglite");
const { pgcrypto } = require("@electric-sql/pglite/contrib/pgcrypto");

const mig = fs.readFileSync(path.join(__dirname, "../supabase/migrations/20261207130000_saldos_api.sql"), "utf8");
const ajusteLeitura = fs.readFileSync(path.join(__dirname, "../supabase/migrations/20261207140000_saldo_ultima_leitura.sql"), "utf8");
const schemaInteiro = fs.readFileSync(path.join(__dirname, "../supabase/schema.sql"), "utf8");
const schema = schemaInteiro.split("-- Cadastro MEI por CNPJ, integração NFS-e e reprocessamento")[0];
const org = "00000000-0000-4000-8000-000000000001";
const admin = "00000000-0000-4000-8000-000000000010";
const gestor = "00000000-0000-4000-8000-000000000011";
const auth = `create schema auth; create table auth.users(id uuid primary key);
  create role anon; create role authenticated; create role service_role bypassrls;
  create function auth.uid() returns uuid language sql stable as $$select nullif(current_setting('test.uid',true),'')::uuid$$;
  grant usage on schema auth to authenticated; grant execute on function auth.uid() to authenticated;`;

async function banco() {
  const db = new PGlite({ extensions: { pgcrypto } });
  await db.exec(auth);
  await db.exec(schema);
  await db.exec(mig);
  await db.exec(mig); // reaplicável
  await db.exec(`insert into auth.users values('${admin}'),('${gestor}');
    insert into organizacoes(id,nome) values('${org}','A');
    insert into perfis(id,org_id,nome,email,papel) values ('${admin}',null,'Admin','a@example.test','admin'),
      ('${gestor}','${org}','Gestor','g@example.test','gestor');`);
  return db;
}
const registrar = (db, servico, saldo, unidade, usos, aviso) =>
  db.query("select xml_api_registrar_saldo($1,$2,$3,$4,$5)", [servico, saldo, unidade, usos, aviso]);
const linha = async (db, servico) => (await db.query("select saldo::float, unidade, uso_mes, mes, aviso, aviso_em is not null as tem_aviso from xml_api_saldos where servico=$1", [servico])).rows[0];

test("schema.sql traz a migração dos saldos das APIs", () => {
  const corpo = mig.split("begin;\n")[1].split("notify pgrst")[0];
  assert.ok(schemaInteiro.includes(corpo));
});

test("robô grava o saldo do 2Captcha e soma o uso do mês do Meu Danfe sem perder o saldo", async () => {
  const db = await banco();
  try {
    await registrar(db, "2captcha", 3.5, "USD", 0, "");
    await registrar(db, "2captcha", 2.25, "USD", 0, null);
    assert.deepEqual(await linha(db, "2captcha"), { saldo: 2.25, unidade: "USD", uso_mes: 0, mes: (await db.query("select to_char(now() at time zone 'America/Sao_Paulo','YYYY-MM') as m")).rows[0].m, aviso: "", tem_aviso: false });

    await registrar(db, "meudanfe", null, "BRL", 3, "");
    await registrar(db, "meudanfe", null, "BRL", 2, "acabaram os créditos do Meu Danfe");
    let m = await linha(db, "meudanfe");
    assert.equal(m.uso_mes, 5); assert.equal(m.saldo, null); assert.equal(m.aviso, "acabaram os créditos do Meu Danfe"); assert.equal(m.tem_aviso, true);
    await registrar(db, "meudanfe", null, "BRL", 0, null); // sem aviso novo: mantém o que havia
    assert.equal((await linha(db, "meudanfe")).aviso, "acabaram os créditos do Meu Danfe");
    await registrar(db, "meudanfe", null, "BRL", 1, ""); // voltou a baixar: limpa
    m = await linha(db, "meudanfe");
    assert.equal(m.uso_mes, 6); assert.equal(m.aviso, ""); assert.equal(m.tem_aviso, false);

    // virada do mês zera o uso
    await db.exec("update xml_api_saldos set mes = '2026-01' where servico = 'meudanfe'");
    await registrar(db, "meudanfe", null, "BRL", 4, null);
    assert.equal((await linha(db, "meudanfe")).uso_mes, 4);

    await assert.rejects(registrar(db, "outro", 1, "USD", 0, ""), /servi/);
    await assert.rejects(registrar(db, "2captcha", 1, "USD", -1, ""), /uso/);
  } finally {
    await db.close();
  }
});

test("só o administrador lê os saldos; ninguém do portal grava", async () => {
  const db = await banco();
  try {
    await registrar(db, "2captcha", 3.5, "USD", 0, "");
    await db.exec(`set role authenticated; select set_config('test.uid','${gestor}',false);`);
    assert.equal((await db.query("select count(*)::int as n from xml_api_saldos")).rows[0].n, 0);
    await assert.rejects(registrar(db, "2captcha", 9, "USD", 0, ""), /permission denied/);
    await db.query("select set_config('test.uid',$1,false)", [admin]);
    assert.equal((await db.query("select count(*)::int as n from xml_api_saldos")).rows[0].n, 1);
    await assert.rejects(db.query("update xml_api_saldos set saldo = 100"), /permission denied/);
  } finally {
    await db.close();
  }
});

test("ajuste de leitura preserva saldo e último sucesso durante falhas e é reaplicável", async () => {
  const db = await banco();
  try {
    await registrar(db, "2captcha", 5, "USD", 0, "");
    await db.exec(ajusteLeitura);
    await db.exec(ajusteLeitura);
    const ler = async () => (await db.query(
      "select saldo::float, saldo_lido_em::text, atualizado_em::text, aviso from xml_api_saldos where servico='2captcha'",
    )).rows[0];
    assert.equal((await ler()).saldo_lido_em, null);
    await registrar(db, "2captcha", 5, "USD", 0, "");
    await db.exec("update xml_api_saldos set saldo_lido_em = '2026-12-06T11:00:00Z', atualizado_em = '2026-12-06T11:00:00Z' where servico='2captcha'");
    const antes = await ler();
    await registrar(db, "2captcha", null, "USD", 0, "tempo esgotado");
    const falha = await ler();
    assert.equal(falha.saldo, 5);
    assert.equal(falha.saldo_lido_em, antes.saldo_lido_em);
    assert.notEqual(falha.atualizado_em, antes.atualizado_em);
    assert.equal(falha.aviso, "tempo esgotado");
    await registrar(db, "2captcha", 5, "USD", 0, "");
    const voltou = await ler();
    assert.equal(voltou.saldo_lido_em, voltou.atualizado_em);
    assert.equal(voltou.aviso, "");
  } finally {
    await db.close();
  }
});

test("instalação pelo esquema consolidado e migração entrega o mesmo contrato de saldos", async () => {
  const nova = new PGlite({ extensions: { pgcrypto } });
  const existente = await banco();
  try {
    await nova.exec(auth);
    await nova.exec(schemaInteiro);
    const ler = async (db) => {
      await db.exec(ajusteLeitura);
      await registrar(db, "2captcha", 7, "USD", 0, "");
      return (await db.query(`select saldo::float, saldo_lido_em = atualizado_em as leitura_atual,
        has_function_privilege('authenticated', 'xml_api_registrar_saldo(text,numeric,text,integer,text)', 'execute') as usuario_grava
        from xml_api_saldos where servico='2captcha'`)).rows[0];
    };
    assert.deepEqual(await ler(nova), { saldo: 7, leitura_atual: true, usuario_grava: false });
    assert.deepEqual(await ler(existente), { saldo: 7, leitura_atual: true, usuario_grava: false });
  } finally {
    await Promise.all([nova.close(), existente.close()]);
  }
});
