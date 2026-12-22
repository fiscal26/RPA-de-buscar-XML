// Spec 02 / D1, D3, D4 e D5: oráculos do revisor B escritos ANTES da implementação.
// Contrato: docs/engineering/V1.0.0-SPEC02-DESENHO.md; onde divergir, vale "Refutação do C (22/12) e ajustes".
// Caixa-preta: funções públicas e estado das tabelas. Os que dependem de código novo ficam como `todo` (falha
// esperada), com o motivo; os marcados "já vale" passam hoje e não podem regredir. Dados fictícios, PGlite.
// Nomes que o desenho dá e o teste usa: xml_agendamentos.pausado_em, xml_pausar_agendamento(id, pausar boolean),
// xml_agendar_periodo(..., p_nova_captura boolean default false).
const { test } = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const { PGlite } = require("@electric-sql/pglite");
const { pgcrypto } = require("@electric-sql/pglite/contrib/pgcrypto");

const pasta = path.join(__dirname, "../supabase");
const schema = fs.readFileSync(path.join(pasta, "schema.sql"), "utf8");
const A = "00000000-0000-4000-8000-0000000000a1";
const B = "00000000-0000-4000-8000-0000000000b1";
const UA = "00000000-0000-4000-8000-00000000aa01";
const UB = "00000000-0000-4000-8000-00000000bb01";
const auth = `create schema auth; create table auth.users(id uuid primary key);
  create role anon; create role authenticated; create role service_role bypassrls;
  create function auth.uid() returns uuid language sql stable as $$select nullif(current_setting('test.uid', true), '')::uuid$$;
  grant usage on schema auth to authenticated; grant execute on function auth.uid() to authenticated;`;

async function banco(empresas = 3, sql = schema) {
  const db = new PGlite({ extensions: { pgcrypto } });
  await db.exec(auth); await db.exec(sql);
  await db.exec(`insert into organizacoes(id,nome) values('${A}','Esc 1'),('${B}','Esc 2');
    insert into auth.users values('${UA}'),('${UB}');
    insert into perfis(id,org_id,nome,email,papel,ativo) values('${UA}','${A}','Gestor A','a@ficticio.test','gestor',true),
      ('${UB}','${B}','Gestor B','b@ficticio.test','gestor',true)
      on conflict (id) do update set org_id=excluded.org_id, papel=excluded.papel, ativo=true;
    insert into xml_acessos(org_id,login,senha_cifrada) values('${A}','login1','v1:x'),('${B}','login2','v1:x');`);
  for (let i = 1; i <= empresas; i++) {
    await db.query(`insert into xml_empresas(org_id,ie,cnpj,nome,acesso_id,tipos)
      select $1,$2,$3,$4,id,array['nfe_saida','nfe_entrada'] from xml_acessos where org_id=$1`,
      [A, `1601${String(i).padStart(5, "0")}`, `112223330${String(i).padStart(3, "0")}81`.slice(0, 14), `Emp ${String(i).padStart(2, "0")}`]);
  }
  await como(db, UA);
  return db;
}
const como = (db, uid) => db.query("select set_config('test.uid', $1, false)", [uid ?? ""]);
const mes = (n) => { const h = new Date(); return new Date(Date.UTC(h.getUTCFullYear(), h.getUTCMonth() - n, 1)).toISOString().slice(0, 10); };
const rows = async (db, sql, p) => (await db.query(sql, p)).rows;
const empresas = (db, nomes, tipos = ["nfe_saida"]) => rows(db,
  `select id from xml_empresas where org_id=$1 and ($2::text[] is null or nome = any($2)) order by nome`, [A, nomes]).then((r) =>
  JSON.stringify(r.map((x) => ({ id: x.id, tipos }))));
// 9 argumentos: a chamada que o portal antigo faz
async function agendar(db, m, { nomes = null, tipos = ["nfe_saida"], extra = "" } = {}) {
  return (await rows(db, `select xml_agendar_periodo($1::uuid, null, $2::date, $2::date, now(), 'sefaz', 'x', $3::jsonb, null${extra}) r`,
    [A, m, await empresas(db, nomes, tipos)]))[0].r[0];
}
const envelhecer = (db, ag, min = 31) => db.query(`update xml_agendamentos set criado_em = now() - make_interval(mins => $2) where id=$1`, [ag, min]);
const reservar = (db, max = 15, robo = "r1") => rows(db, "select id, tentativa_id from xml_atf_reservar_lote($1, '', $2)", [robo, max]);
const tarefas = (db, ag) => rows(db, "select t.id, t.status, t.tentativa_id, e.nome from xml_tarefas t join xml_empresas e on e.id=t.empresa_id where agendamento_id=$1 order by e.nome", [ag]);
const agDe = async (db, id) => (await rows(db, "select agendamento_id a from xml_tarefas where id=$1", [id]))[0].a;
const terminar = (db, t, status = "concluido") => rows(db, "select xml_atualizar_tarefa_reservada($1,$2,$3::jsonb) r", [t.id, t.tentativa_id, JSON.stringify({ status })]);
const pausar = (db, ag, p = true) => rows(db, "select xml_pausar_agendamento($1, $2) r", [ag, p]);
const filhos = (db, ag) => rows(db, "select id, executar_em, reprocessamento_automatico from xml_agendamentos where reprocessamento_de=$1", [ag]);
const falha = (detalhes) => JSON.stringify(detalhes);
const SAIDA_OK_ENTRADA_ERRO = { nfe_saida: { situacao: "concluido", arquivos: 1 }, nfe_entrada: { situacao: "erro" } };

// ======================================================================== D1
test("D1: dois pedidos da mesma competência e do mesmo acesso: a reserva traz um só pedido; o outro sai depois", {
  todo: "D1: o lote ainda junta tarefas de pedidos diferentes com o mesmo acesso e período",
}, async () => {
  const db = await banco(4);
  try {
    const ag1 = await agendar(db, mes(0), { nomes: ["Emp 01", "Emp 02"] });
    const ag2 = await agendar(db, mes(0), { nomes: ["Emp 03", "Emp 04"] }); // empresas diferentes: não é repetição
    const r1 = await reservar(db);
    const pedidos = new Set(await Promise.all(r1.map((t) => agDe(db, t.id))));
    assert.deepEqual([...pedidos], [ag1], "uma reserva, um pedido (o mais antigo)");
    assert.equal(r1.length, 2);
    for (const t of r1) await terminar(db, t);
    const r2 = await reservar(db);
    assert.deepEqual(new Set(await Promise.all(r2.map((t) => agDe(db, t.id)))), new Set([ag2]));
  } finally { await db.close(); }
});

// ======================================================================== D3
test("D3-1 (N1): pedido com uma empresa e um serviço em comum com outro em coleta há menos de 30 min é recusado", {
  todo: "D3: hoje só recusa quando TODAS as empresas e serviços pedidos estão no pedido anterior",
}, async () => {
  const db = await banco(3);
  try {
    await agendar(db, mes(0), { nomes: ["Emp 01", "Emp 02"] });
    await assert.rejects(agendar(db, mes(0), { nomes: ["Emp 02", "Emp 03"] }), /Pedido repetido/);
  } finally { await db.close(); }
});

test("D3-1 / D1 (cenário 6): sobreposição com pedido de 30 min ou mais é aceita e a fila serializa: nunca a mesma empresa em coleta duas vezes", {
  todo: "D1: hoje o lote junta as tarefas dos dois pedidos e a mesma empresa fica em coleta duas vezes (o robô recusa a rodada por IE duplicada)",
}, async () => {
  const db = await banco(2);
  try {
    const ag1 = await agendar(db, mes(0));
    await envelhecer(db, ag1, 31);
    const ag2 = await agendar(db, mes(0));
    assert.ok(ag2);
    for (let i = 0; i < 4; i++) {
      await reservar(db, 15, `r${i}`);
      const dupl = await rows(db, "select empresa_id from xml_tarefas where status='processando' group by empresa_id having count(*) > 1");
      assert.deepEqual(dupl, [], "cenário 6: nenhuma empresa em coleta em dois pedidos");
      for (const t of await rows(db, "select id, tentativa_id from xml_tarefas where status='processando'")) await terminar(db, t);
    }
  } finally { await db.close(); }
});

test("D3-2 (PO-78-29): pedido concluído há menos de 30 min: recusa com código próprio sem confirmação; com p_nova_captura é aceito", {
  todo: "D3: hoje um pedido todo concluído não é considerado e a função não tem p_nova_captura",
}, async () => {
  const db = await banco(2);
  try {
    const ag1 = await agendar(db, mes(0));
    for (const t of await reservar(db)) await terminar(db, t, "concluido");
    let concluido;
    await assert.rejects(agendar(db, mes(0)), (e) => { concluido = e; return /Pedido repetido/.test(e.message); },
      "a mensagem segue com 'Pedido repetido' (o teste da janela de 30 min, em regressao-mutacao-db, exige)");
    const ativo = await rows(db, "select 1").then(async () => {
      const ag2 = await agendar(db, mes(1));
      try { await agendar(db, mes(1)); } catch (e) { return e; }
      assert.fail(`pedido ativo repetido aceito (${ag2})`);
    });
    assert.notEqual(concluido.code, ativo.code, "a recusa do concluído tem código próprio, diferente da do pedido ativo");
    const novo = (await rows(db, `select xml_agendar_periodo($1::uuid, null, $2::date, $2::date, now(), 'sefaz', 'x', $3::jsonb, null, p_nova_captura => true) r`,
      [A, mes(0), await empresas(db, null)]))[0].r[0];
    assert.ok(novo && novo !== ag1);
  } finally { await db.close(); }
});

test("D3-3 (já vale): repetição depois de erro, dentro dos 30 min, é aceita sem confirmação", async () => {
  const db = await banco(2);
  try {
    await agendar(db, mes(0));
    const [t1, t2] = await reservar(db);
    await terminar(db, t1, "concluido"); await terminar(db, t2, "erro");
    assert.ok(await agendar(db, mes(0)));
  } finally { await db.close(); }
});

test("D3-a: uma só xml_agendar_periodo, com p_nova_captura; a chamada de 9 argumentos agenda; só service_role executa", {
  todo: "D3: hoje existe só a versão de 9 argumentos",
}, async () => {
  const db = await banco(1);
  try {
    const fns = await rows(db, `select p.oid::regprocedure::text f, pronargs n,
        has_function_privilege('service_role', p.oid, 'execute') s, has_function_privilege('authenticated', p.oid, 'execute') a,
        has_function_privilege('anon', p.oid, 'execute') x
      from pg_proc p join pg_namespace n on n.oid = p.pronamespace where n.nspname='public' and proname='xml_agendar_periodo'`);
    assert.equal(fns.length, 1, `uma versão só: ${fns.map((f) => f.f).join(", ")}`);
    assert.equal(fns[0].n, 10);
    assert.match(fns[0].f, /boolean\)$/);
    assert.deepEqual([fns[0].s, fns[0].a, fns[0].x], [true, false, false]);
    assert.ok(await agendar(db, mes(0)), "9 argumentos: o portal antigo continua agendando");
  } finally { await db.close(); }
});

async function pedidoComRepeticaoAutomatica(db) {
  const ag = await agendar(db, mes(0));
  for (const t of await reservar(db)) {
    await rows(db, "select xml_atualizar_tarefa_reservada($1,$2,$3::jsonb) r",
      [t.id, t.tentativa_id, JSON.stringify({ status: "erro", detalhes: SAIDA_OK_ENTRADA_ERRO })]);
  }
  return ag;
}

test("D3-b: pedido igual com repetição automática ainda não iniciada: ela é antecipada e o id dela volta, sem pedido novo", {
  todo: "D3/D5: hoje nem a repetição automática nasce com menos de 15 erros, nem o agendar a antecipa",
}, async () => {
  const db = await banco(2);
  try {
    const ag = await pedidoComRepeticaoAutomatica(db);
    const [rep] = await filhos(db, ag);
    assert.ok(rep, "a repetição automática existe (D5, qualquer quantidade)");
    const total = (await rows(db, "select count(*)::int n from xml_agendamentos"))[0].n;
    const ids = (await rows(db, `select xml_agendar_periodo($1::uuid, null, $2::date, $2::date, now(), 'sefaz', 'x', $3::jsonb, null) r`,
      [A, mes(0), await empresas(db, null, ["nfe_entrada"])]))[0].r;
    assert.deepEqual(ids, [rep.id]);
    assert.equal((await rows(db, "select count(*)::int n from xml_agendamentos"))[0].n, total, "nenhum pedido novo");
    assert.equal((await rows(db, "select executar_em <= now() ok from xml_agendamentos where id=$1", [rep.id]))[0].ok, true, "antecipada");
  } finally { await db.close(); }
});

// ======================================================================== D4
test("P1: pausar com 1 empresa em coleta e 2 na fila: a primeira termina e é registrada, as outras não saem, a competência nova vem em seguida", {
  todo: "D4: xml_pausar_agendamento e pausado_em ainda não existem",
}, async () => {
  const db = await banco(3);
  try {
    const ag = await agendar(db, mes(1));
    const [t1] = await reservar(db, 1);
    const nova = await agendar(db, mes(0));
    await pausar(db, ag);
    assert.ok((await rows(db, "select pausado_em from xml_agendamentos where id=$1", [ag]))[0].pausado_em);
    assert.deepEqual(await reservar(db, 15, "r2"), [], "a vaga do escritório continua com a empresa em coleta");
    assert.deepEqual((await terminar(db, t1)).map((x) => x.r), [true], "a empresa em coleta termina e é registrada");
    const seguinte = await reservar(db, 15, "r3");
    assert.ok(seguinte.length > 0);
    assert.deepEqual(new Set(await Promise.all(seguinte.map((t) => agDe(db, t.id)))), new Set([nova]));
    assert.deepEqual((await tarefas(db, ag)).map((t) => t.status), ["concluido", "pendente", "pendente"]);
  } finally { await db.close(); }
});

test("P2: retomar coleta só as que faltavam, uma vez cada, na ordem original", {
  todo: "D4: xml_pausar_agendamento ainda não existe",
}, async () => {
  const db = await banco(3);
  try {
    const ag = await agendar(db, mes(0));
    const [t1] = await reservar(db, 1);
    await pausar(db, ag);
    await terminar(db, t1);
    assert.deepEqual(await reservar(db), []);
    await pausar(db, ag, false);
    assert.equal((await rows(db, "select pausado_em from xml_agendamentos where id=$1", [ag]))[0].pausado_em, null);
    const r = await reservar(db, 15, "r2");
    const nomes = (await tarefas(db, ag)).filter((t) => r.some((x) => x.id === t.id)).map((t) => t.nome);
    assert.deepEqual(nomes, ["Emp 02", "Emp 03"]);
    for (const t of r) await terminar(db, t);
    assert.deepEqual(await reservar(db, 15, "r3"), [], "nenhuma é coletada de novo");
  } finally { await db.close(); }
});

test("P5: robô morto com o pedido pausado: continua pausado; a reserva vencida volta para a fila e não é reservada", {
  todo: "D4: xml_pausar_agendamento ainda não existe",
}, async () => {
  const db = await banco(2);
  try {
    const ag = await agendar(db, mes(0));
    const [t1] = await reservar(db, 1);
    await pausar(db, ag);
    await db.query("update xml_tarefas set reserva_ate = now() - interval '1 minute', iniciado_em = now() - interval '3 hours' where id=$1", [t1.id]);
    assert.deepEqual(await reservar(db, 15, "r2"), [], "pausado: nem a vencida nem as outras saem");
    assert.ok((await rows(db, "select pausado_em from xml_agendamentos where id=$1", [ag]))[0].pausado_em, "continua pausado");
    assert.equal((await terminar(db, t1)).map((x) => x.r)[0], false, "o retorno do robô morto não vale mais");
    await pausar(db, ag, false);
    assert.equal((await reservar(db, 15, "r3")).length, 2, "retomado, as duas saem, inclusive a da reserva vencida");
  } finally { await db.close(); }
});

test("P7: outro escritório não pausa, não retoma e não cancela", {
  todo: "D4: xml_pausar_agendamento ainda não existe",
}, async () => {
  const db = await banco(2);
  try {
    const ag = await agendar(db, mes(0));
    await como(db, UB);
    await pausar(db, ag).catch(() => null);
    await rows(db, "select xml_cancelar_agendamento($1) n", [ag]).catch(() => null);
    await como(db, UA);
    assert.equal((await rows(db, "select pausado_em from xml_agendamentos where id=$1", [ag]))[0].pausado_em, null);
    await pausar(db, ag);
    await como(db, UB);
    await pausar(db, ag, false).catch(() => null);
    await como(db, UA);
    assert.ok((await rows(db, "select pausado_em from xml_agendamentos where id=$1", [ag]))[0].pausado_em, "B não retomou");
    assert.deepEqual((await tarefas(db, ag)).map((t) => t.status), ["pendente", "pendente"], "B não cancelou");
  } finally { await db.close(); }
});

test("P9: lote de 15 com só a primeira consultada: pausar devolve as 14 à fila na ordem e o pedido novo vem depois da primeira", {
  todo: "D4: xml_pausar_agendamento ainda não existe. Suposição a confirmar no desenho: 'consulta enviada' = algum serviço com situação 'andamento' ou 'aguardando' nos detalhes",
}, async () => {
  const db = await banco(15);
  try {
    const ag = await agendar(db, mes(1));
    const lote = await reservar(db, 15);
    assert.equal(lote.length, 15);
    const [primeira] = await tarefas(db, ag);
    const t1 = lote.find((t) => t.id === primeira.id);
    await rows(db, "select xml_atualizar_tarefa_reservada($1,$2,$3::jsonb) r", [t1.id, t1.tentativa_id,
      JSON.stringify({ detalhes: { nfe_saida: { situacao: "aguardando", mensagem: "consulta enviada" } } })]);
    const nova = await agendar(db, mes(0));
    await pausar(db, ag);
    for (const t of lote.filter((x) => x.id !== t1.id)) { // a conferência que o robô já faz antes de cada consulta
      assert.equal((await rows(db, "select xml_atualizar_tarefa_reservada($1,$2,'{}'::jsonb) r", [t.id, t.tentativa_id]))[0].r, false);
    }
    const st = await tarefas(db, ag);
    assert.equal(st[0].status, "processando", "a consultada termina");
    assert.deepEqual(st.slice(1).map((t) => [t.status, t.tentativa_id]), Array(14).fill(["pendente", null]));
    await terminar(db, t1);
    const seguinte = await reservar(db, 15, "r2");
    assert.deepEqual(new Set(await Promise.all(seguinte.map((t) => agDe(db, t.id)))), new Set([nova]));
    for (const t of seguinte) await terminar(db, t);
    await pausar(db, ag, false);
    const depois = await reservar(db, 15, "r3");
    assert.deepEqual(depois.map((t) => t.id), lote.filter((x) => x.id !== t1.id).map((x) => x.id), "as 14 voltam na ordem original");
  } finally { await db.close(); }
});

test("P10: pausar com entrega pendente e pedir a mesma pasta: a entrega termina e o pedido novo segue", {
  todo: "D4: xml_pausar_agendamento ainda não existe",
}, async () => {
  const db = await banco(1);
  try {
    const ag = await agendar(db, mes(0));
    const [t] = await reservar(db);
    const arq = { servico: "nfe_saida", caminho: `Arquivos por empresa v2/portal/org_${A}--Esc/x/n1.xml`, md5: "1".repeat(32), tamanho: 1 };
    await rows(db, "select xml_entrega_registrar($1::uuid,$2::uuid,$3::jsonb,$4::jsonb) r", [t.id, t.tentativa_id,
      JSON.stringify({ mensagem: "ok", qtd_xml: 1, detalhes: { nfe_saida: { situacao: "concluido", arquivos: 1 } } }), JSON.stringify([arq])]);
    await pausar(db, ag);
    await envelhecer(db, ag, 31);
    const nova = await agendar(db, mes(0));
    assert.deepEqual(await reservar(db, 15, "r2"), [], "a coleta nova espera a pasta");
    assert.equal((await rows(db, "select xml_entrega_autorizar($1,$2) r", [t.id, t.tentativa_id]))[0].r, true, "a pausa não para a entrega");
    assert.equal((await rows(db, "select xml_entrega_confirmar($1,$2,$3,$4) r", [t.id, t.tentativa_id, arq.caminho, arq.md5]))[0].r, true);
    assert.equal((await rows(db, "select status from xml_tarefas where id=$1", [t.id]))[0].status, "concluido");
    const r = await reservar(db, 15, "r3");
    assert.deepEqual(new Set(await Promise.all(r.map((x) => agDe(db, x.id)))), new Set([nova]));
  } finally { await db.close(); }
});

// ======================================================================== D5
async function pedidoComErros(db, n, { status = "erro", detalhes = SAIDA_OK_ENTRADA_ERRO } = {}) {
  const ag = await agendar(db, mes(0), { tipos: ["nfe_saida", "nfe_entrada"] });
  for (const t of await reservar(db, 15)) {
    await rows(db, "select xml_atualizar_tarefa_reservada($1,$2,$3::jsonb) r", [t.id, t.tentativa_id, JSON.stringify({ status, detalhes })]);
  }
  assert.equal((await rows(db, "select count(*)::int n from xml_tarefas where agendamento_id=$1 and status=$2", [ag, status]))[0].n, n);
  return ag;
}
for (const n of [1, 14]) {
  test(`D5: ${n} empresa(s) em erro criam uma repetição automática às 22h só com os serviços em erro`, {
    todo: "D5: hoje só com 15 ou mais",
  }, async () => {
    const db = await banco(n);
    try {
      const ag = await pedidoComErros(db, n);
      const reps = await filhos(db, ag);
      assert.equal(reps.length, 1);
      assert.equal(reps[0].reprocessamento_automatico, true);
      assert.equal((await rows(db, "select executar_em = xml_proxima_22h(now()) ok from xml_agendamentos where id=$1", [reps[0].id]))[0].ok, true);
      const tipos = await rows(db, "select tipos from xml_tarefas where agendamento_id=$1", [reps[0].id]);
      assert.equal(tipos.length, n);
      assert.ok(tipos.every((t) => JSON.stringify(t.tipos) === '["nfe_entrada"]'), "o que deu certo não se repete");
    } finally { await db.close(); }
  });
}

test("D5 (já vale): 15 em erro criam uma; a repetição que falha não gera outra", async () => {
  const db = await banco(15);
  try {
    const ag = await pedidoComErros(db, 15);
    const [rep] = await filhos(db, ag);
    assert.ok(rep);
    await db.query("update xml_agendamentos set executar_em = now() where id=$1", [rep.id]);
    for (const t of await reservar(db, 15, "r2")) {
      await rows(db, "select xml_atualizar_tarefa_reservada($1,$2,$3::jsonb) r", [t.id, t.tentativa_id, JSON.stringify({ status: "erro" })]);
    }
    assert.deepEqual(await filhos(db, rep.id), []);
  } finally { await db.close(); }
});

for (const status of ["senha_invalida", "certificado"]) {
  test(`D5: ${status} não entra na repetição automática (15 empresas), mas a manual aceita`, {
    todo: "D5: hoje a automática repete qualquer status de erro",
  }, async () => {
    const db = await banco(15);
    try {
      const ag = await pedidoComErros(db, 15, { status, detalhes: { nfe_saida: { situacao: "erro" }, nfe_entrada: { situacao: "erro" } } });
      assert.deepEqual(await filhos(db, ag), [], "não repete sozinho: depende de alguém corrigir");
      const id = (await rows(db, "select xml_reprocessar_erros_sefaz($1) id", [ag]))[0].id;
      assert.equal((await rows(db, "select count(*)::int n from xml_tarefas where agendamento_id=$1", [id]))[0].n, 15);
    } finally { await db.close(); }
  });
}

test("D5: 'Repetir agora' com a automática ainda não iniciada antecipa a mesma, sem criar outra; duas vezes não duplica", {
  todo: "D5: hoje a manual devolve a automática sem antecipar",
}, async () => {
  const db = await banco(15);
  try {
    const ag = await pedidoComErros(db, 15);
    const [rep] = await filhos(db, ag);
    const a = (await rows(db, "select xml_reprocessar_erros_sefaz($1) id", [ag]))[0].id;
    const b = (await rows(db, "select xml_reprocessar_erros_sefaz($1) id", [ag]))[0].id;
    assert.deepEqual([a, b], [rep.id, rep.id]);
    assert.equal((await filhos(db, ag)).length, 1);
    assert.equal((await rows(db, "select executar_em <= now() ok from xml_agendamentos where id=$1", [rep.id]))[0].ok, true);
  } finally { await db.close(); }
});

test("D5, disparo: atualizar tarefa já terminada (sem sair de pendente ou processando) não cria repetição", {
  todo: "D5: hoje o gatilho dispara em qualquer atualização de status ou detalhes fora de pendente/processando",
}, async () => {
  const db = await banco(15);
  try {
    const ag = await agendar(db, mes(0), { tipos: ["nfe_saida", "nfe_entrada"] });
    await db.exec("alter table xml_tarefas disable trigger user");
    await db.query("update xml_tarefas set status='erro', detalhes=$2::jsonb where agendamento_id=$1", [ag, falha(SAIDA_OK_ENTRADA_ERRO)]);
    await db.exec("alter table xml_tarefas enable trigger user");
    await db.query("update xml_tarefas set detalhes = detalhes || '{}'::jsonb, mensagem = 'revisado' where agendamento_id=$1", [ag]);
    assert.deepEqual(await filhos(db, ag), []);
  } finally { await db.close(); }
});

test("D5-b: cancelar o pedido cancela a repetição automática ainda não iniciada", {
  todo: "D5: hoje cancelar um pedido terminado não alcança a repetição",
}, async () => {
  const db = await banco(15);
  try {
    const ag = await pedidoComErros(db, 15);
    const [rep] = await filhos(db, ag);
    await rows(db, "select xml_cancelar_agendamento($1) n", [ag]);
    assert.deepEqual([...new Set((await rows(db, "select status from xml_tarefas where agendamento_id=$1", [rep.id])).map((x) => x.status))], ["cancelado"]);
    assert.deepEqual(await reservar(db, 15, "r2"), []);
  } finally { await db.close(); }
});

test("D5-a: tarefa de pedido criado antes da migração não cria repetição ao terminar depois dela", {
  todo: "D5: hoje qualquer pedido cria (com 15 erros)",
}, async () => {
  // a migração do D5 é a mais nova que mexe na repetição automática; o banco "antigo" é o schema até ela
  const migracao = fs.readdirSync(path.join(pasta, "migrations")).sort().reverse()
    .map((f) => fs.readFileSync(path.join(pasta, "migrations", f), "utf8"))
    .find((t) => /xml_reprocessar_sefaz_automatico|xml_criar_reprocessamento_sefaz/.test(t));
  const corte = schema.indexOf(migracao.trim());
  assert.ok(corte > 0, "a migração está, igual, no schema.sql");
  const db = new PGlite({ extensions: { pgcrypto } });
  try {
    await db.exec(auth); await db.exec(schema.slice(0, corte)); // banco de antes da migração
    await db.exec(`insert into organizacoes(id,nome) values('${A}','Esc 1');
      insert into xml_empresas(org_id,ie,nome,tipos) select '${A}',lpad(i::text,9,'0'),'Empresa '||i,array['nfe_saida','nfe_entrada'] from generate_series(1,15) i;`);
    const ag = (await rows(db, `insert into xml_agendamentos(org_id,competencia,total,origem) values($1,$2::date,15,'sefaz') returning id`, [A, mes(0)]))[0].id;
    await db.query(`insert into xml_tarefas(org_id,agendamento_id,empresa_id,ie,nome,tipos)
      select $2,$1,id,ie,nome,array['nfe_saida','nfe_entrada'] from xml_empresas where org_id=$2`, [ag, A]);
    await db.exec(schema.slice(corte)); // aplica a migração (e as seguintes) com o pedido já existente
    await db.query("update xml_tarefas set status='erro', detalhes=$2::jsonb where agendamento_id=$1 and status='pendente'", [ag, falha(SAIDA_OK_ENTRADA_ERRO)]);
    assert.equal((await rows(db, "select count(*)::int n from xml_tarefas where agendamento_id=$1 and status='erro'", [ag]))[0].n, 15);
    assert.deepEqual(await filhos(db, ag), []);
  } finally { await db.close(); }
});
