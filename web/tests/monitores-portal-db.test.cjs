// Spec 03, passo 7c-e: o que o portal pede e mostra dos monitores na pasta da Domínio (PO-78-45). Dados fictícios.
const { test, before, after, beforeEach } = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const { PGlite } = require("@electric-sql/pglite");
const { pgcrypto } = require("@electric-sql/pglite/contrib/pgcrypto");

const uuid = (n) => `00000000-0000-4000-8000-${String(n).padStart(12, "0")}`;
const [A, B, ANA, BIA, ADM] = [1, 2, 11, 12, 13].map(uuid);
const IE = "160100003", IE_2 = "160100011", COM_IE = "11222333000181", SO_MONITOR = "11222333000262", MES = "2026-11-01", ORIGEM = "nfce_monitor";
const ROTA = { sefaz_pb: "nova", nfe_recebidas: "nova", nfe_emitidas: "nova", nfce_monitor: "nova" };
const MIGRACAO = require.resolve("../supabase/migrations/20261231160000_monitores_portal.sql");
let db, reserva;
const linhas = async (sql, p = []) => (await db.query(sql, p)).rows;
const um = async (sql, p = []) => Object.values((await linhas(sql, p))[0] ?? {})[0];
const como = async (uid, sql, p = []) => {
  await db.exec(`set t.uid='${uid}'; set role authenticated`);
  try { return await linhas(sql, p); } finally { await db.exec("reset role; reset t.uid"); }
};
const robo = async (sql, p = []) => { await db.exec("set role service_role"); try { return await um(sql, p); } finally { await db.exec("reset role"); } };
const forcar = (org, r) => db.query(`with x as (select set_config('session_replication_role','replica',true)) update organizacoes set drive_rotas=$2,
  drive_rotas_desde='{"nfe_recebidas":"2026-11-05","nfe_emitidas":"2026-11-05","nfce_monitor":"2026-11-05"}' from x where id=$1`, [org, r && JSON.stringify(r)]);
const nomear = async (uid, ie, codigo, apelido, visto = "", org = A) => (await como(uid, "select xml_pasta_nomear($1,$2,$3,$4,$5) r", [org, ie, codigo, apelido, visto]))[0].r;
const pastas = async (uid) => Object.fromEntries((await como(uid, "select * from xml_pastas_portal()")).map((x) => [`${x.org_id === A ? "A" : "B"}${x.ie}`, x]));
const pedir = async (uid, o = {}) => (await como(uid, "select xml_monitor_pedir($1,$2,$3,$4) r", [o.org ?? A, o.origem ?? ORIGEM, o.cnpj ?? COM_IE, o.mes === undefined ? MES : o.mes]))[0].r;
const entrega = async (uid, o = {}) => (await como(uid, "select xml_monitor_entrega($1,$2,$3) r", [o.org ?? A, o.origem ?? ORIGEM, o.cnpj ?? COM_IE]))[0]?.r ?? null;
const meses = () => robo("select xml_monitor_meses($1)", [A]);
const chave = (n, cnpj = COM_IE) => `242611${cnpj}65001${String(n).padStart(9, "0")}1`.padEnd(44, "0");
const monitor = (tabela, cnpj, o = {}) => db.query(`insert into ${tabela}(org_id,cnpj,nome,codigo) values($1,$2,$3,$4)`, [o.org ?? A, cnpj, o.nome ?? "Mercado do Monitor", o.codigo ?? ""]);
const pendencia = (motivo, o = {}) => db.query("insert into xml_monitor_pendencias(org_id,origem,cnpj,competencia,motivo,quantidade,exemplos) values($1,$2,$3,$4,$5,$6,$7)",
  [o.org ?? A, o.origem ?? ORIGEM, o.cnpj ?? COM_IE, MES, motivo, o.quantidade ?? 1, o.exemplos ?? [chave(1)]]);

before(async () => {
  db = new PGlite({ extensions: { pgcrypto } });
  await db.exec(`create schema auth; create table auth.users(id uuid primary key); create role anon; create role authenticated;
    create role service_role bypassrls; create function auth.uid() returns uuid language sql stable as $$select nullif(current_setting('t.uid', true),'')::uuid$$;`);
  await db.exec(fs.readFileSync(require.resolve("../supabase/schema.sql"), "utf8"));
  await db.exec(fs.readFileSync(MIGRACAO, "utf8")); // reaplicável
  await db.exec(`insert into auth.users values('${ANA}'),('${BIA}'),('${ADM}'); insert into organizacoes(id,nome) values('${A}','Escritório A'),('${B}','Escritório B');
    insert into perfis(id,org_id,papel,nome,email) values('${ANA}','${A}','usuario','Ana','ana@ficticio.test'),('${BIA}','${B}','gestor','Bia','bia@ficticio.test'),('${ADM}',null,'admin','','adm@ficticio.test')
      on conflict (id) do update set org_id=excluded.org_id, papel=excluded.papel, nome=excluded.nome, email=excluded.email;
    grant usage on schema auth, public to authenticated;`);
});
after(() => db.close());
beforeEach(async () => {
  await db.exec(`delete from xml_publicadores; delete from xml_monitor_pedidos; delete from xml_monitor_pendencias; delete from xml_pastas_entrega; delete from xml_empresas; delete from xml_nfse_empresas;
    delete from xml_nfe_monitor; delete from xml_nfe_emit_monitor; delete from xml_nfce_monitor; delete from xml_nfce_notas; update organizacoes set ativo=true;
    insert into xml_empresas(org_id,ie,cnpj,codigo,nome) values('${A}','${IE}','${COM_IE}','7','Padaria');
    insert into xml_pastas_entrega(org_id,ie,codigo,apelido) values('${A}','${IE}','7','Padaria');`);
  await forcar(A, ROTA); await forcar(B, ROTA);
  await monitor("xml_nfce_monitor", COM_IE, { nome: "Padaria" });
  reserva = await um("select xml_publicador_reservar($1)", [A]);
});

test("a empresa que só tem monitor ganha pasta pelo CNPJ, e a que tem inscrição não vira segunda linha", async () => {
  await monitor("xml_nfce_monitor", SO_MONITOR, { codigo: "9" });
  await monitor("xml_nfe_monitor", SO_MONITOR, { codigo: "8", nome: "Mercado Recebidas" });
  await monitor("xml_nfe_monitor", COM_IE);
  const p = await pastas(ANA);
  assert.deepEqual(Object.keys(p).sort(), [`A${IE}`, `A${SO_MONITOR}`].sort());
  const m = p[`A${SO_MONITOR}`];
  assert.deepEqual([m.cnpj, m.empresa, m.no_cadastro, m.codigo_cadastro, m.codigo, m.pode_mudar], [SO_MONITOR, "Mercado Recebidas", true, "8", null, true]);
  assert.deepEqual((await como(ANA, "select cnpj, codigos, completar from xml_pastas_monitor_portal()")), [{ cnpj: SO_MONITOR, codigos: ["8", "9"], completar: "" }]);
  await db.query("delete from xml_publicadores");
  assert.equal(await nomear(ANA, SO_MONITOR, "8", "Mercado"), "ok");
  assert.equal((await pastas(ANA))[`A${SO_MONITOR}`].nome_pasta, "8-Mercado");
  // removida dos monitores, sem entrega: some. Com entrega, continua
  await db.query("insert into xml_pasta_meses(pasta_id,competencia) select id,$1 from xml_pastas_entrega where ie=$2", [MES, SO_MONITOR]);
  await db.exec("delete from xml_nfce_monitor; delete from xml_nfe_monitor");
  assert.equal((await pastas(ANA))[`A${SO_MONITOR}`].no_cadastro, false);
});

test("a pasta do CNPJ é a mesma da NFS-e, e passa para a inscrição que aparecer", async () => {
  await monitor("xml_nfce_monitor", SO_MONITOR, { codigo: "9" });
  await db.query("insert into xml_nfse_empresas(org_id,cnpj,codigo,nome) values($1,$2,'12','Mercado NFS-e')", [A, SO_MONITOR]);
  await forcar(A, { ...ROTA, nfse_nacional: "nova" });
  const p = (await pastas(ANA))[`A${SO_MONITOR}`];
  assert.deepEqual([p.codigo_cadastro, p.empresa], ["12", "Mercado NFS-e"], "o da NFS-e vem da planilha");
  await db.query("delete from xml_publicadores");
  assert.equal(await nomear(ANA, SO_MONITOR, "12", "Mercado"), "ok");
  await db.query("insert into xml_empresas(org_id,ie,cnpj,codigo,nome) values($1,$2,$3,'12','Mercado')", [A, IE_2, SO_MONITOR]);
  assert.equal(await nomear(ANA, IE_2, "12", "Mercado"), "ok");
  assert.equal(await um("select count(*)::int from xml_pastas_entrega where org_id=$1", [A]), 2, "a mesma pasta, agora com a inscrição");
});

test("sem a entrega dos monitores preparada, ou em outro escritório, a empresa do monitor não aparece nem ganha pasta", async () => {
  await monitor("xml_nfce_monitor", SO_MONITOR);
  await db.query("delete from xml_publicadores");
  assert.deepEqual(await pastas(BIA), {});
  assert.deepEqual(await como(BIA, "select * from xml_pastas_monitor_portal()"), []);
  assert.equal(await nomear(BIA, SO_MONITOR, "9", "Mercado"), "sem_empresa");
  assert.equal(await nomear(BIA, SO_MONITOR, "9", "Mercado", "", B), "sem_empresa", "o monitor é do outro");
  await forcar(A, { sefaz_pb: "nova" });
  assert.deepEqual(Object.keys(await pastas(ANA)), [`A${IE}`]);
  assert.equal(await nomear(ANA, SO_MONITOR, "9", "Mercado"), "sem_empresa");
  await forcar(A, { sefaz_pb: "nova", nfce_monitor: "preparando" });
  assert.equal(await nomear(ANA, SO_MONITOR, "9", "Mercado"), "ok", "os nomes são confirmados antes de ligar");
});

test("empresa do cadastro sem CNPJ e com o mesmo nome ou código: a tela pede para completar antes de criar outra pasta", async () => {
  await monitor("xml_nfce_monitor", SO_MONITOR, { codigo: "9" });
  const completar = () => como(ANA, "select completar from xml_pastas_monitor_portal()").then((r) => r[0].completar);
  await db.query("insert into xml_empresas(org_id,ie,cnpj,codigo,nome) values($1,$2,'','','MERCADO DO MONITOR')", [A, IE_2]);
  assert.equal(await completar(), "MERCADO DO MONITOR");
  await db.query("update xml_empresas set nome='Outro nome', codigo='9' where ie=$1", [IE_2]);
  assert.equal(await completar(), "Outro nome");
  await db.query("update xml_empresas set codigo='' where ie=$1", [IE_2]);
  assert.equal(await completar(), "");
  await db.query("insert into xml_empresas(org_id,ie,cnpj,nome,codigo) values($1,'160100097','','Mercado do Monitor','')", [B]);
  assert.equal(await completar(), "", "o cadastro de outro escritório não aparece");
});

test("entregar este mês: um pedido aberto por vez, só do próprio escritório, e o robô o vê mesmo sem nota nenhuma", async () => {
  assert.equal(await pedir(BIA), "sem_empresa");
  assert.equal(await entrega(BIA), null);
  assert.equal(await pedir(ANA, { cnpj: SO_MONITOR }), "sem_empresa");
  assert.equal(await pedir(ANA, { origem: "nfe_recebidas" }), "sem_empresa", "não está neste monitor");
  for (const mes of ["2026-11-02", "2099-01-01", "2005-12-01", null]) assert.equal(await pedir(ANA, { mes }), "invalido");
  assert.deepEqual(await meses(), []);
  assert.equal(await pedir(ANA), "ok");
  assert.equal(await pedir(ANA), "ja_pedido");
  const [m] = await meses(), e = await entrega(ANA);
  assert.deepEqual([m.origem, m.cnpj, m.competencia, m.ies, Object.keys(m.pedido).sort()], [ORIGEM, COM_IE, MES, null, ["andamento", "em", "id", "vencido"]]);
  assert.deepEqual([e.situacao, e.pastas, e.sem_pasta, e.pedidos.length, e.pedidos[0].pedido_nome, e.pedidos[0].desfecho], ["", ["7-Padaria"], [], 1, "Ana", ""]);
  assert.ok(!("pedido_por" in e.pedidos[0]) && !("andamento" in e.pedidos[0]) && !JSON.stringify(e).includes("@"));
  assert.equal(await robo("select xml_monitor_pedido_fechar($1,$2,$3,3,false)", [A, uuid(99), m.pedido.id]), false, "a reserva não é dele");
  assert.equal(await robo("select xml_monitor_pedido_andar($1,$2,$3,$4)", [A, uuid(99), m.pedido.id, "{}"]), false);
  assert.equal(await robo("select xml_monitor_pedido_andar($1,$2,$3,$4)", [A, reserva, m.pedido.id, '{"no_atf":2,"nao_voltaram":1}']), true);
  assert.equal((await meses())[0].pedido.andamento.no_atf, 2);
  assert.equal(await robo("select xml_monitor_pedido_fechar($1,$2,$3,3,false)", [A, reserva, m.pedido.id]), true);
  const [f] = (await entrega(ANA)).pedidos;
  assert.deepEqual([f.desfecho, f.entregues, f.pendentes, f.no_atf, f.nao_voltaram], ["atendido", 0, 3, 2, 1]);
  assert.deepEqual(await meses(), []);
  assert.equal(await pedir(ADM), "ok");
  assert.equal((await entrega(ANA)).pedidos[0].pedido_nome, "LotiVisse", "sem o e-mail de quem é da LotiVisse");
});

test("o pedido abre o mês antigo inteiro, mesmo que o ATF só o tenha aberto para uma inscrição, e muda o carimbo", async () => {
  await db.query("insert into xml_nfce_notas(org_id,chave,cnpj,serie,numero,situacao,valor,xml_importacao,encontrada_em) values($1,$2,$3,'001',1,'autorizada',10,'<x/>','2026-01-10')",
    [A, chave(1).replace("242611", "242601"), COM_IE]);
  assert.deepEqual(await meses(), []);
  assert.equal(await pedir(ANA, { mes: "2026-01-01" }), "ok");
  const [m] = await meses();
  assert.deepEqual([m.competencia, m.ies], ["2026-01-01", null]);
  assert.ok(m.carimbo.startsWith(m.pedido.id));
});

test("suspender ou pausar encerra o pedido, e a tela diz por que não dá para pedir", async () => {
  for (const [sql, situacao] of [["ativo=false", "suspenso"], [`drive_rotas='${JSON.stringify({ ...ROTA, nfce_monitor: "pausada" })}'`, "pausada"], [`drive_rotas='${JSON.stringify({ ...ROTA, sefaz_pb: "pausada" })}'`, "pausada"]]) {
    assert.equal(await pedir(ADM), "ok");
    await db.exec("alter table organizacoes disable trigger xml_drive_rota_mudar");
    await db.exec(`update organizacoes set ${sql} where id='${A}'`);
    const e = await entrega(ADM);
    assert.deepEqual([e.situacao, e.pedidos[0].desfecho], [situacao, "parou"]);
    assert.equal(await pedir(ADM), situacao);
    await db.exec(`update organizacoes set ativo=true, drive_rotas='${JSON.stringify(ROTA)}' where id='${A}'; alter table organizacoes enable trigger xml_drive_rota_mudar`);
    assert.equal(await um("select count(*)::int from xml_monitor_pedidos where encerrado_em is null"), 0, "liberado, nada volta sozinho");
  }
  assert.equal(await pedir(ANA), "ok");
  await db.exec("alter table organizacoes disable trigger xml_drive_rota_mudar");
  await db.exec(`update organizacoes set drive_rotas='${JSON.stringify({ ...ROTA, nfe_recebidas: "pausada" })}' where id='${A}'; alter table organizacoes enable trigger xml_drive_rota_mudar`);
  assert.equal(await um("select count(*)::int from xml_monitor_pedidos where encerrado_em is null"), 1, "a pausa de outro monitor não o encerra");
  await forcar(A, { ...ROTA, nfce_monitor: "preparando" });
  assert.equal(await pedir(ANA), "desligada");
  await forcar(A, ROTA); await db.exec("delete from xml_monitor_pedidos; delete from xml_pastas_entrega");
  assert.equal(await pedir(ANA), "sem_pasta");
  assert.deepEqual((await entrega(ANA)).sem_pasta, [IE]);
});

test("as pendências: cada escritório vê as suas, a cancelada ainda na pasta vem primeiro e a de inscrição traz as opções", async () => {
  await db.query("insert into xml_empresas(org_id,ie,cnpj,nome) values($1,$2,$3,'Padaria Filial')", [A, IE_2, COM_IE]);
  await pendencia("sem_xml", { quantidade: 3 });
  await pendencia("monitor_inscricao", { exemplos: [`${chave(2)} 999`] });
  await pendencia("falhou", { origem: "retirada", cnpj: "", exemplos: [IE] });
  await pendencia("nao_abre", { org: B });
  const v = await como(ANA, "select * from xml_monitor_pendencias_portal()");
  assert.deepEqual(v.map((x) => [x.origem, x.motivo, x.quantidade, x.empresa]).slice(0, 1), [["retirada", "falhou", 1, ""]]);
  assert.deepEqual(v[0].exemplos, ["7-Padaria"]);
  assert.equal(v.length, 3);
  const i = v.find((x) => x.motivo === "monitor_inscricao");
  assert.deepEqual([i.empresa, i.exemplos, i.inscricoes], ["Padaria", [`${chave(2)} 999`], [{ ie: IE, pasta: "7-Padaria", indicada: false }, { ie: IE_2, pasta: null, indicada: false }]]);
  assert.equal((await como(ADM, "select * from xml_monitor_pendencias_portal()")).length, 4);
  assert.equal((await como(ADM, "select xml_monitor_indicar_pasta($1,$2,$3) r", [A, COM_IE, IE]))[0].r, "ok");
  assert.equal((await como(ANA, "select inscricoes from xml_monitor_pendencias_portal() where motivo='monitor_inscricao'"))[0].inscricoes[0].indicada, true);
});

test("pedido de mês antigo interrompido: a falha que ninguém mais tenta sai da tela, e a do mês corrente continua", async () => {
  const vistas = async () => (await como(ANA, "select competencia::text c, motivo from xml_monitor_pendencias_portal() order by 1, 2")).map((x) => `${x.c.slice(0, 7)} ${x.motivo}`);
  for (const mes of ["2026-01-01", MES]) for (const motivo of ["falhou", "sem_pasta"])
    await db.query("insert into xml_monitor_pendencias(org_id,origem,cnpj,competencia,motivo,quantidade,exemplos) values($1,$2,$3,$4,$5,1,'{}')", [A, ORIGEM, COM_IE, mes, motivo]);
  const todas = ["2026-01 falhou", "2026-01 sem_pasta", "2026-11 falhou", "2026-11 sem_pasta"];
  for (const mes of ["2026-01-01", MES]) assert.equal(await pedir(ANA, { mes }), "ok");
  assert.deepEqual(await vistas(), todas);
  await db.exec("update xml_monitor_pedidos set encerrado_em=now(), desfecho='parou'");
  assert.deepEqual(await vistas(), todas.slice(1), "o que falta fazer continua dito");
  await db.query("insert into xml_nfce_notas(org_id,chave,cnpj,serie,numero,situacao,valor,xml_importacao,encontrada_em) values($1,$2,$3,'001',1,'autorizada',10,'<x/>','2026-01-10')", [A, chave(1).replace("242611", "242601"), COM_IE]);
  assert.deepEqual(await meses(), [], "interrompido, o mês antigo espera outro pedido");
  await db.exec("update xml_monitor_pedidos set desfecho='atendido'");
  assert.deepEqual((await meses()).map((x) => x.competencia), ["2026-01-01"], "atendido, o robô continua a olhar o que faltou");
  await db.exec("update xml_monitor_pedidos set desfecho='parou'");
  assert.equal(await pedir(ANA, { mes: "2026-01-01" }), "ok");
  assert.deepEqual(await vistas(), todas, "pedido de novo, o robô volta a tentar");
});

test("com pedido aberto, o arquivo que ainda está sendo criado conta como entregue, e o que saiu não", async () => {
  const item = `nota:${chave(1)}`, hex = (n) => "a".repeat(n);
  await db.query("insert into xml_pasta_meses(pasta_id,competencia) select id,$1 from xml_pastas_entrega", [MES]);
  await db.query("insert into xml_monitor_entregas(org_id,origem,cnpj,competencia,item,md5,destino) values($1,$2,$3,$4,$5,$6,'pasta')", [A, ORIGEM, COM_IE, MES, item, hex(32)]);
  await db.query(`insert into xml_publicacoes(pasta_id,competencia,nome,servico,origem,caminho,solto,md5,tamanho,itens,drive_id,estado)
    select id,$1,'1.xml','mon_nfce',$2,'x',true,$3,1,$4,'d1','criar' from xml_pastas_entrega`, [MES, hex(64), hex(32), JSON.stringify([{ id: item, situacao: "100", qualidade: 0 }])]);
  const itens = async () => Object.keys((await robo("select xml_monitor_ler($1,$2,$3,$4,$5)", [A, reserva, ORIGEM, COM_IE, MES])).itens);
  assert.equal(await pedir(ANA), "ok");
  assert.deepEqual(await itens(), [item]);
  await db.exec("update xml_publicacoes set estado='retirada'");
  assert.deepEqual(await itens(), []);
});

test("nota cancelada que veio em duas versões deixa de ser pedida à LotiVisse", async () => {
  const versao = (v) => ({ versao: v.repeat(64), servico: "nfce", situacao: "100", recebido_em: "", qualidade: 2, conteudo: v, caminho: `a/${v}.zip`, origem: v.repeat(64) });
  await db.query("insert into xml_pasta_meses(pasta_id,competencia) select id,$1 from xml_pastas_entrega", [MES]);
  for (const n of [1, 2]) await db.query("insert into xml_pasta_conferencias(pasta_id,competencia,item,versoes) select id,$1,$2,$3 from xml_pastas_entrega", [MES, `nota:${chave(n)}`, JSON.stringify([versao("a"), versao("b")])]);
  const vistas = async () => (await como(ANA, "select item from xml_conferencias_portal() order by 1")).map((x) => x.item);
  assert.equal((await vistas()).length, 2);
  await db.query("insert into xml_nfce_notas(org_id,chave,cnpj,serie,numero,situacao,valor) values($1,$2,$3,'001',1,'cancelada',10)", [A, chave(1), COM_IE]);
  assert.deepEqual(await vistas(), [`nota:${chave(2)}`]);
});

test("ninguém chega às tabelas nem às funções do robô pelo portal", async () => {
  for (const sql of ["select * from xml_monitor_pedidos", "select xml_monitor_meses(null)", "select xml_monitor_pedido_fechar(null,null,null,0,false)", "select xml_monitor_pedido_andar(null,null,null,null)", "select * from xml_monitor_empresas()", "select xml_monitor_entrega_situacao(null,'','')"])
    await assert.rejects(como(ANA, sql), (e) => e.code === "42501", sql);
  await db.exec("set role anon");
  try {
    for (const f of ["xml_monitor_pedir(null,'','',null)", "xml_monitor_entrega(null,'','')", "xml_monitor_pendencias_portal()", "xml_pastas_monitor_portal()", "xml_pastas_portal()"])
      await assert.rejects(db.query(`select ${f}`), (e) => e.code === "42501", f);
  } finally { await db.exec("reset role"); }
});
