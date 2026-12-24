// Spec 01, rodada 4 (papel B): contraprovas de banco. Dados fictícios, PGlite (conexão única: sem concorrência real).
const { test } = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const { PGlite } = require("@electric-sql/pglite");
const { pgcrypto } = require("@electric-sql/pglite/contrib/pgcrypto");

const schema = fs.readFileSync(path.join(__dirname, "../supabase/schema.sql"), "utf8");
const A = "00000000-0000-4000-8000-0000000000a1";
const auth = `create schema auth; create table auth.users(id uuid primary key);
  create role anon; create role authenticated; create role service_role bypassrls;
  create function auth.uid() returns uuid language sql stable as $$select null::uuid$$;`;
const q = async (db, sql, p) => (await db.query(sql, p)).rows;

async function banco() {
  const db = new PGlite({ extensions: { pgcrypto } });
  await db.exec(auth); await db.exec(schema);
  await db.exec(`insert into organizacoes(id,nome,ativo) values('${A}','Esc 1',true);
    insert into xml_acessos(org_id,login,senha_cifrada) values('${A}','login1','v1:x');
    insert into xml_empresas(org_id,ie,cnpj,nome,acesso_id,tipos)
      select '${A}','160123451','11222333000181','Emp 1',id,array['nfe_saida','mei'] from xml_acessos where org_id='${A}';`);
  await db.query(`select xml_agendar_periodo($1::uuid, null, $2::date, $2::date, now(), 'sefaz', 'x',
     (select jsonb_agg(jsonb_build_object('id', id, 'tipos', array['nfe_saida','mei'])) from xml_empresas where org_id=$1::uuid), null)`,
    [A, new Date().toISOString().slice(0, 7) + "-01"]);
  return db;
}

for (const suspenso of [false, true]) {
  test(`MEI com controle positivo: escritório ${suspenso ? "suspenso" : "ativo"} depois da reserva`, async () => {
    const db = await banco();
    try {
      const [t] = await q(db, `select id, org_id, tentativa_id from xml_atf_reservar_lote('r1', '', 15)`);
      assert.ok(t, "pré-condição: tarefa reservada");
      if (suspenso) await db.query("update organizacoes set ativo=false where id=$1", [A]);
      const meses = { [new Date().toISOString().slice(0, 7)]: { saidas: 10, consultado_em: new Date().toISOString() } };
      let r = null, erro = null;
      try {
        r = (await q(db, "select xml_mei_registrar_tarefa_reservada($1,$2,$3,$4,$5) r", [t.id, t.tentativa_id, A, "160123451", meses]))[0].r;
      } catch (e) { erro = e.message; }
      const n = (await q(db, "select count(*)::int n from xml_mei_meses where org_id=$1", [A]))[0].n;
      if (suspenso) assert.equal(n, 0, `suspenso gravou MEI (r=${r}, erro=${erro})`);
      else assert.ok(n > 0, `controle positivo não gravou: r=${r}, erro=${erro}`);
    } finally { await db.close(); }
  });
}
