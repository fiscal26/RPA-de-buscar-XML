// Spec 02 / D1, D3, D4 e D5: oráculos do revisor B escritos ANTES da implementação.
// Contrato: docs/engineering/V1.0.0-SPEC02-DESENHO.md; onde divergir, vale "Refutação do C (22/12) e ajustes".
// Caixa-preta: funções públicas e estado das tabelas. Escritos como `todo` em 444f1fa (falhavam pelo motivo certo);
// marcas retiradas depois de conferidos contra a implementação. Dados fictícios, PGlite.
// Nomes que o desenho dá e o teste usa: xml_agendamentos.pausado_em, xml_pausar_agendamento(id, pausar boolean),
// xml_agendar_pedido(os 9 argumentos de xml_agendar_periodo, p_nova_captura boolean sem padrão, p_atuais uuid[] default
// null, p_acao text default null); a de 9 argumentos continua e chama a nova sem nova captura. Concluído há menos de
// 30 min, sem confirmação: SQLSTATE PT409, com o término em DETAIL.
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
// "consulta iniciada" = a tentativa já registrou andamento em detalhes (o robô grava "consultando no ATF" antes da 1ª consulta)
const iniciar = (db, t) => rows(db, "select xml_atualizar_tarefa_reservada($1,$2,$3::jsonb) r", [t.id, t.tentativa_id,
  JSON.stringify({ detalhes: { nfe_saida: { situacao: "andamento", mensagem: "consultando no ATF" } } })]);
const pausar = (db, ag, p = true) => rows(db, "select xml_pausar_agendamento($1, $2) r", [ag, p]);
const filhos = (db, ag) => rows(db, "select id, executar_em, reprocessamento_automatico from xml_agendamentos where reprocessamento_de=$1", [ag]);
const falha = (detalhes) => JSON.stringify(detalhes);
const SAIDA_OK_ENTRADA_ERRO = { nfe_saida: { situacao: "concluido", arquivos: 1 }, nfe_entrada: { situacao: "erro" } };

// ======================================================================== D1
test("D1: dois pedidos da mesma competência e do mesmo acesso: a reserva traz um só pedido; o outro sai depois", async () => {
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
test("D3-1 (N1): pedido com uma empresa e um serviço em comum com outro em coleta há menos de 30 min é recusado", async () => {
  const db = await banco(3);
  try {
    await agendar(db, mes(0), { nomes: ["Emp 01", "Emp 02"] });
    await assert.rejects(agendar(db, mes(0), { nomes: ["Emp 02", "Emp 03"] }), /Pedido repetido/);
  } finally { await db.close(); }
});

test("D3-1 / D1 (cenário 6): sobreposição com pedido de 30 min ou mais é aceita e a fila serializa: nunca a mesma empresa em coleta duas vezes", async () => {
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

const pedido = (db, m, confirma, json) => rows(db,
  "select xml_agendar_pedido($1::uuid, null, $2::date, $2::date, now(), 'sefaz', 'x', $3::jsonb, null, $4) r", [A, m, json, confirma]);

test("D3-2 (PO-78-29): pedido concluído há menos de 30 min: recusa PT409 com o término em DETAIL; confirmado (xml_agendar_pedido com p_nova_captura) é aceito", async () => {
  const db = await banco(2);
  try {
    const ag1 = await agendar(db, mes(0));
    for (const t of await reservar(db)) await terminar(db, t, "concluido");
    const fim = (await rows(db, "select max(concluido_em) f from xml_tarefas where agendamento_id=$1", [ag1]))[0].f;
    let concluido;
    await assert.rejects(agendar(db, mes(0)), (e) => { concluido = e; return /Pedido repetido/.test(e.message); },
      "a mensagem segue com 'Pedido repetido' (o teste da janela de 30 min, em regressao-mutacao-db, exige)");
    assert.equal(concluido.code, "PT409", "código próprio do pedido concluído");
    assert.ok(concluido.detail && Math.abs(Date.parse(concluido.detail) - new Date(fim).getTime()) < 1000,
      `DETAIL com o horário do término (${concluido.detail} x ${new Date(fim).toISOString()})`);
    await agendar(db, mes(1));
    await assert.rejects(agendar(db, mes(1)), (e) => /Pedido repetido/.test(e.message) && e.code !== "PT409",
      "pedido ativo repetido: a recusa de antes, sem PT409");
    await assert.rejects(pedido(db, mes(0), false, await empresas(db, null)), (e) => e.code === "PT409", "sem confirmação, a nova recusa igual");
    const novo = (await pedido(db, mes(0), true, await empresas(db, null)))[0].r[0];
    assert.ok(novo && novo !== ag1, "confirmado, é aceito");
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

test("D3-a: xml_agendar_periodo de 9 argumentos continua e agenda; xml_agendar_pedido é única, com p_nova_captura obrigatório; só service_role executa", async () => {
  const db = await banco(1);
  try {
    const fns = await rows(db, `select proname nome, pronargs n, pronargdefaults d, p.oid::regprocedure::text f,
        has_function_privilege('service_role', p.oid, 'execute') s, has_function_privilege('authenticated', p.oid, 'execute') a,
        has_function_privilege('anon', p.oid, 'execute') x
      from pg_proc p join pg_namespace n on n.oid = p.pronamespace
      where n.nspname='public' and proname in ('xml_agendar_periodo', 'xml_agendar_pedido') order by proname`);
    const por = Object.fromEntries(fns.map((f) => [f.nome, f]));
    assert.equal(fns.length, 2, `uma versão de cada, sem sobrecarga que torne a chamada ambígua: ${fns.map((f) => f.f).join(", ")}`);
    assert.equal(por.xml_agendar_periodo.n, 9, "a de 9 argumentos não muda (o teste periodo-db a recria assim)");
    assert.equal(por.xml_agendar_pedido.n - por.xml_agendar_pedido.d, 10, "10 obrigatórios; o que vier depois tem padrão");
    assert.match(por.xml_agendar_pedido.f, /^xml_agendar_pedido\(uuid,uuid,date,date,timestamp with time zone,text,text,jsonb,uuid,boolean[,)]/);
    for (const f of fns) assert.deepEqual([f.s, f.a, f.x], [true, false, false], f.f);
    assert.ok(await agendar(db, mes(0)), "9 argumentos: o portal antigo continua agendando");
    assert.ok((await pedido(db, mes(1), false, await empresas(db, null)))[0].r[0], "10 argumentos: agenda");
  } finally { await db.close(); }
});

test("D3/D4 (atomicidade): cancelar o atual e pedir as mesmas empresas é aceito; pausar o atual e pedir as mesmas é recusado sem pausar; p_atuais de outro escritório não tem efeito", async () => {
  const db = await banco(2);
  try {
    const json = await empresas(db, null);
    const atual = await agendar(db, mes(0));
    await assert.rejects(rows(db, `select xml_agendar_pedido($1::uuid, null, $2::date, $2::date, now(), 'sefaz', 'x', $3::jsonb, null, false,
      p_atuais => array[$4::uuid], p_acao => 'pausar') r`, [A, mes(0), json, atual]), /Pedido repetido/, "pausar não tira as empresas do pedido atual");
    assert.equal((await rows(db, "select pausado_em from xml_agendamentos where id=$1", [atual]))[0].pausado_em, null, "recusado: nada é pausado");
    // outro escritório: o pedido de B nas mãos de A não é pausado nem cancelado
    await como(db, UB);
    await db.query(`insert into xml_empresas(org_id,ie,cnpj,nome,acesso_id,tipos) select $1,'160200001','11222333000999','Emp B',id,array['nfe_saida']
      from xml_acessos where org_id=$1`, [B]);
    const deB = (await rows(db, `select xml_agendar_periodo($1::uuid, null, $2::date, $2::date, now(), 'sefaz', 'x',
      (select jsonb_agg(jsonb_build_object('id', id, 'tipos', array['nfe_saida'])) from xml_empresas where org_id=$1::uuid), null) r`, [B, mes(0)]))[0].r[0];
    await como(db, UA);
    await rows(db, `select xml_agendar_pedido($1::uuid, null, $2::date, $2::date, now(), 'sefaz', 'x', $3::jsonb, null, false,
      p_atuais => array[$4::uuid], p_acao => 'cancelar') r`, [A, mes(1), json, deB]).catch(() => null);
    assert.deepEqual((await rows(db, "select status from xml_tarefas where agendamento_id=$1", [deB])).map((x) => x.status), ["pendente"]);
    assert.equal((await rows(db, "select pausado_em from xml_agendamentos where id=$1", [deB]))[0].pausado_em, null);
    // cancelar o atual na mesma transação: as mesmas empresas são aceitas
    const novo = (await rows(db, `select xml_agendar_pedido($1::uuid, null, $2::date, $2::date, now(), 'sefaz', 'x', $3::jsonb, null, false,
      p_atuais => array[$4::uuid], p_acao => 'cancelar') r`, [A, mes(0), json, atual]))[0].r[0];
    assert.ok(novo && novo !== atual);
    assert.deepEqual([...new Set((await rows(db, "select status from xml_tarefas where agendamento_id=$1", [atual])).map((x) => x.status))], ["cancelado"]);
  } finally { await db.close(); }
});

async function pedidoComRepeticaoAutomatica(db) {
  const ag = await agendar(db, mes(0), { tipos: ["nfe_saida", "nfe_entrada"] }); // o erro fica num serviço do pedido
  for (const t of await reservar(db)) {
    await rows(db, "select xml_atualizar_tarefa_reservada($1,$2,$3::jsonb) r",
      [t.id, t.tentativa_id, JSON.stringify({ status: "erro", detalhes: SAIDA_OK_ENTRADA_ERRO })]);
  }
  return ag;
}

test("D3-b: pedido igual com repetição automática ainda não iniciada: ela é antecipada e o id dela volta, sem pedido novo", async () => {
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
test("P1: pausar com 1 empresa em coleta e 2 na fila: a primeira termina e é registrada, as outras não saem, a competência nova vem em seguida", async () => {
  const db = await banco(3);
  try {
    const ag = await agendar(db, mes(1));
    const [t1] = await reservar(db, 1);
    assert.deepEqual((await iniciar(db, t1)).map((x) => x.r), [true], "a primeira já começou a consulta");
    const nova = await agendar(db, mes(0));
    await pausar(db, ag);
    assert.ok((await rows(db, "select pausado_em from xml_agendamentos where id=$1", [ag]))[0].pausado_em);
    assert.deepEqual(await reservar(db, 15, "r2"), [], "a vaga do escritório continua com a empresa em coleta");
    assert.deepEqual((await terminar(db, t1)).map((x) => x.r), [true], "a empresa em coleta termina e é registrada");
    const seguinte = await reservar(db, 15, "r3");
    assert.ok(seguinte.length > 0);
    assert.deepEqual(new Set(await Promise.all(seguinte.map((t) => agDe(db, t.id)))), new Set([nova]));
    const st = await tarefas(db, ag); // a reservada é a primeira da fila (criado_em, id), não a primeira pelo nome
    assert.deepEqual(st.map((t) => t.status).sort(), ["concluido", "pendente", "pendente"]);
    assert.equal(st.find((t) => t.id === t1.id).status, "concluido");
  } finally { await db.close(); }
});

test("P2: retomar coleta só as que faltavam, uma vez cada, na ordem original", async () => {
  const db = await banco(3);
  try {
    const ag = await agendar(db, mes(0));
    const [t1] = await reservar(db, 1);
    assert.deepEqual((await iniciar(db, t1)).map((x) => x.r), [true], "a primeira já começou a consulta");
    await pausar(db, ag);
    assert.deepEqual((await terminar(db, t1)).map((x) => x.r), [true], "a iniciada termina e é registrada");
    assert.deepEqual(await reservar(db), []);
    await pausar(db, ag, false);
    assert.equal((await rows(db, "select pausado_em from xml_agendamentos where id=$1", [ag]))[0].pausado_em, null);
    const r = await reservar(db, 15, "r2");
    // a reservada antes da pausa é a primeira da fila (criado_em, id), não a primeira pelo nome
    const fila = (await rows(db, "select id from xml_tarefas where agendamento_id=$1 and id<>$2 order by criado_em, id", [ag, t1.id])).map((x) => x.id);
    assert.deepEqual(r.map((x) => x.id), fila, "só as que faltavam, na ordem da fila");
    for (const t of r) await terminar(db, t);
    assert.deepEqual(await reservar(db, 15, "r3"), [], "nenhuma é coletada de novo");
  } finally { await db.close(); }
});

test("P5: robô morto com o pedido pausado: continua pausado; a reserva vencida volta para a fila e não é reservada", async () => {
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

test("P7: outro escritório não pausa, não retoma e não cancela", async () => {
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

test("P9: lote de 15 com só a primeira consultada: pausar devolve as 14 à fila na ordem e o pedido novo vem depois da primeira", async () => {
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

test("P10: pausar com entrega pendente e pedir a mesma pasta: a entrega termina e o pedido novo segue", async () => {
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
  test(`D5: ${n} empresa(s) em erro criam uma repetição automática às 22h só com os serviços em erro`, async () => {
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
  test(`D5: ${status} não entra na repetição automática (15 empresas), mas a manual aceita`, async () => {
    const db = await banco(15);
    try {
      const ag = await pedidoComErros(db, 15, { status, detalhes: { nfe_saida: { situacao: "erro" }, nfe_entrada: { situacao: "erro" } } });
      assert.deepEqual(await filhos(db, ag), [], "não repete sozinho: depende de alguém corrigir");
      const id = (await rows(db, "select xml_reprocessar_erros_sefaz($1) id", [ag]))[0].id;
      assert.equal((await rows(db, "select count(*)::int n from xml_tarefas where agendamento_id=$1", [id]))[0].n, 15);
    } finally { await db.close(); }
  });
}

test("D5: 'Repetir agora' com a automática ainda não iniciada antecipa a mesma, sem criar outra; duas vezes não duplica", async () => {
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

test("D5, disparo: atualizar tarefa já terminada (sem sair de pendente ou processando) não cria repetição", async () => {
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

test("D5-b: cancelar o pedido cancela a repetição automática ainda não iniciada", async () => {
  const db = await banco(15);
  try {
    const ag = await pedidoComErros(db, 15);
    const [rep] = await filhos(db, ag);
    await rows(db, "select xml_cancelar_agendamento($1) n", [ag]);
    assert.deepEqual([...new Set((await rows(db, "select status from xml_tarefas where agendamento_id=$1", [rep.id])).map((x) => x.status))], ["cancelado"]);
    assert.deepEqual(await reservar(db, 15, "r2"), []);
  } finally { await db.close(); }
});

test("D5-a: tarefa de pedido criado antes da migração não cria repetição ao terminar depois dela", async () => {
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
