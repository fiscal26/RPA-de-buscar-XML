const { test } = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const { PGlite } = require("@electric-sql/pglite");
const { pgcrypto } = require("@electric-sql/pglite/contrib/pgcrypto");

const mig = fs.readFileSync(path.join(__dirname, "../supabase/migrations/20261202120000_monitor_nfce.sql"), "utf8");
const schema = fs.readFileSync(path.join(__dirname, "../supabase/schema.sql"), "utf8").split("-- Cadastro MEI por CNPJ, integração NFS-e e reprocessamento")[0];
const org = "00000000-0000-4000-8000-000000000001";
const outra = "00000000-0000-4000-8000-000000000002";
const gestor = "00000000-0000-4000-8000-000000000011";
const estranho = "00000000-0000-4000-8000-000000000013";
const cnpj = "11222333000181";
const auth = `create schema auth; create table auth.users(id uuid primary key);
  create role anon; create role authenticated; create role service_role bypassrls;
  create function auth.uid() returns uuid language sql stable as $$select nullif(current_setting('test.uid',true),'')::uuid$$;
  grant usage on schema auth to authenticated; grant execute on function auth.uid() to authenticated;`;

function dv(c43) { let s = 0, p = 2; for (let i = 42; i >= 0; i--) { s += Number(c43[i]) * p; p = p === 9 ? 2 : p + 1; } const r = s % 11; return r < 2 ? "0" : String(11 - r); }
const chave = (numero, serie = "001", aamm = "2611", doc = cnpj) => { const b = `24${aamm}${doc}65${serie}${String(numero).padStart(9, "0")}1${String(12345678 + numero).slice(-8)}`; return b + dv(b); };

async function banco() {
  const db = new PGlite({ extensions: { pgcrypto } });
  await db.exec(auth);
  await db.exec(schema);
  await db.exec(mig);
  await db.exec(mig); // reaplicável
  await db.exec(`insert into auth.users values('${gestor}'),('${estranho}');
    insert into organizacoes(id,nome) values('${org}','A'),('${outra}','B');
    insert into perfis(id,org_id,nome,email,papel) values ('${gestor}','${org}','Gestor','g@example.test','gestor'),
      ('${estranho}','${outra}','Outro','o@example.test','gestor');
    insert into xml_nfse_certificados(org_id, cnpj, nome, pfx_cifrado, senha_cifrada) values ('${org}','11222333000100','Matriz','v2:pfx','v1:senha');
    insert into xml_nfce_monitor(id, org_id, cnpj, nome, uf, cuf, xml_referencia, proxima_consulta)
      values ('00000000-0000-4000-8000-0000000000a1','${org}','${cnpj}','Loja','RN','24','<nfeProc/>', now() - interval '1 minute');
    insert into xml_nfce_series(monitor_id, serie, chave_referencia) values ('00000000-0000-4000-8000-0000000000a1','001','${chave(2581)}');`);
  return db;
}
const ID = "00000000-0000-4000-8000-0000000000a1";
const concluir = (db, series, notas, status = "ok", extra = {}) => db.query(
  "select xml_nfce_concluir($1, $2, $3, $4, '', $5, $6) as n",
  [ID, JSON.stringify(series), JSON.stringify(notas), status, extra.espera ?? 0, extra.reconsultado ?? false]);

test("fila entrega a empresa com o A1 da matriz, a série e nada a refazer; concluir grava notas e série", async () => {
  const db = await banco();
  try {
    const lote = (await db.query("select * from xml_nfce_pegar_monitor('robo-1', 4)")).rows;
    assert.equal(lote.length, 1);
    assert.equal(lote[0].certificado_cnpj, "11222333000100");
    assert.deepEqual(lote[0].series, [{ serie: "001", chave_referencia: chave(2581), maior_numero: null, menor_consultado: null, vagos: [] }]);
    assert.deepEqual(lote[0].conhecidos, {});
    assert.equal(lote[0].xml_referencia, "<nfeProc/>");
    // a mesma empresa não sai duas vezes enquanto está em processamento
    assert.equal((await db.query("select * from xml_nfce_pegar_monitor('robo-2', 4)")).rows.length, 0);

    const notas = [
      { chave: chave(2581), serie: "001", numero: 2581, emissao: "2026-11-18T15:55:12-03:00", valor: 320, situacao: "autorizada", protocolo: "224260424785506",
        pdf_sefaz: true, danfce: true, xml_importacao: "<nfeProc>2581</nfeProc>", conferencia: "", documentos: true, situacao_consultada: true },
      { chave: chave(2566), serie: "001", numero: 2566, emissao: "2026-11-12T13:46:08-03:00", valor: 165, situacao: "autorizada", reaproveitada: true,
        situacao_consultada: true },
      { chave: chave(2574), serie: "001", numero: 2574, emissao: "2026-11-06T17:25:07-03:00", valor: 4800, situacao: "autorizada", pdf_sefaz: true,
        danfce: true, xml_importacao: "<nfeProc>2574</nfeProc>", conferencia: "itens não fecham com o total", documentos: true },
      { chave: chave(9, "001", "2611", "99999999000191"), numero: 9, valor: 1 }, // de outro CNPJ: ignorada
    ];
    const r = await concluir(db, [{ serie: "001", maior_numero: 2583, menor_consultado: 2281, vagos: [2579] }], notas);
    assert.equal(r.rows[0].n, 3);
    const m = (await db.query("select status, ultima_consulta is not null as consultada, proxima_consulta > now() as depois from xml_nfce_monitor")).rows[0];
    assert.deepEqual(m, { status: "ok", consultada: true, depois: true });
    const s = (await db.query("select maior_numero, menor_consultado, vagos from xml_nfce_series")).rows[0];
    assert.deepEqual(s, { maior_numero: 2583, menor_consultado: 2281, vagos: [2579] });
    const pronto = (await db.query("select numero, xml_pronto from xml_nfce_notas order by numero")).rows;
    assert.deepEqual(pronto, [{ numero: 2566, xml_pronto: false }, { numero: 2574, xml_pronto: false }, { numero: 2581, xml_pronto: true }]);

    // próxima rodada: números conhecidos e notas que esperam documentos
    await db.exec("update xml_nfce_monitor set proxima_consulta = now() - interval '1 minute'");
    const l2 = (await db.query("select conhecidos, documentos from xml_nfce_pegar_monitor('robo-1', 4)")).rows[0];
    assert.deepEqual(l2.conhecidos, { "001": [2566, 2574, 2581] });
    assert.deepEqual(l2.documentos.map((d) => d.numero).sort(), [2566]);

    // situação nova sem documentos não apaga o XML; cancelamento vale mais
    await concluir(db, [], [{ chave: chave(2581), situacao: "cancelada", situacao_consultada: true }]);
    const n = (await db.query(`select situacao, xml_importacao from xml_nfce_notas where chave='${chave(2581)}'`)).rows[0];
    assert.deepEqual(n, { situacao: "cancelada", xml_importacao: "<nfeProc>2581</nfeProc>" });
    await concluir(db, [], [{ chave: chave(2581), situacao: "autorizada", situacao_consultada: true }]);
    assert.equal((await db.query(`select situacao from xml_nfce_notas where chave='${chave(2581)}'`)).rows[0].situacao, "cancelada");

    // leitura nova do PDF corrige a conferência
    await concluir(db, [], [{ chave: chave(2574), pdf_sefaz: true, danfce: true, xml_importacao: "<nfeProc>2574 ok</nfeProc>", conferencia: "", documentos: true }]);
    assert.equal((await db.query(`select xml_pronto from xml_nfce_notas where chave='${chave(2574)}'`)).rows[0].xml_pronto, true);

    // SEFAZ pediu para esperar (656): a próxima consulta sai em 61 minutos
    await concluir(db, [], [], "erro", { espera: 61 });
    const espera = (await db.query("select status, round(extract(epoch from proxima_consulta - now())/60) as min from xml_nfce_monitor")).rows[0];
    assert.equal(espera.status, "erro");
    assert.equal(Number(espera.min), 61);
  } finally {
    await db.close();
  }
});

test("ações do portal respeitam o escritório e a leitura esconde os XML do navegador", async () => {
  const db = await banco();
  try {
    await concluir(db, [], [{ chave: chave(2581), valor: 320, emissao: "2026-11-18T15:55:12-03:00", pdf_sefaz: true, xml_importacao: "<x/>", documentos: true }]);
    await db.exec(`update xml_nfce_monitor set proxima_consulta = now() + interval '1 day', status = 'ok';
      set role authenticated; select set_config('test.uid','${estranho}',false);`);
    assert.equal((await db.query(`select xml_nfce_pedir_reconsulta('${ID}') as ok`)).rows[0].ok, false);
    assert.equal((await db.query("select count(*)::int as n from xml_nfce_notas")).rows[0].n, 0);
    await db.query("select set_config('test.uid',$1,false)", [gestor]);
    assert.equal((await db.query(`select xml_nfce_pedir_reconsulta('${ID}') as ok`)).rows[0].ok, true);
    assert.equal((await db.query(`select xml_nfce_pedir_releitura('${ID}', '${chave(2581)}') as ok`)).rows[0].ok, true);
    assert.ok((await db.query(`select xml_nfce_consultar_agora('${ID}') as t`)).rows[0].t);
    const visivel = (await db.query("select numero, reler, xml_pronto from xml_nfce_notas")).rows;
    assert.deepEqual(visivel, [{ numero: 2581, reler: true, xml_pronto: true }]);
    await assert.rejects(db.query("select xml_importacao from xml_nfce_notas"), /permission denied/);
    await assert.rejects(db.query("select xml_referencia from xml_nfce_monitor"), /permission denied/);
    await assert.rejects(db.query("select * from xml_nfce_pegar_monitor('x', 1)"), /permission denied/);
    const resumo = (await db.query("select xml_nfce_resumo('2026-11-01T03:00:00Z','2026-12-01T03:00:00Z') as r")).rows[0].r;
    assert.deepEqual(resumo.map(({ notas, valor, conferir, series }) => ({ notas, valor, conferir, series })), [{ notas: 1, valor: 320, conferir: 0, series: ["001"] }]);
    await db.exec("reset role");
    const m = (await db.query("select reconsultar, proxima_consulta <= now() as agora from xml_nfce_monitor")).rows[0];
    assert.deepEqual(m, { reconsultar: true, agora: true });
    // a reconsulta pedida volta a falso quando o robô avisa que reconsultou
    await db.exec("update xml_nfce_monitor set status = 'processando'");
    await concluir(db, [], [], "ok", { reconsultado: true });
    assert.equal((await db.query("select reconsultar from xml_nfce_monitor")).rows[0].reconsultar, false);
  } finally {
    await db.close();
  }
});

test("empresa sem série fica pedindo a nota de referência e não entra na fila", async () => {
  const db = await banco();
  try {
    await db.exec("delete from xml_nfce_series");
    assert.equal((await db.query("select * from xml_nfce_pegar_monitor('robo-1', 4)")).rows.length, 0);
    const m = (await db.query("select status, mensagem from xml_nfce_monitor")).rows[0];
    assert.equal(m.status, "referencia");
    assert.match(m.mensagem, /NFC-e de cada série/);
  } finally {
    await db.close();
  }
});
