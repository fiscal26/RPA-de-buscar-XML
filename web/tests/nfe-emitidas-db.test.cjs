const { test } = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const { PGlite } = require("@electric-sql/pglite");
const { pgcrypto } = require("@electric-sql/pglite/contrib/pgcrypto");

const mig = fs.readFileSync(path.join(__dirname, "../supabase/migrations/20261206120000_monitor_nfe_emitidas.sql"), "utf8");
const migQualquerData = fs.readFileSync(path.join(__dirname, "../supabase/migrations/20261207120000_nfe_emitidas_xml_qualquer_data.sql"), "utf8");
const schemaInteiro = fs.readFileSync(path.join(__dirname, "../supabase/schema.sql"), "utf8");
const schema = schemaInteiro.split("-- Cadastro MEI por CNPJ, integração NFS-e e reprocessamento")[0];
const org = "00000000-0000-4000-8000-000000000001";
const outra = "00000000-0000-4000-8000-000000000002";
const gestor = "00000000-0000-4000-8000-000000000011";
const estranho = "00000000-0000-4000-8000-000000000013";
const cnpj = "11222333000181";
const ID = "00000000-0000-4000-8000-0000000000e1";
const auth = `create schema auth; create table auth.users(id uuid primary key);
  create role anon; create role authenticated; create role service_role bypassrls;
  create function auth.uid() returns uuid language sql stable as $$select nullif(current_setting('test.uid',true),'')::uuid$$;
  grant usage on schema auth to authenticated; grant execute on function auth.uid() to authenticated;`;

function dv(c43) { let s = 0, p = 2; for (let i = 42; i >= 0; i--) { s += Number(c43[i]) * p; p = p === 9 ? 2 : p + 1; } const r = s % 11; return r < 2 ? "0" : String(11 - r); }
const chave = (numero, mod = "55", doc = cnpj) => { const b = `242611${doc}${mod}001${String(numero).padStart(9, "0")}1${String(12345678 + numero).slice(-8)}`; return b + dv(b); };

async function banco() {
  const db = new PGlite({ extensions: { pgcrypto } });
  await db.exec(auth);
  await db.exec(schema);
  await db.exec(mig);
  await db.exec(mig); // reaplicável
  await db.exec(migQualquerData);
  await db.exec(migQualquerData); // reaplicável
  await db.exec(`insert into auth.users values('${gestor}'),('${estranho}');
    insert into organizacoes(id,nome) values('${org}','A'),('${outra}','B');
    insert into perfis(id,org_id,nome,email,papel) values ('${gestor}','${org}','Gestor','g@example.test','gestor'),
      ('${estranho}','${outra}','Outro','o@example.test','gestor');
    insert into xml_nfse_certificados(org_id, cnpj, nome, pfx_cifrado, senha_cifrada) values ('${org}','11222333000100','Matriz','v2:pfx','v1:senha');
    insert into xml_nfe_emit_monitor(id, org_id, cnpj, nome, uf, cuf, proxima_consulta)
      values ('${ID}','${org}','${cnpj}','Empresa','RN','24', now() - interval '1 minute');
    insert into xml_nfe_emit_series(monitor_id, serie, chave_referencia) values ('${ID}','001','${chave(6998)}');`);
  return db;
}
const concluir = (db, tentativa, series, notas, status = "ok", extra = {}) => db.query(
  "select xml_nfe_emit_concluir($1, $2, $3, $4, $5, '', $6, $7) as n",
  [ID, tentativa, JSON.stringify(series), JSON.stringify(notas), status, extra.espera ?? 0, extra.reconsultado ?? false]);
const reservar = async (db) => (await db.query("select * from xml_nfe_emit_pegar_monitor('robo-1', 1)")).rows[0];
const disponivel = (db) => db.exec("update xml_nfe_emit_monitor set proxima_consulta = now() - interval '1 minute'");

test("schema.sql traz a mesma migração das NF-e emitidas", () => {
  const corpo = mig.split("begin;\n")[1].split("notify pgrst")[0];
  assert.ok(schemaInteiro.includes(corpo));
});

test("schema.sql traz a migração do XML em qualquer data", () => {
  const corpo = migQualquerData.split("create or replace function")[1].split("notify pgrst")[0];
  assert.ok(schemaInteiro.includes(corpo));
});

test("nota antiga sem XML também volta para o robô buscar; a que já está na pasta não", async () => {
  const db = await banco();
  try {
    await db.exec(`insert into xml_nfe_emit_notas(org_id, chave, cnpj, serie, numero, emissao, situacao, arquivos)
      values ('${org}','${chave(5000)}','${cnpj}','001',5000, now() - interval '400 days','autorizada', false),
             ('${org}','${chave(5001)}','${cnpj}','001',5001, now() - interval '400 days','autorizada', true)`);
    const l = await reservar(db);
    assert.deepEqual(l.documentos.map((d) => [d.numero, d.xml]), [[5000, null]]);
  } finally {
    await db.close();
  }
});

test("fila entrega a série ligada com o A1 da matriz; concluir grava notas, XML e série", async () => {
  const db = await banco();
  try {
    const l = await reservar(db);
    assert.equal(l.certificado_cnpj, "11222333000100");
    assert.deepEqual(l.series, [{ serie: "001", chave_referencia: chave(6998), maior_numero: null, menor_consultado: null, vagos: [] }]);
    assert.equal((await db.query("select * from xml_nfe_emit_pegar_monitor('robo-2', 4)")).rows.length, 0);
    const notas = [
      { chave: chave(6998), situacao: "autorizada", protocolo: "224260000006998", emissao: "2026-11-30T10:15:00-03:00", valor: 3257.74,
        destinatario_doc: "78592532002015", destinatario_nome: "Cliente", natureza: "VENDA", xml: "<nfeProc>6998</nfeProc>",
        arquivos: true, danfe: true, documentos: true, situacao_consultada: true },
      { chave: chave(6997), situacao: "autorizada", emissao: "2026-11-29T10:00:00-03:00", problema_xml: "o portal não mostrou o download",
        situacao_consultada: true },
      { chave: chave(6999, "65"), situacao: "autorizada" },              // NFC-e: ignorada
      { chave: chave(5, "55", "99999999000191"), situacao: "autorizada" }, // outro CNPJ: ignorada
    ];
    const r = await concluir(db, l.tentativa_id, [{ serie: "001", maior_numero: 6998, menor_consultado: 6898, vagos: [6990] }], notas);
    assert.equal(r.rows[0].n, 2);
    const linhas = (await db.query("select numero, xml_pronto, arquivos, problema_xml from xml_nfe_emit_notas order by numero")).rows;
    assert.deepEqual(linhas, [{ numero: 6997, xml_pronto: false, arquivos: false, problema_xml: "o portal não mostrou o download" },
      { numero: 6998, xml_pronto: true, arquivos: true, problema_xml: "" }]);

    // próxima rodada: a nota sem XML volta para baixar; a que já está na pasta não
    await disponivel(db);
    const l2 = await reservar(db);
    assert.deepEqual(l2.conhecidos, { "001": [6997, 6998] });
    assert.deepEqual(l2.documentos.map((d) => d.numero), [6997]);
    // situação sem documentos não apaga o XML; cancelamento vale mais
    await concluir(db, l2.tentativa_id, [], [{ chave: chave(6998), situacao: "cancelada", situacao_consultada: true }]);
    assert.deepEqual((await db.query(`select situacao, xml from xml_nfe_emit_notas where chave='${chave(6998)}'`)).rows[0],
      { situacao: "cancelada", xml: "<nfeProc>6998</nfeProc>" });

    // XML enviado pelo escritório (sem arquivos) sai com o conteúdo para o robô salvar
    await db.exec(`insert into xml_nfe_emit_notas(org_id, chave, cnpj, serie, numero, emissao, situacao, xml)
      values ('${org}','${chave(6000)}','${cnpj}','001',6000, now() - interval '400 days','autorizada','<nfeProc>6000</nfeProc>')`);
    await disponivel(db);
    const l3 = await reservar(db);
    assert.deepEqual(l3.documentos.map((d) => [d.numero, d.xml]), [[6000, "<nfeProc>6000</nfeProc>"], [6997, null]]);
    await concluir(db, l3.tentativa_id, [], [], "erro", { espera: 61 });
    const m = (await db.query("select status, round(extract(epoch from proxima_consulta - now())/60) as min from xml_nfe_emit_monitor")).rows[0];
    assert.deepEqual([m.status, Number(m.min)], ["erro", 61]);
  } finally {
    await db.close();
  }
});

test("série desligada ou ausente pede nota de referência; leitura esconde o XML do navegador", async () => {
  const db = await banco();
  try {
    await concluir(db, (await reservar(db)).tentativa_id, [], [{ chave: chave(6998), situacao: "autorizada", valor: 10,
      emissao: "2026-11-30T10:15:00-03:00", xml: "<x/>", documentos: true, arquivos: true }]);
    await db.exec(`update xml_nfe_emit_monitor set status = 'ok';
      set role authenticated; select set_config('test.uid','${estranho}',false);`);
    assert.equal((await db.query(`select xml_nfe_emit_pedir_reconsulta('${ID}') as ok`)).rows[0].ok, false);
    assert.equal((await db.query("select count(*)::int as n from xml_nfe_emit_notas")).rows[0].n, 0);
    await db.query("select set_config('test.uid',$1,false)", [gestor]);
    assert.equal((await db.query(`select xml_nfe_emit_pedir_reconsulta('${ID}') as ok`)).rows[0].ok, true);
    assert.ok((await db.query(`select xml_nfe_emit_consultar_agora('${ID}') as t`)).rows[0].t);
    assert.deepEqual((await db.query("select numero, xml_pronto from xml_nfe_emit_notas")).rows, [{ numero: 6998, xml_pronto: true }]);
    await assert.rejects(db.query("select xml from xml_nfe_emit_notas"), /permission denied/);
    await assert.rejects(db.query("select * from xml_nfe_emit_pegar_monitor('x', 1)"), /permission denied/);
    await assert.rejects(concluir(db, ID, [], []), /permission denied/);
    await assert.rejects(db.query("insert into xml_nfe_emit_series(monitor_id, serie, chave_referencia) values ($1,'002',$2)", [ID, chave(1)]), /permission denied/);
    const resumo = (await db.query("select xml_nfe_emit_resumo('2026-11-01T03:00:00Z','2026-12-01T03:00:00Z') as r")).rows[0].r;
    assert.deepEqual(resumo.map(({ notas, valor, sem_xml }) => ({ notas, valor, sem_xml })), [{ notas: 1, valor: 10, sem_xml: 0 }]);
    await db.exec("reset role; update xml_nfe_emit_series set ativa = false; update xml_nfe_emit_monitor set status = 'ok', proxima_consulta = now() - interval '1 minute'");
    assert.equal((await db.query("select * from xml_nfe_emit_pegar_monitor('robo-1', 4)")).rows.length, 0);
    const m = (await db.query("select status, mensagem from xml_nfe_emit_monitor")).rows[0];
    assert.equal(m.status, "referencia");
    assert.match(m.mensagem, /Falta nota de referência/);
  } finally {
    await db.close();
  }
});

test("reserva vencida não confirma nem publica", async () => {
  const db = await banco();
  try {
    const primeira = await reservar(db);
    await db.exec("update xml_nfe_emit_monitor set iniciado_em = now() - interval '91 minutes'");
    assert.equal((await db.query("select xml_nfe_emit_confirmar($1, $2) as ok", [ID, primeira.tentativa_id])).rows[0].ok, false);
    assert.equal((await concluir(db, primeira.tentativa_id, [], [{ chave: chave(6998) }])).rows[0].n, null);
    const atual = await reservar(db);
    assert.notEqual(atual.tentativa_id, primeira.tentativa_id);
    assert.equal((await db.query("select xml_nfe_emit_devolver($1, $2) as ok", [ID, primeira.tentativa_id])).rows[0].ok, false);
    assert.equal((await db.query("select xml_nfe_emit_devolver($1, $2) as ok", [ID, atual.tentativa_id])).rows[0].ok, true);
    assert.equal((await db.query("select count(*)::int as n from xml_nfe_emit_notas")).rows[0].n, 0);
  } finally {
    await db.close();
  }
});
