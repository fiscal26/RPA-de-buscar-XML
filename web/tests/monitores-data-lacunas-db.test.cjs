// SPEC 05: data da nota que ainda não tem documento e registro dos documentos que não abriram. Dados fictícios.
const { test } = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const { PGlite } = require("@electric-sql/pglite");
const { pgcrypto } = require("@electric-sql/pglite/contrib/pgcrypto");

const org = "00000000-0000-4000-8000-000000000001", tentativa = "00000000-0000-4000-8000-0000000000aa";
const cnpj = "11222333000181";
const chave = (n, modelo, aamm = "2611") => `24${aamm}${cnpj}${modelo}001${String(n).padStart(9, "0")}1123456780`;
async function banco() {
  const db = new PGlite({ extensions: { pgcrypto } });
  await db.exec(`create schema auth; create table auth.users(id uuid primary key);
    create role anon; create role authenticated; create role service_role bypassrls;
    create function auth.uid() returns uuid language sql stable as $$select null::uuid$$;`);
  await db.exec(fs.readFileSync(require.resolve("../supabase/schema.sql"), "utf8"));
  await db.exec(`insert into organizacoes(id,nome) values('${org}','A')`);
  return db;
}

for (const [nome, monitor, notas, concluir, modelo] of [
  ["NFC-e", "xml_nfce_monitor", "xml_nfce_notas", "xml_nfce_concluir", "65"],
  ["NF-e emitidas", "xml_nfe_emit_monitor", "xml_nfe_emit_notas", "xml_nfe_emit_concluir", "55"],
]) test(`${nome}: nota sem documento aparece no mês da chave e recebe a data real quando ela chega`, async () => {
  const db = await banco();
  try {
    const id = (await db.query(`insert into ${monitor}(org_id,cnpj) values($1,$2) returning id`, [org, cnpj])).rows[0].id;
    const gravar = async (...n) => {
      await db.query(`update ${monitor} set status='processando', iniciado_em=now(), tentativa_id=$2 where id=$1`, [id, tentativa]);
      const r = await db.query(`select ${concluir}($1,$2,'[]',$3,'ok','') n`, [id, tentativa, JSON.stringify(n)]);
      assert.notEqual(r.rows[0].n, null);
    };
    const linha = async (n) => (await db.query(`select to_char(emissao at time zone 'America/Fortaleza','YYYY-MM-DD HH24:MI') d,
      emissao_estimada e, situacao s from ${notas} where chave=$1`, [chave(n, modelo)])).rows[0];
    const nota = (n, x) => ({ chave: chave(n, modelo), situacao: "autorizada", situacao_consultada: true, ...x });
    await gravar(nota(1, { autorizacao: "2026-11-18T15:55:12-03:00" }), nota(2, { autorizacao: "2026-12-01T00:30:00-03:00" }),
      { chave: chave(3, modelo) }, nota(4, { situacao: "cancelada", autorizacao: "2026-11-20T10:00:00-03:00" }));
    assert.deepEqual(await linha(1), { d: "2026-11-18 15:55", e: true, s: "autorizada" });
    assert.deepEqual(await linha(2), { d: "2026-11-30 12:00", e: true, s: "autorizada" });
    assert.deepEqual(await linha(3), { d: "2026-11-01 12:00", e: true, s: "pendente" });
    assert.deepEqual(await linha(4), { d: "2026-11-20 10:00", e: true, s: "cancelada" });
    // a estimada melhora; a real substitui a estimada; a real não volta a ser estimada
    await gravar(nota(3, { autorizacao: "2026-11-09T08:00:00-03:00" }), nota(2, { emissao: "2026-11-30T23:45:00-03:00" }));
    assert.deepEqual(await linha(3), { d: "2026-11-09 08:00", e: true, s: "autorizada" });
    assert.deepEqual(await linha(2), { d: "2026-11-30 23:45", e: false, s: "autorizada" });
    await gravar(nota(2, { situacao: "cancelada", autorizacao: "2026-12-01T00:30:00-03:00" }));
    assert.deepEqual(await linha(2), { d: "2026-11-30 23:45", e: false, s: "cancelada" });
    // chave com mês inválido não derruba a gravação das outras
    await db.query(`update ${monitor} set status='processando', iniciado_em=now(), tentativa_id=$2 where id=$1`, [id, tentativa]);
    await db.query(`select ${concluir}($1,$2,'[]',$3,'ok','')`, [id, tentativa, JSON.stringify([{ chave: chave(9, modelo, "2613") }, nota(5, {})])]);
    assert.equal((await linha(5)).d, "2026-11-01 12:00");
  } finally { await db.close(); }
});

test("documentos sem leitura: só a tentativa vigente, com o escritório ativo, lê e grava", async () => {
  const db = await banco();
  try {
    const id = (await db.query(`insert into xml_nfe_monitor(org_id,cnpj,status,iniciado_em,tentativa_id)
      values($1,$2,'processando',now(),$3) returning id`, [org, cnpj, tentativa])).rows[0].id;
    const chamar = async (t, l) => (await db.query("select xml_nfe_lacunas($1,$2,$3) l", [id, t, l === undefined ? null : JSON.stringify(l)])).rows[0].l;
    const reg = { 2: { desde: "2026-11-20", ultima: "2026-11-20", tentativas: 3 } };
    assert.deepEqual(await chamar(tentativa), {});
    assert.deepEqual(await chamar(tentativa, reg), reg);
    assert.deepEqual(await chamar(tentativa), reg);
    assert.equal(await chamar(org, {}), null);
    await db.query("update organizacoes set ativo=false");
    assert.equal(await chamar(tentativa, {}), null);
    assert.deepEqual((await db.query("select lacunas l from xml_nfe_monitor")).rows[0].l, reg);
    const p = await db.query("select has_function_privilege('authenticated','xml_nfe_lacunas(uuid,uuid,jsonb)','execute') a, has_function_privilege('service_role','xml_nfe_lacunas(uuid,uuid,jsonb)','execute') s");
    assert.deepEqual(p.rows[0], { a: false, s: true });
  } finally { await db.close(); }
});
