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
      { chave: chave(3, modelo) }, nota(4, { situacao: "cancelada", autorizacao: "2026-11-20T10:00:00-03:00" }),
      nota(6, { autorizacao: "2026-10-31T23:59:00-03:00" }));
    assert.deepEqual(await linha(6), { d: "2026-11-01 12:00", e: true, s: "autorizada" });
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

test("documentos sem leitura: lidos só pela tentativa vigente e gravados junto com as notas e o NSU", async () => {
  const db = await banco();
  try {
    const id = (await db.query("insert into xml_nfe_monitor(org_id,cnpj) values($1,$2) returning id", [org, cnpj])).rows[0].id;
    const reservar = () => db.query("update xml_nfe_monitor set status='processando',iniciado_em=now(),tentativa_id=$1", [tentativa]);
    const ler = async (t) => (await db.query("select xml_nfe_lacunas($1,$2) l", [id, t])).rows[0].l;
    const concluir = (t, nsu, l) => db.query(`select xml_nfe_concluir(p_id=>$1,p_ultimo_nsu=>$2,p_max_nsu=>9,p_notas=>'[]',p_status=>'ok',
      p_mensagem=>'',p_tentativa=>$3${l === undefined ? "" : ",p_lacunas=>$4"})`, [id, nsu, t, ...(l === undefined ? [] : [JSON.stringify(l)])]);
    const estado = async () => (await db.query("select lacunas l, ultimo_nsu::int n from xml_nfe_monitor")).rows[0];
    const reg = { 2: { desde: "2026-11-20", ultima: "2026-11-20", tentativas: 3 } };
    await reservar();
    assert.deepEqual(await ler(tentativa), {});
    await concluir(org, 5, reg);
    assert.deepEqual(await estado(), { l: {}, n: 0 }, "tentativa vencida não grava");
    await concluir(tentativa, 5, reg);
    assert.deepEqual(await estado(), { l: reg, n: 5 });
    await reservar();
    assert.deepEqual(await ler(tentativa), reg);
    assert.equal(await ler(org), null);
    await concluir(tentativa, 6);
    assert.deepEqual(await estado(), { l: reg, n: 6 }, "robô anterior, que não envia o campo, não apaga o registro");
    // a reserva vale 90 minutos: a execução vencida não lê nem grava
    await reservar();
    await db.query("update xml_nfe_monitor set iniciado_em=now()-interval '91 minutes'");
    assert.equal(await ler(tentativa), null);
    await concluir(tentativa, 8, {});
    assert.deepEqual(await estado(), { l: reg, n: 6 }, "reserva vencida não grava");
    await db.query("update xml_nfe_monitor set iniciado_em=now()-interval '89 minutes'");
    assert.deepEqual(await ler(tentativa), reg);
    await reservar();
    await db.query("update organizacoes set ativo=false");
    assert.equal(await ler(tentativa), null);
    await concluir(tentativa, 7, {});
    assert.deepEqual(await estado(), { l: reg, n: 6 }, "suspenso no meio: nem o cursor nem o registro mudam");
    const p = await db.query("select has_function_privilege('authenticated','xml_nfe_lacunas(uuid,uuid)','execute') a, has_function_privilege('service_role','xml_nfe_lacunas(uuid,uuid)','execute') s");
    assert.deepEqual(p.rows[0], { a: false, s: true });
  } finally { await db.close(); }
});

test("migração: roda de novo sem perder dados, corrige as datas antigas e retira o cancelamento por suspensão", async () => {
  const db = await banco();
  try {
    await db.query(`insert into xml_nfce_notas(org_id,chave,cnpj,serie,numero,situacao,emissao,autorizacao,pdf_sefaz) values
      ($1,$2,$4,'001',1,'autorizada','2026-12-01T00:30:00-03:00','2026-12-01T00:30:00-03:00',false),
      ($1,$3,$4,'001',2,'autorizada','2026-12-01T00:30:00-03:00','2026-12-01T00:30:00-03:00',true)`, [org, chave(1, "65"), chave(2, "65"), cnpj]);
    await db.exec(`create function xml_suspender_coletas() returns trigger language plpgsql as $$begin raise exception 'cancelaria'; end$$;
      create trigger xml_suspender_coletas after update of ativo on organizacoes for each row execute function xml_suspender_coletas();`);
    const migracao = fs.readFileSync(require.resolve("../supabase/migrations/20261224140000_monitores_data_e_lacunas.sql"), "utf8");
    await db.exec(migracao); await db.exec(migracao);
    await db.query("update organizacoes set ativo=false");
    const r = await db.query("select to_char(emissao at time zone 'America/Fortaleza','YYYY-MM-DD') d, emissao_estimada e from xml_nfce_notas order by numero");
    assert.deepEqual(r.rows, [{ d: "2026-11-30", e: true }, { d: "2026-12-01", e: false }]);
  } finally { await db.close(); }
});

test("as telas podem ler todas as colunas que pedem", async () => {
  const colunas = (arquivo, nome) => {
    const m = fs.readFileSync(require.resolve(arquivo), "utf8").match(new RegExp(`${nome} =\\s*("[^;]+);`));
    return [...m[1].matchAll(/"([^"]*)"/g)].map((x) => x[1]).join("");
  };
  const db = await banco();
  try {
    await db.exec("grant usage on schema auth, public to authenticated; set role authenticated");
    for (const [tabela, arquivo, nome] of [["xml_nfce_notas", "../lib/nfce.ts", "COLUNAS_NOTA"],
      ["xml_nfe_emit_notas", "../lib/nfe-emitidas.ts", "COLUNAS_NOTA_EMITIDA"]]) {
      const lista = colunas(arquivo, nome);
      assert.match(lista, /emissao_estimada/);
      await db.query(`select ${lista} from public.${tabela}`);
    }
  } finally { await db.close(); }
});

test("migração: corrige também a data das NF-e emitidas que nunca tiveram documento", async () => {
  const db = await banco();
  try {
    const fim = "2026-12-01T00:30:00-03:00";
    await db.query(`insert into xml_nfe_emit_notas(org_id,chave,cnpj,serie,numero,situacao,emissao,autorizacao,arquivos,xml) values
      ($1,$2,$5,'001',1,'autorizada',$6,$6,false,null), ($1,$3,$5,'001',2,'autorizada',$6,$6,true,null),
      ($1,$4,$5,'001',3,'autorizada',$6,$6,false,'<nfe/>')`, [org, chave(1, "55"), chave(2, "55"), chave(3, "55"), cnpj, fim]);
    await db.exec(fs.readFileSync(require.resolve("../supabase/migrations/20261224140000_monitores_data_e_lacunas.sql"), "utf8"));
    const r = await db.query("select to_char(emissao at time zone 'America/Fortaleza','YYYY-MM-DD') d, emissao_estimada e from xml_nfe_emit_notas order by numero");
    assert.deepEqual(r.rows, [{ d: "2026-11-30", e: true }, { d: "2026-12-01", e: false }, { d: "2026-12-01", e: false }]);
  } finally { await db.close(); }
});
