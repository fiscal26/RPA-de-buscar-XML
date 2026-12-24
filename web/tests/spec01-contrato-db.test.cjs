// SPEC 01 (LotiVisse V1.0.0) — contrato de tentativa entregue pela frente 01 (papel A). PGlite em memória, dados fictícios.
// Cobre as funções novas da migração 20261218100000 e o ciclo suspender → vencer → reativar (condição C-2 do revisor C).
const { test } = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const { PGlite } = require("@electric-sql/pglite");
const { pgcrypto } = require("@electric-sql/pglite/contrib/pgcrypto");

const schema = fs.readFileSync(path.join(__dirname, "../supabase/schema.sql"), "utf8").replace(/\r\n/g, "\n");
const migracao = fs.readFileSync(path.join(__dirname,
  "../supabase/migrations/20261218100000_tentativa_exige_escritorio_ativo.sql"), "utf8").replace(/\r\n/g, "\n");
const A = "00000000-0000-4000-8000-0000000000a1";
const B = "00000000-0000-4000-8000-0000000000b1";
const CNPJ = { [A]: "11222333000181", [B]: "44555666000181" };
const mes = () => new Date().toISOString().slice(0, 7) + "-01";
const auth = `create schema auth; create table auth.users(id uuid primary key);
  create role anon; create role authenticated; create role service_role bypassrls;
  create function auth.uid() returns uuid language sql stable as $$select null::uuid$$;`;

async function banco() {
  const db = new PGlite({ extensions: { pgcrypto } });
  await db.exec(auth); await db.exec(schema);
  for (const [org, n] of [[A, "1"], [B, "2"]]) {
    await db.exec(`insert into organizacoes(id,nome,ativo) values('${org}','Esc ${n}',true);
      insert into xml_acessos(org_id,login,senha_cifrada) values('${org}','login${n}','v1:x');
      insert into xml_empresas(org_id,ie,cnpj,nome,acesso_id,tipos)
        select '${org}','16012345${n}','${CNPJ[org]}','Emp ${n}',id,array['nfe_saida'] from xml_acessos where org_id='${org}';
      insert into xml_nfse_certificados(org_id,cnpj,nome,pfx_cifrado,senha_cifrada) values ('${org}','${CNPJ[org]}','M','v2:p','v1:s');
      insert into xml_nfe_monitor(org_id,cnpj,nome,proxima_consulta) values ('${org}','${CNPJ[org]}','Emp ${n}',now()-interval '1 minute');`);
  }
  return db;
}
const q = async (db, sql, p) => (await db.query(sql, p)).rows;
const um = async (db, sql, p) => (await q(db, sql, p))[0];
const suspender = (db, org, ativo = false) => db.query("update organizacoes set ativo=$2 where id=$1", [org, ativo]);
async function reservarAtf(db, org) {
  await db.query(`select xml_agendar_periodo($1::uuid, null, $2::date, $2::date, now(), 'sefaz', 'x',
     (select jsonb_agg(jsonb_build_object('id', id, 'tipos', array['nfe_saida'])) from xml_empresas where org_id=$1::uuid), null)`,
  [org, mes()]);
  return (await q(db, "select id, org_id, tentativa_id from xml_atf_reservar_lote('r', '', 15)")).find((x) => x.org_id === org);
}
const motivo = async (db, t, tent) => (await um(db, "select xml_tarefa_motivo_recusa($1,$2) m", [t, tent])).m;

test("migração 20261218100000 está no schema.sql sem alteração", () => {
  assert.ok(schema.includes(migracao));
});

test("motivo da recusa distingue vigente, tentativa, escritório inativo, cancelada e inexistente", async () => {
  const db = await banco();
  try {
    const t = await reservarAtf(db, A);
    assert.ok(t, "pré-condição: tarefa reservada");
    assert.equal(await motivo(db, t.id, t.tentativa_id), null);
    assert.equal(await motivo(db, t.id, "00000000-0000-4000-8000-000000000999"), "tentativa");
    assert.equal(await motivo(db, t.id, null), "tentativa");
    await db.query("update xml_tarefas set reserva_ate = now() - interval '1 second' where id=$1", [t.id]);
    assert.equal(await motivo(db, t.id, t.tentativa_id), "tentativa", "reserva vencida");
    await suspender(db, A);
    assert.equal(await motivo(db, t.id, t.tentativa_id), "escritorio_inativo");
    await suspender(db, A, true);
    assert.equal(await motivo(db, t.id, t.tentativa_id), "suspensa", "PO-78-38: não volta a valer com a liberação");
    await db.query("select xml_pedido_cancelar(agendamento_id, org_id) from xml_tarefas where id=$1", [t.id]);
    assert.equal(await motivo(db, t.id, t.tentativa_id), "cancelada");
    assert.equal(await motivo(db, "00000000-0000-4000-8000-000000000998", t.tentativa_id), "inexistente");
  } finally { await db.close(); }
});

test("C-2: suspenso depois da reserva é cancelado; ao reativar não volta à fila, e só o pedido novo é reservado (PO-78-38)", async () => {
  const db = await banco();
  try {
    const t = await reservarAtf(db, A);
    await suspender(db, A);
    assert.equal(await um(db, "select xml_atualizar_tarefa_reservada($1,$2,'{}') r", [t.id, t.tentativa_id]).then((x) => x.r), false);
    // nem suspenso nem depois de liberado alguma reserva pega a tarefa de A; ela não é apagada
    assert.equal((await q(db, "select id from xml_atf_reservar_lote('r2', '', 15)")).length, 0);
    await suspender(db, A, true);
    assert.equal((await q(db, "select id from xml_atf_reservar_lote('r3', '', 15)")).length, 0);
    assert.equal((await um(db, "select status from xml_tarefas where id=$1", [t.id])).status, "cancelado");
    const nova = await reservarAtf(db, A);
    assert.ok(nova && nova.id !== t.id, "o pedido novo é outra tarefa");
    assert.equal(await um(db, "select xml_atualizar_tarefa_reservada($1,$2,'{}') r", [t.id, t.tentativa_id]).then((x) => x.r), false, "a tentativa antiga continua recusada");
  } finally { await db.close(); }
});

test("recebidas: confirmar exige tentativa vigente e escritório ativo; devolver exige só a tentativa", async () => {
  const db = await banco();
  try {
    const lote = await q(db, "select m.id, x.org_id, m.tentativa_id from xml_nfe_pegar_monitor('r', 20) m join xml_nfe_monitor x on x.id=m.id");
    const ma = lote.find((x) => x.org_id === A), mb = lote.find((x) => x.org_id === B);
    const confirmar = async (m, tent = m.tentativa_id) => (await um(db, "select xml_nfe_confirmar($1,$2) r", [m.id, tent])).r;
    const devolver = async (m, tent = m.tentativa_id) => (await um(db, "select xml_nfe_devolver($1,$2) r", [m.id, tent])).r;
    assert.equal(await confirmar(ma), true);
    assert.equal(await confirmar(ma, null), false);
    assert.equal(await confirmar(ma, mb.tentativa_id), false, "tentativa de outro monitor");
    await suspender(db, A);
    assert.equal(await confirmar(ma), false, "escritório suspenso não confirma");
    assert.equal(await devolver(ma, mb.tentativa_id), false, "devolver com tentativa errada não devolve");
    assert.equal(await devolver(ma), true, "suspenso pode devolver (reduz efeito)");
    const ea = await um(db, "select status, tentativa_id, robo from xml_nfe_monitor where id=$1", [ma.id]);
    assert.deepEqual(ea, { status: "fila", tentativa_id: null, robo: null });
    assert.equal(await devolver(ma), false, "segunda devolução não tem efeito");
    // vencida (91 min): não confirma nem devolve
    await db.query("update xml_nfe_monitor set iniciado_em = now() - interval '91 minutes' where id=$1", [mb.id]);
    assert.equal(await confirmar(mb), false);
    assert.equal(await devolver(mb), false);
  } finally { await db.close(); }
});

test("funções novas só para service_role", async () => {
  const db = await banco();
  try {
    for (const f of ["xml_nfe_confirmar(uuid,uuid)", "xml_nfe_devolver(uuid,uuid)", "xml_tarefa_motivo_recusa(uuid,uuid)"]) {
      for (const papel of ["anon", "authenticated", "public"]) {
        const r = await um(db, `select has_function_privilege($1, $2, 'execute') p`, [papel === "public" ? "anon" : papel, `public.${f}`]);
        assert.equal(r.p, false, `${papel} executa ${f}`);
      }
      assert.equal((await um(db, `select has_function_privilege('service_role', $1, 'execute') p`, [`public.${f}`])).p, true);
    }
  } finally { await db.close(); }
});

test("R26: xml_nfe_pegar_monitor devolve o org_id de cada monitor (pasta por escritório, não pelo nome)", async () => {
  const db = await banco();
  try {
    const mig = fs.readFileSync(path.join(__dirname, "../supabase/migrations/20261218110000_recebidas_por_escritorio.sql"), "utf8")
      .replace(/\r\n/g, "\n");
    assert.ok(schema.includes(mig), "migração 20261218110000 no schema.sql sem alteração");
    const lote = await q(db, "select m.id, m.org_id, x.org_id as org_tabela from xml_nfe_pegar_monitor('r', 20) m join xml_nfe_monitor x on x.id=m.id");
    assert.equal(lote.length, 2);
    for (const l of lote) assert.equal(l.org_id, l.org_tabela);
    assert.deepEqual(new Set(lote.map((l) => l.org_id)), new Set([A, B]));
  } finally { await db.close(); }
});
