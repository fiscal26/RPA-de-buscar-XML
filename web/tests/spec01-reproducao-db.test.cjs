// SPEC 01 (LotiVisse V1.0.0) — reprodução ANTES da correção (papel B). PGlite em memória, dados fictícios.
// Oráculo: estado persistido nas tabelas (status, robo, tentativa, reserva, NSU, notas gravadas), não só o retorno.
//  - 01-B: escritório suspenso (organizacoes.ativo=false) DEPOIS da reserva: nenhuma escrita nova é aceita (inclusive
//    a "renovação" {} que entrega_drive.py usa antes de cada envio ao Drive); outro escritório avança; reativar retoma.
//  - 01-C: A vence (91 min), B reserva, A escreve tarde (sucesso e erro) em cada escritor tardio. B fica intacta.
const { test } = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const { PGlite } = require("@electric-sql/pglite");
const { pgcrypto } = require("@electric-sql/pglite/contrib/pgcrypto");

const schema = fs.readFileSync(path.join(__dirname, "../supabase/schema.sql"), "utf8");
const A = "00000000-0000-4000-8000-0000000000a1"; // escritório que será suspenso
const B = "00000000-0000-4000-8000-0000000000b1"; // outro escritório (deve avançar)
const auth = `create schema auth; create table auth.users(id uuid primary key);
  create role anon; create role authenticated; create role service_role bypassrls;
  create function auth.uid() returns uuid language sql stable as $$select null::uuid$$;`;
const CNPJ = { [A]: "11222333000181", [B]: "44555666000181" };
const mes = () => new Date().toISOString().slice(0, 7) + "-01";

async function banco() {
  const db = new PGlite({ extensions: { pgcrypto } });
  await db.exec(auth); await db.exec(schema);
  for (const [org, n] of [[A, "1"], [B, "2"]]) {
    await db.exec(`insert into organizacoes(id,nome,ativo) values('${org}','Esc ${n}',true);
      insert into xml_acessos(org_id,login,senha_cifrada) values('${org}','login${n}','v1:x');
      insert into xml_empresas(org_id,ie,cnpj,nome,acesso_id,tipos)
        select '${org}','16012345${n}','${CNPJ[org]}','Emp ${n}',id,array['nfe_saida','mei'] from xml_acessos where org_id='${org}';
      insert into xml_nfse_certificados(org_id,cnpj,nome,pfx_cifrado,senha_cifrada) values ('${org}','${CNPJ[org]}','M','v2:p','v1:s');
      insert into xml_nfse_empresas(org_id,cnpj,nome) values ('${org}','${CNPJ[org]}','Emp ${n}');`);
  }
  return db;
}
const q = async (db, sql, p) => (await db.query(sql, p)).rows;
const suspender = (db, org, ativo = false) => db.query("update organizacoes set ativo=$2 where id=$1", [org, ativo]);
const tarefa = async (db, id) => (await q(db, `select status, robo, tentativa_id, reserva_ate, qtd_xml, mensagem, pasta,
  detalhes, tentar_novamente_em from xml_tarefas where id=$1`, [id]))[0];

async function agendarAtf(db, org) {
  await db.query(`select xml_agendar_periodo($1::uuid, null, $2::date, $2::date, now(), 'sefaz', 'x',
     (select jsonb_agg(jsonb_build_object('id', id, 'tipos', array['nfe_saida','mei'])) from xml_empresas where org_id=$1::uuid), null)`,
  [org, mes()]);
}
async function agendarNfse(db, org) {
  await db.exec(`insert into xml_agendamentos(org_id,competencia,executar_em,origem) values ('${org}','${mes()}',now()-interval '1 day','nfse');
    insert into xml_tarefas(org_id,agendamento_id,nfse_empresa_id,ie,tipos)
      select '${org}', a.id, e.id, e.cnpj, array['nfse_emitidas'] from xml_agendamentos a, xml_nfse_empresas e
       where a.org_id='${org}' and a.origem='nfse' and e.org_id='${org}';`);
}
const reservarAtf = async (db, robo) => q(db, `select id, org_id, tentativa_id from xml_atf_reservar_lote($1, '', 15)`, [robo]);
const reservarNfse = async (db, robo) => q(db, `select id, org_id, tentativa_id from xml_nfse_reservar_lote($1, 10)`, [robo]);
const atualizar = async (db, t, tentativa, campos) =>
  (await q(db, "select xml_atualizar_tarefa_reservada($1,$2,$3) r", [t, tentativa, campos]))[0].r;

// ====================================================================================== 01-B — ATF e NFS-e
for (const origem of ["sefaz", "nfse"]) {
  test(`01-B ${origem}: escritório suspenso depois da reserva não conclui, não renova e não autoriza envio ao Drive`, async () => {
    const db = await banco();
    try {
      for (const org of [A, B]) await (origem === "sefaz" ? agendarAtf(db, org) : agendarNfse(db, org));
      const lote = origem === "sefaz" ? [...await reservarAtf(db, "r1"), ...await reservarAtf(db, "r2")]
        : await reservarNfse(db, "r1");
      const ta = lote.find((x) => x.org_id === A), tb = lote.find((x) => x.org_id === B);
      assert.ok(ta && tb, "pré-condição: um lote por escritório");
      await suspender(db, A);
      const antes = await tarefa(db, ta.id);
      const recusas = [];
      if (origem === "sefaz") { // primeiro, para não confundir com a renovação feita por xml_atualizar_tarefa_reservada
        await db.query("select xml_renovar_reservas_atf($1::uuid[])", [[ta.tentativa_id]]);
        if ((await tarefa(db, ta.id)).reserva_ate > antes.reserva_ate) recusas.push("xml_renovar_reservas_atf estendeu a reserva");
      }
      if (await atualizar(db, ta.id, ta.tentativa_id, {})) recusas.push("renovação {} (portão de entrega_drive.py antes do rclone)");
      if (await atualizar(db, ta.id, ta.tentativa_id, { detalhes: { nfe_saida: { situacao: "andamento" } } })) recusas.push("andamento");
      if (await atualizar(db, ta.id, ta.tentativa_id, { status: "concluido", qtd_xml: 7, pasta: "x", mensagem: "fim" })) recusas.push("conclusão");
      const depois = await tarefa(db, ta.id);
      assert.deepEqual(recusas, [], `escritório suspenso ainda aceitou: ${recusas.join("; ")} (estado final ${depois.status}, qtd ${depois.qtd_xml})`);
      assert.equal(depois.status, "cancelado", "PO-78-38: a suspensão cancela a coleta");
      // o outro escritório avança
      assert.equal(await atualizar(db, tb.id, tb.tentativa_id, { status: "concluido", qtd_xml: 1 }), true);
    } finally { await db.close(); }
  });

  test(`01-B ${origem}: suspenso não reserva; outro escritório avança; reativar exige pedido novo (PO-78-38)`, async () => {
    const db = await banco();
    try {
      for (const org of [A, B]) await (origem === "sefaz" ? agendarAtf(db, org) : agendarNfse(db, org));
      const reservar = origem === "sefaz" ? reservarAtf : reservarNfse;
      await suspender(db, A);
      const r = [...await reservar(db, "r1"), ...await reservar(db, "r2")];
      assert.deepEqual([...new Set(r.map((x) => x.org_id))], [B]);
      await suspender(db, A, true);
      assert.deepEqual(await reservar(db, "r3"), [], "liberar não retoma o que a suspensão cancelou");
      await (origem === "sefaz" ? agendarAtf(db, A) : agendarNfse(db, A));
      assert.deepEqual([...new Set((await reservar(db, "r4")).map((x) => x.org_id))], [A], "o pedido novo é atendido");
    } finally { await db.close(); }
  });
}

test("01-B MEI: registro mensal de escritório suspenso depois da reserva não grava", async () => {
  const db = await banco();
  try {
    await agendarAtf(db, A);
    const [ta] = await reservarAtf(db, "r1");
    await suspender(db, A);
    const meses = { [mes().slice(0, 7)]: { saidas: 10, consultado_em: new Date().toISOString() } };
    try {
      await db.query("select xml_mei_registrar_tarefa_reservada($1,$2,$3,$4,$5)", [ta.id, ta.tentativa_id, A, "160123451", meses]);
    } catch { /* recusa por exceção também é aceitável */ }
    assert.equal((await q(db, "select count(*)::int n from xml_mei_meses where org_id=$1", [A]))[0].n, 0);
  } finally { await db.close(); }
});

// ====================================================================================== 01-B — três monitores
const antes1 = "now() - interval '1 minute'";
async function monitores(db) {
  await db.exec(`insert into xml_nfce_monitor(org_id,cnpj,nome,uf,cuf,xml_referencia,proxima_consulta) values
      ('${A}','${CNPJ[A]}','A','RN','24','<x/>',${antes1}),('${B}','${CNPJ[B]}','B','RN','24','<x/>',${antes1});
    insert into xml_nfce_series(monitor_id,serie,chave_referencia) select id,'001',lpad('1',44,'0') from xml_nfce_monitor;
    insert into xml_nfe_emit_monitor(org_id,cnpj,nome,uf,cuf,proxima_consulta) values
      ('${A}','${CNPJ[A]}','A','RN','24',${antes1}),('${B}','${CNPJ[B]}','B','RN','24',${antes1});
    insert into xml_nfe_emit_series(monitor_id,serie,chave_referencia) select id,'001',lpad('1',44,'0') from xml_nfe_emit_monitor;
    insert into xml_nfe_monitor(org_id,cnpj,nome,proxima_consulta) values
      ('${A}','${CNPJ[A]}','A',${antes1}),('${B}','${CNPJ[B]}','B',${antes1});`);
}
const chaveNota = (cnpj, modelo, n = 1) => `242611${cnpj}${modelo}001${String(n).padStart(9, "0")}1${String(n).padStart(8, "0")}0`;
const MON = {
  nfce: {
    tabela: "xml_nfce_monitor", notas: "xml_nfce_notas", pegar: "select id, org_id, tentativa_id from xml_nfce_pegar_monitor($1, 20)",
    concluir: (db, m, st) => q(db, "select xml_nfce_concluir($1,$2,'[]',$3,$4,'x',0,false) r",
      [m.id, m.tentativa_id, JSON.stringify([{ chave: chaveNota(CNPJ[m.org_id], "65"), situacao: "autorizada" }]), st]),
    confirmar: (db, m) => q(db, "select xml_nfce_confirmar($1,$2) r", [m.id, m.tentativa_id]),
    devolver: (db, m) => q(db, "select xml_nfce_devolver($1,$2) r", [m.id, m.tentativa_id]),
  },
  emitidas: {
    tabela: "xml_nfe_emit_monitor", notas: "xml_nfe_emit_notas", pegar: "select id, org_id, tentativa_id from xml_nfe_emit_pegar_monitor($1, 20)",
    concluir: (db, m, st) => q(db, "select xml_nfe_emit_concluir($1,$2,'[]',$3,$4,'x',0,false) r",
      [m.id, m.tentativa_id, JSON.stringify([{ chave: chaveNota(CNPJ[m.org_id], "55"), situacao: "autorizada" }]), st]),
    confirmar: (db, m) => q(db, "select xml_nfe_emit_confirmar($1,$2) r", [m.id, m.tentativa_id]),
    devolver: (db, m) => q(db, "select xml_nfe_emit_devolver($1,$2) r", [m.id, m.tentativa_id]),
  },
  recebidas: {
    tabela: "xml_nfe_monitor", notas: "xml_nfe_notas", pegar: "select m.id, x.org_id, m.tentativa_id from xml_nfe_pegar_monitor($1, 20) m join xml_nfe_monitor x on x.id=m.id",
    concluir: (db, m, st) => q(db, "select xml_nfe_concluir($1, 9, 9, $2, $3, 'x', 0, $4) r",
      [m.id, JSON.stringify([{ chave: chaveNota(CNPJ[m.org_id], "55", 7), completa: true }]), st, m.tentativa_id]),
  },
};
const estadoMon = async (db, tab, id) => (await q(db, `select status, robo, tentativa_id, iniciado_em, mensagem,
  ${tab === "xml_nfe_monitor" ? "ultimo_nsu::int" : "null::int"} as nsu from ${tab} where id=$1`, [id]))[0];
const notasDe = async (db, tab, org) => (await q(db, `select count(*)::int n from ${tab} where org_id=$1`, [org]))[0].n;

for (const [nome, M] of Object.entries(MON)) {
  test(`01-B monitor ${nome}: suspenso durante a execução não grava notas nem conclui; outro avança; reativar retoma`, async () => {
    const db = await banco();
    try {
      await monitores(db);
      const lote = await q(db, M.pegar, ["r1"]);
      const ma = lote.find((x) => x.org_id === A), mb = lote.find((x) => x.org_id === B);
      assert.ok(ma && mb && ma.tentativa_id, "pré-condição: os dois escritórios reservados");
      await suspender(db, A);
      const efeitos = [];
      if (M.confirmar && (await M.confirmar(db, ma))[0].r) efeitos.push("confirmar renovou a reserva");
      await M.concluir(db, ma, "ok");
      if (await notasDe(db, M.notas, A)) efeitos.push(`concluir gravou ${await notasDe(db, M.notas, A)} nota(s)`);
      const ea = await estadoMon(db, M.tabela, ma.id);
      if (ea.nsu) efeitos.push(`NSU avançou para ${ea.nsu}`);
      if (ea.status !== "processando") efeitos.push(`status virou ${ea.status}`);
      assert.deepEqual(efeitos, [], `escritório suspenso: ${efeitos.join("; ")}`);
      // outro escritório avança
      await M.concluir(db, mb, "ok");
      assert.equal(await notasDe(db, M.notas, B), 1);
      // reativar: a empresa volta a ser reservável (depois do prazo da tentativa antiga)
      await suspender(db, A, true);
      await db.query(`update ${M.tabela} set iniciado_em = now() - interval '91 minutes', proxima_consulta = now() - interval '1 minute' where id=$1 and status='processando'`, [ma.id]);
      await db.query(`update ${M.tabela} set proxima_consulta = now() - interval '1 minute' where id=$1`, [ma.id]);
      const retomada = await q(db, M.pegar, ["r2"]);
      assert.ok(retomada.some((x) => x.id === ma.id), "reativado precisa poder ser retomado");
    } finally { await db.close(); }
  });
}

// ====================================================================================== 01-C — escritores tardios
// A reserva, vence (91 min), B reserva, A escreve tarde com sucesso e com erro. B deve ficar intacta.
async function vencerTarefa(db, id) {
  await db.query("update xml_tarefas set iniciado_em = now() - interval '91 minutes', reserva_ate = now() - interval '1 minute' where id=$1", [id]);
}
for (const origem of ["sefaz", "nfse"]) {
  test(`01-C ${origem}: tentativa vencida não altera a reserva nova (atualizar, renovar, devolver, MEI)`, async () => {
    const db = await banco();
    try {
      await (origem === "sefaz" ? agendarAtf(db, A) : agendarNfse(db, A));
      const reservar = origem === "sefaz" ? reservarAtf : reservarNfse;
      const [a] = await reservar(db, "robo-a");
      await vencerTarefa(db, a.id);
      const [b] = await reservar(db, "robo-b");
      assert.equal(b.id, a.id); assert.notEqual(b.tentativa_id, a.tentativa_id);
      const intacta = await tarefa(db, b.id);
      const aceitos = [];
      for (const campos of [{ status: "concluido", qtd_xml: 9, pasta: "a" }, { status: "erro", mensagem: "tarde" }, {}, { detalhes: { x: 1 } }]) {
        if (await atualizar(db, a.id, a.tentativa_id, campos)) aceitos.push(`atualizar ${JSON.stringify(campos)}`);
      }
      if ((await q(db, "select xml_devolver_tarefa_reservada($1,$2) r", [a.id, a.tentativa_id]))[0].r) aceitos.push("devolver");
      if (origem === "sefaz") {
        await db.query("select xml_renovar_reservas_atf($1::uuid[])", [[a.tentativa_id]]);
        const meses = { [mes().slice(0, 7)]: { saidas: 10, consultado_em: new Date().toISOString() } };
        const r = (await q(db, "select xml_mei_registrar_tarefa_reservada($1,$2,$3,$4,$5) r", [a.id, a.tentativa_id, A, "160123451", meses]))[0].r;
        if (r !== null) aceitos.push("mei_registrar");
        assert.equal((await q(db, "select count(*)::int n from xml_mei_meses"))[0].n, 0);
      }
      assert.deepEqual(aceitos, []);
      assert.deepEqual(await tarefa(db, b.id), intacta, "a reserva de B continua intacta");
      assert.equal(await atualizar(db, b.id, b.tentativa_id, { status: "concluido", qtd_xml: 1 }), true, "B conclui");
    } finally { await db.close(); }
  });
}

for (const [nome, M] of Object.entries(MON)) {
  test(`01-C monitor ${nome}: tentativa vencida (91 min) não conclui (ok/erro), não confirma e não devolve a reserva de B`, async () => {
    const db = await banco();
    try {
      await monitores(db);
      const a = (await q(db, M.pegar, ["robo-a"])).find((x) => x.org_id === A);
      await db.query(`update ${M.tabela} set iniciado_em = now() - interval '91 minutes' where id=$1`, [a.id]);
      const b = (await q(db, M.pegar, ["robo-b"])).find((x) => x.id === a.id);
      assert.ok(b && b.tentativa_id !== a.tentativa_id, "pré-condição: B reservou a mesma empresa");
      const intacta = await estadoMon(db, M.tabela, b.id);
      for (const st of ["ok", "erro"]) await M.concluir(db, a, st);
      if (M.confirmar) await M.confirmar(db, a);
      if (M.devolver) await M.devolver(db, a);
      assert.equal(await notasDe(db, M.notas, A), 0, "A tardia não grava notas");
      assert.deepEqual(await estadoMon(db, M.tabela, b.id), intacta, "a reserva de B continua intacta");
    } finally { await db.close(); }
  });
}
