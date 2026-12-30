// PO-78-47: procurar na SEFAZ uma nota que não consta no acervo. Dados fictícios.
const { test, before, after, beforeEach } = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const { PGlite } = require("@electric-sql/pglite");
const { pgcrypto } = require("@electric-sql/pglite/contrib/pgcrypto");

const uuid = (n) => `00000000-0000-4000-8000-${String(n).padStart(12, "0")}`;
const [A, B, ANA, BIA, ADM] = [1, 2, 11, 12, 13].map(uuid);
const CNPJ = "11222333000181", OUTRO = "11222333000262", FORNECEDOR = "99888777000166";
const TABELA = { nfe_recebidas: "xml_nfe_monitor", nfe_emitidas: "xml_nfe_emit_monitor", nfce_monitor: "xml_nfce_monitor" };
const NOTAS = { nfe_emitidas: "xml_nfe_emit_notas", nfce_monitor: "xml_nfce_notas" }, SERIES = { nfe_emitidas: "xml_nfe_emit_series", nfce_monitor: "xml_nfce_series" };
const PEGAR = { nfe_recebidas: "xml_nfe_pegar_monitor", nfe_emitidas: "xml_nfe_emit_pegar_monitor", nfce_monitor: "xml_nfce_pegar_monitor" };
const MIGRACAO = require.resolve("../supabase/migrations/20261231180000_monitores_busca.sql");
let db;
const linhas = async (sql, p = []) => (await db.query(sql, p)).rows;
const um = async (sql, p = []) => Object.values((await linhas(sql, p))[0] ?? {})[0];
const como = async (uid, sql, p = []) => {
  await db.exec(`set t.uid='${uid}'; set role authenticated`);
  try { return await um(sql, p); } finally { await db.exec("reset role; reset t.uid"); }
};
const robo = async (sql, p = []) => { await db.exec("set role service_role"); try { return await linhas(sql, p); } finally { await db.exec("reset role"); } };
const chave = (n, { mes = "2611", serie = "001", modelo = "65", cnpj = CNPJ } = {}) => `24${mes}${cnpj}${modelo}${serie}${String(n).padStart(9, "0")}1`.padEnd(44, "0");
const RECEBIDA = chave(77, { modelo: "55", cnpj: FORNECEDOR });

const buscar = (uid, o = {}) => como(uid, "select xml_monitor_buscar($1,$2,$3,$4,$5,$6)", [o.org ?? A, o.origem ?? "nfce_monitor", o.cnpj ?? CNPJ, o.serie === undefined ? "001" : o.serie, o.numero === undefined ? 123 : o.numero, o.chave ?? null]);
const receber = (uid, o = {}) => buscar(uid, { origem: "nfe_recebidas", serie: null, numero: null, chave: RECEBIDA, ...o });
const tela = (uid, o = {}) => como(uid, "select xml_monitor_procurar($1,$2,$3,$4,$5,$6)", [o.org ?? A, o.origem ?? "nfce_monitor", o.cnpj ?? CNPJ, o.serie ?? null, o.numero ?? null, o.chave ?? null]);
const monitor = async (origem, o = {}) => um(`insert into ${TABELA[origem]}(org_id,cnpj,nome,proxima_consulta,ultima_consulta,status) values($1,$2,$3,now()+interval '20 hours',now()-interval '4 hours','ok') returning id`, [o.org ?? A, o.cnpj ?? CNPJ, o.nome ?? "Padaria"]);
const serie = (origem, id, o = {}) => db.query(`insert into ${SERIES[origem]}(monitor_id,serie,chave_referencia,maior_numero,menor_consultado) values($1,'001',$2,$3,$4)`, [id, chave(o.ref ?? 2200, { modelo: origem === "nfce_monitor" ? "65" : "55" }), o.maior ?? null, o.menor ?? null]);
const nota = (origem, n, o = {}) => db.query(`insert into ${NOTAS[origem]}(org_id,chave,cnpj,serie,numero,emissao,situacao) values($1,$2,$3,$4,$5,$6,'autorizada')`,
  [o.org ?? A, chave(n, { modelo: origem === "nfce_monitor" ? "65" : "55", ...o }), o.cnpj ?? CNPJ, o.serie ?? "001", n, o.emissao ?? "2026-11-10T12:00:00Z"]);
const estado = (origem) => linhas(`select status, round(extract(epoch from proxima_consulta - now())/60)::int as faltam from ${TABELA[origem]} where org_id=$1 and cnpj=$2`, [A, CNPJ]).then((r) => r[0]);
const pegar = async (origem) => { await db.exec(`update ${TABELA[origem]} set proxima_consulta=now() where org_id='${A}'`); return (await robo(`select * from ${PEGAR[origem]}('r', 4)`))[0]; };
const abertas = async (origem, m) => Object.values((await robo("select xml_monitor_buscas_abertas($1,$2,$3)", [origem, m.id, m.tentativa_id]))[0])[0];
const responder = async (origem, m, respostas) => Object.values((await robo("select xml_monitor_buscas_responder($1,$2,$3,$4)", [origem, m.id, m.tentativa_id, JSON.stringify(respostas)]))[0])[0];
const concluir = (origem, m, notas = [], espera = 0, status = "ok") => (origem === "nfe_recebidas"
  ? robo("select xml_nfe_concluir($1,0,0,$2,$3,'',$4,$5)", [m.id, JSON.stringify(notas), status, espera, m.tentativa_id])
  : robo(`select ${origem === "nfce_monitor" ? "xml_nfce_concluir" : "xml_nfe_emit_concluir"}($1,$2,'[]',$3,$4,'',$5)`, [m.id, m.tentativa_id, JSON.stringify(notas), status, espera]));
const resultado = async (o = {}) => (await tela(ANA, o)).buscas[0]?.resultado;

before(async () => {
  db = new PGlite({ extensions: { pgcrypto } });
  await db.exec(`create schema auth; create table auth.users(id uuid primary key); create role anon; create role authenticated;
    create role service_role bypassrls; create function auth.uid() returns uuid language sql stable as $$select nullif(current_setting('t.uid', true),'')::uuid$$;`);
  await db.exec(fs.readFileSync(require.resolve("../supabase/schema.sql"), "utf8"));
  if (!process.env.SEM_REAPLICAR) await db.exec(fs.readFileSync(MIGRACAO, "utf8")); // reaplicável
  await db.exec(`insert into auth.users values('${ANA}'),('${BIA}'),('${ADM}'); insert into organizacoes(id,nome) values('${A}','Escritório A'),('${B}','Escritório B');
    insert into perfis(id,org_id,papel,nome,email) values('${ANA}','${A}','usuario','Ana','ana@ficticio.test'),('${BIA}','${B}','gestor','','bia@ficticio.test'),('${ADM}',null,'admin','','adm@ficticio.test')
      on conflict (id) do update set org_id=excluded.org_id, papel=excluded.papel, nome=excluded.nome, email=excluded.email;
    grant usage on schema auth, public to authenticated, service_role;`);
});
after(() => db.close());
beforeEach(async () => {
  await db.exec(`update organizacoes set ativo=true, monitor_hora=((now() at time zone 'America/Fortaleza') + interval '12 hours')::time; delete from xml_nfe_monitor; delete from xml_nfe_emit_monitor; delete from xml_nfce_monitor; delete from xml_nfce_notas; delete from xml_nfe_emit_notas;
    delete from xml_nfe_notas; delete from xml_nfe_notas_empresas; delete from xml_monitor_buscas; delete from xml_nfse_certificados;`);
  for (const org of [A, B]) await db.query("insert into xml_nfse_certificados(org_id,cnpj,pfx_cifrado,senha_cifrada,validade) values($1,$2,'v2:p','v1:s',now()+interval '1 year')", [org, CNPJ]);
});

for (const origem of ["nfce_monitor", "nfe_emitidas"]) test(`${origem}: pedida pela tela, a busca vai ao robô na próxima consulta, e a nota gravada é a resposta`, async () => {
  await serie(origem, await monitor(origem), { maior: 2500, menor: 2200 });
  assert.equal(await buscar(ANA, { origem }), "ok");
  assert.deepEqual(await estado(origem), { status: "ok", faltam: 0 }, "adianta a consulta do dia seguinte");
  assert.equal(await buscar(ANA, { origem }), "ja_pedida");
  assert.deepEqual((await tela(ANA, { origem })).avulsas, [], "sem nota, não há avulsa");
  const m = await pegar(origem);
  const [b] = await abertas(origem, m);
  assert.deepEqual([b.serie, b.numero, b.chave], ["001", 123, null]);
  await concluir(origem, m, [{ chave: chave(123, { modelo: origem === "nfce_monitor" ? "65" : "55" }), situacao: "autorizada", emissao: "2026-11-03T12:00:00Z" }]);
  const t = await tela(ANA, { origem, numero: 123 });
  assert.deepEqual([t.buscas[0].resultado, t.buscas[0].pedida_nome, t.notas.length, t.notas[0].serie], ["achada", "Ana", 1, "001"]);
  assert.ok(t.buscas[0].emissao.startsWith("2026-11-03"));
  assert.deepEqual(await abertas(origem, await pegar(origem)), [], "a achada não volta ao robô");
  assert.equal(await buscar(ANA, { origem }), "ja_consta");
});

test("recebidas: só pela chave, no vínculo da própria empresa, e uma hora depois da última consulta", async () => {
  await monitor("nfe_recebidas"); await monitor("nfe_recebidas", { cnpj: OUTRO, nome: "Transportadora" });
  await db.query("insert into xml_nfe_notas(org_id,chave,cnpj,numero,serie) values($1,$2,$3,'77','1')", [A, RECEBIDA, OUTRO]);
  assert.deepEqual((await tela(ANA, { origem: "nfe_recebidas", chave: RECEBIDA })), { notas: [], outras: ["Transportadora"], avulsas: [], buscas: [] });
  await db.exec(`update xml_nfe_monitor set ultima_consulta=now()-interval '20 minutes'`);
  assert.equal(await receber(ANA), "ok", "a outra empresa do escritório ter a nota não impede esta");
  assert.equal((await estado("nfe_recebidas")).faltam, 41, "61 minutos depois da última");
  const m = (await db.exec("update xml_nfe_monitor set proxima_consulta=now()+interval '1 day' where cnpj='" + OUTRO + "'"), await db.exec(`update xml_nfe_monitor set proxima_consulta=now() where cnpj='${CNPJ}'`), (await robo("select * from xml_nfe_pegar_monitor('r',1)"))[0]);
  assert.equal((await abertas("nfe_recebidas", m))[0].chave, RECEBIDA);
  await concluir("nfe_recebidas", m, [{ chave: RECEBIDA, numero: "77", serie: "1", completa: true }]);
  assert.equal(await resultado({ origem: "nfe_recebidas" }), "achada");
  assert.equal((await tela(ANA, { origem: "nfe_recebidas", chave: RECEBIDA })).notas[0].numero, "77");
  const naLista = async () => { const x = await tela(ANA, { origem: "nfe_recebidas", chave: RECEBIDA }); return [x.notas[0].na_lista, x.buscas[0].na_lista]; };
  assert.deepEqual(await naLista(), [false, false], "a tela lista a nota na empresa que a trouxe primeiro");
  await db.query("update xml_nfe_notas set cnpj=$1", [CNPJ]);
  assert.deepEqual(await naLista(), [true, true]);
  assert.deepEqual((await tela(ANA, { origem: "nfe_recebidas", chave: RECEBIDA })).outras, ["Transportadora"], "a própria empresa não é outra");
  assert.equal(await receber(ANA, { chave: chave(5, { modelo: "55" }) }), "propria");
  assert.equal(await receber(ANA, { chave: chave(5, { modelo: "65", cnpj: FORNECEDOR }) }), "invalido");
  assert.equal(await receber(ANA, { chave: "123" }), "invalido");
});

test("recusa sem gravar: outro escritório, empresa fora do monitor, dado inválido, suspenso, sem certificado, sem referência", async () => {
  const id = await monitor("nfce_monitor");
  assert.equal(await buscar(ANA), "sem_referencia");
  await serie("nfce_monitor", id);
  assert.equal(await buscar(BIA), "sem_empresa");
  assert.equal(await buscar(BIA, { org: B }), "sem_empresa");
  assert.equal(await buscar(ANA, { cnpj: OUTRO }), "sem_empresa");
  assert.equal(await buscar(ANA, { origem: "outra" }), "sem_empresa");
  for (const o of [{ serie: "1" }, { serie: null }, { numero: 0 }, { numero: null }]) assert.equal(await buscar(ANA, o), "invalido");
  await db.exec("update xml_nfse_certificados set validade=now()-interval '1 day'");
  assert.equal(await buscar(ANA), "sem_certificado");
  await db.exec("update xml_nfse_certificados set validade=now()+interval '1 day'; update organizacoes set ativo=false");
  assert.equal(await buscar(ANA), "sem_empresa");
  assert.equal(await buscar(ADM), "suspenso");
  assert.equal(await um("select count(*)::int from xml_monitor_buscas"), 0);
  assert.equal(await tela(BIA), null, "a tela de outro escritório não vê nada");
  const e = await monitor("nfe_emitidas");
  await serie("nfe_emitidas", e);
  await db.exec("update organizacoes set ativo=true; update xml_nfe_emit_series set ativa=false");
  assert.equal(await buscar(ANA, { origem: "nfe_emitidas" }), "sem_referencia");
  for (const f of ["select xml_monitor_buscas_abertas('nfce_monitor',null,null)", "select xml_monitor_buscas_responder('nfce_monitor',null,null,'[]')", "select * from xml_monitor_buscas", "select * from xml_monitor_avulsas(null,'','')"])
    await assert.rejects(() => como(ANA, f), /permission denied/);
});

test("nunca atrasa nem encurta a espera: em erro espera a SEFAZ, e a cota de 15 minutos vale", async () => {
  await serie("nfce_monitor", await monitor("nfce_monitor"));
  const caso = async (sql, numero) => { await db.exec(`update xml_nfce_monitor set ${sql}`); assert.equal(await buscar(ANA, { numero }), "ok"); return estado("nfce_monitor"); };
  assert.deepEqual(await caso("status='erro', ultima_consulta=now()-interval '20 minutes', proxima_consulta=now()+interval '41 minutes'", 1), { status: "erro", faltam: 41 });
  assert.deepEqual(await caso("status='ok', ultima_consulta=now()-interval '5 minutes', proxima_consulta=now()+interval '1 day'", 2), { status: "ok", faltam: 10 });
  assert.deepEqual(await caso("status='ok', ultima_consulta=now()-interval '5 minutes', proxima_consulta=now()+interval '3 minutes'", 3), { status: "ok", faltam: 3 });
  assert.deepEqual(await caso("status='referencia', ultima_consulta=null, proxima_consulta=now()+interval '1 day'", 4), { status: "fila", faltam: 0 });
  assert.deepEqual(await caso("status='processando', proxima_consulta=now()+interval '1 day'", 5), { status: "processando", faltam: 1440 });
});

test("no máximo 20 buscas por empresa em 24 horas", async () => {
  await serie("nfce_monitor", await monitor("nfce_monitor"));
  for (let n = 1; n <= 20; n++) assert.equal(await buscar(ANA, { numero: n }), "ok");
  assert.equal(await buscar(ANA, { numero: 21 }), "limite");
  assert.equal(await buscar(ANA, { numero: 20 }), "ja_pedida");
  assert.equal((await tela(ANA)).buscas.length, 20, "a tela recebe todas as do dia");
  await serie("nfce_monitor", await monitor("nfce_monitor", { cnpj: OUTRO }));
  assert.equal(await buscar(ANA, { cnpj: OUTRO, numero: 21 }), "ok", "o limite é de cada empresa");
  await db.exec("update xml_monitor_buscas set pedida_em=pedida_em-interval '25 hours'");
  assert.equal(await buscar(ANA, { numero: 21 }), "ok");
});

test("a busca pedida durante a consulta adianta a próxima uma vez; a sem resposta e a espera do robô, não", async () => {
  await serie("nfce_monitor", await monitor("nfce_monitor"));
  let m = await pegar("nfce_monitor");
  assert.equal(await buscar(ANA), "ok");
  await concluir("nfce_monitor", m);
  assert.equal((await estado("nfce_monitor")).faltam, 15);
  m = await pegar("nfce_monitor");
  await concluir("nfce_monitor", m); // robô antigo, que não responde: não vira laço
  assert.ok((await estado("nfce_monitor")).faltam > 15);
  m = await pegar("nfce_monitor");
  assert.equal(await buscar(ANA, { numero: 124 }), "ok");
  await concluir("nfce_monitor", m, [], 61);
  assert.equal((await estado("nfce_monitor")).faltam, 61);
  m = await pegar("nfce_monitor");
  assert.equal(await buscar(ANA, { numero: 126 }), "ok");
  await concluir("nfce_monitor", m, [], 0, "erro");
  assert.ok((await estado("nfce_monitor")).faltam > 15, "consulta com erro não é adiantada");
  m = await pegar("nfce_monitor");
  await buscar(ANA, { numero: 125 });
  await concluir("nfce_monitor", m, [{ chave: chave(125), situacao: "autorizada" }]);
  assert.ok((await estado("nfce_monitor")).faltam > 15, "a achada na mesma consulta não pede outra");
  const r = await monitor("nfe_recebidas");
  await db.query("update xml_nfe_monitor set status='processando', iniciado_em=now()-interval '1 minute', tentativa_id=$2 where id=$1", [r, uuid(99)]);
  await receber(ANA);
  await concluir("nfe_recebidas", { id: r, tentativa_id: uuid(99) });
  assert.equal((await estado("nfe_recebidas")).faltam, 61);
});

test("o robô responde só o que não achou; três vezes sem resposta da SEFAZ encerram", async () => {
  await serie("nfce_monitor", await monitor("nfce_monitor"));
  await buscar(ANA, { numero: 1 }); await buscar(ANA, { numero: 2 });
  let m = await pegar("nfce_monitor"); const [b1, b2] = await abertas("nfce_monitor", m);
  assert.equal(await responder("nfce_monitor", { ...m, tentativa_id: uuid(98) }, [{ id: b1.id, desfecho: "nao_existe" }]), 0, "tentativa vencida");
  assert.equal(await responder("nfe_emitidas", m, [{ id: b1.id, desfecho: "nao_existe" }]), 0, "outro monitor");
  assert.equal(await responder("nfce_monitor", m, [{ id: b1.id, desfecho: "achada" }, { id: b2.id, desfecho: "inconclusiva", motivo: "999" }]), 1);
  await responder("nfce_monitor", m, [{ id: b1.id, desfecho: "nao_existe", motivo: "nao consta" }]);
  await concluir("nfce_monitor", m);
  let t = await tela(ANA);
  assert.deepEqual(t.buscas.map((b) => [b.numero, b.resultado, b.tentativas]), [[2, "", 1], [1, "nao_existe", 0]]);
  assert.ok(t.buscas[1].encerrada_em);
  assert.equal(JSON.stringify(t).includes("nao consta"), false, "o texto da SEFAZ não vai para a tela");
  for (const quantas of [2, 3]) {
    m = await pegar("nfce_monitor");
    await responder("nfce_monitor", m, [{ id: b2.id, desfecho: "inconclusiva" }]);
    await concluir("nfce_monitor", m);
    t = await tela(ANA);
    assert.deepEqual([t.buscas[0].tentativas, t.buscas[0].resultado], [quantas, quantas === 3 ? "sem_resposta" : ""]);
  }
  assert.equal(await buscar(ANA, { numero: 1 }), "ok", "o número pode chegar depois: dá para pedir de novo");
});

test("cada resultado que o robô sabe dizer é aceito e chega à tela", async () => {
  await serie("nfce_monitor", await monitor("nfce_monitor"));
  const robo = ["nfe.py", "nfce.py"].map((f) => fs.readFileSync(require("node:path").join(__dirname, "../../robo", f), "utf8")).join();
  const desfechos = ["nao_existe", "sem_chave", "prazo", "sem_acesso", "cancelada", "denegada", "recusada", "ilegivel"];
  for (const d of desfechos) { assert.ok(robo.includes(`"${d}"`), d); assert.equal(await buscar(ANA, { numero: 900 + desfechos.indexOf(d) }), "ok"); }
  const m = await pegar("nfce_monitor"), pedidas = await abertas("nfce_monitor", m);
  assert.equal(await responder("nfce_monitor", m, pedidas.map((b) => ({ id: b.id, desfecho: desfechos[b.numero - 900] }))), desfechos.length);
  assert.deepEqual((await tela(ANA)).buscas.map((b) => [b.numero, b.resultado]).sort(), desfechos.map((d, i) => [900 + i, d]));
});

test("a busca não alcança outra série, outra empresa nem outro monitor", async () => {
  const EMIT = { origem: "nfe_emitidas" }, NFCE = { origem: "nfce_monitor" };
  for (const o of ["nfce_monitor", "nfe_emitidas"]) for (const cnpj of [CNPJ, OUTRO]) await serie(o, await monitor(o, { cnpj }), { ref: 2300, maior: 2500, menor: 2200 });
  // o que já consta é da mesma empresa e da mesma série
  for (const o of ["nfce_monitor", "nfe_emitidas"]) {
    await nota(o, 123, { serie: "002" }); await nota(o, 123, { cnpj: OUTRO });
    assert.equal(await buscar(ANA, { origem: o }), "ok");
    assert.equal(await buscar(ANA, { origem: o, serie: "002" }), "ja_consta");
    assert.equal(await buscar(ANA, { origem: o, cnpj: OUTRO }), "ja_consta");
    assert.deepEqual((await tela(ANA, { origem: o, serie: "001", numero: 123 })).notas, [], "a tela filtra a série");
    assert.equal((await tela(ANA, { origem: o, numero: 123 })).notas.length, 1);
    // a faixa de uma série não vale para outra
    assert.equal(await buscar(ANA, { origem: o, serie: "002", numero: 2400 }), "ok");
    await nota(o, 2400, { serie: "002" });
    assert.deepEqual((await tela(ANA, { origem: o })).avulsas, [{ serie: "002", numero: 2400 }]);
  }
  // o robô de um monitor só lê as buscas dele
  await monitor("nfe_recebidas"); await receber(ANA);
  const lidas = async (o) => { await db.exec(`update ${TABELA[o]} set proxima_consulta=now()+interval '1 day' where cnpj='${OUTRO}'`); await db.exec(`update ${TABELA[o]} set proxima_consulta=now() where cnpj='${CNPJ}'`);
    const m = (await robo(`select * from ${PEGAR[o]}('r',1)`))[0]; return [m, (await abertas(o, m)).map((b) => b.chave ?? `${b.serie}:${b.numero}`)]; };
  assert.deepEqual((await lidas("nfe_recebidas"))[1], [RECEBIDA]);
  assert.deepEqual((await lidas("nfe_emitidas"))[1], ["001:123"]);
  const [m, da] = await lidas("nfce_monitor");
  assert.deepEqual(da, ["001:123"]);
  // busca pedida durante a consulta em outro monitor ou em outra empresa não adianta esta
  await buscar(ANA, { ...EMIT, numero: 700 }); await buscar(ANA, { ...NFCE, cnpj: OUTRO, numero: 700 });
  await concluir("nfce_monitor", m);
  assert.ok((await estado("nfce_monitor")).faltam > 15);
  // tirar uma empresa do monitor não encerra as buscas da outra
  await db.exec(`delete from xml_nfce_monitor where cnpj='${OUTRO}'`);
  assert.equal(await resultado({ numero: 123 }) === "parou", false);
  assert.equal(await um("select count(*)::int from xml_monitor_buscas where origem='nfce_monitor' and cnpj=$1 and encerrada_em is null and numero=123", [CNPJ]), 1);
  assert.equal(await um("select count(*)::int from xml_monitor_buscas where cnpj=$1 and encerrada_em is null", [OUTRO]), 0);
});

test("a resposta atrasada não muda a busca já encerrada", async () => {
  await serie("nfce_monitor", await monitor("nfce_monitor"));
  await buscar(ANA);
  const m = await pegar("nfce_monitor"), [b] = await abertas("nfce_monitor", m);
  await db.exec("update xml_monitor_buscas set encerrada_em=now(), desfecho='parou'");
  assert.equal(await responder("nfce_monitor", m, [{ id: b.id, desfecho: "nao_existe" }]), 0);
  assert.equal(await resultado(), "parou");
});

test("certificado de outra raiz não serve", async () => {
  await serie("nfce_monitor", await monitor("nfce_monitor"));
  await db.query("update xml_nfse_certificados set cnpj=$1", [FORNECEDOR]);
  assert.equal(await buscar(ANA), "sem_certificado");
  await db.query("update xml_nfse_certificados set cnpj=$1", [OUTRO]);
  assert.equal(await buscar(ANA), "ok", "o da filial vale para a raiz");
});

test("suspender ou tirar a empresa do monitor encerra a busca, e a volta exige pedido novo", async () => {
  const parar = async (origem, sql, volta) => {
    const id = await monitor(origem); if (SERIES[origem]) await serie(origem, id);
    assert.equal(origem === "nfe_recebidas" ? await receber(ANA) : await buscar(ANA, { origem }), "ok");
    await db.exec(sql); if (volta) await db.exec(volta);
    assert.equal(await resultado({ origem }), "parou", `${origem}: ${sql}`);
    await db.exec(`delete from xml_monitor_buscas; delete from ${TABELA[origem]}`);
  };
  for (const o of Object.keys(TABELA)) {
    await parar(o, "update organizacoes set ativo=false", "update organizacoes set ativo=true");
    await parar(o, `update ${TABELA[o]} set ativo=false`);
    await parar(o, `delete from ${TABELA[o]}`);
  }
  await serie("nfce_monitor", await monitor("nfce_monitor"));
  await monitor("nfe_recebidas"); await receber(ANA);
  await buscar(ANA); await db.exec(`delete from xml_nfe_monitor; update organizacoes set ativo=false where id='${B}'; update organizacoes set nome='Outro nome'`);
  assert.equal(await resultado(), "", "a suspensão de outro escritório e a saída de outro monitor não mexem nesta");
});

for (const origem of ["nfce_monitor", "nfe_emitidas"]) test(`${origem}: a nota procurada fora da faixa não entra nos números conhecidos até a numeração chegar nela`, async () => {
  const id = await monitor(origem); await serie(origem, id, { ref: 2300, maior: 2500, menor: 2200 });
  for (const n of [2200, 2500]) await nota(origem, n);
  for (const n of [5, 2600, 2400]) await buscar(ANA, { origem, numero: n });
  await nota(origem, 5, { mes: "2601", emissao: "2026-01-10T12:00:00Z" }); await nota(origem, 2600); await nota(origem, 2400);
  const lidos = async () => { const m = await pegar(origem); await db.exec(`update ${TABELA[origem]} set status='ok'`); return [m.conhecidos["001"], m.series[0].mes_anterior]; };
  assert.deepEqual(await lidos(), [[2200, 2400, 2500], false]);
  assert.deepEqual((await tela(ANA, { origem })).avulsas, [{ serie: "001", numero: 5 }, { serie: "001", numero: 2600 }]);
  await db.exec(`update ${SERIES[origem]} set maior_numero=2600, menor_consultado=5`);
  assert.deepEqual(await lidos(), [[5, 2200, 2400, 2500, 2600], true]);
  await db.exec(`update ${SERIES[origem]} set maior_numero=null, menor_consultado=null`);
  assert.deepEqual(await lidos(), [[2200, 2500], false], "série ainda sem faixa: só valem as que a numeração achou");
  await db.exec(`update ${SERIES[origem]} set maior_numero=2500`);
  assert.deepEqual((await lidos())[0], [2200, 2400, 2500], "sem busca para trás, a faixa começa na referência");
  await db.exec(`delete from ${NOTAS[origem]} where numero=5`); await nota(origem, 2450, { mes: "2601", emissao: "2026-01-10T12:00:00Z" });
  assert.equal((await lidos())[1], false, "nota antiga acima da referência não diz que a busca para trás já chegou ao mês anterior");
  await db.exec(`delete from ${NOTAS[origem]} where numero=2450`); await nota(origem, 5, { mes: "2601", emissao: "2026-01-10T12:00:00Z" });
  await nota(origem, 7);
  assert.ok((await lidos())[0].includes(7), "a nota que ninguém procurou continua conhecida");
  await db.exec(`delete from ${SERIES[origem]}`);
  assert.deepEqual((await tela(ANA, { origem })).avulsas.map((a) => a.numero), [5, 2400, 2600], "série não acompanhada");
});
