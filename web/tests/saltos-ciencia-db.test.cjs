// PO-78-37: o cliente confirma que está ciente do salto da numeração. Schema completo no PGlite, dados fictícios.
const { test } = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const { PGlite } = require("@electric-sql/pglite");
const { pgcrypto } = require("@electric-sql/pglite/contrib/pgcrypto");

const uuid = (n) => `00000000-0000-4000-8000-${String(n).padStart(12, "0")}`;
const [orgA, orgB, ana, bia, caio, adm] = [1, 2, 11, 12, 13, 14].map(uuid);
const cnpj = "11222333000181";
const sql = (nome) => fs.readFileSync(require.resolve(`../supabase/${nome}`), "utf8");
const faixa = (a, b, valor) => Object.fromEntries(Array.from({ length: b - a + 1 }, (_, i) => [a + i, valor]));

async function banco() {
  const db = new PGlite({ extensions: { pgcrypto } });
  await db.exec(`create schema auth; create table auth.users(id uuid primary key);
    create role anon; create role authenticated; create role service_role bypassrls;
    create function auth.uid() returns uuid language sql stable as $$select nullif(current_setting('teste.uid', true), '')::uuid$$;
    grant usage on schema auth to authenticated, anon;`);
  await db.exec(sql("schema.sql"));
  await db.exec(sql("migrations/20261224150000_monitores_salto_numeracao.sql")); // reaplicável
  await db.exec(`insert into organizacoes(id,nome) values('${orgA}','A'),('${orgB}','B');
    insert into auth.users values('${ana}'),('${bia}'),('${caio}'),('${adm}');
    insert into perfis(id,org_id,nome,email,papel,ativo) values
      ('${ana}','${orgA}','Ana','ana@ficticio.test','usuario',true), ('${caio}','${orgA}','Caio','caio@ficticio.test','gestor',true),
      ('${bia}','${orgB}','Bia','bia@ficticio.test','gestor',true), ('${adm}',null,'Adm','adm@ficticio.test','admin',true)
      on conflict (id) do update set org_id=excluded.org_id, nome=excluded.nome, papel=excluded.papel, ativo=true;`);
  const como = async (uid, consulta, valores = []) => {
    await db.exec(`set teste.uid = '${uid}'; set role authenticated;`);
    try { return (await db.query(consulta, valores)).rows; } finally { await db.exec("reset role; reset teste.uid"); }
  };
  return { db, como, saltos: (uid, id = null) => como(uid, "select * from xml_saltos_numeracao($1)", [id]),
    confirmar: async (uid, id, de, ate) => (await como(uid, "select xml_salto_ciente($1,'001',$2,$3) r", [id, de, ate]))[0].r };
}

for (const [nome, modelo, monitor, series] of [["NFC-e", "65", "xml_nfce_monitor", "xml_nfce_series"], ["NF-e emitidas", "55", "xml_nfe_emit_monitor", "xml_nfe_emit_series"]]) {
  test(`${nome}: o salto aparece para o escritório, e só um usuário dele confirma a ciência`, async () => {
    const { db, como, saltos, confirmar } = await banco();
    try {
      const id = (await db.query(`insert into ${monitor}(org_id,cnpj,nome) values($1,$2,'Loja') returning id`, [orgA, cnpj])).rows[0].id;
      const gravar = (estado) => db.query(`insert into ${series}(monitor_id,serie,chave_referencia,vagos,vagos_estado) values($1,'001',$2,$3,$4)
        on conflict (monitor_id,serie) do update set vagos=excluded.vagos, vagos_estado=excluded.vagos_estado`,
      [id, "2".repeat(44), Object.keys(estado).map(Number), JSON.stringify(estado)]);
      const solto = { 50: { visto: "2026-12-10", ultima: "2026-12-10" } };
      await gravar({ ...solto, ...faixa(201, 899, { salto: true }), ...faixa(900, 999, { visto: "2026-12-10", novo: true }) });
      assert.deepEqual(await saltos(ana), [], "a busca do trecho ainda não terminou");
      await gravar({ ...solto, ...faixa(201, 999, { salto: true }), 500: { visto: "2026-12-10", inconclusiva: true } });
      const [s, ...resto] = await saltos(ana);
      assert.equal(resto.length, 0);
      assert.deepEqual({ ...s, org_id: 0 }, { modelo, monitor_id: id, org_id: 0, cnpj, nome: "Loja", serie: "001", de: 201, ate: 999,
        ciente_nome: null, ciente_em: null, pode_confirmar: true });
      assert.equal((await saltos(adm, id))[0].pode_confirmar, false);
      assert.deepEqual(await saltos(bia, id), [], "outro escritório não vê");

      assert.equal(await confirmar(bia, id, 201, 999), false);
      assert.equal(await confirmar(adm, id, 201, 999), false, "a LotiVisse não confirma pelo cliente");
      await db.query("update perfis set org_id=$1 where id=$2", [orgA, adm]);
      assert.equal(await confirmar(adm, id, 201, 999), false, "nem com o escritório no cadastro dela");
      await db.query("update perfis set org_id=null where id=$1", [adm]);
      assert.equal(await confirmar(ana, id, 201, 1500), false, "só o salto que existe");
      assert.equal(await confirmar(ana, id, 201, 999), true);
      assert.equal(await confirmar(caio, id, 201, 999), true, "repetir não dá erro");
      assert.equal((await saltos(caio, id))[0].ciente_nome, "Ana", "vale a primeira confirmação");
      assert.ok((await saltos(adm, id))[0].ciente_em);
      assert.equal((await db.query("select count(*)::int n from xml_saltos_ciencia")).rows[0].n, 1);
      assert.deepEqual(await como(bia, "select * from xml_saltos_ciencia"), []);
      await assert.rejects(como(ana, "update xml_saltos_ciencia set ciente_nome='Outro'"), /permission denied/);
      await assert.rejects(como(ana, "delete from xml_saltos_ciencia"), /permission denied/);

      await gravar({ ...faixa(201, 499, { salto: true }), ...faixa(501, 999, { salto: true }) });
      assert.deepEqual((await saltos(ana)).map((x) => [x.de, x.ate, x.ciente_nome]), [[201, 499, "Ana"], [501, 999, "Ana"]]);
      await gravar(faixa(201, 1200, { salto: true }));
      assert.equal((await saltos(ana))[0].ciente_nome, null, "o salto cresceu: pede de novo");
      await db.query("update organizacoes set ativo=false where id=$1", [orgA]);
      assert.equal(await confirmar(ana, id, 201, 1200), false, "escritório suspenso");
      await db.query("update organizacoes set ativo=true where id=$1", [orgA]);
      await db.query("delete from auth.users where id=$1", [ana]);
      const guardada = (await db.query("select ciente_por, ciente_nome from xml_saltos_ciencia")).rows[0];
      assert.deepEqual(guardada, { ciente_por: null, ciente_nome: "Ana" }, "a confirmação continua guardada");
    } finally { await db.close(); }
  });
}

test("visitante sem login não consulta nem confirma", async () => {
  const { db } = await banco();
  try {
    await db.exec("set role anon");
    await assert.rejects(db.query("select * from xml_saltos_numeracao(null)"), /permission denied/);
    await assert.rejects(db.query("select xml_salto_ciente(null,'001',1,2)"), /permission denied/);
  } finally { await db.close(); }
});
