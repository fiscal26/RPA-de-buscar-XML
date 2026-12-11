// Testes escritos para matar mutantes que sobreviveram (subagente B7): emitidas (teto e vagos_estado), devolução do
// estado ao robô e filtro de monitor inativo no gatilho do certificado.
const { test } = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const { PGlite } = require("@electric-sql/pglite");
const { pgcrypto } = require("@electric-sql/pglite/contrib/pgcrypto");

const schema = fs.readFileSync(path.join(__dirname, "../supabase/schema.sql"), "utf8");
const org = "00000000-0000-4000-8000-000000000001";
const ID = "00000000-0000-4000-8000-0000000000a1";
const cnpj = "11222333000181";
const auth = `create schema auth; create table auth.users(id uuid primary key);
  create role anon; create role authenticated; create role service_role bypassrls;
  create function auth.uid() returns uuid language sql stable as $$select null::uuid$$;`;
const k = (n) => String(n).padStart(44, "0");
const inicio = "(date_trunc('month', now() at time zone 'America/Fortaleza') - interval '2 months') at time zone 'America/Fortaleza'";
const cert = `insert into xml_nfse_certificados(org_id,cnpj,nome,pfx_cifrado,senha_cifrada) values ('${org}','11222333000100','M','v2:p','v1:s');`;

async function novo() {
  const db = new PGlite({ extensions: { pgcrypto } });
  await db.exec(auth); await db.exec(schema);
  await db.exec(`insert into organizacoes(id,nome) values('${org}','A');` + cert);
  return db;
}

// Vale a ÚLTIMA definição da função (migração 20261211140000). O teste da migração 130000 reaplica a sua própria
// versão por cima do schema e por isso não enxerga a definição que realmente fica no banco.
for (const [nome, mon, ser, notas, pegar, extra, vals] of [
  ["NFC-e", "xml_nfce_monitor", "xml_nfce_series", "xml_nfce_notas", "xml_nfce_pegar_monitor", ", xml_referencia", ", '<x/>'"],
  ["NF-e emitidas", "xml_nfe_emit_monitor", "xml_nfe_emit_series", "xml_nfe_emit_notas", "xml_nfe_emit_pegar_monitor", "", ""],
]) {
  test(`${nome}: Reconsultar (definição final do schema) vai até o começo da competência de 2 meses atrás`, async () => {
    const db = await novo();
    try {
      await db.exec(`insert into ${mon}(id,org_id,cnpj,nome,uf,cuf${extra},reconsultar,proxima_consulta)
          values ('${ID}','${org}','${cnpj}','Emp','RN','24'${vals}, true, now() - interval '1 minute');
        insert into ${ser}(monitor_id,serie,chave_referencia) values ('${ID}','001','${k(1)}');
        insert into ${notas}(org_id,chave,cnpj,serie,numero,emissao,situacao,situacao_em) values
          ('${org}','${k(10)}','${cnpj}','001',10, ${inicio} + interval '1 hour','autorizada', now()),
          ('${org}','${k(11)}','${cnpj}','001',11, ${inicio} - interval '1 hour','autorizada', now()),
          ('${org}','${k(12)}','${cnpj}','001',12, now() - interval '10 days','autorizada', now());`);
      const l = (await db.query(`select situacao from ${pegar}('r', 1)`)).rows[0];
      const chaves = l.situacao.map((x) => x.chave);
      assert.ok(chaves.includes(k(10)) && chaves.includes(k(12)));
      assert.ok(!chaves.includes(k(11)), "nota de antes da competência-limite não entra");
    } finally { await db.close(); }
  });
}

for (const [nome, mon, ser, pegar, concluir] of [
  ["NFC-e", "xml_nfce_monitor", "xml_nfce_series", "xml_nfce_pegar_monitor", "xml_nfce_concluir"],
  ["NF-e emitidas", "xml_nfe_emit_monitor", "xml_nfe_emit_series", "xml_nfe_emit_pegar_monitor", "xml_nfe_emit_concluir"],
]) {
  test(`${nome}: o estado gravado volta ao robô na rodada seguinte e um robô antigo não o apaga`, async () => {
    const db = await novo();
    try {
      const cuf = nome === "NFC-e" ? ", xml_referencia" : "";
      const val = nome === "NFC-e" ? ", '<x/>'" : "";
      await db.exec(`insert into ${mon}(id,org_id,cnpj,nome,uf,cuf${cuf},proxima_consulta)
          values ('${ID}','${org}','${cnpj}','Emp','RN','24'${val}, now() - interval '1 minute');
        insert into ${ser}(monitor_id,serie,chave_referencia,vagos) values ('${ID}','001','${k(1)}','{2579}');`);
      const t = (await db.query(`select tentativa_id from ${pegar}('r', 1)`)).rows[0].tentativa_id;
      const estado = { 2579: { visto: "2026-12-10", ultima: "2026-12-11" } };
      await db.query(`select ${concluir}($1,$2,$3,'[]','ok','',0,false)`,
        [ID, t, JSON.stringify([{ serie: "001", maior_numero: 2583, menor_consultado: 2551, vagos: [2579], vagos_estado: estado }])]);
      assert.deepEqual((await db.query(`select vagos_estado from ${ser}`)).rows[0].vagos_estado, estado, "gravou");
      await db.exec(`update ${mon} set status='fila', proxima_consulta = now() - interval '1 minute'`);
      const l = (await db.query(`select series, tentativa_id from ${pegar}('r', 1)`)).rows[0];
      assert.deepEqual(l.series[0].vagos_estado, estado, "o robô recebe o estado gravado (senão reconsulta a cada rodada)");
      await db.query(`select ${concluir}($1,$2,$3,'[]','ok','',0,false)`,
        [ID, l.tentativa_id, JSON.stringify([{ serie: "001", maior_numero: 2584, vagos: [2579] }])]);
      assert.deepEqual((await db.query(`select vagos_estado from ${ser}`)).rows[0].vagos_estado, estado, "robô antigo não apaga");
    } finally { await db.close(); }
  });
}

test("gatilho do certificado não reativa monitor inativo (NFC-e e recebidas)", async () => {
  const db = await novo();
  try {
    await db.exec(`insert into xml_nfce_monitor(org_id,cnpj,status,mensagem,ativo) values ('${org}','${cnpj}','certificado','x',false);
      insert into xml_nfe_monitor(org_id,cnpj,status,mensagem,ativo) values ('${org}','${cnpj}','certificado','x',false);
      insert into xml_nfse_certificados(org_id,cnpj,nome,pfx_cifrado,senha_cifrada,validade)
        values ('${org}','${cnpj}','X','v2:novo','v1:s', now() + interval '300 days')
        on conflict (org_id,cnpj) do update set pfx_cifrado=excluded.pfx_cifrado, validade=excluded.validade;`);
    assert.equal((await db.query("select status from xml_nfce_monitor")).rows[0].status, "certificado");
    assert.equal((await db.query("select status from xml_nfe_monitor")).rows[0].status, "certificado");
  } finally { await db.close(); }
});
