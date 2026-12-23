// Testes de regressão escritos a partir da mutação manual de R27, R28 e Spec 02 (Papel B, Quality Engineering).
// Cada teste mata um mutante que sobrevivia aos testes anteriores. Dados fictícios, banco PGlite em memória.
const { test } = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const { PGlite } = require("@electric-sql/pglite");
const { pgcrypto } = require("@electric-sql/pglite/contrib/pgcrypto");

const schema = fs.readFileSync(path.join(__dirname, "../supabase/schema.sql"), "utf8");
const A = "00000000-0000-4000-8000-0000000000a1";
const B = "00000000-0000-4000-8000-0000000000b1";
const auth = `create schema auth; create table auth.users(id uuid primary key);
  create role anon; create role authenticated; create role service_role bypassrls;
  create function auth.uid() returns uuid language sql stable as $$select null::uuid$$;`;
const mes = (d) => d.toISOString().slice(0, 7) + "-01";
const hoje = new Date();
const m1 = mes(hoje);
const m0 = mes(new Date(Date.UTC(hoje.getUTCFullYear(), hoje.getUTCMonth() - 1, 1)));

async function banco({ nfse = false, bAtivo = true } = {}) {
  const db = new PGlite({ extensions: { pgcrypto } });
  await db.exec(auth);
  await db.exec(schema);
  await db.exec(`insert into organizacoes(id,nome,ativo) values('${A}','Esc 1',true),('${B}','Esc 2',${bAtivo});`);
  for (const [org, n] of [[A, "1"], [B, "2"]]) {
    await db.exec(`insert into xml_acessos(org_id,login,senha_cifrada) values('${org}','login${n}','v1:x');
      insert into xml_empresas(org_id,ie,cnpj,nome,acesso_id,tipos)
        select '${org}','16012345${n}','1122233300018${n}','Emp ${n}',id,array['nfe_saida','nfe_entrada'] from xml_acessos where org_id='${org}';`);
    if (nfse) {
      await db.exec(`insert into xml_nfse_certificados(org_id,cnpj,nome,pfx_cifrado,senha_cifrada) values ('${org}','1122233${n}000100','M','v2:p','v1:s');
        insert into xml_nfse_empresas(org_id,cnpj,nome,tipos) values
          ('${org}','1122233${n}000181','N ${n}a',array['nfse_emitidas']),('${org}','1122233${n}000262','N ${n}b',array['nfse_emitidas']);`);
    }
  }
  return db;
}
const agendar = (db, org, mesISO, tipos = ["nfe_saida"], origem = "sefaz") => db.query(
  `select xml_agendar_periodo($1::uuid, null, $2::date, $2::date, now(), $4, 'x',
     (select jsonb_agg(jsonb_build_object('id', id, 'tipos', $3::text[])) from ${origem === "sefaz" ? "xml_empresas" : "xml_nfse_empresas"} where org_id=$1::uuid), null) r`,
  [org, mesISO, tipos, origem]);
const rows = async (db, sql, p) => (await db.query(sql, p)).rows;
const admin = (db) => db.exec("create or replace function public.sou_admin() returns boolean language sql as 'select true'");

// ---------------------------------------------------------------- R27
test("R27 (mutante NF-e recebidas): escritório inativo não tem monitor 'processando' em NENHUMA das 3 tabelas e volta a ser reservável ao reativar", async () => {
  const db = await banco({ bAtivo: false });
  try {
    const antes = "now() - interval '1 minute'";
    await db.exec(`insert into xml_nfse_certificados(org_id,cnpj,nome,pfx_cifrado,senha_cifrada) values
        ('${A}','11222333000100','M','v2:p','v1:s'),('${B}','44555666000100','M','v2:p','v1:s');
      insert into xml_nfce_monitor(org_id,cnpj,nome,uf,cuf,xml_referencia,proxima_consulta) values
        ('${A}','11222333000181','A','RN','24','<x/>',${antes}),('${B}','44555666000181','B','RN','24','<x/>',${antes});
      insert into xml_nfce_series(monitor_id,serie,chave_referencia) select id,'001',lpad('1',44,'0') from xml_nfce_monitor;
      insert into xml_nfe_emit_monitor(org_id,cnpj,nome,uf,cuf,proxima_consulta) values
        ('${A}','11222333000181','A','RN','24',${antes}),('${B}','44555666000181','B','RN','24',${antes});
      insert into xml_nfe_emit_series(monitor_id,serie,chave_referencia) select id,'001',lpad('1',44,'0') from xml_nfe_emit_monitor;
      insert into xml_nfe_monitor(org_id,cnpj,nome,proxima_consulta) values
        ('${A}','11222333000181','A',${antes}),('${B}','44555666000181','B',${antes});`);
    for (const f of ["xml_nfce_pegar_monitor", "xml_nfe_emit_pegar_monitor", "xml_nfe_pegar_monitor"]) {
      assert.deepEqual((await rows(db, `select org_nome from ${f}('r', 20)`)).map((x) => x.org_nome), ["Ativo".replace("Ativo", "Esc 1")], f);
    }
    for (const t of ["xml_nfce_monitor", "xml_nfe_emit_monitor", "xml_nfe_monitor"]) {
      const r = await rows(db, `select org_id, status from ${t} order by org_id`);
      assert.deepEqual(r.map((x) => x.status === "processando"), [true, false], `${t}: só o escritório ativo pode ficar 'processando'`);
    }
    // reativar o escritório: o monitor volta a ser reservável (o bloqueio é só pelo ativo da organização)
    await db.exec(`update organizacoes set ativo=true where id='${B}'; update xml_nfe_monitor set status='fila'`);
    const r = await rows(db, "select org_nome from xml_nfe_pegar_monitor('r2', 20)");
    assert.ok(r.some((x) => x.org_nome === "Esc 2"), "após reativar, o escritório B é reservado");
  } finally { await db.close(); }
});

// ---------------------------------------------------------------- R28
test("R28 (mutantes b, c, f, g): só a tentativa vigente, ativa, dentro dos 90 min e em 'processando' conclui o monitor de NF-e recebidas", async () => {
  const db = await banco();
  try {
    await db.exec(`insert into xml_nfse_certificados(org_id,cnpj,nome,pfx_cifrado,senha_cifrada) values ('${A}','11222333000100','M','v2:p','v1:s');
      insert into xml_nfe_monitor(org_id,cnpj,nome,proxima_consulta) values ('${A}','11222333000181','A', now() - interval '1 minute');`);
    const conc = (id, t) => db.query("select xml_nfe_concluir($1, 7, 9, '[]', 'ok', 'x', 0, $2) r", [id, t]).then((x) => x.rows[0].r);
    const estado = async () => (await db.query("select status, tentativa_id, ultimo_nsu from xml_nfe_monitor")).rows[0];
    const T = (await rows(db, "select id, tentativa_id from xml_nfe_pegar_monitor('a', 1)"))[0];

    // (b) linha 'processando' legada, sem tentativa gravada: chamada sem tentativa não pode concluir (null is not distinct from null)
    await db.exec("update xml_nfe_monitor set tentativa_id = null");
    assert.equal(await conc(T.id, null), 0, "p_tentativa nula nunca conclui, nem para linha legada sem tentativa");
    assert.equal((await estado()).status, "processando");
    await db.query("update xml_nfe_monitor set tentativa_id = $1", [T.tentativa_id]);

    // (c) a própria tentativa, mas vencida (91 min) e sem que outra tenha reservado: não conclui; com 89 min conclui (fronteira)
    await db.exec("update xml_nfe_monitor set iniciado_em = now() - interval '91 minutes'");
    assert.equal(await conc(T.id, T.tentativa_id), 0, "tentativa vencida há 91 min não conclui mesmo sem sucessora");
    assert.equal((await estado()).status, "processando");

    // (g) monitor desativado enquanto rodava: o retorno é descartado
    await db.exec("update xml_nfe_monitor set iniciado_em = now() - interval '89 minutes', ativo = false");
    assert.equal(await conc(T.id, T.tentativa_id), 0, "monitor inativo não conclui");
    assert.equal(Number((await estado()).ultimo_nsu), 0);

    // (f) status diferente de 'processando' com tentativa igual (estado incoerente): não conclui
    await db.exec("update xml_nfe_monitor set ativo = true, status = 'fila'");
    assert.equal(await conc(T.id, T.tentativa_id), 0, "só conclui quem está 'processando'");
    assert.equal(Number((await estado()).ultimo_nsu), 0);

    // controle positivo: 89 min, ativo, processando, tentativa certa => conclui e libera a tentativa
    await db.exec("update xml_nfe_monitor set status = 'processando'");
    assert.ok((await conc(T.id, T.tentativa_id)) >= 0);
    const f = await estado();
    assert.deepEqual([f.status, f.tentativa_id, Number(f.ultimo_nsu)], ["ok", null, 7]);
    // retorno repetido da mesma tentativa já concluída: recusado
    assert.equal(await conc(T.id, T.tentativa_id), 0);
  } finally { await db.close(); }
});

test("R28: devolver o monitor ao 'fila' (robô) e reservar de novo gera tentativa nova; a antiga fica inválida", async () => {
  const db = await banco();
  try {
    await db.exec(`insert into xml_nfse_certificados(org_id,cnpj,nome,pfx_cifrado,senha_cifrada) values ('${A}','11222333000100','M','v2:p','v1:s');
      insert into xml_nfe_monitor(org_id,cnpj,nome,proxima_consulta) values ('${A}','11222333000181','A', now() - interval '1 minute');`);
    const T1 = (await rows(db, "select id, tentativa_id from xml_nfe_pegar_monitor('a', 1)"))[0];
    await db.exec("update xml_nfe_monitor set status='fila', iniciado_em=null, robo=null, tentativa_id=null"); // o que Portal.devolver_monitor faz
    const T2 = (await rows(db, "select id, tentativa_id from xml_nfe_pegar_monitor('b', 1)"))[0];
    assert.notEqual(T1.tentativa_id, T2.tentativa_id);
    assert.equal((await db.query("select xml_nfe_concluir($1,5,5,'[]','ok','',0,$2) r", [T1.id, T1.tentativa_id])).rows[0].r, 0);
    assert.equal((await rows(db, "select status from xml_nfe_monitor"))[0].status, "processando");
  } finally { await db.close(); }
});

// ---------------------------------------------------------------- Spec 02: fila
test("Spec 02 / NFS-e: reservar_lote com dois agendamentos do mesmo escritório reserva um só; o outro escritório avança; só um agendamento por lote", async () => {
  const db = await banco({ nfse: true });
  try {
    await agendar(db, A, m0, ["nfse_emitidas"], "nfse"); // mais antigo
    await agendar(db, A, m1, ["nfse_emitidas"], "nfse");
    await agendar(db, B, m1, ["nfse_emitidas"], "nfse");
    // a NFS-e reserva, numa só chamada, um agendamento POR escritório (os dois escritórios andam juntos)
    const r1 = await rows(db, "select id, org_id from xml_nfse_reservar_lote('r1', 10)");
    assert.equal(r1.length, 4, "2 empresas do agendamento mais antigo do escritório A + 2 do escritório B");
    const ags = await rows(db, "select org_id, count(distinct agendamento_id)::int n from xml_tarefas where status='processando' group by org_id");
    assert.deepEqual(ags.map((x) => x.n), [1, 1], "um único agendamento ativo por escritório");
    const antigo = (await rows(db, "select competencia from xml_agendamentos where id = (select agendamento_id from xml_tarefas where org_id=$1 and status='processando' limit 1)", [A]))[0].competencia;
    assert.equal(new Date(antigo).toISOString().slice(0, 10), m0, "o mais antigo vai primeiro");
    assert.equal((await rows(db, "select id from xml_nfse_reservar_lote('r2', 10)")).length, 0, "os dois escritórios já têm tarefa ativa; o 2º agendamento de A espera");
    const porOrg = await rows(db, "select org_id, count(distinct agendamento_id)::int n from xml_tarefas where status='processando' group by org_id");
    assert.ok(porOrg.every((x) => x.n === 1), JSON.stringify(porOrg));
  } finally { await db.close(); }
});

test("Spec 02: reserva vencida libera o escritório (volta a ser reservável), reserva viva continua bloqueando; vale para ATF e NFS-e", async () => {
  const db = await banco({ nfse: true });
  try {
    for (const [origem, reservar, tipos] of [
      ["sefaz", "select id, tentativa_id, org_id from xml_atf_reservar_lote($1, '', 15)", ["nfe_saida"]],
      ["nfse", "select id, tentativa_id, org_id from xml_nfse_reservar_lote($1, 10)", ["nfse_emitidas"]]]) {
      await db.exec("delete from xml_tarefas; delete from xml_agendamentos");
      await agendar(db, A, m1, tipos, origem);
      await agendar(db, A, m0, tipos, origem);
      const t1 = (await rows(db, reservar, ["r1"]));
      assert.ok(t1.length >= 1, origem);
      await db.exec("update xml_tarefas set reserva_ate = now() + interval '5 minutes' where status='processando'");
      assert.equal((await rows(db, reservar, ["r2"])).length, 0, `${origem}: reserva viva bloqueia o escritório`);
      await db.exec("update xml_tarefas set reserva_ate = now() - interval '1 minute' where status='processando'");
      const t2 = await rows(db, reservar, ["r3"]);
      assert.ok(t2.length >= 1, `${origem}: reserva vencida libera o escritório`);
      assert.ok(t2.every((x) => !t1.some((y) => y.tentativa_id === x.tentativa_id)), `${origem}: tentativa nova`);
      const n = (await rows(db, "select count(distinct agendamento_id)::int n from xml_tarefas where status='processando' and org_id=$1", [A]))[0].n;
      assert.equal(n, 1, `${origem}: um agendamento ativo por escritório depois do reaproveitamento`);
    }
  } finally { await db.close(); }
});

// ---------------------------------------------------------------- Spec 02: janela de 30 min
test("Spec 02: janela de 30 minutos nas fronteiras (29m59s bloqueia, 30m01s libera) e é por escritório, competência e origem", async () => {
  const db = await banco({ nfse: true });
  try {
    await agendar(db, A, m1);
    const idade = (s) => db.exec(`update xml_agendamentos set criado_em = now() - interval '${s} seconds' where org_id='${A}'`);
    await idade(29 * 60 + 59);
    await assert.rejects(agendar(db, A, m1), /Pedido repetido/, "29m59s: ainda bloqueado");
    await idade(29 * 60);
    await assert.rejects(agendar(db, A, m1), /Pedido repetido/, "29m: bloqueado");
    await idade(30 * 60 + 1);
    await agendar(db, A, m1); // 30m01s: liberado
    // origem diferente e competência diferente não colidem
    await agendar(db, A, m1, ["nfse_emitidas"], "nfse");
    await agendar(db, A, m0);
    // um pedido que NÃO está contido no anterior (tipo extra) é um pedido diferente
    await agendar(db, A, m1, ["nfe_saida", "nfe_entrada"]);
    // e um subconjunto do que já foi pedido é repetido
    await assert.rejects(agendar(db, A, m1, ["nfe_saida"]), /Pedido repetido/);
    // pedido com o mesmo conteúdo para o mês 31 min depois de cancelado ou concluído? concluído também deve bloquear até 30 min
    await db.exec(`update xml_tarefas set status='concluido' where org_id='${A}'`);
    await assert.rejects(agendar(db, A, m1, ["nfe_saida"]), /Pedido repetido/, "tarefa concluída recente ainda conta como pedido ativo");
  } finally { await db.close(); }
});

// ---------------------------------------------------------------- Spec 02: cancelamento
test("Spec 02: cancelamento em andamento seguido de retorno tardio real (atualizar e devolver) não ressuscita nem altera a tarefa", async () => {
  const db = await banco();
  try {
    await agendar(db, A, m1);
    const t = (await rows(db, "select id, tentativa_id from xml_atf_reservar_lote('r1', '', 15)"))[0];
    const ag = (await rows(db, "select agendamento_id from xml_tarefas where id=$1", [t.id]))[0].agendamento_id;
    // sem ser dono nem admin, o cancelamento não vale (autorização)
    assert.equal((await rows(db, "select xml_cancelar_agendamento($1) n", [ag]))[0].n, 0);
    assert.equal((await rows(db, "select status from xml_tarefas where id=$1", [t.id]))[0].status, "processando");
    await admin(db);
    assert.equal((await rows(db, "select xml_cancelar_agendamento($1) n", [ag]))[0].n, 1);
    // retornos tardios reais do robô com a tentativa que foi cancelada
    const a = (await rows(db, `select xml_atualizar_tarefa_reservada($1, $2, '{"status":"concluido","qtd_xml":42,"mensagem":"tarde"}'::jsonb) r`, [t.id, t.tentativa_id]))[0].r;
    const d = (await rows(db, "select xml_devolver_tarefa_reservada($1, $2) r", [t.id, t.tentativa_id]))[0].r;
    assert.equal(a, false); assert.equal(d, false);
    const l = (await rows(db, "select status, tentativa_id, qtd_xml, mensagem, reserva_ate from xml_tarefas where id=$1", [t.id]))[0];
    assert.deepEqual([l.status, l.tentativa_id, l.qtd_xml, l.reserva_ate], ["cancelado", null, 0, null]);
    assert.equal(l.mensagem, "Cancelado pelo usuário.");
    // cancelada não é reservada de novo e libera o escritório para outro pedido
    assert.equal((await rows(db, "select id from xml_atf_reservar_lote('r2', '', 15)")).length, 0);
    await agendar(db, A, m0);
    assert.equal((await rows(db, "select id from xml_atf_reservar_lote('r3', '', 15)")).length, 1, "o escritório não fica preso pela tarefa cancelada");
    // cancelar de novo é inócuo, e tarefa já concluída não é cancelada
    assert.equal((await rows(db, "select xml_cancelar_agendamento($1) n", [ag]))[0].n, 0);
    await db.exec("update xml_tarefas set status='concluido' where status='processando'");
    const ag2 = (await rows(db, "select id from xml_agendamentos where competencia=$1::date", [m0]))[0].id;
    assert.equal((await rows(db, "select xml_cancelar_agendamento($1) n", [ag2]))[0].n, 0);
    assert.equal((await rows(db, "select count(*)::int n from xml_tarefas where status='concluido'"))[0].n, 1);
  } finally { await db.close(); }
});

test("Spec 02: cancelar de outro escritório (não admin) não cancela; cancelamento da NFS-e em andamento também recusa o retorno tardio", async () => {
  const db = await banco({ nfse: true });
  try {
    await agendar(db, A, m1, ["nfse_emitidas"], "nfse");
    const ts = await rows(db, "select id, tentativa_id from xml_nfse_reservar_lote('r1', 10)");
    assert.ok(ts.length >= 1);
    const ag = (await rows(db, "select agendamento_id from xml_tarefas where id=$1", [ts[0].id]))[0].agendamento_id;
    assert.equal((await rows(db, "select xml_cancelar_agendamento($1) n", [ag]))[0].n, 0, "sem permissão");
    await admin(db);
    assert.equal((await rows(db, "select xml_cancelar_agendamento($1) n", [ag]))[0].n, ts.length);
    for (const x of ts) {
      assert.equal((await rows(db, `select xml_atualizar_tarefa_reservada($1,$2,'{"status":"concluido"}'::jsonb) r`, [x.id, x.tentativa_id]))[0].r, false);
    }
    assert.equal((await rows(db, "select count(*)::int n from xml_tarefas where status='cancelado'"))[0].n, ts.length);
  } finally { await db.close(); }
});

// ---------------------------------------------------------------- Spec 02 + R27 combinados
test("Spec 02 / R27: escritório inativo com o pedido mais antigo não reserva nem bloqueia a fila do escritório ativo (ATF e NFS-e)", async () => {
  const db = await banco({ nfse: true, bAtivo: true });
  try {
    for (const [origem, reservar, tipos] of [
      ["sefaz", "select org_id from xml_atf_reservar_lote('r', '', 15)", ["nfe_saida"]],
      ["nfse", "select org_id from xml_nfse_reservar_lote('r', 10)", ["nfse_emitidas"]]]) {
      await db.exec("delete from xml_tarefas; delete from xml_agendamentos; update organizacoes set ativo=true");
      await agendar(db, B, m0, tipos, origem); // B é o mais antigo...
      await agendar(db, A, m1, tipos, origem);
      await db.exec(`update organizacoes set ativo=false where id='${B}'`); // ...e é suspenso depois de pedir
      const r = await rows(db, reservar);
      assert.ok(r.length >= 1 && r.every((x) => x.org_id === A), `${origem}: só o escritório ativo é servido, sem ser travado pelo inativo`);
      assert.equal((await rows(db, "select count(*)::int n from xml_tarefas where org_id=$1 and status<>'cancelado'", [B]))[0].n, 0, `${origem}: suspender cancela a fila do escritório`);
    }
  } finally { await db.close(); }
});

test("Spec 02 / R27: agendar para escritório inativo é recusado", async () => {
  const db = await banco({ bAtivo: false });
  try {
    await assert.rejects(agendar(db, B, m1), /Escritório inativo/);
    assert.equal((await rows(db, "select count(*)::int n from xml_agendamentos where org_id=$1", [B]))[0].n, 0);
  } finally { await db.close(); }
});


test("Fila do escritório: suspender cancela coleta e fila e não reinicia ao liberar", async () => {
  const db = await banco({ nfse: true });
  try {
    await agendar(db, A, m0);
    const [t] = await rows(db, "select id,tentativa_id from xml_atf_reservar_lote('r', '', 1)");
    await agendar(db, A, m1, ["nfse_emitidas"], "nfse");
    await agendar(db, B, m1);
    await db.query("update organizacoes set ativo=false where id=$1", [A]);
    const fila = await rows(db, "select status,tentativa_id,reserva_ate from xml_tarefas where org_id=$1", [A]);
    assert.equal(fila.length, 3);
    assert.ok(fila.every(x => x.status === 'cancelado' && !x.tentativa_id && !x.reserva_ate), JSON.stringify(fila));
    const [outro] = await rows(db, "select org_id from xml_atf_reservar_lote('r', '', 1)");
    assert.equal(outro.org_id, B);
    await db.query("update organizacoes set ativo=true where id=$1", [A]);
    const [r] = await rows(db, "select xml_atualizar_tarefa_reservada($1,$2,'{}') ok", [t.id,t.tentativa_id]);
    assert.equal(r.ok, false);
    assert.equal((await rows(db, "select id from xml_atf_reservar_lote('r', '', 1)")).length, 0);
    assert.equal((await rows(db, "select id from xml_nfse_reservar_lote('r', 10)")).length, 0);
    await agendar(db, A, m0);
    const [nova] = await rows(db, "select id from xml_atf_reservar_lote('r', '', 1)");
    assert.notEqual(nova.id, t.id);
  } finally { await db.close(); }
});
