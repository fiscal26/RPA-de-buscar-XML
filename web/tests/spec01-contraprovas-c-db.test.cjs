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
test("CP-C4: suspenso com reserva vencida: motivo da recusa", { todo: "C10-P2-03: motivo devolve tentativa para escritório suspenso com reserva vencida" }, async () => {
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
