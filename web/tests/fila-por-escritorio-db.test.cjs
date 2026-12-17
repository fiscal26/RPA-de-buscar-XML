const { test } = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const { PGlite } = require("@electric-sql/pglite");
const { pgcrypto } = require("@electric-sql/pglite/contrib/pgcrypto");

const schema = fs.readFileSync(path.join(__dirname, "../supabase/schema.sql"), "utf8");
const mig = fs.readFileSync(path.join(__dirname, "../supabase/migrations/20261217140000_fila_unica_por_escritorio.sql"), "utf8");
assert.ok(schema.replace(/\r\n/g, "\n").includes(mig.replace(/\r\n/g, "\n")), "schema.sql precisa conter a migração");
const A = "00000000-0000-4000-8000-0000000000a1";
const B = "00000000-0000-4000-8000-0000000000b1";
const auth = `create schema auth; create table auth.users(id uuid primary key);
  create role anon; create role authenticated; create role service_role bypassrls;
  create function auth.uid() returns uuid language sql stable as $$select null::uuid$$;`;

async function banco() {
  const db = new PGlite({ extensions: { pgcrypto } });
  await db.exec(auth); await db.exec(schema);
  for (const [org, n] of [[A, "1"], [B, "2"]]) {
    await db.exec(`insert into organizacoes(id,nome) values('${org}','Esc ${n}') on conflict do nothing;
      insert into xml_acessos(org_id,login,senha_cifrada) values('${org}','login${n}','v1:x');
      insert into xml_empresas(org_id,ie,cnpj,nome,acesso_id,tipos)
        select '${org}','16012345${n}','1122233300018${n}','Emp ${n}',id,array['nfe_saida'] from xml_acessos where org_id='${org}';`);
  }
  return db;
}
const mes = (d) => d.toISOString().slice(0, 7) + "-01";
const agendar = (db, org, mesISO, tipos = ["nfe_saida"]) => db.query(
  `select xml_agendar_periodo($1::uuid, null, $2::date, $2::date, now(), 'sefaz', 'x',
     (select jsonb_agg(jsonb_build_object('id', id, 'tipos', $3::text[])) from xml_empresas where org_id=$1::uuid), null) r`, [org, mesISO, tipos]);

test("Spec 02 / T01: duas competências do mesmo escritório não correm em paralelo; outro escritório avança", async () => {
  const db = await banco();
  try {
    const hoje = new Date(); const m1 = mes(hoje); const m0 = mes(new Date(Date.UTC(hoje.getUTCFullYear(), hoje.getUTCMonth() - 1, 1)));
    await agendar(db, A, m0); await agendar(db, A, m1); await agendar(db, B, m1);
    const r1 = (await db.query("select org_id from xml_atf_reservar_lote('r1', '', 15)")).rows;
    const r2 = (await db.query("select org_id from xml_atf_reservar_lote('r2', '', 15)")).rows;
    const r3 = (await db.query("select org_id from xml_atf_reservar_lote('r3', '', 15)")).rows;
    const orgs = [...r1, ...r2, ...r3].map((x) => x.org_id).sort();
    assert.deepEqual(orgs, [A, B], "uma reserva ativa por escritório; o outro escritório segue");
    const ativas = (await db.query("select org_id, count(distinct agendamento_id)::int n from xml_tarefas where status='processando' group by org_id")).rows;
    assert.ok(ativas.every((x) => x.n === 1));
  } finally { await db.close(); }
});

test("Spec 02: pedido idêntico em menos de 30 min é bloqueado, depois do cancelamento pode repetir", async () => {
  const db = await banco();
  try {
    const m1 = mes(new Date());
    const ids = (await agendar(db, A, m1)).rows[0].r;
    await assert.rejects(agendar(db, A, m1), /Pedido repetido/);
    await agendar(db, B, m1); // outro escritório não é afetado
    await db.exec("update xml_tarefas set status='cancelado' where agendamento_id in (select id from xml_agendamentos where org_id='" + A + "')");
    await agendar(db, A, m1); // cancelado: pode pedir de novo
    await db.exec("update xml_agendamentos set criado_em = now() - interval '31 minutes' where org_id='" + B + "'");
    await agendar(db, B, m1); // passou da janela
  } finally { await db.close(); }
});

test("Spec 02: cancelar também vale para tarefa em andamento e o retorno tardio da tentativa é recusado", async () => {
  const db = await banco();
  try {
    await agendar(db, A, mes(new Date()));
    const t = (await db.query("select id, tentativa_id from xml_atf_reservar_lote('r1', '', 15)")).rows[0];
    assert.ok(t.tentativa_id);
    await db.exec("create or replace function public.sou_admin() returns boolean language sql as 'select true'");
    const ag = (await db.query("select agendamento_id from xml_tarefas where id=$1", [t.id])).rows[0].agendamento_id;
    assert.equal((await db.query("select xml_cancelar_agendamento($1) n", [ag])).rows[0].n, 1);
    // retorno tardio da tentativa cancelada não escreve nada
    const tarde = (await db.query("select xml_atualizar_tarefa_reservada($1, $2, '{\"status\":\"concluido\"}'::jsonb) r", [t.id, t.tentativa_id]).catch((e) => ({ rows: [{ r: "erro" }] }))).rows[0].r;
    assert.notEqual(tarde, true);
    const lida = (await db.query("select status, tentativa_id from xml_tarefas where id=$1", [t.id])).rows[0];
    assert.deepEqual([lida.status, lida.tentativa_id], ["cancelado", null]);
  } finally { await db.close(); }
});
