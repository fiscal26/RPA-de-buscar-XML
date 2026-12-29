// Spec 04, item 5 (E6, ensaio 04-D): um e-mail por falha aberta, sem repetir, e outro quando ela volta. Banco de laboratório, dados fictícios.
const { test, before, after, beforeEach } = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const { PGlite } = require("@electric-sql/pglite");
const { pgcrypto } = require("@electric-sql/pglite/contrib/pgcrypto");

const uuid = (n) => `00000000-0000-4000-8000-${String(n).padStart(12, "0")}`;
const A = uuid(1), B = uuid(2);
const migracao = fs.readFileSync(require.resolve("../supabase/migrations/20261230110000_entrega_emails.sql"), "utf8");
let db;
before(async () => {
  db = new PGlite({ extensions: { pgcrypto } });
  await db.exec(`create schema auth; create table auth.users(id uuid primary key); create role anon; create role authenticated;
    create role service_role bypassrls; create function auth.uid() returns uuid language sql stable as $$select null::uuid$$;`);
  await db.exec(fs.readFileSync(require.resolve("../supabase/schema.sql"), "utf8"));
});
after(() => db.close());
beforeEach(() => db.exec(`reset role; delete from xml_robos; delete from xml_entrega_emails; delete from organizacoes; insert into organizacoes(id,nome) values('${A}','A'),('${B}','B');
  insert into xml_agendamentos(id,org_id,competencia) values('${A}','${A}','2026-09-01'),('${B}','${B}','2026-09-01')`));

let n = 100;
/** Uma empresa com a entrega parada há `min` minutos. */
async function parar(codigo, min = 60, org = A) {
  const id = uuid(++n);
  await db.query("insert into xml_tarefas(id,agendamento_id,org_id,ie,nome,status,tentativa_id,tipos) values($1,$2,$2,$3,'Padaria','processando',$1,'{nfe_saida}')", [id, org, String(160000000 + n)]);
  await db.exec(`update xml_tarefas set status='entregando' where id='${id}'`);
  await db.exec(`update xml_tarefas set entrega_vista_em=now()-interval '${min} minutes', entrega_falha=${codigo ? `'${codigo}'` : "null"},
    entrega_falha_desde=${codigo ? `now()-interval '${min} minutes'` : "null"} where id='${id}'`);
  return id;
}
const reservar = async () => {
  await db.exec("set role service_role");
  try { return (await db.query("select * from xml_entrega_emails_reservar() order by codigo, empresas")).rows; } finally { await db.exec("reset role"); }
};
const concluir = (id, ok) => db.query("select xml_entrega_emails_concluir($1,$2)", [id, ok]);
const codigos = async () => (await reservar()).map((r) => [r.codigo, r.empresas]);
const resolver = (id) => db.exec(`update xml_tarefas set status='concluido' where id='${id}'`);

test("o schema traz a migração, que pode rodar de novo sem reenviar", async () => {
  assert.ok(fs.readFileSync(require.resolve("../supabase/schema.sql"), "utf8").includes(migracao));
  await parar("sem_espaco"); await concluir((await reservar())[0].id, true);
  await db.exec(migracao);
  assert.deepEqual(await reservar(), []);
});

test("a falha da instalação é um aviso só; a do escritório, um por escritório", async () => {
  await parar("sem_espaco"); await parar("sem_espaco", 200, B); await parar("conflito"); await parar("conflito", 60, B); await parar("conflito", 60, B);
  const r = await reservar();
  assert.deepEqual(r.map((x) => [x.codigo, x.empresas]), [["conflito", 1], ["conflito", 2], ["sem_espaco", 2]]);
  assert.ok(Math.abs(Date.now() - r[2].desde - 200 * 60_000) < 60_000, "o início mais antigo");
});

test("primeira falha, resolução e nova falha: dois e-mails", async () => {
  const t1 = await parar("sem_espaco");
  const [a] = await reservar(); await concluir(a.id, true);
  await parar("sem_espaco", 1);
  assert.deepEqual(await reservar(), [], "mais empresas na mesma falha não repetem");
  await db.exec("update xml_tarefas set status='concluido'");
  assert.deepEqual(await reservar(), []);
  await parar("sem_espaco", 1);
  const [b] = await reservar();
  assert.equal(b.codigo, "sem_espaco"); assert.notEqual(b.id, a.id); assert.ok(t1);
});

test("envio recusado tenta de novo; queda no meio libera em 15 minutos; em andamento ninguém mais leva", async () => {
  await parar("sem_autorizacao");
  const [a] = await reservar();
  assert.deepEqual(await reservar(), [], "outro robô, ou o agendamento diário");
  await concluir(a.id, false);
  assert.equal((await reservar())[0].id, a.id);
  await db.exec("update xml_entrega_emails set reservado_em = now() - interval '14 minutes'");
  assert.deepEqual(await reservar(), []);
  await db.exec("update xml_entrega_emails set reservado_em = now() - interval '16 minutes'");
  assert.equal((await reservar())[0].id, a.id);
  await concluir(a.id, true); await concluir(a.id, false);
  await db.exec("update xml_entrega_emails set reservado_em = now() - interval '1 day'");
  assert.deepEqual(await reservar(), [], "resposta atrasada não desfaz o envio aceito");
});

test("o que pode passar sozinho espera; o que já acabou, está suspenso ou tem aviso próprio não gera e-mail", async () => {
  for (const [codigo, cedo, tarde] of [["drive_fora", 29, 31], ["inesperada", 29, 31], ["danfe_pendente", 29, 31], [null, 23 * 60, 25 * 60]]) {
    const id = await parar(codigo, cedo);
    assert.deepEqual(await reservar(), [], String(codigo));
    await resolver(id);
    await parar(codigo, tarde);
    assert.deepEqual(await codigos(), [[codigo ?? "sem_noticia", 1]]);
    await db.exec("delete from xml_tarefas; delete from xml_entrega_emails");
  }
  await parar("sem_pasta"); await parar("codigo_nfse"); await resolver(await parar("conflito"));
  assert.deepEqual(await reservar(), []);
  await parar("sem_destino", 60, B); await db.exec(`update organizacoes set ativo=false where id='${B}'`);
  assert.deepEqual(await reservar(), []);
});

const copia = (codigo, min, id = "r1") => db.query(`insert into xml_robos(id,info) values($1,$2) on conflict (id) do update set info=excluded.info`,
  [id, JSON.stringify(codigo ? { copia_drive: { codigo, desde: new Date(Date.now() - min * 60_000).toISOString(), diferentes: 1 } } : { pc: "x" })]);

test("falha só da cópia automática também avisa, uma vez, e junta com a das tarefas quando o motivo é o mesmo", async () => {
  await copia(null); assert.deepEqual(await reservar(), []);
  await copia("copia_parada", 29); assert.deepEqual(await reservar(), []);
  await copia("copia_parada", 31); assert.deepEqual(await codigos(), [["copia_parada", 0]]);
  await copia("copia_conflito", 1); assert.deepEqual(await codigos(), [["copia_conflito", 0]]);
  await copia("sem_espaco", 1); await copia("sem_espaco", 90, "r2"); await parar("sem_espaco", 5);
  const r = await reservar();
  assert.deepEqual(r.map((x) => [x.codigo, x.empresas]), [["sem_espaco", 1]]);
  assert.ok(Date.now() - r[0].desde > 89 * 60_000);
  assert.equal((await db.query("select count(*)::int n from xml_entrega_emails where encerrado_em is null")).rows[0].n, 1);
});

test("resolvida antes do envio, não sai", async () => {
  const id = await parar("conflito");
  const [a] = await reservar(); await concluir(a.id, false); await resolver(id);
  assert.deepEqual(await reservar(), []);
});

test("ninguém do portal lê nem dispara", async () => {
  for (const papel of ["anon", "authenticated"]) for (const sql of ["select * from xml_entrega_emails", "select * from xml_entrega_emails_reservar()",
    "select * from xml_entrega_falhas_abertas()", `select xml_entrega_emails_concluir('${A}', true)`]) {
    await db.exec(`set role ${papel}`);
    try { await assert.rejects(db.query(sql), (e) => e.code === "42501", `${papel}: ${sql}`); } finally { await db.exec("reset role"); }
  }
});
