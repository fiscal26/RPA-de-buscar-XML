// Revisor B, rodada 4 (e77a444): o portal manda p_atuais vindos do navegador e pede a lista de pedidos atuais.
// Nenhum dos dois pode alcançar pedido de outro escritório, nem quando quem pede é o administrador escolhendo um
// escritório. Caixa-preta, PGlite, dados fictícios.
const { test } = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const { PGlite } = require("@electric-sql/pglite");
const { pgcrypto } = require("@electric-sql/pglite/contrib/pgcrypto");

const schema = fs.readFileSync(path.join(__dirname, "../supabase/schema.sql"), "utf8");
const A = "00000000-0000-4000-8000-0000000000a1";
const B = "00000000-0000-4000-8000-0000000000b1";
const UA = "00000000-0000-4000-8000-00000000aa01";
const UB = "00000000-0000-4000-8000-00000000bb01";
const ADM = "00000000-0000-4000-8000-00000000ad01";
const auth = `create schema auth; create table auth.users(id uuid primary key);
  create role anon; create role authenticated; create role service_role bypassrls;
  create function auth.uid() returns uuid language sql stable as $$select nullif(current_setting('test.uid', true), '')::uuid$$;
  grant usage on schema auth to authenticated; grant execute on function auth.uid() to authenticated;`;
const mes = () => { const h = new Date(); return new Date(Date.UTC(h.getUTCFullYear(), h.getUTCMonth(), 1)).toISOString().slice(0, 10); };

async function banco() {
  const db = new PGlite({ extensions: { pgcrypto } });
  await db.exec(auth); await db.exec(schema);
  await db.exec(`insert into organizacoes(id,nome) values('${A}','Esc 1'),('${B}','Esc 2');
    insert into auth.users values('${UA}'),('${UB}'),('${ADM}');
    insert into perfis(id,org_id,nome,email,papel,ativo) values('${UA}','${A}','Gestor A','a@ficticio.test','gestor',true),
      ('${UB}','${B}','Gestor B','b@ficticio.test','gestor',true), ('${ADM}',null,'Adm','adm@ficticio.test','admin',true)
      on conflict (id) do update set org_id=excluded.org_id, papel=excluded.papel, ativo=true;
    insert into xml_acessos(org_id,login,senha_cifrada) values('${A}','login1','v1:x'),('${B}','login2','v1:x');`);
  let i = 0;
  for (const org of [A, A, B, B]) {
    i++;
    await db.query(`insert into xml_empresas(org_id,ie,cnpj,nome,acesso_id,tipos)
      select $1,$2,$3,$4,id,array['nfe_saida'] from xml_acessos where org_id=$1`,
      [org, `1601${String(i).padStart(5, "0")}`, `112223330${String(i).padStart(3, "0")}81`.slice(0, 14), `Emp ${i}`]);
  }
  return db;
}
const rows = async (db, sql, p) => (await db.query(sql, p)).rows;
const empresasDe = async (db, org) => JSON.stringify((await rows(db, "select id from xml_empresas where org_id=$1 order by nome", [org]))
  .map((x) => ({ id: x.id, tipos: ["nfe_saida"] })));
// a chamada do servidor do portal (chave de serviço), como em web/lib/pedido.ts
const pedido = async (db, org, { atuais = null, acao = null } = {}) => (await rows(db,
  `select xml_agendar_pedido($1::uuid, null, $2::date, $2::date, now(), 'sefaz', 'x', $3::jsonb, null, true, $4::uuid[], $5) r`,
  [org, mes(), await empresasDe(db, org), atuais, acao]))[0].r[0];
const situacao = (db, ag) => rows(db, `select a.pausado_em is not null pausado,
  (select string_agg(status, ',' order by id) from xml_tarefas where agendamento_id=a.id) st from xml_agendamentos a where a.id=$1`, [ag]).then((r) => r[0]);
const como = async (db, uid, fn) => {
  await db.query("select set_config('test.uid', $1, false)", [uid]);
  await db.exec("grant select on xml_agendamentos, xml_tarefas to authenticated; set role authenticated");
  try { return await fn(); } finally { await db.exec("reset role"); }
};

for (const acao of ["pausar", "cancelar"]) {
  test(`p_atuais com pedido de outro escritório (${acao}): o pedido de B não muda, nem com a reserva em coleta`, async () => {
    const db = await banco();
    try {
      const deB = await pedido(db, B);
      const [emColeta] = await rows(db, "select id, tentativa_id from xml_atf_reservar_lote('r1', 'login2', 1)");
      assert.ok(emColeta, "B tem uma empresa em coleta");
      await db.query(`with e as (insert into xml_entregas(org_id,ie,competencia,servico,caminho,md5)
          select org_id, ie, $2::date, 'nfe_saida', 'B/x.xml', repeat('a',32) from xml_tarefas where id=$1 returning id)
        insert into xml_entrega_tarefas(entrega_id,tarefa_id) select id, $1 from e`, [emColeta.id, mes()]);
      const antes = await situacao(db, deB);
      // gestor de A, ou o administrador que escolheu o escritório A, mandando o id de B na lista vinda do navegador
      const deA = await pedido(db, A, { atuais: [deB], acao });
      assert.ok(deA);
      assert.deepEqual(await situacao(db, deB), antes);
      assert.equal((await rows(db, "select parada_tentativa from xml_tarefas where id=$1", [emColeta.id]))[0].parada_tentativa, null);
      assert.deepEqual((await rows(db, "select estado from xml_entregas where org_id=$1", [B])).map((x) => x.estado), ["pendente"],
        "a entrega a caminho do Drive no escritório B continua");
    } finally { await db.close(); }
  });
}

test("pausar e cancelar pela tela: o gestor de A não alcança o pedido de B; o administrador alcança", async () => {
  const db = await banco();
  try {
    const deB = await pedido(db, B);
    await db.exec("grant execute on function xml_pausar_agendamento(uuid,boolean), xml_cancelar_agendamento(uuid) to authenticated");
    assert.equal(await como(db, UA, async () => (await rows(db, "select xml_pausar_agendamento($1,true) r", [deB]))[0].r), false);
    assert.equal(await como(db, UA, async () => (await rows(db, "select xml_cancelar_agendamento($1) r", [deB]))[0].r), 0);
    assert.deepEqual(await situacao(db, deB), { pausado: false, st: "pendente,pendente" });
    assert.equal(await como(db, ADM, async () => (await rows(db, "select xml_pausar_agendamento($1,true) r", [deB]))[0].r), true);
  } finally { await db.close(); }
});

test("xml_pedidos_atuais: roda com a permissão de quem chama; cada escritório só vê o seu, e o administrador vê o escritório que escolheu", async () => {
  const db = await banco();
  try {
    const deA = await pedido(db, A);
    const deB = await pedido(db, B);
    const [f] = await rows(db, `select prosecdef d, has_function_privilege('anon', p.oid, 'execute') anon
      from pg_proc p where proname='xml_pedidos_atuais'`);
    assert.deepEqual(f, { d: false, anon: false });
    const atuais = (uid, org) => como(db, uid, async () => (await rows(db, "select xml_pedidos_atuais($1) r", [org]))[0].r.map((x) => x.id));
    assert.deepEqual(await atuais(UA, A), [deA]);
    assert.deepEqual(await atuais(UA, B), []);
    assert.deepEqual(await atuais(UB, A), []);
    assert.deepEqual(await atuais(UB, B), [deB]);
    assert.deepEqual(await atuais(ADM, A), [deA], "o administrador escolheu A: o pedido de B não entra na lista de A");
    assert.deepEqual(await atuais(ADM, B), [deB]);
    assert.deepEqual(await atuais(UA, null), []);
  } finally { await db.close(); }
});

test("NFS-e: pedido pausado na frente da fila não segura o pedido seguinte do mesmo escritório", async () => {
  const db = await banco();
  try {
    await db.exec(`insert into xml_nfse_empresas(org_id,cnpj,nome) values('${A}','11222333000181','Emp NFS-e');
      insert into xml_nfse_certificados(org_id,cnpj,pfx_cifrado,senha_cifrada,procurador) values('${A}','11222333000181','v2:x','v1:x',false);`);
    const emp = JSON.stringify((await rows(db, "select id from xml_nfse_empresas where org_id=$1", [A])).map((x) => ({ id: x.id, tipos: ["nfse_emitidas"] })));
    const m = (n) => { const h = new Date(); return new Date(Date.UTC(h.getUTCFullYear(), h.getUTCMonth() - n, 1)).toISOString().slice(0, 10); };
    const nfse = async (n, quando) => (await rows(db,
      `select xml_agendar_pedido($1::uuid, null, $2::date, $2::date, $3::timestamptz, 'nfse', 'x', $4::jsonb, null, true) r`,
      [A, m(n), quando, emp]))[0].r[0];
    const primeiro = await nfse(1, new Date(Date.now() - 120e3).toISOString());
    const segundo = await nfse(0, new Date(Date.now() - 60e3).toISOString());
    await rows(db, "select xml_pedido_pausar($1,$2)", [primeiro, A]);
    const r = await rows(db, "select t.agendamento_id a from xml_nfse_reservar_lote('r1', 10) l join xml_tarefas t on t.id = l.id");
    assert.deepEqual(r.map((x) => x.a), [segundo]);
  } finally { await db.close(); }
});

test("NFS-e: a reserva limpa o andamento da tentativa anterior; a pausa devolve a que ainda não começou", async () => {
  const db = await banco();
  try {
    await db.exec(`insert into xml_nfse_empresas(org_id,cnpj,nome) values('${A}','11222333000181','Emp NFS-e');
      insert into xml_nfse_certificados(org_id,cnpj,pfx_cifrado,senha_cifrada,procurador) values('${A}','11222333000181','v2:x','v1:x',false);`);
    const emp = JSON.stringify((await rows(db, "select id from xml_nfse_empresas where org_id=$1", [A])).map((x) => ({ id: x.id, tipos: ["nfse_emitidas"] })));
    const ag = (await rows(db, `select xml_agendar_pedido($1::uuid, null, $2::date, $2::date, now(), 'nfse', 'x', $3::jsonb, null, true) r`,
      [A, mes(), emp]))[0].r[0];
    const [t1] = await rows(db, "select id, tentativa_id from xml_nfse_reservar_lote('r1', 10)");
    await rows(db, "select xml_atualizar_tarefa_reservada($1,$2,$3::jsonb)", [t1.id, t1.tentativa_id,
      JSON.stringify({ detalhes: { nfse_emitidas: { situacao: "andamento", mensagem: "" } } })]);
    await db.query("update xml_tarefas set reserva_ate = now() - interval '1 second' where id=$1", [t1.id]); // o robô caiu
    const [t2] = await rows(db, "select id, tentativa_id from xml_nfse_reservar_lote('r2', 10)");
    assert.equal(t2.id, t1.id);
    assert.deepEqual((await rows(db, "select detalhes from xml_tarefas where id=$1", [t1.id]))[0].detalhes, {});
    assert.equal((await rows(db, "select xml_pedido_pausar($1,$2) r", [ag, A]))[0].r, true);
    assert.equal((await rows(db, "select status from xml_tarefas where id=$1", [t1.id]))[0].status, "pendente");
  } finally { await db.close(); }
});

// ------------------------------------------------------------------ limites: janela de 30 min, término e 2 h
const empresasA = (db) => empresasDe(db, A);
const tentar = async (db, confirma = false) => {
  try {
    await rows(db, `select xml_agendar_pedido($1::uuid, null, $2::date, $2::date, now(), 'sefaz', 'x', $3::jsonb, null, $4) r`,
      [A, mes(), await empresasA(db), confirma]);
    return "aceito";
  } catch (e) { return `${e.code}:${e.detail ?? ""}:${/Pedido repetido/.test(e.message)}`; }
};
const idade = (db, ag, seg) => db.query("update xml_agendamentos set criado_em = now() - make_interval(secs => $2) where id=$1", [ag, seg]);

for (const [seg, esperado] of [[29 * 60 + 30, "repetido"], [30 * 60 + 30, "aceito"]]) {
  test(`janela: pedido igual em andamento feito há ${seg} s`, async () => {
    const db = await banco();
    try {
      const ag = await pedido(db, A);
      await idade(db, ag, seg);
      const r = await tentar(db);
      assert.equal(esperado === "aceito" ? r : r.endsWith(":true") && !r.startsWith("PT409") ? "repetido" : r, esperado);
    } finally { await db.close(); }
  });
  // PO-78-29: "o pedido inteiro terminou com sucesso há 5 minutos": a janela do concluído conta do término, não da criação
  test(`janela: pedido igual feito há 2 h e concluído há ${seg} s`, async () => {
    const db = await banco();
    try {
      const ag = await pedido(db, A);
      for (const t of await rows(db, "select id, tentativa_id from xml_atf_reservar_lote('r1', '', 15)")) {
        await rows(db, "select xml_atualizar_tarefa_reservada($1,$2,$3::jsonb)", [t.id, t.tentativa_id, JSON.stringify({ status: "concluido" })]);
      }
      await idade(db, ag, 2 * 3600);
      await db.query("update xml_tarefas set concluido_em = now() - make_interval(secs => $2) where agendamento_id=$1", [ag, seg]);
      const r = await tentar(db);
      assert.equal(esperado === "aceito" ? r : r.startsWith("PT409") ? "repetido" : r, esperado);
    } finally { await db.close(); }
  });
}

test("término informado é o da última empresa a terminar; sem hora de término, vale a hora do pedido", async () => {
  const db = await banco();
  try {
    const ag = await pedido(db, A);
    for (const t of await rows(db, "select id, tentativa_id from xml_atf_reservar_lote('r1', '', 15)")) {
      await rows(db, "select xml_atualizar_tarefa_reservada($1,$2,$3::jsonb)", [t.id, t.tentativa_id, JSON.stringify({ status: "concluido" })]);
    }
    const ids = (await rows(db, "select id from xml_tarefas where agendamento_id=$1 order by id", [ag])).map((x) => x.id);
    await db.query(`update xml_tarefas set concluido_em = now() - case when id=$1 then interval '3 minutes' else interval '10 minutes' end
      where agendamento_id=$2`, [ids[1], ag]);
    const fim = (await rows(db, `select to_char(max(concluido_em) at time zone 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS"Z"') f from xml_tarefas where agendamento_id=$1`, [ag]))[0].f;
    assert.equal(await tentar(db), `PT409:${fim}:true`);
    await db.query("update xml_tarefas set concluido_em = null where agendamento_id=$1", [ag]);
    const criado = (await rows(db, `select to_char(criado_em at time zone 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS"Z"') f from xml_agendamentos where id=$1`, [ag]))[0].f;
    assert.equal(await tentar(db), `PT409:${criado}:true`);
  } finally { await db.close(); }
});

test("caixa ocupada: com 1h59 de espera ainda volta à fila; com 2h01 não", async () => {
  const db = await banco();
  try {
    await pedido(db, A);
    const [t] = await rows(db, "select id, tentativa_id from xml_atf_reservar_lote('r1', '', 1)");
    await rows(db, "select xml_atualizar_tarefa_reservada($1,$2,$3::jsonb)", [t.id, t.tentativa_id,
      JSON.stringify({ detalhes: { nfe_saida: { situacao: "andamento", mensagem: "consultando no ATF" } } })]);
    await db.query("update xml_tarefas set adiada_desde = now() - interval '119 minutes' where id=$1", [t.id]);
    assert.equal((await rows(db, "select xml_tarefa_adiar($1,$2,'caixa em uso') r", [t.id, t.tentativa_id]))[0].r, true);
    const [d] = await rows(db, "select status, detalhes, tentar_novamente_em > now() + interval '9 minutes' espera from xml_tarefas where id=$1", [t.id]);
    assert.deepEqual(d, { status: "pendente", detalhes: {}, espera: true });
    await db.query("update xml_tarefas set tentar_novamente_em = now(), adiada_desde = now() - interval '121 minutes' where id=$1", [t.id]);
    const [t2] = await rows(db, "select id, tentativa_id from xml_atf_reservar_lote('r1', '', 15)");
    assert.equal(t2.id, t.id);
    assert.equal((await rows(db, "select xml_tarefa_adiar($1,$2,'caixa em uso') r", [t2.id, t2.tentativa_id]))[0].r, false);
  } finally { await db.close(); }
});

test("repetição automática deixa de fora a empresa cujo cadastro mudou durante a coleta; as outras se repetem", async () => {
  const db = await banco();
  try {
    const ag = await pedido(db, A);
    const ts = await rows(db, `select l.id, l.tentativa_id, e.nome from xml_atf_reservar_lote('r1', '', 15) l
      join xml_tarefas t on t.id = l.id join xml_empresas e on e.id = t.empresa_id order by e.nome`);
    assert.equal(ts.length, 2);
    await db.query("update xml_empresas set ie = '160199999' where nome = $1 and org_id = $2", [ts[0].nome, A]);
    for (const t of ts) {
      const r = await rows(db, "select xml_atualizar_tarefa_reservada($1,$2,$3::jsonb) r", [t.id, t.tentativa_id,
        JSON.stringify({ status: "erro", detalhes: { nfe_saida: { situacao: "erro", mensagem: "falha fictícia" } } })]);
      assert.equal(r[0].r, true);
    }
    const filhos = await rows(db, `select e.nome from xml_agendamentos f join xml_tarefas t on t.agendamento_id = f.id
      join xml_empresas e on e.id = t.empresa_id where f.reprocessamento_de = $1 and f.reprocessamento_automatico`, [ag]);
    assert.deepEqual(filhos.map((x) => x.nome), [ts[1].nome]);
  } finally { await db.close(); }
});

test("pedido igual com as empresas ainda esperando o Drive (entregando) é repetido", async () => {
  const db = await banco();
  try {
    const ag = await pedido(db, A);
    // como o robô deixa: coleta feita, arquivos esperando o Drive (sem isso o gatilho veria erro e criaria a repetição)
    await db.query(`update xml_tarefas set status = 'entregando',
      detalhes = '{"nfe_saida":{"situacao":"aguardando_drive","arquivos":1}}' where agendamento_id = $1`, [ag]);
    assert.equal((await rows(db, "select count(*)::int n from xml_agendamentos where reprocessamento_de=$1", [ag]))[0].n, 0);
    const r = await tentar(db, true);
    assert.ok(r.endsWith(":true") && !r.startsWith("PT409"), r);
  } finally { await db.close(); }
});

test("pedido feito antes da migração (repete_erros falso) não ganha repetição automática; pela pessoa, sim", async () => {
  const db = await banco();
  try {
    const ag = await pedido(db, A);
    await db.query("update xml_agendamentos set repete_erros = false where id = $1", [ag]);
    for (const t of await rows(db, "select id, tentativa_id from xml_atf_reservar_lote('r1', '', 15)")) {
      await rows(db, "select xml_atualizar_tarefa_reservada($1,$2,$3::jsonb)", [t.id, t.tentativa_id,
        JSON.stringify({ status: "erro", detalhes: { nfe_saida: { situacao: "erro", mensagem: "falha fictícia" } } })]);
    }
    assert.equal((await rows(db, "select count(*)::int n from xml_agendamentos where reprocessamento_de=$1", [ag]))[0].n, 0);
    assert.ok((await rows(db, "select xml_criar_reprocessamento_sefaz($1, false) r", [ag]))[0].r);
  } finally { await db.close(); }
});

test("CT-e: pedido igual com CT-e ainda em andamento é repetido (a comparação expande cte em cte_rem e cte_dest)", async () => {
  const db = await banco();
  try {
    const cte = async () => rows(db, `select xml_agendar_pedido($1::uuid, null, $2::date, $2::date, now(), 'sefaz', 'x', $3::jsonb, null, true) r`,
      [A, mes(), JSON.stringify((await rows(db, "select id from xml_empresas where org_id=$1 order by nome", [A])).map((x) => ({ id: x.id, tipos: ["cte"] })))]);
    await cte();
    await assert.rejects(cte(), /Pedido repetido/);
  } finally { await db.close(); }
});

test("\"Reprocessar agora\": pedido igual marcado para amanhã não está em andamento e não tira a empresa da repetição", async () => {
  const db = await banco();
  try {
    const ag = await pedido(db, A);
    for (const t of await rows(db, "select id, tentativa_id from xml_atf_reservar_lote('r1', '', 15)")) {
      await rows(db, "select xml_atualizar_tarefa_reservada($1,$2,$3::jsonb)", [t.id, t.tentativa_id,
        JSON.stringify({ status: "erro", detalhes: { nfe_saida: { situacao: "erro", mensagem: "falha fictícia" } } })]);
    }
    await rows(db, `select xml_agendar_pedido($1::uuid, null, $2::date, $2::date, now() + interval '2 days', 'sefaz', 'x', $3::jsonb, null, true)`,
      [A, mes(), await empresasA(db)]);
    const [r] = await rows(db, "select xml_criar_reprocessamento_sefaz($1, false) r", [ag]);
    assert.ok(r.r);
    assert.equal((await rows(db, "select count(*)::int n from xml_tarefas where agendamento_id=$1 and status='pendente'", [r.r]))[0].n, 2);
  } finally { await db.close(); }
});

test("pedido novo de um mês não tira serviços da repetição automática de outro mês", async () => {
  const db = await banco();
  try {
    const mesAtras = (n) => { const h = new Date(); return new Date(Date.UTC(h.getUTCFullYear(), h.getUTCMonth() - n, 1)).toISOString().slice(0, 10); };
    const pedir = async (m) => (await rows(db, `select xml_agendar_pedido($1::uuid, null, $2::date, $2::date, now(), 'sefaz', 'x', $3::jsonb, null, true) r`,
      [A, m, await empresasA(db)]))[0].r[0];
    const antigo = await pedir(mesAtras(3));
    for (const t of await rows(db, "select id, tentativa_id from xml_atf_reservar_lote('r1', '', 15)")) {
      await rows(db, "select xml_atualizar_tarefa_reservada($1,$2,$3::jsonb)", [t.id, t.tentativa_id,
        JSON.stringify({ status: "erro", detalhes: { nfe_saida: { situacao: "erro", mensagem: "falha fictícia" } } })]);
    }
    const automatica = async () => rows(db, `select t.status, t.tipos, g.total from xml_agendamentos g join xml_tarefas t on t.agendamento_id = g.id
      where g.reprocessamento_de = $1 and g.reprocessamento_automatico order by t.id`, [antigo]);
    const antes = await automatica();
    assert.equal(antes.length, 2);
    await pedir(mesAtras(1));
    assert.deepEqual(await automatica(), antes);
  } finally { await db.close(); }
});
