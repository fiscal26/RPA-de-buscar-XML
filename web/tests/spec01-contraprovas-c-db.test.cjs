// SPEC 01 rodada 5 (revisor C): contraprovas do banco. PGlite em memória, dados fictícios.
const { test } = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const { PGlite } = require("@electric-sql/pglite");
const { pgcrypto } = require("@electric-sql/pglite/contrib/pgcrypto");

const schema = fs.readFileSync(path.join(__dirname, "../supabase/schema.sql"), "utf8").replace(/\r\n/g, "\n");
const A = "00000000-0000-4000-8000-0000000000a1";
const CNPJ = "11222333000181";
const mes = () => new Date().toISOString().slice(0, 7) + "-01";
const auth = `create schema auth; create table auth.users(id uuid primary key);
  create role anon; create role authenticated; create role service_role bypassrls;
  create function auth.uid() returns uuid language sql stable as $$select null::uuid$$;`;

async function banco() {
  const db = new PGlite({ extensions: { pgcrypto } });
  await db.exec(auth); await db.exec(schema);
  await db.exec(`insert into organizacoes(id,nome,ativo) values('${A}','Esc 1',true);
    insert into xml_acessos(org_id,login,senha_cifrada) values('${A}','login1','v1:x');
    insert into xml_empresas(org_id,ie,cnpj,nome,acesso_id,tipos)
      select '${A}','160123451','${CNPJ}','Emp 1',id,array['nfe_saida'] from xml_acessos where org_id='${A}';
    insert into xml_nfse_certificados(org_id,cnpj,nome,pfx_cifrado,senha_cifrada) values ('${A}','${CNPJ}','M','v2:p','v1:s');
    insert into xml_nfe_monitor(org_id,cnpj,nome,proxima_consulta) values ('${A}','${CNPJ}','Emp 1',now()-interval '1 minute');`);
  return db;
}
const um = async (db, sql, p) => (await db.query(sql, p)).rows[0];

// C-3: a entrega grava o motivo para 02/04 decidirem entre suspender (retomar) e descartar.
// Um escritório suspenso cuja reserva já venceu (o caso normal: C-2 diz que ela fica vencida até a reativação)
// deveria continuar sendo identificado como escritório inativo.
test("CP-C4: suspenso com reserva vencida: motivo da recusa", async () => {
  const db = await banco();
  try {
    await db.query(`select xml_agendar_periodo($1::uuid, null, $2::date, $2::date, now(), 'sefaz', 'x',
       (select jsonb_agg(jsonb_build_object('id', id, 'tipos', array['nfe_saida'])) from xml_empresas where org_id=$1::uuid), null)`,
    [A, mes()]);
    const t = (await db.query("select id, tentativa_id from xml_atf_reservar_lote('r', '', 15)")).rows[0];
    assert.ok(t);
    await db.query("update organizacoes set ativo=false where id=$1", [A]);
    await db.query("update xml_tarefas set reserva_ate = now() - interval '1 second' where id=$1", [t.id]);
    const m = (await um(db, "select xml_tarefa_motivo_recusa($1,$2) m", [t.id, t.tentativa_id])).m;
    console.log("motivo devolvido para suspenso + reserva vencida:", m);
    assert.equal(m, "escritorio_inativo");
  } finally { await db.close(); }
});

// Recebidas: a devolução por prazo dentro de xml_nfe_pegar_monitor não exige escritório ativo (diferente das tarefas).
test("CP-C5: recebidas de escritório suspenso com reserva vencida voltam à fila", async () => {
  const db = await banco();
  try {
    const m = (await db.query("select id, tentativa_id from xml_nfe_pegar_monitor('r', 5)")).rows[0];
    assert.ok(m);
    await db.query("update organizacoes set ativo=false where id=$1", [A]);
    await db.query("update xml_nfe_monitor set iniciado_em = now() - interval '91 minutes' where id=$1", [m.id]);
    const outra = (await db.query("select id from xml_nfe_pegar_monitor('r', 5)")).rows;
    const estado = await um(db, "select status, tentativa_id from xml_nfe_monitor where id=$1", [m.id]);
    console.log("estado do monitor suspenso após vencer:", estado, "reservados:", outra.length);
    assert.equal(outra.length, 0, "suspenso não é reservado de novo");
  } finally { await db.close(); }
});

// PO-78-28 (revisor C): a coluna nova só é escrita pelo robô. O administrador do portal (authenticated, RLS) lê a
// situação, mas não marca "Suspenso" por conta própria, nem direto na tabela nem pela função do robô.
test("CP-S4: authenticated (admin) lê suspensao_efetiva_em e não consegue marcá-la", async () => {
  const db = new PGlite({ extensions: { pgcrypto } });
  const U = "00000000-0000-4000-8000-00000000ad01";
  const M = "00000000-0000-4000-8000-00000000ad02";
  const B = "00000000-0000-4000-8000-0000000000b1";
  try {
    await db.exec(auth.replace("select null::uuid", "select nullif(current_setting('t.uid', true), '')::uuid"));
    // privilégios padrão do Supabase: tabelas e funções novas abertas a anon/authenticated (o RLS e os revoke decidem)
    await db.exec(`grant usage on schema public, auth to anon, authenticated, service_role;
      alter default privileges in schema public grant all on tables to anon, authenticated, service_role;
      alter default privileges in schema public grant all on functions to anon, authenticated, service_role;`);
    await db.exec(schema);
    await db.exec(`insert into organizacoes(id,nome,ativo) values('${A}','Esc 1',true),('${B}','Esc 2',true);
      insert into auth.users values ('${U}'),('${M}');
      insert into perfis(id,org_id,nome,papel) values ('${U}',null,'Adm','admin'),('${M}','${B}','Colab','usuario');
      update organizacoes set ativo=false where id='${A}';`);
    const tentar = async (sql) => { try { return (await db.query(sql)).affectedRows ?? 0; } catch { return "negado"; } };
    await db.exec(`set role authenticated; select set_config('t.uid', '${U}', false);`);
    const lidas = (await db.query("select id, ativo, suspensao_efetiva_em from organizacoes order by id")).rows;
    assert.deepEqual(lidas.map((x) => [x.id, x.ativo, x.suspensao_efetiva_em]), [[A, false, null], [B, true, null]]);
    const direto = await tentar(`update organizacoes set suspensao_efetiva_em=now() where id='${A}'`);
    assert.ok(direto === 0 || direto === "negado", `update direto: ${direto}`);
    assert.equal(await tentar(`select xml_confirmar_suspensoes(array['${A}']::uuid[])`), "negado");
    await db.exec(`select set_config('t.uid', '${M}', false);`);
    const doMembro = (await db.query("select id from organizacoes")).rows.map((x) => x.id);
    assert.deepEqual(doMembro, [B], "membro só lê o próprio escritório");
    await db.exec("reset role");
    assert.equal((await um(db, `select suspensao_efetiva_em from organizacoes where id='${A}'`)).suspensao_efetiva_em, null);
  } finally { await db.close(); }
});

// Rodada 5 (revisor C, 22/12/2026): marca da suspensão (migração 20261222100000).
async function bancoMarca() {
  const db = new PGlite({ extensions: { pgcrypto } });
  await db.exec(auth); await db.exec(schema);
  await db.exec(`insert into organizacoes(id,nome,ativo) values('${A}','Esc 1',true),('00000000-0000-4000-8000-0000000000b1','Esc 2',true);
    update organizacoes set ativo=false;`);
  return db;
}

test("CP-S6: a marca vai e volta pelo JSON (como no PostgREST) sem perder precisão e confirma", async () => {
  const db = await bancoMarca();
  try {
    const { m } = await um(db, `select to_jsonb(suspensa_em) #>> '{}' m from organizacoes where id=$1`, [A]);
    assert.match(m, /\.\d{1,6}\+00:00$|\d{2}:\d{2}:\d{2}\+00:00$/, m);
    assert.equal((await um(db, "select xml_confirmar_suspensoes(array[$1]::uuid[], array[$2]::timestamptz[]) n", [A, m])).n, 1);
  } finally { await db.close(); }
});

test("CP-S7: reaplicar a migração não muda a marca nem a confirmação", async () => {
  const db = await bancoMarca();
  try {
    const antes = await um(db, `select suspensa_em::text m from organizacoes where id=$1`, [A]);
    await db.exec(fs.readFileSync(path.join(__dirname, "../supabase/migrations/20261222100000_confirmacao_da_suspensao_conferida.sql"), "utf8"));
    assert.deepEqual(await um(db, `select suspensa_em::text m from organizacoes where id=$1`, [A]), antes);
  } finally { await db.close(); }
});

// C14-P3-02: listas de tamanhos diferentes são aceitas; unnest completa a menor com nulo, e um escritório sem marca
// na chamada é confirmado se a marca dele no banco for nula (suspenso antes da migração). O robô sempre manda as duas
// do mesmo tamanho; a função deveria recusar a chamada malformada.
test("CP-S8 (C14-P3-02): listas de tamanhos diferentes são recusadas", { todo: "C14-P3-02" }, async () => {
  const db = await bancoMarca();
  try {
    await db.exec(`alter table organizacoes disable trigger organizacoes_suspensao_recomeca;
      update organizacoes set suspensa_em=null; alter table organizacoes enable trigger organizacoes_suspensao_recomeca;`);
    let n;
    try { n = (await um(db, "select xml_confirmar_suspensoes(array[$1,$2]::uuid[], array[null]::timestamptz[]) n",
      [A, "00000000-0000-4000-8000-0000000000b1"])).n; } catch { n = "recusada"; }
    assert.equal(n, "recusada");
  } finally { await db.close(); }
});
