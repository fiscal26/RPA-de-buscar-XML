// Spec 04, item 3: a tarefa guarda por que a entrega está parada e desde quando.
const { test, before, after, beforeEach } = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const { PGlite } = require("@electric-sql/pglite");
const { pgcrypto } = require("@electric-sql/pglite/contrib/pgcrypto");

const A = "00000000-0000-4000-8000-0000000000a1", T = "00000000-0000-4000-8000-0000000000c1", TENT = "00000000-0000-4000-8000-0000000000d1";
const migracao = fs.readFileSync(require.resolve("../supabase/migrations/20261230100000_falha_de_entrega.sql"), "utf8");
let db;

const um = async (sql, p = []) => Object.values((await db.query(sql, p)).rows[0] ?? {})[0];
const anotar = (codigo, mensagem = "m") => um("select xml_entrega_anotar_falha(p_tarefa=>$1, p_tentativa=>$2, p_mensagem=>$3, p_codigo=>$4)", [T, TENT, mensagem, codigo]);
const falha = async () => (await db.query("select entrega_falha c, entrega_falha_desde d from xml_tarefas")).rows[0];
const ha2h = () => db.exec("update xml_tarefas set entrega_falha_desde = now() - interval '2 hours'");
const horas = async () => Math.round((Date.now() - (await falha()).d) / 3_600_000);

before(async () => {
  db = new PGlite({ extensions: { pgcrypto } });
  await db.exec(`create schema auth; create table auth.users(id uuid primary key); create role anon; create role authenticated;
    create role service_role bypassrls; create function auth.uid() returns uuid language sql stable as $$select null::uuid$$;`);
  await db.exec(fs.readFileSync(require.resolve("../supabase/schema.sql"), "utf8"));
});
after(() => db.close());
beforeEach(async () => {
  await db.exec(`delete from organizacoes; insert into organizacoes(id,nome) values('${A}','A');
    insert into xml_agendamentos(id,org_id,competencia) values('${T}','${A}','2026-09-01');
    insert into xml_tarefas(id,agendamento_id,org_id,ie,nome,status,tentativa_id,tipos)
      values('${T}','${T}','${A}','160100003','Padaria','processando','${TENT}','{nfe_saida}');`);
  await um("select xml_entrega_registrar($1,$2,$3,$4)", [T, TENT, JSON.stringify({ status: "concluido", mensagem: "ok", detalhes: { nfe_saida: { situacao: "concluido" } } }),
    JSON.stringify([{ servico: "nfe_saida", caminho: "acervo/1", md5: "1".padStart(32, "0"), tamanho: 1 }])]);
});

test("o schema traz a migração, que pode rodar de novo sem perder a falha aberta", async () => {
  assert.ok(fs.readFileSync(require.resolve("../supabase/schema.sql"), "utf8").includes(migracao));
  await anotar("sem_espaco"); await ha2h();
  await db.exec(migracao);
  assert.deepEqual([(await falha()).c, await horas()], ["sem_espaco", 2]);
  assert.deepEqual((await db.query("select proname, count(*)::int n from pg_proc where proname ~ '^xml_entrega_anotar' group by 1 order by 1")).rows.map((r) => r.n), [1, 1],
    "com duas versões de uma função, a API não saberia qual chamar");
});

test("o início vale enquanto o motivo é o mesmo e recomeça quando muda", async () => {
  assert.deepEqual(await falha(), { c: null, d: null });
  assert.equal(await anotar("drive_fora"), true); await ha2h();
  await anotar("drive_fora", "outra mensagem");
  assert.deepEqual([(await falha()).c, await horas()], ["drive_fora", 2]);
  await anotar("sem_espaco");
  assert.deepEqual([(await falha()).c, await horas()], ["sem_espaco", 0]);
});

test("a mesma mensagem com outro motivo também é gravada", async () => {
  await anotar("drive_fora", "igual"); await anotar("sem_espaco", "igual");
  assert.equal((await falha()).c, "sem_espaco");
});

test("pausa encerra a falha; pasta ocupada e robô antigo não mexem nela", async () => {
  await anotar("conflito"); await ha2h();
  await anotar(null);
  await um("select xml_entrega_anotar(p_tarefa=>$1, p_tentativa=>$2, p_mensagem=>'x', p_caminho=>null)", [T, TENT]);
  assert.deepEqual([(await falha()).c, await horas()], ["conflito", 2]);
  await anotar("");
  assert.deepEqual(await falha(), { c: null, d: null });
});

test("sair da entrega por qualquer caminho encerra a falha", async () => {
  for (const sai of ["update xml_tarefas set status='concluido'", "update xml_tarefas set status='cancelado', suspensa_em=now()",
    "update xml_tarefas set status='pendente', tentativa_id=null", `select xml_entrega_confirmar('${T}','${TENT}','acervo/1','${"1".padStart(32, "0")}')`]) {
    await anotar("sem_autorizacao");
    await db.exec("begin"); await db.exec(sai);
    assert.notEqual(await um("select status from xml_tarefas"), "entregando", sai);
    assert.deepEqual(await falha(), { c: null, d: null }, sai);
    await db.exec("rollback");
    assert.equal((await falha()).c, "sem_autorizacao");
  }
});

test("entrega substituída por coleta mais nova termina sem ficar com falha", async () => {
  await db.exec("update xml_entregas set estado='cancelada', motivo='substituida'");
  assert.equal(await anotar("conflito"), true);
  assert.notEqual(await um("select status from xml_tarefas"), "entregando");
  assert.deepEqual(await falha(), { c: null, d: null });
});

test("motivo desconhecido é recusado, e escritório suspenso ou outra tentativa não anotam", async () => {
  await assert.rejects(anotar("qualquer"), /entrega_falha/);
  assert.equal(await um("select xml_entrega_anotar_falha($1,$1,'m','conflito')", [T]), false);
  await db.exec("update organizacoes set ativo=false");
  assert.equal(await anotar("conflito"), false);
  assert.equal((await falha()).c, null);
});

test("só o robô anota", async () => {
  const f = "xml_entrega_anotar_falha(uuid,uuid,text,text,text)";
  const pode = async (r) => um("select has_function_privilege($1,$2,'execute')", [r, f]);
  assert.deepEqual([await pode("anon"), await pode("authenticated"), await pode("service_role")], [false, false, true]);
});
