const { test } = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const { PGlite } = require("@electric-sql/pglite");
const { pgcrypto } = require("@electric-sql/pglite/contrib/pgcrypto");

const schema = fs.readFileSync(path.join(__dirname, "../supabase/schema.sql"), "utf8");
const mig = fs.readFileSync(path.join(__dirname, "../supabase/migrations/20261217130000_monitor_recebidas_tentativa_vigente.sql"), "utf8");
assert.ok(schema.replace(/\r\n/g, "\n").includes(mig.replace(/\r\n/g, "\n")), "schema.sql precisa conter a migração");
const org = "00000000-0000-4000-8000-0000000000a1";
const auth = `create schema auth; create table auth.users(id uuid primary key);
  create role anon; create role authenticated; create role service_role bypassrls;
  create function auth.uid() returns uuid language sql stable as $$select null::uuid$$;`;

test("R28: execução vencida que devolve o resultado tarde não conclui a reserva da execução nova", async () => {
  const db = new PGlite({ extensions: { pgcrypto } });
  try {
    await db.exec(auth); await db.exec(schema);
    await db.exec(`insert into organizacoes(id,nome) values('${org}','A');
      insert into xml_nfse_certificados(org_id,cnpj,nome,pfx_cifrado,senha_cifrada) values ('${org}','11222333000100','M','v2:p','v1:s');
      insert into xml_nfe_monitor(org_id,cnpj,nome,proxima_consulta) values ('${org}','11222333000181','A', now() - interval '1 minute');`);
    const conc = (id, t, st = "ok") => db.query("select xml_nfe_concluir($1, 7, 9, '[]', $3, 'x', 0, $2) r", [id, t, st]).then((x) => x.rows[0].r);
    const A = (await db.query("select id, tentativa_id from xml_nfe_pegar_monitor('a', 1)")).rows[0];
    assert.ok(A.tentativa_id);
    await db.exec("update xml_nfe_monitor set iniciado_em = now() - interval '91 minutes'"); // A venceu
    const B = (await db.query("select id, tentativa_id from xml_nfe_pegar_monitor('b', 1)")).rows[0];
    assert.notEqual(B.tentativa_id, A.tentativa_id);
    for (const st of ["ok", "erro"]) {
      assert.equal(await conc(A.id, A.tentativa_id, st), 0, "A, vencida, não pode alterar nada");
      const m = (await db.query("select status, robo, tentativa_id, ultimo_nsu from xml_nfe_monitor")).rows[0];
      assert.deepEqual([m.status, m.robo, m.tentativa_id, Number(m.ultimo_nsu)], ["processando", "b", B.tentativa_id, 0], "a reserva de B continua intacta");
    }
    assert.equal(await conc(B.id, null), 0, "sem tentativa não conclui");
    assert.ok(await conc(B.id, B.tentativa_id) >= 0);
    const f = (await db.query("select status, tentativa_id, ultimo_nsu from xml_nfe_monitor")).rows[0];
    assert.deepEqual([f.status, f.tentativa_id, Number(f.ultimo_nsu)], ["ok", null, 7]);
  } finally { await db.close(); }
});
