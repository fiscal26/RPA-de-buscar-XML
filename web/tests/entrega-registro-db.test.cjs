// Spec 02 / D2 (registro de entrega), oráculos do revisor B escritos antes da implementação.
// Contrato: docs/engineering/V1.0.0-SPEC02-DESENHO.md, seção "Refutação do C (22/12) e texto que vale".
// Caixa-preta: só funções públicas (xml_atf_reservar_lote, xml_agendar_periodo, xml_cancelar_agendamento e as três
// novas) e o estado final das tabelas. Os oráculos ficam como `todo` até o código existir; a reprodução do E1 no
// banco atual passa hoje e mostra a recaptura.
// Lacuna de contrato: o desenho não dá os nomes das colunas de xml_entregas; os testes supõem `caminho`, `md5`,
// `estado` e `confirmada_em` (ajuste num lugar só: ENT).
const { test } = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const { PGlite } = require("@electric-sql/pglite");
const { pgcrypto } = require("@electric-sql/pglite/contrib/pgcrypto");

const schema = fs.readFileSync(path.join(__dirname, "../supabase/schema.sql"), "utf8");
const A = "00000000-0000-4000-8000-0000000000a1";
const ADMIN = "00000000-0000-4000-8000-00000000ad01";
const ENT = { caminho: "caminho", md5: "md5", estado: "estado" };
const auth = `create schema auth; create table auth.users(id uuid primary key);
  create role anon; create role authenticated; create role service_role bypassrls;
  create function auth.uid() returns uuid language sql stable as $$select '${ADMIN}'::uuid$$;`;

async function banco(empresas = 1) {
  const db = new PGlite({ extensions: { pgcrypto } });
  await db.exec(auth); await db.exec(schema);
  await db.exec(`insert into organizacoes(id,nome) values('${A}','Esc 1');
    insert into auth.users values('${ADMIN}');
    insert into perfis(id,org_id,nome,email,papel,ativo) values('${ADMIN}','${A}','Adm','adm@ficticio.test','admin',true)
      on conflict (id) do update set papel='admin', ativo=true;
    insert into xml_acessos(org_id,login,senha_cifrada) values('${A}','login1','v1:x');`);
  for (let i = 1; i <= empresas; i++) {
    const cnpj = `112223330${String(i).padStart(3, "0")}81`.slice(0, 14);
    const ie = `1601${String(i).padStart(5, "0")}`;
    await db.query(`insert into xml_empresas(org_id,ie,cnpj,nome,acesso_id,tipos)
      select $1,$2,$3,$4,id,array['nfe_saida','nfe_entrada'] from xml_acessos where org_id=$1`, [A, ie, cnpj, `Emp ${i}`]);
  }
  return db;
}
const mes = (n) => { const h = new Date(); return new Date(Date.UTC(h.getUTCFullYear(), h.getUTCMonth() - n, 1)).toISOString().slice(0, 10); };
const agendar = async (db, m, tipos = ["nfe_saida"]) => (await db.query(
  `select xml_agendar_periodo($1::uuid, null, $2::date, $2::date, now(), 'sefaz', 'x',
     (select jsonb_agg(jsonb_build_object('id', id, 'tipos', $3::text[])) from xml_empresas where org_id=$1::uuid), null) r`,
  [A, m, tipos])).rows[0].r[0];
const reservar = async (db, robo = "r1", max = 15) =>
  (await db.query("select id, tentativa_id from xml_atf_reservar_lote($1, '', $2)", [robo, max])).rows;
const vencer = (db, id) => db.query("update xml_tarefas set reserva_ate = now() - interval '1 second' where id=$1", [id]);
const tarefa = async (db, id) => (await db.query("select * from xml_tarefas where id=$1", [id])).rows[0];
const doAgendamento = async (db, ag) => (await db.query("select id from xml_tarefas where agendamento_id=$1 order by nome", [ag])).rows.map((r) => r.id);
const arquivo = (i, md5 = `${String(i).padStart(32, "0")}`) => ({ servico: "nfe_saida", caminho: `Arquivos por empresa v2/portal/org_${A}--Esc/sefaz_pb/emp/122026/NF-e Saida/n${i}.xml`, md5, tamanho: 100 + i });
const campos = (detalhes = { nfe_saida: { situacao: "concluido", arquivos: 1 } }) => ({ mensagem: "Coleta concluída.", qtd_xml: 1, detalhes });
const registrar = (db, id, tent, arqs, c = campos()) =>
  db.query("select xml_entrega_registrar($1::uuid, $2::uuid, $3::jsonb, $4::jsonb) r", [id, tent, JSON.stringify(c), JSON.stringify(arqs)]);
const autorizar = async (db, id, tent) => (await db.query("select xml_entrega_autorizar($1::uuid, $2::uuid) r", [id, tent])).rows[0].r;
const confirmar = (db, id, tent, a, md5 = a.md5) => db.query("select xml_entrega_confirmar($1::uuid, $2::uuid, $3, $4) r", [id, tent, a.caminho, md5]);
const entregas = async (db) => (await db.query(`select ${ENT.caminho} caminho, ${ENT.md5} md5, ${ENT.estado} estado from xml_entregas order by 1, 3`)).rows;

test("E1 (reprodução no banco atual): coleta terminada esperando o Drive, reserva vencida, a mesma competência é recapturada", async () => {
  const db = await banco();
  try {
    const ag0 = await agendar(db, mes(1)); await agendar(db, mes(0));
    const [t0] = await doAgendamento(db, ag0);
    const [r1] = await reservar(db);
    assert.equal(r1.id, t0, "a competência mais antiga sai primeiro");
    // a coleta terminou e o robô espera o Drive: hoje a tarefa continua em 'processando' (aguardando_drive)
    const ok = (await db.query("select xml_atualizar_tarefa_reservada($1,$2,$3::jsonb) r",
      [t0, r1.tentativa_id, JSON.stringify({ mensagem: "Aguardando o Drive", detalhes: { nfe_saida: { situacao: "aguardando_drive" } } })])).rows[0].r;
    assert.equal(ok, true);
    assert.equal((await tarefa(db, t0)).status, "processando");
    await vencer(db, t0); // Drive desligado por mais que a reserva de coleta
    const [r2] = await reservar(db, "r2");
    assert.equal(r2.id, t0, "RECAPTURA: a mesma tarefa volta à coleta (o ATF seria consultado de novo)");
    assert.notEqual(r2.tentativa_id, r1.tentativa_id);
    const tarde = (await db.query("select xml_atualizar_tarefa_reservada($1,$2,'{\"status\":\"concluido\"}'::jsonb) r", [t0, r1.tentativa_id])).rows[0].r;
    assert.equal(tarde, false, "e a entrega do primeiro robô não pode mais concluir a tarefa");
  } finally { await db.close(); }
});

test("E1: com o registro de entrega, a competência seguinte avança, a primeira não é recapturada e a entrega conclui", async () => {
  const db = await banco();
  try {
    const ag0 = await agendar(db, mes(1)); const ag1 = await agendar(db, mes(0));
    const [t0] = await doAgendamento(db, ag0); const [t1] = await doAgendamento(db, ag1);
    const [r1] = await reservar(db);
    await vencer(db, t0); // prazo vencido, ninguém substituiu a tentativa: o registro ainda é aceito
    const a = arquivo(1);
    await registrar(db, t0, r1.tentativa_id, [a]);
    assert.equal((await tarefa(db, t0)).status, "entregando");
    await registrar(db, t0, r1.tentativa_id, [a]); // repetir devolve o mesmo resultado, sem duplicar
    assert.equal((await entregas(db)).length, 1);
    await vencer(db, t0);
    const r2 = await reservar(db, "r2");
    assert.deepEqual(r2.map((r) => r.id), [t1], "a competência seguinte avança; a primeira não volta à coleta");
    assert.equal(await autorizar(db, t0, r1.tentativa_id), true);
    await confirmar(db, t0, r1.tentativa_id, a);
    const fim = await tarefa(db, t0);
    assert.equal(fim.status, "concluido");
    assert.equal(fim.tentativa_id, r1.tentativa_id);
    assert.deepEqual((await entregas(db)).map((e) => e.estado), ["confirmada"]);
  } finally { await db.close(); }
});

test("E4: confirmação e registro tardios de tentativa antiga são recusados sem mudar a linha", async () => {
  const db = await banco();
  try {
    const [t0] = await doAgendamento(db, await agendar(db, mes(0)));
    const [velha] = await reservar(db);
    await vencer(db, t0);
    const [nova] = await reservar(db, "r2"); // recaptura legítima: a tentativa velha foi substituída antes do registro
    assert.notEqual(nova.tentativa_id, velha.tentativa_id);
    const a = arquivo(1);
    await registrar(db, t0, nova.tentativa_id, [a]);
    const antes = { t: await tarefa(db, t0), e: await entregas(db) };
    await registrar(db, t0, velha.tentativa_id, [arquivo(1, "f".repeat(32))]).catch(() => null);
    assert.equal(await autorizar(db, t0, velha.tentativa_id).catch(() => false), false);
    await confirmar(db, t0, velha.tentativa_id, a).catch(() => null);
    assert.deepEqual({ t: await tarefa(db, t0), e: await entregas(db) }, antes);
  } finally { await db.close(); }
});

test("E6: 500 arquivos com 1 em conflito: 499 confirmados, a tarefa não conclui e a coleta seguinte está livre", async () => {
  const db = await banco();
  try {
    const [t0] = await doAgendamento(db, await agendar(db, mes(1)));
    const [t1] = await doAgendamento(db, await agendar(db, mes(0)));
    const [r] = await reservar(db);
    const arqs = Array.from({ length: 500 }, (_, i) => arquivo(i));
    await registrar(db, t0, r.tentativa_id, arqs);
    for (const [i, a] of arqs.entries()) await confirmar(db, t0, r.tentativa_id, a, i === 250 ? "e".repeat(32) : a.md5);
    const n = Object.groupBy(await entregas(db), (e) => e.estado);
    assert.equal(n.confirmada?.length, 499);
    assert.equal(n.conflito?.length, 1);
    assert.notEqual((await tarefa(db, t0)).status, "concluido");
    assert.deepEqual((await reservar(db, "r2")).map((x) => x.id), [t1]);
  } finally { await db.close(); }
});

test("E10: pedido novo da mesma pasta espera a entrega ativa; nunca duas entregas ativas no mesmo caminho", async () => {
  const db = await banco();
  try {
    const ag0 = await agendar(db, mes(0));
    const [t0] = await doAgendamento(db, ag0);
    const [r] = await reservar(db);
    const a = arquivo(1);
    await registrar(db, t0, r.tentativa_id, [a]);
    await db.query("update xml_agendamentos set criado_em = now() - interval '31 minutes' where id=$1", [ag0]);
    const [tNova] = await doAgendamento(db, await agendar(db, mes(0))); // mesma empresa, serviço e competência
    const [tOutra] = await doAgendamento(db, await agendar(db, mes(1))); // outra competência não espera
    assert.deepEqual((await reservar(db, "r2")).map((x) => x.id), [tOutra]);
    assert.equal((await tarefa(db, tNova)).status, "pendente");
    const ativas = (await entregas(db)).filter((e) => e.caminho === a.caminho && !["confirmada", "cancelada", "substituida", "conflito"].includes(e.estado));
    assert.ok(ativas.length <= 1);
    // Lacuna: o desenho diz que conteúdo novo no mesmo caminho cancela a pendente ("substituida"), mas também que a
    // coleta nova espera a entrega ativa da pasta. Não achei caminho público que leve um segundo conteúdo ao mesmo
    // caminho com a primeira ativa; a substituição fica sem oráculo até o contrato dizer como ela acontece.
  } finally { await db.close(); }
});

test("E12: indicação MEI vale em 'entregando', uma vez só", async () => {
  const db = await banco();
  try {
    const [t0] = await doAgendamento(db, await agendar(db, mes(0)));
    const [r] = await reservar(db);
    // Lacuna: o gatilho de indicação exige ie de 14 dígitos (CNPJ), e a tarefa SEFAZ leva a IE de 9; para exercitar o
    // gatilho a tarefa recebe o CNPJ da empresa. O desenho não diz que origem chega a 'entregando' com indicação MEI.
    await db.query("update xml_tarefas set ie='11222333000181' where id=$1", [t0]);
    const itens = async () => (await db.query("select count(*)::int n from xml_mei_sincronizacao_itens where org_id=$1", [A])).rows[0].n;
    const antes = await itens();
    const c = campos({ nfe_saida: { situacao: "concluido", arquivos: 1 }, mei_nfse: { detectado_no_xml: true } });
    const a = arquivo(1);
    await registrar(db, t0, r.tentativa_id, [a], c);
    const depois = await itens();
    assert.ok(depois > antes, "a indicação sai no registro, antes da entrega");
    await confirmar(db, t0, r.tentativa_id, a);
    assert.equal(await itens(), depois, "concluir a entrega não indica de novo");
    // Lacuna: os meses NFS-e (xml_mei_nfse_meses) e a "hora da consulta = a do registrar" ficam sem oráculo aqui: a
    // origem NFS-e não passa pelo publicador por tarefa na 02.
  } finally { await db.close(); }
});

test("E14: cancelar em 'entregando': nada mais é autorizado; a entrega de outro pedido continua", async () => {
  const db = await banco();
  try {
    const ag0 = await agendar(db, mes(1)); const ag1 = await agendar(db, mes(0));
    const [t0] = await doAgendamento(db, ag0); const [t1] = await doAgendamento(db, ag1);
    const [r0] = await reservar(db);
    await registrar(db, t0, r0.tentativa_id, [arquivo(1), arquivo(2)]);
    const [r1] = await reservar(db, "r2");
    assert.equal(r1.id, t1);
    await registrar(db, t1, r1.tentativa_id, [arquivo(3)]);
    await db.query("select xml_cancelar_agendamento($1)", [ag0]);
    assert.equal((await tarefa(db, t0)).status, "cancelado");
    assert.equal(await autorizar(db, t0, r0.tentativa_id), false, "nada é publicado depois do cancelamento");
    const porCaminho = Object.fromEntries((await entregas(db)).map((e) => [e.caminho, e.estado]));
    assert.equal(porCaminho[arquivo(1).caminho], "cancelada");
    assert.equal(porCaminho[arquivo(2).caminho], "cancelada");
    assert.equal(porCaminho[arquivo(3).caminho], "pendente");
    assert.equal(await autorizar(db, t1, r1.tentativa_id), true);
  } finally { await db.close(); }
});

test("E17: reprocessamento automático sai na passagem para 'entregando', só com os serviços que falharam", async () => {
  const db = await banco(15);
  try {
    const ag = await agendar(db, mes(0), ["nfe_saida", "nfe_entrada"]);
    const lote = await reservar(db, "r1", 15);
    assert.equal(lote.length, 15);
    for (const [i, r] of lote.entries()) {
      await registrar(db, r.id, r.tentativa_id, [arquivo(i)],
        campos({ nfe_saida: { situacao: "concluido", arquivos: 1 }, nfe_entrada: { situacao: "erro", mensagem: "ATF fora" } }));
    }
    const novo = (await db.query("select id from xml_agendamentos where reprocessamento_de=$1", [ag])).rows;
    assert.equal(novo.length, 1, "o reprocessamento não espera o fim da entrega");
    const tipos = (await db.query("select distinct tipos from xml_tarefas where agendamento_id=$1", [novo[0].id])).rows;
    assert.deepEqual(tipos.map((t) => t.tipos), [["nfe_entrada"]], "a pasta de NF-e de saída, com entrega pendente, não é refeita");
  } finally { await db.close(); }
});

test("Revisor B (mutação T3): o robô repete o registro depois do cancelamento (resposta perdida) e a tarefa não renasce", async () => {
  const db = await banco();
  try {
    const ag = await agendar(db, mes(0));
    const [t] = await doAgendamento(db, ag);
    const [r] = await reservar(db);
    const a = arquivo(1);
    assert.equal((await registrar(db, t, r.tentativa_id, [a])).rows[0].r, true);
    await db.query("select xml_cancelar_agendamento($1)", [ag]);
    assert.equal((await registrar(db, t, r.tentativa_id, [a])).rows[0].r, false, "cancelada: o registro repetido é recusado");
    assert.equal((await tarefa(db, t)).status, "cancelado");
    assert.deepEqual((await entregas(db)).map((e) => e.estado), ["cancelada"]);
    assert.equal(await autorizar(db, t, r.tentativa_id), false, "nada é enviado ao Drive");
  } finally { await db.close(); }
});

test("Revisor B (mutação W3): no mesmo lote, a empresa com entrega pendente na pasta fica de fora; a outra segue", async () => {
  const db = await banco(2);
  try {
    const so1 = (await db.query(`select xml_agendar_periodo($1::uuid, null, $2::date, $2::date, now(), 'sefaz', 'x',
      (select jsonb_agg(jsonb_build_object('id', id, 'tipos', array['nfe_saida'])) from xml_empresas where org_id=$1::uuid and nome='Emp 1'), null) r`,
      [A, mes(0)])).rows[0].r[0];
    const [t1] = await doAgendamento(db, so1);
    const [r] = await reservar(db);
    assert.equal(r.id, t1);
    assert.equal((await registrar(db, t1, r.tentativa_id, [arquivo(1)])).rows[0].r, true);
    await db.query("update xml_agendamentos set criado_em = now() - interval '31 minutes' where id=$1", [so1]);
    const [n1, n2] = await doAgendamento(db, await agendar(db, mes(0))); // as duas, mesma competência e serviço
    assert.deepEqual((await reservar(db, "r2")).map((x) => x.id), [n2], "a Emp 1 espera o Drive; a Emp 2 não");
    assert.equal((await tarefa(db, n1)).status, "pendente");
  } finally { await db.close(); }
});

test("Revisor B (mutação D5): confirmar depois do cancelamento não diz que o arquivo foi entregue", async () => {
  const db = await banco();
  try {
    const ag = await agendar(db, mes(0));
    const [t] = await doAgendamento(db, ag);
    const [r] = await reservar(db);
    const a = arquivo(1);
    await registrar(db, t, r.tentativa_id, [a]);
    await db.query("select xml_cancelar_agendamento($1)", [ag]);
    assert.equal((await confirmar(db, t, r.tentativa_id, a)).rows[0].r, false);
    assert.equal((await tarefa(db, t)).status, "cancelado");
    assert.deepEqual((await entregas(db)).map((e) => e.estado), ["cancelada"]);
  } finally { await db.close(); }
});

test("Revisor B (mutação D7): arquivo local sumido vira conflito e libera a pasta para a coleta nova", async () => {
  const db = await banco();
  try {
    const ag = await agendar(db, mes(0));
    const [t] = await doAgendamento(db, ag);
    const [r] = await reservar(db);
    const a = arquivo(1);
    await registrar(db, t, r.tentativa_id, [a]);
    const ok = (await db.query("select xml_entrega_anotar($1::uuid, $2::uuid, $3, $4) r", [t, r.tentativa_id, "sumiu", a.caminho])).rows[0].r;
    assert.equal(ok, true);
    assert.deepEqual((await entregas(db)).map((e) => e.estado), ["conflito"]);
    await db.query("update xml_agendamentos set criado_em = now() - interval '31 minutes' where id=$1", [ag]);
    const [nova] = await doAgendamento(db, await agendar(db, mes(0)));
    assert.deepEqual((await reservar(db, "r2")).map((x) => x.id), [nova], "a pasta em conflito não segura a coleta nova");
  } finally { await db.close(); }
});

test("Revisor B (mutação C3): cancelar um pedido não cancela a entrega que outro pedido ainda espera", async () => {
  const db = await banco();
  try {
    const ag1 = await agendar(db, mes(0), ["nfe_saida"]);
    const [t1] = await doAgendamento(db, ag1);
    const [r1] = await reservar(db);
    const a = arquivo(1);
    await registrar(db, t1, r1.tentativa_id, [a]);
    await db.query("update xml_agendamentos set criado_em = now() - interval '31 minutes' where id=$1", [ag1]);
    const ag2 = await agendar(db, mes(0), ["nfe_entrada"]); // outro serviço: não espera a pasta da nfe_saida
    const [t2] = await doAgendamento(db, ag2);
    const [r2] = await reservar(db, "r2");
    assert.equal(r2?.id, t2);
    await registrar(db, t2, r2.tentativa_id, [{ ...a, servico: "nfe_entrada" }], campos({ nfe_entrada: { situacao: "concluido", arquivos: 1 } }));
    const ligadas = (await db.query("select count(*)::int n from xml_entrega_tarefas")).rows[0].n;
    assert.equal(ligadas, 2, "as duas tarefas esperam a mesma entrega");
    await db.query("select xml_cancelar_agendamento($1)", [ag1]);
    assert.equal((await tarefa(db, t2)).status, "entregando");
    assert.equal(await autorizar(db, t2, r2.tentativa_id), true);
    assert.equal((await confirmar(db, t2, r2.tentativa_id, a)).rows[0].r, true, "a entrega do outro pedido continua");
    assert.equal((await tarefa(db, t2)).status, "concluido");
  } finally { await db.close(); }
});
