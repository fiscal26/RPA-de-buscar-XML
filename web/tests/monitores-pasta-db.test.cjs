// Spec 03, passo 7c-b: o banco dos monitores na pasta da Domínio (PO-78-42 a 45). Dados fictícios.
const { test, before, after, beforeEach } = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const { PGlite } = require("@electric-sql/pglite");
const { pgcrypto } = require("@electric-sql/pglite/contrib/pgcrypto");

const A = "00000000-0000-4000-8000-0000000000a1", B = "00000000-0000-4000-8000-0000000000b2", ADMIN = "00000000-0000-4000-8000-0000000000aa";
const PASTA = "00000000-0000-4000-8000-0000000000f1", PASTA_2 = "00000000-0000-4000-8000-0000000000f2";
const TAREFA = "00000000-0000-4000-8000-0000000000c1", TENTATIVA = "00000000-0000-4000-8000-0000000000d1";
const IE = "160100003", IE_2 = "160100011", CNPJ = "11222333000181", MES = "2026-11-01", CONSULTA = "2026-11-04";
const ORIGENS = ["nfe_recebidas", "nfe_emitidas", "nfce_monitor"], TABELA = { nfe_recebidas: "xml_nfe_notas", nfe_emitidas: "xml_nfe_emit_notas", nfce_monitor: "xml_nfce_notas" };
const SERVICO = { nfe_recebidas: "mon_recebidas", nfe_emitidas: "mon_emitidas", nfce_monitor: "mon_nfce" };
const hex = (n, c) => String(c).repeat(n), chave = (n, mes = "2611") => `25${mes}${CNPJ}55001${String(n).padStart(9, "0")}100000000`.padEnd(44, "0");
const MIGRACAO = require.resolve("../supabase/migrations/20261231140000_monitores_pasta.sql");
let db, reserva, serie = 0;

const um = async (sql, p = []) => Object.values((await db.query(sql, p)).rows[0] ?? {})[0];
const robo = async (f) => { await db.exec("set role service_role"); try { return await f(); } finally { await db.exec("reset role"); } };
const forcar = (org, r, desde = null) => db.query(`with x as (select set_config('session_replication_role','replica',true)) update organizacoes set drive_rotas=$2, drive_rotas_desde=coalesce($3::jsonb, drive_rotas_desde) from x where id=$1`,
  [org, r && JSON.stringify(r), desde && JSON.stringify(desde)]);
const TODAS = { sefaz_pb: "nova", nfe_recebidas: "nova", nfe_emitidas: "nova", nfce_monitor: "nova" };
const nota = (origem, n, o = {}) => {
  const extra = { nfe_recebidas: ["completa", o.pronta ?? true], nfe_emitidas: ["xml", o.pronta === false ? null : "<x/>"], nfce_monitor: ["xml_importacao", o.pronta === false ? null : "<x/>"] }[origem];
  return db.query(`insert into ${TABELA[origem]}(org_id,chave,cnpj,situacao,numero,serie,valor,encontrada_em,${extra[0]}) values($1,$2,$3,$4,$5,'1',10.5,$6,$7)
    on conflict (org_id,chave) do update set situacao=excluded.situacao, ${extra[0]}=excluded.${extra[0]}`,
  [o.org ?? A, o.chave ?? chave(n), o.cnpj ?? CNPJ, o.situacao ?? "autorizada", n, o.em ?? "2026-11-20T12:00:00Z", extra[1]]);
};
const arquivo = (nome, notas, o = {}) => ({ nome, servico: "mon_recebidas", origem: hex(64, "a"), caminho: `acervo/${nome}`, solto: true, md5: hex(32, ++serie % 10), tamanho: 10,
  drive_id: `drv-${serie}`, itens: notas.map((n) => ({ id: `nota:${chave(n)}`, conteudo: `c${n}`, situacao: "100" })), ...o });
const item = (n, o = {}) => ({ origem: "nfe_recebidas", cnpj: CNPJ, item: `nota:${chave(n)}`, md5: hex(32, "b"), destino: "pasta", ...o });
const ler = (mes = MES, ie = IE) => robo(() => um("select xml_pasta_ler($1,$2,$3,$4)", [A, reserva, ie, mes]));
const monitor = async (arquivos, itens, o = {}) => {
  const versao = o.versao ?? (await ler(o.mes, o.ie))?.versao ?? 0;
  return robo(() => um("select xml_pasta_decidir_monitor($1,$2,$3,$4,$5,$6,$7,p_avisos=>$8)", [o.org ?? A, o.reserva ?? reserva, o.pasta ?? PASTA, o.mes ?? MES,
    versao, arquivos && JSON.stringify(arquivos), JSON.stringify(itens), JSON.stringify(o.avisos ?? {})]));
};
const pedido = async (arquivos, o = {}) => { const { versao } = await ler(); return robo(() => um("select xml_pasta_decidir($1,$2,$3,$4,$5,$6,$7,$8)", [A, reserva, TAREFA, TENTATIVA, o.pasta ?? PASTA, MES, versao, JSON.stringify(arquivos)])); };
const convergir = async () => {
  for (const a of (await db.query("select id, md5 from xml_publicacoes where estado='criar' order by ordem")).rows) assert.equal(await um("select xml_publicacao_confirmar($1,$2,$3,$4)", [A, reserva, a.id, a.md5]), true);
  for (const a of (await db.query("select id from xml_publicacoes where estado='retirar'")).rows) assert.equal(await um("select xml_publicacao_retirada($1,$2,$3,'')", [A, reserva, a.id]), true);
};
const naPasta = async (mes = MES, pasta = PASTA) => (await db.query("select i->>'id' id from xml_publicacoes a, jsonb_array_elements(a.itens) i where estado='publicada' and competencia=$1 and pasta_id=$2 order by 1", [mes, pasta])).rows.map((r) => Number(r.id.slice(30, 39)));
const retirar = async (mes = MES) => robo(() => um("select xml_monitor_retirar($1,$2)", [A, mes]));
const mesesDe = (org = A) => robo(() => um("select xml_monitor_meses($1)", [org]));
const linhas = async () => Object.fromEntries((await ler()).arquivos.map((a) => [a.nome, a]));

before(async () => {
  db = new PGlite({ extensions: { pgcrypto } });
  await db.exec(`create schema auth; create table auth.users(id uuid primary key); create role anon; create role authenticated;
    create role service_role bypassrls; create function auth.uid() returns uuid language sql stable as $$select nullif(current_setting('t.uid', true),'')::uuid$$;`);
  await db.exec(fs.readFileSync(require.resolve("../supabase/schema.sql"), "utf8"));
  await db.exec(`insert into auth.users values('${ADMIN}'); insert into organizacoes(id,nome) values('${A}','A'),('${B}','B');
    insert into perfis(id,papel) values('${ADMIN}','admin') on conflict (id) do update set papel='admin'; grant usage on schema auth, public to authenticated;`);
});
after(() => db.close());
beforeEach(async () => {
  await db.exec(`delete from xml_publicadores; delete from xml_pastas_entrega; delete from xml_agendamentos; delete from xml_empresas; delete from xml_monitor_entregas; delete from xml_monitor_pendencias;
    delete from xml_nfe_notas; delete from xml_nfe_notas_empresas; delete from xml_nfe_emit_notas; delete from xml_nfce_notas; update organizacoes set ativo=true;
    insert into xml_empresas(org_id,ie,cnpj,nome) values('${A}','${IE}','${CNPJ}','Padaria');
    insert into xml_pastas_entrega(id,org_id,ie,codigo,apelido) values('${PASTA}','${A}','${IE}','7','Padaria'),('${PASTA_2}','${A}','${IE_2}','8','Filial');
    insert into xml_agendamentos(id,org_id,competencia) values('${PASTA}','${A}','${MES}');`);
  await db.query(`insert into xml_tarefas(id,agendamento_id,org_id,ie,nome,status,tentativa_id,tipos) values($1,$2,$3,$4,'Padaria','entregando',$5,'{nfe_entrada}')`, [TAREFA, PASTA, A, IE, TENTATIVA]);
  for (const org of [A, B]) await forcar(org, TODAS, Object.fromEntries(ORIGENS.map((o) => [o, "2026-11-10T12:00:00Z"])));  // como o gatilho deixa
  reserva = await um("select xml_publicador_reservar($1)", [A]);
  assert.ok(reserva);
});
const segundaInscricao = () => db.exec(`insert into xml_empresas(org_id,ie,cnpj,nome) values('${A}','${IE_2}','${CNPJ}','Filial')`);

test("o schema traz a migração, e rodar de novo não marca o acervo do ATF num mês que o monitor abriu", async () => {
  const sql = fs.readFileSync(MIGRACAO, "utf8");
  assert.ok(fs.readFileSync(require.resolve("../supabase/schema.sql"), "utf8").includes(sql));
  await nota("nfe_recebidas", 1);
  assert.equal(await monitor([arquivo("1.xml", [1])], [item(1)]), true);
  const antes = await ler();
  assert.deepEqual([antes.versao, antes.acervo_atf], [1, false]);
  await db.exec(sql);
  assert.deepEqual(await ler(), antes);
});

test("mês que já tinha entrega nasce com o acervo do ATF levado; o da NFS-e não", async () => {
  await db.exec(`alter table xml_pasta_meses drop column acervo_atf; insert into xml_pasta_meses(pasta_id,competencia,versao) values('${PASTA}','${MES}',3),('${PASTA}','2026-10-01',0),('${PASTA}','2026-12-31',1),('${PASTA}','2026-11-02',4)`);
  await db.exec(fs.readFileSync(MIGRACAO, "utf8"));
  assert.deepEqual((await db.query("select to_char(competencia,'MMDD') d, acervo_atf a from xml_pasta_meses order by 1")).rows.map((r) => [r.d, r.a]),
    [["1001", false], ["1101", true], ["1102", false], ["1231", true]]);
});

test("rota de monitor: fechada até o robô ficar pronto; depois segue os mesmos passos, exige a do ATF e guarda a primeira data", async () => {
  const rota = (r) => db.query("update organizacoes set drive_rotas=$1 where id=$2", [r && JSON.stringify(r), B]);
  await forcar(B, null, {});
  const trava = (aberta) => db.exec(`create or replace function xml_monitor_na_pasta() returns boolean language sql immutable as $$ select ${aberta} $$`);
  await trava(false);  // o banco entre a 140000 e a 170000, que a abre (rotas-faltando-db.test.cjs)
  try { for (const o of ORIGENS) await assert.rejects(rota({ [o]: "preparando" }), /ainda não pode ser ligada/, o); } finally { await trava(true); }
  await rota({ sefaz_pb: "preparando", nfse_nacional: "preparando" });
  await assert.rejects(rota({ sefaz_pb: "preparando", nfse_nacional: "nova" }), /só pode ser ligada com a do ATF/);
  await rota({ sefaz_pb: "nova", nfse_nacional: "nova" });
  const desde = () => um("select drive_rotas_desde from organizacoes where id=$1", [B]);
  assert.deepEqual(Object.keys(await desde()).sort(), ["nfse_nacional", "sefaz_pb"]);
  {
    const base = { sefaz_pb: "nova", nfse_nacional: "nova" };
    for (const o of ORIGENS) {
      await assert.rejects(rota({ ...base, [o]: "nova" }), /não é permitido/, o);
      await rota({ ...base, [o]: "preparando" });
      assert.equal((await desde())[o], undefined, "preparar ainda não é ligar");
      await assert.rejects(rota({ sefaz_pb: "pausada", nfse_nacional: "nova", [o]: "nova" }), /só pode ser ligada com a do ATF/, o);
      await rota({ ...base, [o]: "nova" });
      const primeira = (await desde())[o];
      assert.ok(primeira);
      await db.query("update organizacoes set drive_rotas_desde='{\"nfe_recebidas\":\"2020-01-01\"}' where id=$1", [B]);
      assert.equal((await desde())[o], primeira, "a data não se escreve por fora");
      await rota({ ...base, [o]: "pausada" }); await rota({ ...base, [o]: "nova" });
      assert.equal((await desde())[o], primeira, "pausar e voltar não muda a data");
      await assert.rejects(rota(base), /não é permitido/, `${o} não volta para a cópia periódica`);
      await forcar(B, base);
    }
    for (const r of [{ outra: "nova" }, { nfce_monitor: "legado" }, { nfe_emitidas: null }, { sefaz_pb: 1 }]) await assert.rejects(forcar(B, { sefaz_pb: "nova", ...r }), /drive_rotas_check/, JSON.stringify(r));
    for (const r of [{ outra: "nova" }, { nfe_recebidas: "legado" }, { nfe_recebidas: null }, {}]) await assert.rejects(rota({ ...(Object.keys(r).length ? base : {}), ...r }), undefined, JSON.stringify(r));
  }
});

test("nota do monitor entra sem pedido, e o que foi tratado fica gravado na mesma decisão", async () => {
  for (const [i, o] of ORIGENS.entries()) await nota(o, i + 1);
  const itens = ORIGENS.map((o, i) => item(i + 1, { origem: o }));
  assert.equal(await monitor(ORIGENS.map((o, i) => arquivo(`${i}.xml`, [i + 1], { servico: SERVICO[o] })), itens), true);
  await convergir();
  assert.deepEqual(await naPasta(), [1, 2, 3]);
  assert.equal((await ler()).acervo_atf, false, "só o pedido leva o que o servidor tinha do ATF");
  const lido = await robo(() => um("select xml_monitor_ler($1,$2,'nfe_emitidas',$3,$4)", [A, reserva, CNPJ, MES]));
  assert.deepEqual(lido, { notas: { [chave(2)]: { situacao: "autorizada", presa: false, motivo: "", salva: false } }, itens: { [`nota:${chave(2)}`]: hex(32, "b") }, pastas: [IE] });
  assert.equal(await robo(() => um("select xml_monitor_ler($1,$2,'nfe_emitidas',$3,$4)", [A, TAREFA, CNPJ, MES])), null, "reserva de outro");
  await assert.rejects(monitor([arquivo("9.xml", [1])], [item(1, { md5: "x" })]), undefined, "retrato inválido desfaz a decisão inteira");
  assert.deepEqual([(await ler()).versao, (await ler()).arquivos.length], [1, 3]);
});

test("a decisão do monitor é recusada sem rota, com o escritório suspenso ou com nota que não é daquele CNPJ", async () => {
  await nota("nfe_recebidas", 1);
  const tentar = (o = {}, i = {}) => monitor([arquivo("1.xml", [1])], [item(1, i)], { versao: 0, ...o });
  for (const r of ["preparando", "pausada", undefined]) { await forcar(A, { ...TODAS, nfe_recebidas: r }); assert.equal(await tentar(), false, String(r)); }
  await forcar(A, { ...TODAS, sefaz_pb: "pausada" }); assert.equal(await tentar(), false, "o publicador para com a do ATF");
  await forcar(A, TODAS);
  await db.exec(`update organizacoes set ativo=false where id='${A}'`); assert.equal(await tentar(), false); await db.exec("update organizacoes set ativo=true");
  assert.equal(await tentar({ reserva: TAREFA }), false);
  assert.equal(await tentar({}, { cnpj: "99888777000166" }), false);
  assert.equal(await monitor([arquivo("2.xml", [2])], [item(2)], { versao: 0 }), false, "nota que a rodada ainda não registrou");
  for (const o of ORIGENS) {
    await nota(o, 3, { org: B });
    assert.equal(await monitor([arquivo("3.xml", [3], { servico: SERVICO[o] })], [item(3, { origem: o })], { versao: 0 }), false, `nota de outro escritório: ${o}`);
  }
  await nota("nfe_recebidas", 4, { cnpj: "99888777000166" });
  assert.equal(await monitor([arquivo("1.xml", [1]), arquivo("4.xml", [4])], [item(1), item(4), item(4, { cnpj: "99888777000166" })], { versao: 0 }), false, "nota anotada no CNPJ errado");
  await assert.rejects(monitor([arquivo("1.xml", [1])], [], { versao: 0 }), /sem dizer de qual/);
  await assert.rejects(monitor([arquivo("1.xml", [1], { servico: "mon_nfce" })], [item(1)], { versao: 0 }), /sem dizer de qual/);
  await assert.rejects(tentar({ mes: "2026-11-02" }), /inválida/, "o lote da NFS-e não é do monitor");
  await assert.rejects(monitor([arquivo("1.zip", [1], { servico: "nfe_entrada" })], [], { versao: 0 }), /sem dizer de qual/, "nota nova de outro serviço só entra por pedido");
  const aviso = () => arquivo("Aviso do Sistema.txt", [], { servico: "aviso", itens: [{ id: "doc:aviso" }] });
  for (const mes of [MES, CONSULTA]) {
    await forcar(A, { sefaz_pb: "nova", nfe_recebidas: "pausada" });
    assert.equal(await monitor([aviso()], [], { versao: 0, mes }), false, "nenhum monitor ligado");
    await forcar(A, TODAS);
  }
  assert.equal(await tentar(), true);
});

test("só o resumo, conta que não fechou e nota sem resposta da SEFAZ não entram", async () => {
  for (const o of ORIGENS) {
    await nota(o, 1, { pronta: false });
    const a = [arquivo("1.xml", [1], { servico: SERVICO[o] })];
    assert.equal(await monitor(a, [item(1, { origem: o })], { versao: 0 }), false, o);
    await nota(o, 1, { situacao: "denegada" });
    assert.equal(await monitor(a, [item(1, { origem: o })], { versao: 0 }), false, o);
    await db.exec(`delete from ${TABELA[o]}`);
  }
  await nota("nfce_monitor", 1);
  await db.exec("update xml_nfce_notas set conferencia='total não fecha'");
  assert.equal(await monitor([arquivo("1.xml", [1], { servico: "mon_nfce" })], [item(1, { origem: "nfce_monitor" })], { versao: 0 }), false);
});

test("PO-78-43: a cancelada sai da pasta e não volta, nem pelo ZIP do ATF; a do ZIP já publicado fica", async () => {
  for (const n of [1, 2, 3]) await nota("nfe_recebidas", n);
  assert.equal(await monitor([arquivo("1.xml", [1]), arquivo("2.xml", [2])], [item(1), item(2)]), true);
  await convergir();
  const zip = arquivo("atf.zip", [3, 4], { servico: "nfe_entrada", solto: false });
  let l = await linhas();
  assert.equal(await pedido([{ id: l["1.xml"].id }, { id: l["2.xml"].id }, zip]), true);
  await convergir();
  l = await linhas();
  await assert.rejects(monitor([{ id: l["2.xml"].id }, { id: l["atf.zip"].id }, { sai: l["1.xml"].id, motivo: "cancelada" }], []), /já entregue/, "ela ainda vale");
  await nota("nfe_recebidas", 1, { situacao: "cancelada" });
  await nota("nfe_recebidas", 3, { situacao: "cancelada" });
  assert.deepEqual((await ler()).canceladas[chave(1)], { valor: 10.5, copia: null });
  assert.equal(await monitor([{ id: l["2.xml"].id }, { id: l["atf.zip"].id }, { sai: l["1.xml"].id, motivo: "cancelada" }], []), true);
  await convergir();
  assert.deepEqual(await naPasta(), [2, 3, 4], "o ZIP do ATF que já estava lá não é alterado (PO-78-22)");
  l = await linhas();
  const ficam = [{ id: l["2.xml"].id }, { id: l["atf.zip"].id }];
  const { versao } = await ler();
  assert.equal(await monitor([...ficam, arquivo("1.xml", [1])], [item(1)]), false);
  assert.equal(await pedido([...ficam, arquivo("b.zip", [1, 5], { servico: "nfe_entrada", solto: false })]), false, "ZIP novo com a cancelada");
  assert.equal((await ler()).versao, versao, "a recusa não conta como decisão: quem refaz lê a mesma versão");
  const dela = arquivo("1.xml", [1], { servico: "nfe_entrada" }); dela.itens[0].situacao = "101";
  assert.equal(await monitor([...ficam, { ...dela, servico: "mon_recebidas" }], [item(1)]), false, "do monitor, ela vai para Canceladas");
  assert.equal(await pedido([ficam[0], { ...ficam[1], itens: l["atf.zip"].itens }, dela]), true, "o XML que já diz cancelada continua entrando, como hoje");
});

test("quem não ligou o monitor não vê diferença no ATF; pausar não faz a cancelada voltar", async () => {
  await nota("nfe_emitidas", 1, { situacao: "cancelada" });
  const zip = () => arquivo("a.zip", [1], { servico: "nfe_saida", solto: false });
  await forcar(A, { ...TODAS, nfe_emitidas: "pausada" });
  assert.equal(await pedido([zip()]), false);
  for (const r of [undefined, "preparando"]) { await forcar(A, { ...TODAS, nfe_emitidas: r }); assert.deepEqual((await ler()).canceladas, {}, String(r)); }
  assert.equal(await pedido([zip()]), true);
});

test("só o pedido marca o que o servidor tinha do ATF; o recálculo da LotiVisse e o monitor, não", async () => {
  await db.exec(`insert into xml_pasta_meses(pasta_id,competencia) values('${PASTA}','${MES}'); insert into xml_pasta_conferencias(pasta_id,competencia,item,versoes,vale) values('${PASTA}','${MES}','nota:9','[1,2]','v')`);
  assert.equal(await robo(() => um("select xml_pasta_decidir($1,$2,null,null,$3,$4,0,'[]')", [A, reserva, PASTA, MES])), true);
  assert.deepEqual([(await ler()).acervo_atf, await um("select aplicada from xml_pasta_conferencias")], [false, true]);
  assert.equal(await pedido([arquivo("a.zip", [2], { servico: "nfe_entrada", solto: false })]), true);
  await convergir();
  const l = await linhas();
  await nota("nfe_recebidas", 1);
  assert.equal(await monitor([{ id: l["a.zip"].id }, arquivo("1.xml", [1])], [item(1)]), true);
  assert.equal((await ler()).acervo_atf, true, "o monitor não desmarca");
});

test("a nota do monitor que já está na pasta só é anotada, e o ZIP desfeito devolve só o que tinha", async () => {
  for (const n of [1, 2, 3]) await nota("nfe_recebidas", n);
  assert.equal(await pedido([arquivo("a.zip", [1, 2], { servico: "nfe_entrada", solto: false })]), true);
  await convergir();
  const { versao } = await ler(), zip = (await linhas())["a.zip"];
  assert.equal(await monitor(null, [item(1), item(2)]), true);
  assert.deepEqual([(await ler()).versao, await um("select count(*)::int from xml_monitor_entregas")], [versao, 2], "a pasta não mudou de versão");
  await assert.rejects(monitor(null, [item(3)]), /não confere/);
  await assert.rejects(monitor(null, []), /inválida/);
  await assert.rejects(monitor([arquivo("1.xml", [1]), arquivo("2.xml", [2], { servico: "nfe_entrada" }), arquivo("9.xml", [9], { servico: "nfe_entrada" })], [item(1)]), /sem dizer de qual/, "a 9 não estava no ZIP");
  assert.equal(await monitor([arquivo("1.xml", [1]), arquivo("2.xml", [2], { servico: "nfe_entrada" })], [item(1)]), true, "a 1 melhorou e desfez o ZIP");
  assert.ok(zip);
  await convergir();
  assert.deepEqual(await naPasta(), [1, 2]);
});

test("de qual pasta é a nota: a inscrição do XML, a única, o CNPJ sem inscrição, a que já tem a nota e a indicada", async () => {
  const de = async (ie, n = 1, cnpj = CNPJ) => Object.values(await robo(() => um("select xml_monitor_pastas($1,$2,$3)", [A, cnpj, JSON.stringify({ [chave(n)]: ie })])))[0];
  assert.deepEqual(await de(""), { ie: IE, motivo: "" });
  assert.deepEqual(await de("999999999"), { ie: IE, motivo: "" }, "inscrição de outro estado");
  assert.deepEqual(await de("", 1, "99888777000166"), { ie: "99888777000166", motivo: "sem_pasta" });
  await db.exec(`insert into xml_empresas(org_id,ie,cnpj,nome) values('${A}','${IE_2}','','Sem CNPJ no cadastro')`);
  assert.deepEqual([await de(IE_2), await de("")], [{ ie: IE_2, motivo: "" }, { ie: IE, motivo: "" }]);
  await db.exec(`delete from xml_empresas where ie='${IE_2}'`);
  await segundaInscricao();
  assert.deepEqual(await de(IE_2), { ie: IE_2, motivo: "" });
  assert.deepEqual(await de(""), { ie: null, motivo: "monitor_inscricao" });
  await nota("nfe_recebidas", 1);
  assert.equal(await monitor([arquivo("1.xml", [1])], [item(1)], { pasta: PASTA_2, ie: IE_2 }), true);
  assert.deepEqual([await de(""), await de("", 2)], [{ ie: IE_2, motivo: "" }, { ie: null, motivo: "monitor_inscricao" }]);
  const indicar = (ie) => um("select xml_monitor_indicar_pasta($1,$2,$3)", [A, CNPJ, ie]);
  await db.exec("set role authenticated"); await assert.rejects(indicar(IE), /Só a LotiVisse/); await db.exec("reset role");
  await db.exec(`set t.uid='${ADMIN}'`);
  try {
    assert.deepEqual([await indicar("160100020"), await indicar(IE_2), await indicar(IE)], ["sem_empresa", "ok", "ok"]);
    assert.deepEqual([await de("", 2), await de("", 1)], [{ ie: IE, motivo: "" }, { ie: IE_2, motivo: "" }], "a já entregue fica onde está");
    await db.exec(`insert into xml_empresas(org_id,ie,cnpj,nome) values('${A}','160100038','${CNPJ}','Terceira'); update xml_empresas set cnpj='99888777000166' where ie='${IE}'`);
    assert.deepEqual(await de("", 2), { ie: null, motivo: "monitor_inscricao" }, "a indicada deixou de ser deste CNPJ");
    await db.exec(`update xml_empresas set cnpj='${CNPJ}' where ie='${IE}'`);
    await db.exec(`delete from xml_pastas_entrega where id='${PASTA_2}'`);
    assert.deepEqual([await indicar(IE_2), await de(IE_2)], ["sem_pasta", { ie: IE_2, motivo: "sem_pasta" }]);
  } finally { await db.exec("reset t.uid"); }
});

test("a nota do monitor muda de inscrição só depois de o ATF a entregar na outra pasta", async () => {
  await segundaInscricao();
  await nota("nfe_recebidas", 1);
  assert.equal(await monitor([arquivo("1.xml", [1])], [item(1)]), true);
  await convergir();
  const sai = async () => monitor([{ sai: (await linhas())["1.xml"].id, motivo: "outra_inscricao" }], []);
  await assert.rejects(sai(), /já entregue/, "ainda não está na outra");
  const outra = JSON.stringify([arquivo("c.zip", [2], { servico: "nfe_entrada", solto: false })]);
  assert.equal(await um("select xml_pasta_decidir($1,$2,$3,$4,$5,$6,0,$7)", [A, reserva, TAREFA, TENTATIVA, PASTA_2, MES, outra]), true);
  await convergir();
  await assert.rejects(sai(), /já entregue/, "o que está lá é outra nota");
  await db.exec(`insert into xml_pasta_meses(pasta_id,competencia) values('${PASTA_2}','2026-10-01');
    insert into xml_publicacoes(pasta_id,competencia,subpasta,nome,servico,origem,caminho,solto,md5,tamanho,itens,drive_id,estado) select '${PASTA_2}','2026-10-01','','x.xml','nfe_entrada',origem,caminho,true,md5,tamanho,itens,'drv-x','publicada' from xml_publicacoes where nome='1.xml'`);
  await assert.rejects(sai(), /já entregue/, "está na outra pasta, mas noutro mês");
  await db.exec(`delete from xml_pasta_meses where pasta_id='${PASTA_2}'`);
  const zip = JSON.stringify([arquivo("b.zip", [1], { servico: "nfe_entrada", solto: false })]);
  assert.equal(await um("select xml_pasta_decidir($1,$2,$3,$4,$5,$6,0,$7)", [A, reserva, TAREFA, TENTATIVA, PASTA_2, MES, zip]), true);
  await assert.rejects(sai(), /já entregue/, "decidida, mas ainda não confirmada no Drive");
  await convergir();
  await assert.rejects(monitor([{ sai: (await linhas())["1.xml"].id, motivo: "cancelada" }], []), /já entregue/, "o motivo precisa ser o certo");
  await db.exec(`update xml_empresas set cnpj='99888777000166' where ie='${IE_2}'`);
  await assert.rejects(sai(), /já entregue/, "a outra pasta é de outra empresa");
  await db.exec(`update xml_empresas set cnpj='${CNPJ}', org_id='${B}' where ie='${IE_2}'; update xml_pastas_entrega set org_id='${B}' where id='${PASTA_2}'`);
  assert.deepEqual([(await ler()).em_outra, await retirar()], [{}, []], "o mesmo CNPJ em outro escritório não conta");
  await db.exec(`update xml_empresas set org_id='${A}' where ie='${IE_2}'; update xml_pastas_entrega set org_id='${A}' where id='${PASTA_2}'`);
  await db.exec(`update xml_empresas set cnpj='${CNPJ}'`);
  assert.deepEqual((await ler()).em_outra, { [chave(1)]: "8-Filial" });
  await db.exec(`insert into xml_publicacoes(pasta_id,competencia,subpasta,nome,servico,origem,caminho,solto,md5,tamanho,itens,drive_id,estado) select pasta_id,competencia,'','m.xml','mon_recebidas',origem,caminho,true,md5,tamanho,'[{"id":"nota:${chave(5)}","situacao":"100"}]','drv-m','publicada' from xml_publicacoes where nome='b.zip'`);
  assert.deepEqual((await ler(MES, IE_2)).em_outra, {}, "a pasta que fica com a nota não vê a que cede");
  assert.deepEqual(await retirar(), [IE]);
  assert.equal(await sai(), true);
  await convergir();
  assert.deepEqual([await retirar(), (await ler()).em_outra], [[], {}], "sem nota de monitor aqui, não há o que ceder");
  assert.deepEqual([await naPasta(), await naPasta(MES, PASTA_2)], [[], [1, 5]]);
  // a que veio do ATF nas duas inscrições fica nas duas
  assert.equal(await pedido([arquivo("a.zip", [1], { servico: "nfe_entrada" })]), true);
  await convergir();
  await assert.rejects(monitor([{ sai: (await linhas())["a.zip"].id, motivo: "outra_inscricao" }], []), /já entregue/);
  assert.deepEqual([await retirar(), (await ler()).em_outra], [[], {}], "nem se procura");
});

test("o evento do monitor muda de inscrição com a nota, e a pasta aberta pelo CNPJ também cede", async () => {
  const ev = `evento:${chave(1)}:110110:1`, cce = { ...arquivo("ev.xml", []), itens: [{ id: ev, conteudo: "e", situacao: "135" }] };
  await db.exec(`update xml_pastas_entrega set ie='${CNPJ}' where id='${PASTA}'; update xml_empresas set ie='${IE_2}'`);  // nasceu pelo CNPJ, e a inscrição apareceu depois
  await nota("nfe_recebidas", 1);
  assert.equal(await monitor([arquivo("1.xml", [1]), cce], [item(1), item(1, { item: ev })], { ie: CNPJ }), true);
  await convergir();
  const zip = JSON.stringify([arquivo("b.zip", [1], { servico: "nfe_entrada", solto: false })]);
  assert.equal(await um("select xml_pasta_decidir($1,$2,$3,$4,$5,$6,0,$7)", [A, reserva, TAREFA, TENTATIVA, PASTA_2, MES, zip]), true);
  await convergir();
  const saem = (await ler(MES, CNPJ)).arquivos.map((a) => ({ sai: a.id, motivo: "outra_inscricao" }));
  assert.equal(await monitor(saem, [], { ie: CNPJ }), true);
  await convergir();
  assert.deepEqual([(await ler(MES, CNPJ)).arquivos, await naPasta(MES, PASTA_2)], [[], [1]]);
});

test("a mesma nota recebida vista por duas empresas do escritório vale para as duas", async () => {
  const Y = "99888777000166";
  await db.exec(`insert into xml_empresas(org_id,ie,cnpj,nome) values('${A}','${IE_2}','${Y}','Destinatária')`);
  const concluir = async (cnpj, notas) => {
    const id = await um("insert into xml_nfe_monitor(org_id,cnpj,nome,status,tentativa_id,iniciado_em) values($1,$2,'x','processando',$3,now()) returning id", [A, cnpj, TENTATIVA]);
    await um("select xml_nfe_concluir($1,1,1,$2,'ok','',0,$3)", [id, JSON.stringify(notas), TENTATIVA]);
  };
  await concluir(CNPJ, [{ chave: chave(1), completa: true }]);  // transportadora, autorizada a baixar o XML
  await concluir(Y, [{ chave: chave(1), completa: true }]);     // quem comprou
  const lida = async (cnpj) => Object.keys((await robo(() => um("select xml_monitor_ler($1,$2,'nfe_recebidas',$3,$4)", [A, reserva, cnpj, MES]))).notas);
  assert.deepEqual([await lida(CNPJ), await lida(Y)], [[chave(1)], [chave(1)]]);
  assert.equal(await monitor([arquivo("1.xml", [1])], [item(1, { cnpj: Y })], { pasta: PASTA_2, ie: IE_2 }), true);
  assert.deepEqual((await mesesDe()).map((r) => r.cnpj).sort(), [CNPJ, Y].sort());
  await db.exec("delete from xml_nfe_monitor");
  await nota("nfe_recebidas", 1, { org: B, situacao: "cancelada" });  // comprador e vendedor em escritórios diferentes
  assert.equal((await robo(() => um("select xml_monitor_ler($1,$2,'nfe_recebidas',$3,$4)", [A, reserva, CNPJ, MES]))).notas[chave(1)].situacao, "autorizada");
  assert.equal(await um("select count(*)::int from xml_monitor_notas($1,'nfe_recebidas',$2)", [A, CNPJ]), 1, "a linha do outro escritório não aparece");
});

test("o que se anota como tratado precisa ser verdade depois da decisão", async () => {
  for (const n of [1, 2]) await nota("nfe_recebidas", n);
  const falso = (arqs, itens, o) => assert.rejects(monitor(arqs, itens, { versao: 0, ...o }), /não confere|inválida/, JSON.stringify(itens.map((i) => i.destino)));
  await falso([], [item(1)]);
  await falso([], [item(1, { destino: "conferencia" })]);
  await falso([arquivo("1.xml", [1])], [item(1), item(1)]);  // repetido
  await falso([], [item(1)], { mes: CONSULTA });
  await assert.rejects(monitor([arquivo("1.xml", [1])], [item(1), item(2, { destino: "outro" })], { versao: 0 }));
  assert.equal(await um("select count(*)::int from xml_monitor_entregas"), 0);
  await nota("nfe_recebidas", 2, { situacao: "cancelada" });
  assert.equal(await monitor([arquivo("1.xml", [1])], [item(1), item(2)], { versao: 0 }), false, "a cancelada não se anota: a tabela já diz");
  assert.equal(await monitor([arquivo("1.xml", [1])], [item(1)]), true);
  await convergir();
  await db.exec(`insert into xml_pasta_conferencias(pasta_id,competencia,item,versoes) values('${PASTA}','${MES}','nota:${chave(3)}','[1,2]')`);
  await nota("nfe_recebidas", 3);
  assert.equal(await monitor(null, [item(3, { destino: "conferencia" })]), true);
  await nota("nfe_recebidas", 1, { situacao: "cancelada" });
  const l = await linhas();
  await assert.rejects(monitor([], []), /já entregue/, "sai com o motivo dito, e não por esquecimento");
  await assert.rejects(monitor([{ sai: l["1.xml"].id, motivo: "refeito" }], []), /já entregue/);
});

test("o evento de cancelamento homologado fora do prazo (155) sai com a nota, em vez de travar o mês", async () => {
  const ev = { ...arquivo("ev.xml", [], { servico: "nfe_entrada" }), itens: [{ id: `evento:${chave(1)}:110111:1`, conteudo: "e", situacao: "155" }] };
  assert.equal(await pedido([arquivo("1.xml", [1], { servico: "nfe_entrada" }), ev]), true);
  await convergir();
  await nota("nfe_recebidas", 1, { situacao: "cancelada" });
  assert.equal(await monitor(Object.values(await linhas()).map((a) => ({ sai: a.id, motivo: "cancelada" })), []), true);
});

test("onde há nota a retirar: solta, dentro de ZIP sem aviso e avisada ainda sem o XML em Canceladas", async () => {
  const meses = async () => (await robo(() => um("select xml_monitor_retirar_meses($1)", [A]))).map((r) => ({ m: r.competencia, c: r.carimbo }));
  const naOutra = (arqs) => um("select xml_pasta_decidir($1,$2,$3,$4,$5,$6,0,$7)", [A, reserva, TAREFA, TENTATIVA, PASTA_2, MES, JSON.stringify(arqs)]);
  assert.deepEqual(await meses(), []);
  assert.equal(await pedido([arquivo("a.zip", [1, 2], { servico: "nfe_entrada", solto: false }), arquivo("3.xml", [3], { servico: "nfe_entrada", itens: [{ id: `nota:${chave(3)}`, conteudo: "c", situacao: "101" }] }),
    arquivo("3e.xml", [], { servico: "nfe_entrada", itens: [{ id: `evento:${chave(3)}:110111:1`, conteudo: "e", situacao: "135" }] })]), true);
  assert.equal(await naOutra([arquivo("4.xml", [4], { servico: "nfe_saida", solto: false })]), true);  // a pasta do emitente
  await convergir();
  const [primeiro] = await meses();
  assert.equal(primeiro.m, MES);
  await db.exec(`update organizacoes set ativo=false where id='${A}'`); assert.deepEqual(await meses(), [], "escritório suspenso"); await db.exec(`update organizacoes set ativo=true where id='${A}'`);
  assert.deepEqual(await retirar(), []);
  await nota("nfe_recebidas", 3, { situacao: "cancelada" });
  assert.notEqual((await meses())[0].c, primeiro.c, "cancelamento novo muda o carimbo");
  assert.deepEqual(await retirar(), [], "o XML que já diz cancelada fica, com os eventos dele");
  await nota("nfe_recebidas", 4, { situacao: "cancelada" });
  assert.deepEqual(await retirar(), [IE_2], "solta, na pasta de quem emitiu");
  await nota("nfe_recebidas", 1, { situacao: "cancelada" });
  assert.deepEqual(await retirar(), [IE, IE_2]);
  const ficam = Object.values(await linhas()).map((a) => ({ id: a.id })), avisos = { monitor: { canceladas: [chave(1)] } };
  const sem = (await meses())[0].c;
  assert.equal(await monitor(ficam, [], { avisos }), true);
  assert.notEqual((await meses())[0].c, sem, "o que muda na pasta muda o carimbo");
  assert.deepEqual(await retirar(), [IE, IE_2], "avisada, mas o XML ainda não está em Canceladas");
  const canceladas = arquivo(`${chave(1)}.xml`, [], { subpasta: "Canceladas", itens: [{ id: `doc:Canceladas/${chave(1)}.xml` }] });
  assert.equal(await monitor([canceladas], [], { mes: CONSULTA }), true);
  assert.deepEqual(await retirar(), [IE_2]);
  await convergir();
  await db.exec("delete from xml_publicacoes where subpasta='Canceladas'");
  assert.deepEqual(await retirar(), [IE, IE_2]);
  assert.equal(await monitor([], [], { mes: CONSULTA, avisos: { monitor: { sem_xml: [chave(1)] } } }), true);
  assert.deepEqual(await retirar(), [IE_2], "o XML não existe mais: não se procura para sempre");
  for (const rotas of [{ sefaz_pb: "nova", nfe_recebidas: "pausada" }, { ...TODAS, sefaz_pb: "pausada" }]) { await forcar(A, rotas); assert.deepEqual(await meses(), []); }
});

test("as pendências do monitor: o motivo que não volta foi resolvido, e a data da primeira vez fica", async () => {
  const gravar = (p, r = reserva) => robo(() => um("select xml_monitor_pendencias_gravar($1,$2,'nfe_recebidas',$3,$4,$5)", [A, r, CNPJ, MES, JSON.stringify(p)]));
  const ver = async () => (await db.query("select motivo, quantidade q, exemplos e, desde::text d from xml_monitor_pendencias order by 1")).rows;
  assert.equal(await gravar({ sem_pasta: { quantidade: 30, exemplos: Array.from({ length: 25 }, (_, i) => String(i)) }, nao_abre: { quantidade: 1, exemplos: ["x"] } }), true);
  const [, antes] = await ver();
  assert.deepEqual([antes.motivo, antes.q, antes.e.length], ["sem_pasta", 30, 20]);
  assert.equal(await gravar({ sem_pasta: { quantidade: 29, exemplos: ["1"] } }), true);
  assert.deepEqual(await ver(), [{ motivo: "sem_pasta", q: 29, e: ["1"], d: antes.d }]);
  await db.exec(`insert into xml_monitor_pendencias(org_id,origem,cnpj,competencia,motivo,quantidade) values('${A}','nfe_recebidas','${CNPJ}','2026-10-01','nao_abre',1)`);
  assert.equal(await gravar({ sem_pasta: { quantidade: 29, exemplos: ["1"] } }), true); assert.equal((await ver()).length, 2, "a de outro mês não se mexe");
  await db.exec("delete from xml_monitor_pendencias where competencia='2026-10-01'");
  assert.equal(await gravar({}, TAREFA), false);
  await assert.rejects(gravar([]), /inválidas/); await assert.rejects(gravar({ outro: { quantidade: 1, exemplos: [] } }));
  assert.equal((await ver()).length, 1);
  assert.equal(await gravar({}), true);
  assert.deepEqual(await ver(), []);
});

test("nota de situação já cancelada no próprio XML não sai, nem o evento de nota que ainda vale", async () => {
  const ev = `evento:${chave(2)}:110110:1`, linha = { ...arquivo("ev.xml", [], { servico: "nfe_entrada" }), itens: [{ id: ev, conteudo: "e", situacao: "135" }] };
  const cs = ["101", "151", "155"].map((situacao, i) => arquivo(`c${i}.xml`, [], { servico: "nfe_entrada", itens: [{ id: `nota:${chave(10 + i)}`, conteudo: "c", situacao }] }));
  await nota("nfe_recebidas", 2);
  for (const i of [0, 1, 2]) await nota("nfe_recebidas", 10 + i, { situacao: "cancelada" });
  assert.equal(await pedido([linha, ...cs]), true, "o XML que já diz cancelada entra, como hoje");
  await convergir();
  const l = await linhas();
  for (const nome of ["ev.xml", "c0.xml", "c1.xml", "c2.xml"]) {
    await assert.rejects(monitor(Object.values(l).map((a) => (a.nome === nome ? { sai: a.id, motivo: "cancelada" } : { id: a.id })), []), /já entregue/, nome);
  }
});

test("as canceladas são do escritório e do mês, nas três origens", async () => {
  for (const [i, o] of ORIGENS.entries()) {
    await nota(o, 20 + i, { situacao: "cancelada" });
    await nota(o, 30 + i, { situacao: "cancelada", org: B });
    await nota(o, 40 + i, { situacao: "cancelada", chave: chave(40 + i, "2610") });
  }
  assert.deepEqual(Object.entries((await ler()).canceladas).map(([c]) => Number(c.slice(25, 34))).sort(), [20, 21, 22]);
  await forcar(A, TODAS, Object.fromEntries(ORIGENS.map((o) => [o, "2026-12-01T01:30:00Z"])));
  await db.exec(`delete from xml_nfe_notas where org_id='${A}'; delete from xml_nfe_notas_empresas where org_id='${A}'; delete from xml_nfe_emit_notas where org_id='${A}'; delete from xml_nfce_notas where org_id='${A}'`);
  for (const [i, o] of ORIGENS.entries()) await nota(o, 50 + i, { org: B });
  assert.deepEqual(await mesesDe(), [], "nota de outro escritório não abre mês");
});

test("a cópia da cancelada é a última que saiu desta pasta e deste mês", async () => {
  await nota("nfe_recebidas", 1, { situacao: "cancelada" });
  const outra = "00000000-0000-4000-8000-0000000000fc";
  await db.exec(`insert into xml_pastas_entrega(id,org_id,ie,codigo,apelido) values('${outra}','${B}','160100099','9','De B')`);
  const saiu = (pasta, mes, drive, estado) => db.exec(`insert into xml_pasta_meses(pasta_id,competencia,versao) values('${pasta}','${mes}',1) on conflict do nothing;
    insert into xml_publicacoes(pasta_id,competencia,subpasta,nome,servico,origem,caminho,solto,md5,tamanho,itens,drive_id,estado,retirada_em) values('${pasta}','${mes}','','${chave(1)}.xml','mon_recebidas','${hex(64, "a")}','x',true,'${hex(32, "a")}',1,'[{"id":"nota:${chave(1)}"}]','${drive}','${estado}',case when '${estado}'='retirada' then now() end)`);
  const copia = async () => (await ler()).canceladas[chave(1)].copia?.drive_id;
  await saiu(outra, MES, "de-b", "retirada"); await saiu(PASTA, "2026-10-01", "outro-mes", "retirada");
  assert.equal(await copia(), undefined);
  await saiu(PASTA, MES, "velha", "retirada"); await saiu(PASTA, MES, "nova", "retirar"); await saiu(outra, MES, "de-b2", "retirada");
  assert.equal(await copia(), "nova");
});

test("a decisão do monitor espera a anterior chegar ao Drive", async () => {
  for (const n of [1, 2]) await nota("nfe_recebidas", n);
  assert.equal(await monitor([arquivo("1.xml", [1])], [item(1)]), true);
  const { id } = (await ler()).arquivos[0];
  assert.equal(await monitor([{ id }, arquivo("2.xml", [2])], [item(2)]), false, "ainda em criar");
});

test("a decisão do monitor não dá por aplicada a escolha da LotiVisse", async () => {
  await nota("nfe_recebidas", 1);
  await db.exec(`insert into xml_pasta_meses(pasta_id,competencia) values('${PASTA}','${MES}'); insert into xml_pasta_conferencias(pasta_id,competencia,item,versoes,vale) values('${PASTA}','${MES}','nota:9','[1,2]','v')`);
  assert.equal(await monitor([arquivo("1.xml", [1])], [item(1)]), true);
  assert.equal(await um("select aplicada from xml_pasta_conferencias"), false);
});

test("empresa sem inscrição: a pasta abre pelo CNPJ, com as pastas da consulta que já existem no Drive", async () => {
  const cnpj = "99888777000166", nome = "9-Loja";
  await db.exec(`insert into xml_pastas_entrega(org_id,ie,codigo,apelido) values('${A}','${cnpj}','9','Loja');
    insert into xml_pastas_drive(org_id,caminho,drive_id) values('${A}','Consulta Monitor Fiscal','d1'),('${A}','Consulta Monitor Fiscal/${nome}/112026','d2'),('${A}','Consulta Monitor Fiscal/90-Loja/112026','d3')`);
  for (const mes of [MES, CONSULTA]) {
    const l = await ler(mes, cnpj);
    assert.deepEqual([l.nome, l.bloqueio, Object.values(l.pastas).sort()], [nome, undefined, ["d1", "d2"]]);
  }
  await db.exec("delete from xml_pastas_drive");
});

test("consulta do monitor (dia 4): o arquivo só sai com motivo, e a cancelada pode ficar em Canceladas", async () => {
  await nota("nfe_recebidas", 1, { situacao: "cancelada" });
  const pdf = arquivo("1.pdf", [], { itens: [{ id: `pdf:${chave(1)}` }] });
  assert.equal(await monitor([pdf], [], { mes: CONSULTA }), true);
  await convergir();
  const { id } = (await ler(CONSULTA)).arquivos[0], xml = arquivo("1.xml", [1], { subpasta: "Canceladas" });
  await assert.rejects(monitor([xml], [], { mes: CONSULTA }), /sem motivo/);
  assert.equal(await monitor([xml, { sai: id, motivo: "cancelada" }], [], { mes: CONSULTA }), true);
  assert.deepEqual((await robo(() => db.query("select ie, to_char(competencia,'DD') d from xml_pastas_pendentes()"))).rows, [{ ie: IE, d: "04" }]);
  await convergir();
  assert.deepEqual(await naPasta(CONSULTA), [1]);
});

test("PO-78-44: do mês anterior à ligação em diante; o mais antigo só com nota nova", async () => {
  await forcar(A, TODAS, Object.fromEntries(ORIGENS.map((o) => [o, "2026-12-01T01:30:00Z"])));  // 30/11 às 22h30 na Paraíba
  const antes = "2026-11-01T00:00:00Z", depois = "2026-12-20T00:00:00Z";
  for (const [n, mes, em, o] of [[1, "2612", depois], [2, "2611", antes], [3, "2610", antes], [4, "2609", antes], [5, "2608", depois], [6, "2607", antes], [7, "2606", depois, { pronta: false }]]) {
    await nota("nfe_recebidas", n, { chave: chave(n, mes), em, ...o });
  }
  const meses = async (org = A) => (await mesesDe(org)).map((r) => r.competencia.slice(2, 7).replace("-", ""));
  assert.deepEqual(await meses(), ["2612", "2611", "2610", "2608"]);
  await db.exec("update xml_nfe_notas set pronta_em=null");  // como a coluna nasce
  await db.exec("update xml_nfe_notas set emitente_nome='x'");
  assert.equal(await um("select count(*)::int from xml_nfe_notas where completa and pronta_em is distinct from encontrada_em"), 0);
  assert.deepEqual(await meses(), ["2612", "2611", "2610", "2608"], "mexer numa nota que já estava pronta não a torna nova");
  await db.exec(`update xml_nfe_notas set encontrada_em='${antes}' where chave='${chave(7, "2606")}'; update xml_nfe_notas_empresas set vista_em='${antes}' where chave='${chave(7, "2606")}'`);
  await nota("nfe_recebidas", 7, { chave: chave(7, "2606") });  // só o resumo, que agora ganhou o XML
  for (const [o, mes] of [["nfe_emitidas", "2605"], ["nfce_monitor", "2604"]]) {
    await nota(o, 8, { chave: chave(8, mes), em: antes, pronta: false });
    await nota(o, 8, { chave: chave(8, mes) });
  }
  for (const o of ORIGENS) {  // o relógio do banco é o de verdade; as datas do teste, não
    assert.equal(await um(`select count(*)::int from ${TABELA[o]} where pronta_em > now() - interval '1 minute'`), 1, o);
    await db.exec(`update ${TABELA[o]} set pronta_em='${depois}' where pronta_em > now() - interval '1 minute'`);
  }
  assert.deepEqual(await meses(), ["2612", "2611", "2610", "2608", "2606", "2605", "2604"], "ficou pronta depois da ligação: é nota nova");
  await forcar(A, { ...TODAS, nfe_recebidas: "pausada" }); assert.deepEqual(await meses(), ["2605", "2604"]);
  await forcar(A, TODAS); await db.exec(`update organizacoes set ativo=false where id='${A}'`); assert.deepEqual(await meses(), []);
});

test("o mês antigo pedido no ATF abre só para a inscrição pedida e só com pedido daquele tipo de nota", async () => {
  await forcar(A, TODAS, Object.fromEntries(ORIGENS.map((o) => [o, "2027-02-10T12:00:00Z"])));
  await segundaInscricao();
  for (const o of ORIGENS) await nota(o, 1);
  const abertos = async () => (await mesesDe()).map((r) => [r.origem, r.ies]).sort();
  const terminou = (campos) => db.exec(`update xml_tarefas set ${campos}`);
  await terminou("status='concluido', concluido_em='2027-02-11T00:00:00Z', tipos='{fatura}'");
  assert.deepEqual(await abertos(), []);
  await terminou("tipos='{nfe_entrada}', concluido_em='2027-02-09T00:00:00Z'"); assert.deepEqual(await abertos(), [], "pedido anterior à ligação");
  await terminou("concluido_em='2027-02-11T00:00:00Z', status='erro'"); assert.deepEqual(await abertos(), []);
  await terminou("status='concluido'"); assert.deepEqual(await abertos(), [["nfe_recebidas", [IE]]]);
  await db.exec(`insert into xml_empresas(org_id,ie,cnpj,nome) values('${B}','${IE}','99888777000166','Outra')`); await nota("nfe_recebidas", 7, { cnpj: "99888777000166" });
  assert.deepEqual(await abertos(), [["nfe_recebidas", [IE]]], "a mesma inscrição noutro escritório não abre mês aqui");
  await db.exec(`delete from xml_empresas where org_id='${B}' and ie='${IE}'`);
  await terminou("tipos='{nfe_saida,nfce}'"); assert.deepEqual(await abertos(), [["nfce_monitor", [IE]], ["nfe_emitidas", [IE]]]);
  await terminou("tipos='{nfe_entrada}'"); await nota("nfe_recebidas", 1, { pronta: false });
  assert.deepEqual(await abertos(), [["nfe_recebidas", [IE]]], "só com resumo, continua só para a inscrição pedida");
  await nota("nfe_recebidas", 2, { em: "2027-02-12T00:00:00Z" });
  await terminou("tipos='{nfe_entrada}'"); assert.deepEqual(await abertos(), [["nfe_recebidas", null]], "nota nova abre o mês inteiro");
});

test("o carimbo do mês muda com o que obriga a reler, e só com isso", async () => {
  await nota("nfe_recebidas", 1); await nota("nfe_emitidas", 9);
  const carimbo = async () => (await mesesDe()).find((r) => r.origem === "nfe_recebidas").carimbo;
  const muda = async (motivo, f) => { const antes = await carimbo(); await f(); assert.notEqual(await carimbo(), antes, motivo); };
  assert.equal(await carimbo(), await carimbo());
  await muda("nota nova", () => nota("nfe_recebidas", 2));
  await muda("cancelada", () => nota("nfe_recebidas", 2, { situacao: "cancelada" }));
  await muda("entregue", async () => assert.equal(await monitor([arquivo("1.xml", [1])], [item(1)]), true));
  await muda("pasta indicada", () => db.exec(`update xml_pastas_entrega set monitor_cnpj='${CNPJ}' where id='${PASTA}'`));
  await muda("pasta que não existe mais", () => db.exec(`delete from xml_pastas_entrega where id='${PASTA}'`));
  const antes = await carimbo(); await nota("nfe_emitidas", 10); assert.equal(await carimbo(), antes, "nota de outra origem");
});

test("a primeira leitura da migração traz as recebidas que já existiam", async () => {
  await nota("nfe_recebidas", 1); await nota("nfe_recebidas", 2, { org: B });
  await db.exec("delete from xml_nfe_notas_empresas");
  await db.exec(fs.readFileSync(MIGRACAO, "utf8"));
  assert.deepEqual((await db.query("select org_id o, cnpj c, chave k from xml_nfe_notas_empresas order by 1")).rows, [{ o: A, c: CNPJ, k: chave(1) }, { o: B, c: CNPJ, k: chave(2) }]);
});

test("regravar a nota que já estava pronta não a torna nova, nas três origens", async () => {
  for (const o of ORIGENS) {
    await nota(o, 1, { em: "2026-01-10T00:00:00Z" });
    await db.exec(`update ${TABELA[o]} set pronta_em=null`);
    await nota(o, 1, { em: "2026-01-10T00:00:00Z" });
    assert.equal(await um(`select pronta_em = encontrada_em from ${TABELA[o]}`), true, o);
  }
});

test("mês com 3.000 notas do monitor: decidir e ler continuam rápidos", async () => {
  await db.exec(`insert into xml_nfe_notas(org_id,chave,cnpj,situacao,completa) select '${A}', rpad('252611${CNPJ}55001' || lpad(n::text, 9, '0') || '100000000', 44, '0'), '${CNPJ}', 'autorizada', true from generate_series(1, 3000) n`);
  const ns = Array.from({ length: 3000 }, (_, i) => i + 1), t = performance.now();
  assert.equal(await monitor(ns.map((n) => arquivo(`${n}.xml`, [n], { drive_id: `d-${n}` })), ns.map((n) => item(n)), { versao: 0 }), true);
  assert.equal((await ler()).arquivos.length, 3000);
  await segundaInscricao();
  const p = performance.now(), pastas = await robo(() => um("select xml_monitor_pastas($1,$2,$3)", [A, CNPJ, JSON.stringify(Object.fromEntries(ns.map((n) => [chave(n), ""])))]));
  assert.ok(Object.values(pastas).every((d) => d.ie === IE) && Object.keys(pastas).length === 3000);
  assert.ok(performance.now() - p < 5_000, `pastas: ${Math.round(performance.now() - p)} ms`);
  assert.ok(performance.now() - t < 20_000, `${Math.round(performance.now() - t)} ms`);
  console.log(`# 3.000 notas: ${Math.round(performance.now() - t)} ms`);
});

test("ninguém do portal chama as funções do robô nem lê as tabelas", async () => {
  const funcoes = (await db.query(`select p.oid::regprocedure::text f, has_function_privilege('anon', p.oid, 'execute') or has_function_privilege('authenticated', p.oid, 'execute') portal, has_function_privilege('service_role', p.oid, 'execute') robo
    from pg_proc p where p.pronamespace='public'::regnamespace and (p.proname like 'xml\\_monitor\\_%' or p.proname in ('xml_notas_canceladas','xml_nota_pronta','xml_drive_rota_mudar','xml_pasta_gravar','xml_pasta_decidir','xml_pasta_decidir_monitor','xml_pasta_ler','xml_notas_em_outra'))`)).rows;
  const nome = (r) => r.f.split("(")[0];
  assert.deepEqual(funcoes.filter((r) => r.portal).map(nome).sort(), ["xml_monitor_buscar", "xml_monitor_entrega", "xml_monitor_indicar_pasta", "xml_monitor_pedir", "xml_monitor_pendencias_portal", "xml_monitor_procurar"]);
  assert.deepEqual(funcoes.filter((r) => r.robo).map(nome).sort(), ["xml_monitor_buscas_abertas", "xml_monitor_buscas_responder", "xml_monitor_ler", "xml_monitor_meses", "xml_monitor_pastas", "xml_monitor_pedido_andar", "xml_monitor_pedido_fechar", "xml_monitor_pendencias_gravar", "xml_monitor_retirar", "xml_monitor_retirar_meses", "xml_pasta_decidir", "xml_pasta_decidir_monitor", "xml_pasta_ler"]);
  assert.equal(funcoes.length, 36);
  for (const t of ["xml_monitor_buscas", "xml_monitor_entregas", "xml_monitor_pendencias", "xml_monitor_pedidos", "xml_nfe_notas_empresas"]) for (const papel of ["anon", "authenticated", "service_role"]) assert.equal(await um(`select has_table_privilege($1,$2,'select,insert,update,delete')`, [papel, t]), false, `${papel} ${t}`);
});

test("confirmar outro nome para a pasta da empresa leva junto a da consulta do monitor", async () => {
  await db.exec(`delete from xml_pastas_drive; insert into xml_pastas_drive(org_id,caminho,drive_id) select '${A}', x || '/7-Padaria' || y, x || y from unnest(array['Empresas','Consulta NFS-e','Consulta Monitor Fiscal']) x, unnest(array['','/112026']) y;
    insert into xml_pastas_drive(org_id,caminho,drive_id) values('${A}','Consulta Monitor Fiscal/7-Padaria Nova/112026','outra'); delete from xml_publicadores`);
  await db.exec(`set t.uid='${ADMIN}'`);
  try { assert.equal(await um("select xml_pasta_nomear($1,$2,'70','Padaria','7-Padaria')", [A, IE]), "ok"); } finally { await db.exec("reset t.uid"); }
  assert.deepEqual((await db.query("select caminho from xml_pastas_drive order by 1")).rows.map((r) => r.caminho).sort(), ["Consulta Monitor Fiscal/7-Padaria Nova/112026",
    ...["Consulta Monitor Fiscal", "Consulta NFS-e", "Empresas"].flatMap((x) => [`${x}/70-Padaria`, `${x}/70-Padaria/112026`])].sort());
  await db.exec("delete from xml_pastas_drive");
});

test("ligar ou pausar outro monitor faz o mês ser conferido de novo", async () => {
  await nota("nfe_recebidas", 1);
  await monitor([arquivo("1.xml", [1])], [item(1)]);
  const carimbo = async () => (await robo(() => um("select xml_monitor_retirar_meses($1)", [A])))[0].carimbo;
  const vistos = [];
  for (const r of [TODAS, { ...TODAS, nfe_emitidas: "pausada" }, { sefaz_pb: "nova", nfe_recebidas: "nova" }, { sefaz_pb: "nova", nfe_emitidas: "nova" }]) { await forcar(A, r); vistos.push(await carimbo()); }
  assert.equal(new Set(vistos).size, 4, JSON.stringify(vistos));
});

test("rota fechada no meio do lote: o robô fica sabendo que é ela, e não a nota", async () => {
  await nota("nfe_recebidas", 1);
  const lido = () => robo(() => um("select xml_monitor_ler($1,$2,'nfe_recebidas',$3,$4)", [A, reserva, CNPJ, MES]));
  assert.ok(await lido());
  for (const r of [{ ...TODAS, nfe_recebidas: "pausada" }, { sefaz_pb: "nova", nfe_emitidas: "nova" }]) { await forcar(A, r); assert.equal(await lido(), null); }
});

test("transferência entre duas inscrições: a saída de uma é a entrada da outra, e as duas ficam", async () => {
  await segundaInscricao();
  await nota("nfe_recebidas", 1);
  assert.equal(await monitor([arquivo("1.xml", [1])], [item(1)]), true);
  await convergir();
  const por = (nome, servico) => db.exec(`delete from xml_pasta_meses where pasta_id='${PASTA_2}'; insert into xml_pasta_meses(pasta_id,competencia) values('${PASTA_2}','${MES}');
    insert into xml_publicacoes(pasta_id,competencia,subpasta,nome,servico,origem,caminho,solto,md5,tamanho,itens,drive_id,estado) select '${PASTA_2}','${MES}','','${nome}','${servico}',origem,caminho,true,md5,tamanho,itens,'drv-${nome}','publicada' from xml_publicacoes where nome='1.xml'`);
  for (const s of ["nfe_saida", "mon_recebidas"]) { await por(`${s}.xml`, s); assert.deepEqual([(await ler()).em_outra, await retirar()], [{}, []], s); }
  await por("e.xml", "nfe_entrada");
  assert.deepEqual([(await ler()).em_outra, await retirar()], [{ [chave(1)]: "8-Filial" }, [IE]]);
});

test("nota em duas versões que nunca foi à pasta e foi cancelada: a pasta é revista até o aviso dizer", async () => {
  await db.exec(`insert into xml_pasta_meses(pasta_id,competencia,versao) values('${PASTA}','${MES}',1);
    insert into xml_pasta_conferencias(pasta_id,competencia,item,versoes) values('${PASTA}','${MES}','nota:${chave(1)}','[{"versao":"a"},{"versao":"b"}]')`);
  await nota("nfe_recebidas", 1);
  assert.deepEqual(await retirar(), []);
  await nota("nfe_recebidas", 1, { situacao: "cancelada" });
  assert.deepEqual(await retirar(), [IE]);
  await db.exec("update xml_pasta_conferencias set vale='a'");
  assert.deepEqual(await retirar(), [], "a escolha já foi feita");
  await db.exec("update xml_pasta_conferencias set vale=null");
  await db.query("update xml_pasta_meses set avisos=$1", [JSON.stringify({ monitor: { canceladas: [chave(1)] } })]);
  await db.query(`insert into xml_pasta_meses(pasta_id,competencia,versao,avisos) values('${PASTA}','${CONSULTA}',1,$1)`, [JSON.stringify({ monitor: { sem_xml: [chave(1)] } })]);
  assert.deepEqual(await retirar(), []);
});

test("a carta de correção vale com a nota que o ATF pôs na pasta, mesmo que o monitor não tenha o XML dela", async () => {
  const ev = (n) => `evento:${chave(n)}:110110:1`, cce = (n) => ({ ...arquivo(`ev${n}.xml`, []), itens: [{ id: ev(n), conteudo: "e", situacao: "135" }] });
  await nota("nfe_recebidas", 1, { pronta: false });
  assert.equal(await monitor([cce(1)], [item(1, { item: ev(1) })]), false, "a nota não está na pasta");
  assert.equal(await pedido([arquivo("a.zip", [1, 2], { servico: "nfe_entrada", solto: false })]), true);
  await convergir();
  const ficam = async () => (await ler()).arquivos.map((a) => ({ id: a.id }));
  assert.equal(await monitor([...await ficam(), cce(1), cce(2)], [item(1, { item: ev(1) }), item(2, { item: ev(2) })]), true, "a segunda nem está na tabela do monitor");
  await convergir();
  await nota("nfe_recebidas", 2, { situacao: "cancelada" });
  assert.equal(await monitor(null, [item(2, { item: ev(2) })]), false, "cancelada");
  assert.equal(await monitor(null, [item(1)]), false, "a nota só com o resumo não entra por este caminho");
});

test("pendência gravada no meio da conferência não apaga as outras; a do fim, sim", async () => {
  const gravar = (p, fim) => robo(() => um("select xml_monitor_pendencias_gravar($1,$2,'nfe_recebidas',$3,$4,$5,$6)", [A, reserva, CNPJ, MES, JSON.stringify(p), fim]));
  const x = (quantidade) => ({ quantidade, exemplos: [] }), motivos = async () => um("select json_object_agg(motivo, quantidade) from xml_monitor_pendencias");
  await gravar({ recusada: x(1), falhou: x(2) }, true);
  await gravar({ sem_pasta: x(3), falhou: x(4) }, false);
  assert.deepEqual(await motivos(), { recusada: 1, falhou: 4, sem_pasta: 3 });
  await gravar({ sem_pasta: x(3) }, true);
  assert.deepEqual(await motivos(), { sem_pasta: 3 });
});

test("a mesma inscrição e a mesma nota em dois escritórios: cada um só vê a sua", async () => {
  const deB = "00000000-0000-4000-8000-0000000000fb";
  await db.exec(`insert into xml_pastas_entrega(id,org_id,ie,codigo,apelido) values('${deB}','${B}','160100099','9','De B'); insert into xml_empresas(org_id,ie,cnpj,nome) values('${B}','160100099','${CNPJ}','De B')`);
  await nota("nfe_recebidas", 1, { situacao: "cancelada" });
  for (const p of [deB]) await db.exec(`insert into xml_pasta_meses(pasta_id,competencia,versao,avisos) values('${p}','${MES}',1,'{"monitor":{"canceladas":["${chave(1)}"]}}');
    insert into xml_publicacoes(pasta_id,competencia,subpasta,nome,servico,origem,caminho,solto,md5,tamanho,itens,drive_id,estado) values('${p}','${MES}','','1.xml','nfe_entrada','${hex(64, "a")}','x',true,'${hex(32, "a")}',1,'[{"id":"nota:${chave(1)}","situacao":"100"}]','drv-b','publicada')`);
  assert.deepEqual(await retirar(), [], "a nota cancelada está na pasta do outro escritório");
  assert.deepEqual((await robo(() => um("select xml_monitor_ler($1,$2,'nfe_recebidas',$3,$4)", [A, reserva, CNPJ, MES]))).pastas, [IE]);
  await db.exec(`update xml_pastas_entrega set ie='${CNPJ}' where id='${deB}'`);
  await db.exec(`insert into xml_empresas(org_id,ie,cnpj,nome) values('${B}','${IE_2}','${CNPJ}','Lá é deste CNPJ'),('${A}','${IE_2}','99888777000166','Aqui é de outra')`);
  assert.deepEqual((await robo(() => um("select xml_monitor_ler($1,$2,'nfe_recebidas',$3,$4)", [A, reserva, CNPJ, MES]))).pastas, [IE], "nem a que nasceu pelo CNPJ");
});

test("empresa sem inscrição: confirmar a pasta do CNPJ faz o mês do monitor ser lido de novo", async () => {
  await db.exec("delete from xml_empresas; delete from xml_pastas_entrega");
  await nota("nfe_recebidas", 1);
  const carimbo = async () => (await mesesDe())[0].carimbo, antes = await carimbo();
  await db.exec(`insert into xml_pastas_entrega(org_id,ie,codigo,apelido) values('${A}','${CNPJ}','7','Padaria')`);
  assert.notEqual(await carimbo(), antes);
});
