// Spec 03, passo 4: o banco diz por onde sai cada pedido e encerra todos os arquivos dele de uma vez.
const { test, before, after, beforeEach } = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const { PGlite } = require("@electric-sql/pglite");
const { pgcrypto } = require("@electric-sql/pglite/contrib/pgcrypto");

const A = "00000000-0000-4000-8000-0000000000a1", IE = "160100003", MES = "2026-09-01";
const T1 = "00000000-0000-4000-8000-0000000000c1", T2 = "00000000-0000-4000-8000-0000000000c2", TENT = "00000000-0000-4000-8000-0000000000d1";
const migracao = fs.readFileSync(require.resolve("../supabase/migrations/20261224180000_entrega_pela_pasta.sql"), "utf8");
let db;

const um = async (sql, p = []) => Object.values((await db.query(sql, p)).rows[0] ?? {})[0];
const rota = (v) => db.query("update organizacoes set drive_rotas=$1", [v && JSON.stringify({ sefaz_pb: v })]);
const ligar = async () => { await rota("preparando"); await rota("nova"); };
const arq = (n, md5 = n, servico = "nfe_saida") => ({ servico, caminho: `acervo/${n}`, md5: String(md5).padStart(32, "0"), tamanho: 1 });
const registrar = (t, arqs, campos = {}) => um("select xml_entrega_registrar($1,$2,$3,$4)", [t, TENT, JSON.stringify({ status: "concluido", mensagem: "ok",
  detalhes: { nfe_saida: { situacao: "concluido", mensagem: "2 notas" } }, ...campos }), JSON.stringify(arqs)]);
const md5 = (n) => String(n).padStart(32, "0");
/** O que o robô diz de cada arquivo: por padrão, que todos os do pedido foram para a pasta. */
const encerrar = async (t, outros = {}, tent = TENT) => {
  const { rows } = await db.query("select e.caminho, e.md5 from xml_entregas e join xml_entrega_tarefas v on v.entrega_id=e.id where v.tarefa_id=$1", [t]);
  const mapa = { ...Object.fromEntries(rows.map((r) => [r.caminho, { estado: "confirmada", md5: [r.md5] }])), ...outros };
  return um("select xml_entrega_encerrar($1,$2,$3)", [t, tent, JSON.stringify(Object.fromEntries(Object.entries(mapa).filter(([, a]) => a)))]);
};
const como = (n, estado, ...md5s) => ({ [`acervo/${n}`]: { estado, md5: md5s.length ? md5s : [md5(n)] } });
const status = (t) => um("select status from xml_tarefas where id=$1", [t]);
const estados = async () => Object.fromEntries((await db.query("select caminho, estado from xml_entregas where estado <> 'cancelada'")).rows.map((r) => [r.caminho.slice(7), r.estado]));

before(async () => {
  db = new PGlite({ extensions: { pgcrypto } });
  await db.exec(`create schema auth; create table auth.users(id uuid primary key); create role anon; create role authenticated;
    create role service_role bypassrls; create function auth.uid() returns uuid language sql stable as $$select null::uuid$$;`);
  await db.exec(fs.readFileSync(require.resolve("../supabase/schema.sql"), "utf8"));
});
after(() => db.close());
beforeEach(async () => {
  await db.exec(`delete from organizacoes; insert into organizacoes(id,nome) values('${A}','A');
    insert into xml_agendamentos(id,org_id,competencia) values('${T1}','${A}','${MES}');`);
  for (const t of [T1, T2]) await db.query(`insert into xml_tarefas(id,agendamento_id,org_id,ie,nome,status,tentativa_id,tipos)
    values($1,'${T1}','${A}','${IE}','Padaria','processando','${TENT}','{nfe_saida}')`, [t]);
});

test("o schema traz a migração, que pode rodar de novo", async () => {
  assert.ok(fs.readFileSync(require.resolve("../supabase/schema.sql"), "utf8").includes(migracao));
  await ligar(); await registrar(T1, [arq(1)]);
  await db.exec(migracao);
  assert.deepEqual([await estados(), await um("select drive_rotas->>'sefaz_pb' from organizacoes")], [{ 1: "pendente" }, "nova"]);
});

test("a rota só avança pelo caminho previsto e nunca volta à cópia periódica", async () => {
  await assert.rejects(rota("nova"), /não é permitido/);
  await assert.rejects(rota("pausada"), /não é permitido/);
  await rota("preparando"); await rota(null); await ligar();
  await assert.rejects(rota(null), /não é permitido/);
  await assert.rejects(rota("preparando"), /não é permitido/);
  await rota("pausada");
  await assert.rejects(rota(null), /não é permitido/);
  await rota("nova");
});

test("com rota, a entrega por tarefa não é autorizada; sem rota, tudo como antes", async () => {
  const pergunta = async () => [await um("select xml_entrega_rota($1,$2)", [T1, TENT]), await um("select xml_entrega_autorizar($1,$2)", [T1, TENT])];
  await registrar(T1, [arq(1)]);
  assert.deepEqual(await pergunta(), ["", true]);
  assert.equal(await encerrar(T1), false, "sem a rota nova ninguém encerra o pedido inteiro");
  await rota("preparando"); assert.deepEqual(await pergunta(), ["preparando", false]);
  await rota("nova"); assert.deepEqual(await pergunta(), ["nova", false]);
  await rota("pausada"); assert.deepEqual(await pergunta(), ["pausada", false]);
  assert.equal(await encerrar(T1), false);
  assert.equal(await um("select xml_entrega_rota($1,$2)", [T1, T2]), null, "outra tentativa");
});

test("encerra o pedido inteiro; o outro que divide um arquivo continua esperando", async () => {
  await ligar();
  await registrar(T1, [arq(1), arq(2)]); await registrar(T2, [arq(2), arq(3)]);
  assert.equal(await encerrar(T1, como(1, "so_na_vps")), true);
  assert.deepEqual([await status(T1), await status(T2)], ["concluido", "entregando"]);
  assert.deepEqual(await estados(), { 1: "so_na_vps", 2: "confirmada", 3: "pendente" });
  assert.equal(await encerrar(T1, como(1, "so_na_vps")), true, "resposta perdida");
  assert.equal(await encerrar(T2), true);
  assert.deepEqual([await status(T2), await estados()], ["concluido", { 1: "so_na_vps", 2: "confirmada", 3: "confirmada" }]);
});

test("cancelado, suspenso, tentativa velha ou pasta pela metade não encerram", async () => {
  await ligar(); await registrar(T1, [arq(1)]);
  assert.equal(await encerrar(T1, {}, T2), false);
  await db.exec("update organizacoes set ativo=false"); assert.equal(await encerrar(T1), false); await db.exec("update organizacoes set ativo=true");
  for (const comp of [MES, "2026-12-31"]) {
    await db.exec(`insert into xml_pastas_entrega(id,org_id,ie,codigo,apelido) values('${T1}','${A}','${IE}','7','P');
      insert into xml_pasta_meses(pasta_id,competencia) values('${T1}','${comp}');
      insert into xml_publicacoes(pasta_id,competencia,nome,servico,origem,caminho,solto,md5,tamanho,itens,drive_id)
        values('${T1}','${comp}','a','mei',repeat('a',64),'a',false,repeat('a',32),1,'[{"id":"doc:a"}]','d');`);
    assert.equal(await encerrar(T1), false, comp);
    await db.exec("delete from xml_pastas_entrega");
  }
  for (const invalida of [[], null, { "acervo/1": { estado: "confirmada" } }, { "acervo/1": { estado: "outra", md5: [md5(1)] } }, { "acervo/1": { md5: [md5(1)] } }]) {
    await assert.rejects(um("select xml_entrega_encerrar($1,$2,$3)", [T1, TENT, JSON.stringify(invalida)]), /inválida/, JSON.stringify(invalida));
  }
  await db.exec("update xml_tarefas set status='cancelado'"); assert.equal(await encerrar(T1), false);
});

test("repetir o pedido minutos depois confere tudo de novo, e o documento refeito não derruba o pedido anterior", async () => {
  await ligar();
  await registrar(T1, [arq(1)]); await encerrar(T1);
  await registrar(T2, [arq(1), arq("mei", 7, "mei")]);
  assert.deepEqual(await estados(), { 1: "pendente", mei: "pendente" });
  await db.query("update xml_tarefas set status='processando', entrega_desfecho=null where id=$1", [T1]);
  await registrar(T1, [arq("mei", 8, "mei")]);
  assert.equal(await um("select string_agg(e.md5, ',') from xml_entregas e join xml_entrega_tarefas v on v.entrega_id=e.id where v.tarefa_id=$1 and e.servico='mei'", [T2]), "8".padStart(32, "0"));
  assert.equal(await encerrar(T2), true);
  assert.deepEqual([await status(T2), await status(T1)], ["concluido", "entregando"], "o pedido T1 ainda vai conferir a pasta");
});

test("arquivo registrado de novo com outro conteúdo não é dado como entregue pelo que foi lido antes", async () => {
  await ligar();
  await registrar(T1, [arq("mei", 7, "mei"), arq(1)]);
  const lido = como("mei", "confirmada", md5(7));
  await registrar(T2, [arq("mei", 8, "mei")]);
  assert.equal(await encerrar(T1, lido), false);
  assert.deepEqual(await estados(), { 1: "pendente", mei: "pendente" }, "nada é encerrado pela metade");
  assert.equal(await encerrar(T1, como("mei", "confirmada", md5(7), md5(8))), true, "o robô leu o conteúdo novo");
  assert.deepEqual([await status(T1), await status(T2), await estados()], ["concluido", "entregando", { 1: "confirmada", mei: "confirmada" }]);
});

const PERDIDO = "Um arquivo coletado se perdeu antes de chegar ao Drive. Peça esta competência de novo.";
const ligados = async (t) => um("select count(*)::int from xml_entrega_tarefas where tarefa_id=$1", [t]);
test("arquivo que sumiu da VPS: os outros são entregues e o pedido termina com erro, sem ficar tentando", async () => {
  await ligar();
  await registrar(T1, [arq(1), arq(2)]);
  assert.equal(await encerrar(T1, { "acervo/2": null }), false, "o robô precisa dizer o que houve com cada um");
  assert.equal(await encerrar(T1, como(2, "ausente")), true);
  assert.deepEqual([await status(T1), await estados()], ["erro", { 1: "confirmada" }]);
  assert.equal(await um("select mensagem from xml_tarefas where id=$1", [T1]), PERDIDO);
  assert.deepEqual((await um("select detalhes->'nfe_saida' from xml_tarefas where id=$1", [T1])).situacao, "erro");
  // não é um pedido cancelado: se o arquivo reaparecer, a pasta ainda pode começar com ele
  assert.equal(await um("select motivo from xml_entregas where estado='cancelada'"), "arquivo_local_indisponivel");
  assert.equal(await encerrar(T1, como(2, "ausente")), true, "resposta perdida: repetir dá o mesmo resultado");
  assert.equal(await status(T1), "erro");
  await registrar(T2, [arq(2)]);
  assert.equal(await encerrar(T2), true);
  assert.deepEqual([await status(T2), await estados()], ["concluido", { 1: "confirmada", 2: "confirmada" }]);
});
test("sumiu e já foi coletado de novo: o pedido antigo termina e o novo segue dono do arquivo", async () => {
  await ligar();
  await registrar(T1, [arq(1), arq(2)]);
  await registrar(T2, [arq(2, 9)]);
  assert.equal(await encerrar(T1, como(2, "ausente")), true, "o md5 é o que o pedido antigo esperava");
  assert.deepEqual([await status(T1), await status(T2), await ligados(T2)], ["erro", "entregando", 1]);
  assert.equal(await um("select estado from xml_entregas where caminho='acervo/2' and md5=$1", [arq(2, 9).md5]), "pendente");
  assert.equal(await encerrar(T2), true);
  assert.equal(await status(T2), "concluido");
});
test("sumiu, foi coletado de novo e esse outro pedido foi cancelado: nada fica preso", async () => {
  await ligar();
  await registrar(T1, [arq(1), arq(2)]);
  await registrar(T2, [arq(2, 9)]);
  await um("update xml_tarefas set status='cancelado' where id=$1", [T2]);
  assert.equal(await encerrar(T1, como(2, "ausente")), true);
  assert.equal(await status(T1), "erro");
  assert.equal(await um("select count(*)::int from xml_entregas where estado in ('pendente','conflito')"), 0);
});

test("pedido excluído solta o arquivo mesmo quando um pedido já terminado também o trouxe", async () => {
  await ligar();
  await registrar(T1, [arq(1)]); await encerrar(T1);
  await registrar(T2, [arq(1)]);
  assert.deepEqual([await status(T1), await estados()], ["concluido", { 1: "pendente" }]);
  await um("delete from xml_tarefas where id=$1", [T2]);
  assert.equal(await um("select count(*)::int from xml_entregas where estado in ('pendente','conflito')"), 0, "ninguém mais entrega: não pode segurar a fila");
});
test("ausente para um pedido não desfaz a entrega que outro confirmou", async () => {
  await ligar();
  await registrar(T1, [arq(1)]); await registrar(T2, [arq(1)]);
  await encerrar(T2);
  assert.equal(await encerrar(T1, como(1, "ausente")), true);
  assert.deepEqual([await status(T1), await estados()], ["concluido", { 1: "confirmada" }]);
});

test("serviço que trouxe só uma parte diz o que faltou enquanto espera e no fim", async () => {
  await ligar();
  const detalhes = { nfe_saida: { situacao: "erro", mensagem: "faltou uma consulta" }, nfce: { situacao: "concluido", mensagem: "3 notas" } };
  await registrar(T1, [arq(1), arq(2, 2, "nfce")], { status: "erro", mensagem: "parcial", detalhes });
  const d = await um("select detalhes from xml_tarefas where id=$1", [T1]);
  assert.deepEqual([d.nfe_saida, d.nfce], [{ situacao: "aguardando_drive", mensagem: "faltou uma consulta" }, { situacao: "aguardando_drive", mensagem: "" }]);
  await um("select xml_entrega_anotar($1,$2,'Tentando de novo.')", [T1, TENT]);
  const e = await um("select detalhes from xml_tarefas where id=$1", [T1]);
  assert.deepEqual([e.nfe_saida.mensagem, e.nfce.mensagem], ["faltou uma consulta Tentando de novo.", "Tentando de novo."]);
  await encerrar(T1);
  assert.deepEqual([await status(T1), await um("select detalhes from xml_tarefas where id=$1", [T1])], ["erro", detalhes]);
});

test("só o robô chama as funções", async () => {
  for (const f of ["xml_entrega_rota(uuid,uuid)", "xml_entrega_encerrar(uuid,uuid,jsonb)", "xml_entrega_registrar(uuid,uuid,jsonb,jsonb)", "xml_entrega_autorizar(uuid,uuid)"]) {
    const pode = async (r) => um("select has_function_privilege($1,$2,'execute')", [r, f]);
    assert.deepEqual([await pode("anon"), await pode("authenticated"), await pode("service_role")], [false, false, true], f);
  }
});
