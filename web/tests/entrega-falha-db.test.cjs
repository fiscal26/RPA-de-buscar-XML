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
    create role service_role bypassrls; create function auth.uid() returns uuid language sql stable as $$select nullif(current_setting('t.uid', true),'')::uuid$$;`);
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

const PESSOAS = { escritorio: ["a", "'" + A + "'", "usuario", true], vizinho: ["b", "'00000000-0000-4000-8000-0000000000a2'", "gestor", true],
  lotivisse: ["c", "null", "admin", true], desligado: ["d", "'" + A + "'", "gestor", false] };
const uid = (q) => `00000000-0000-4000-8000-0000000000e${PESSOAS[q][0]}`;
/** Como a pessoa, com o papel do navegador. */
const tentar = async (quem) => {
  await db.exec(`set t.uid='${quem ? uid(quem) : ""}'; set role authenticated`);
  try { return await um("select xml_entrega_tentar_agora($1)", [T]); } finally { await db.exec("reset role; reset t.uid"); }
};
const pessoas = async () => {
  await db.exec("insert into organizacoes(id,nome) values('00000000-0000-4000-8000-0000000000a2','B')");
  for (const [q, [, org, papel, ativo]] of Object.entries(PESSOAS)) {
    await db.exec(`insert into auth.users(id) values('${uid(q)}') on conflict do nothing;
      insert into perfis(id,org_id,nome,email,papel,ativo) values('${uid(q)}',${org},'x','${q}@ficticio.test','${papel}',${ativo})
        on conflict (id) do update set org_id=excluded.org_id, papel=excluded.papel, ativo=excluded.ativo`);
  }
};

test("tentar agora: o escritório e a LotiVisse pedem, uma vez por minuto; outro escritório, desligado ou sem login, não", async () => {
  await pessoas(); await anotar("conflito");
  for (const quem of ["vizinho", "desligado", null]) await assert.rejects(tentar(quem), /Sem permissão/, String(quem));
  assert.equal(await um("select entrega_tentar_em from xml_tarefas"), null);
  assert.equal(await tentar("escritorio"), 1);
  assert.ok(await um("select entrega_tentar_em from xml_tarefas"));
  assert.equal(await tentar("lotivisse"), 0, "acabou de ser pedido");
  await db.exec("update xml_tarefas set entrega_tentar_em = now() - interval '61 seconds'");
  assert.equal(await tentar("lotivisse"), 1);
  assert.deepEqual([(await falha()).c, await um("select status from xml_tarefas")], ["conflito", "entregando"], "nada além da hora muda");
});

test("tentar agora só alcança o que tentar de novo pode resolver", async () => {
  await pessoas();
  assert.equal(await tentar("escritorio"), 0, "sem falha");
  for (const [codigo, n] of [["arquivo_perdido", 0], ["original_ausente", 0], ["sem_destino", 0], ["destino_mudou", 0], ["sem_pasta", 0], ["codigo_nfse", 0], ["sem_espaco", 1]]) {
    await anotar(codigo);
    assert.equal(await tentar("escritorio"), n, codigo);
  }
  await db.exec("update xml_tarefas set entrega_tentar_em=null; update organizacoes set ativo=false");
  await assert.rejects(tentar("lotivisse"), (e) => e.code === "PT423");
});

test("notícia do robô: começa quando a entrega começa, renova de hora em hora, e pasta ocupada não conta", async () => {
  const vista = () => um("select extract(epoch from now() - entrega_vista_em)::int / 60 from xml_tarefas");
  const envelhecer = (min) => db.exec(`update xml_tarefas set entrega_vista_em = now() - interval '${min} minutes'`);
  assert.equal(await vista(), 0, "entrou em entrega agora");
  await envelhecer(50); await anotar("");
  assert.equal(await vista(), 50, "menos de uma hora: nem grava");
  await envelhecer(70); await anotar(null);
  assert.equal(await vista(), 70);
  for (const codigo of ["", "conflito"]) { await envelhecer(70); await anotar(codigo); assert.equal(await vista(), 0, codigo); }
  await db.exec("update xml_tarefas set status='concluido'");
  assert.equal(await um("select entrega_vista_em from xml_tarefas"), null);
});

test("o tempo em que o escritório ficou suspenso não conta como atraso", async () => {
  await anotar("conflito");
  await db.exec("update xml_tarefas set entrega_falha_desde = now() - interval '10 days', entrega_vista_em = now() - interval '10 days'");
  const dias = async () => (await db.query("select extract(day from now() - entrega_falha_desde)::int f, extract(day from now() - entrega_vista_em)::int v, entrega_falha c from xml_tarefas")).rows[0];
  await db.exec("update organizacoes set ativo=false");
  assert.deepEqual(await dias(), { f: 10, v: 10, c: "conflito" });
  await db.exec("update organizacoes set ativo=true");
  assert.deepEqual(await dias(), { f: 0, v: 0, c: "conflito" });
  await db.exec("update xml_tarefas set entrega_falha=null, entrega_falha_desde=null; update organizacoes set ativo=false; update organizacoes set ativo=true");
  assert.equal((await dias()).f, null, "sem falha, continua sem início");
});

test("a reativação só reconta o escritório reativado, e tentar agora só alcança o pedido clicado", async () => {
  await pessoas(); await anotar("conflito");
  const B = "00000000-0000-4000-8000-0000000000a2", outra = (n) => `00000000-0000-4000-8000-0000000000c${n}`;
  for (const [n, org] of [[2, B], [3, A]]) {
    await db.exec(`insert into xml_agendamentos(id,org_id,competencia) values('${outra(n)}','${org}','2026-0${n}-01');
      insert into xml_tarefas(id,agendamento_id,org_id,ie,nome,status,tentativa_id,tipos) values('${outra(n)}','${outra(n)}','${org}','16100000${n}','x','processando','${outra(n)}','{nfe_saida}');
      update xml_tarefas set status='entregando' where id='${outra(n)}'; update xml_tarefas set entrega_falha='conflito' where id='${outra(n)}'`);
  }
  await db.exec("update xml_tarefas set entrega_falha_desde = now() - interval '10 days', entrega_vista_em = now() - interval '10 days'");
  await db.exec(`update organizacoes set ativo=false where id='${A}'; update organizacoes set ativo=true where id='${A}'`);
  assert.deepEqual((await db.query("select extract(day from now() - entrega_falha_desde)::int f, extract(day from now() - entrega_vista_em)::int v from xml_tarefas order by id")).rows,
    [{ f: 0, v: 0 }, { f: 10, v: 10 }, { f: 0, v: 0 }]);
  assert.equal(await tentar("escritorio"), 1);
  assert.deepEqual((await db.query("select id from xml_tarefas where entrega_tentar_em is not null")).rows, [{ id: T }]);
});

test("a migração dá o prazo de notícia a quem já estava em entrega, e só a quem não tem", async () => {
  await db.exec("update xml_tarefas set entrega_vista_em = null");
  await db.exec(migracao);
  assert.equal(await um("select extract(epoch from now() - entrega_vista_em)::int / 60 from xml_tarefas"), 0);
  await db.exec("update xml_tarefas set entrega_vista_em = now() - interval '30 hours'");
  await db.exec(migracao);
  assert.equal(await um("select extract(epoch from now() - entrega_vista_em)::int / 3600 from xml_tarefas"), 30);
});

test("só o robô anota", async () => {
  const f = "xml_entrega_anotar_falha(uuid,uuid,text,text,text)";
  const pode = async (r) => um("select has_function_privilege($1,$2,'execute')", [r, f]);
  assert.deepEqual([await pode("anon"), await pode("authenticated"), await pode("service_role")], [false, false, true]);
});
