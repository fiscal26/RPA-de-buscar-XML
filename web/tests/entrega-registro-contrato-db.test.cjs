// Spec 02 / D2: partes do contrato que os oráculos do revisor B registraram como lacuna (substituição, resposta
// perdida, resultado parcial, pedido apagado, permissões, suspensão). Dados fictícios.
const { test } = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const { PGlite } = require("@electric-sql/pglite");
const { pgcrypto } = require("@electric-sql/pglite/contrib/pgcrypto");

const ler = (p) => fs.readFileSync(path.join(__dirname, "../supabase", p), "utf8");
const schema = ler("schema.sql");
const migracao = ler("migrations/20261223100000_registro_de_entrega.sql");
const A = "00000000-0000-4000-8000-0000000000a1", B = "00000000-0000-4000-8000-0000000000b1";
const UA = "00000000-0000-4000-8000-00000000ad01", UB = "00000000-0000-4000-8000-00000000ad02";
const M1 = "1".repeat(32), M2 = "2".repeat(32);
const OK = { nfe_saida: { situacao: "concluido", arquivos: 1, mensagem: "1 XML" } };

async function banco() {
  const db = new PGlite({ extensions: { pgcrypto } });
  await db.exec(`create schema auth; create table auth.users(id uuid primary key);
    create role anon; create role authenticated; create role service_role bypassrls;
    create function auth.uid() returns uuid language sql stable as $$select nullif(current_setting('t.uid', true), '')::uuid$$;
    grant usage on schema auth to authenticated;`);
  await db.exec(schema);
  await db.exec(`insert into organizacoes(id,nome) values('${A}','Esc A'),('${B}','Esc B');
    insert into auth.users values('${UA}'),('${UB}');
    insert into perfis(id,org_id,nome,email,papel,ativo) values('${UA}','${A}','A','a@ficticio.test','gestor',true),('${UB}','${B}','B','b@ficticio.test','gestor',true)
      on conflict (id) do update set org_id=excluded.org_id, papel='gestor', ativo=true;
    insert into xml_acessos(org_id,login,senha_cifrada) values('${A}','login1','v1:x');
    insert into xml_empresas(org_id,ie,cnpj,nome,acesso_id,tipos)
      select '${A}','160100001','11222333000181','Emp 1',id,array['nfe_saida','nfe_entrada'] from xml_acessos;`);
  return db;
}
const um = async (db, sql, p = []) => (await db.query(sql, p)).rows[0];
async function coletar(db, tipos = ["nfe_saida"]) { // agenda o mês corrente e reserva: { ag, id, tent }
  const ag = (await um(db, `select xml_agendar_periodo('${A}', null, date_trunc('month', now())::date, date_trunc('month', now())::date, now(), 'sefaz', 'x',
    (select jsonb_agg(jsonb_build_object('id', id, 'tipos', $1::text[])) from xml_empresas), null) r`, [tipos])).r[0];
  await db.query("update xml_agendamentos set criado_em = now() - interval '31 minutes' where id=$1", [ag]);
  const r = await um(db, "select id, tentativa_id from xml_atf_reservar_lote('r', '', 15)");
  return { ag, id: r?.id, tent: r?.tentativa_id };
}
const arq = (nome, md5 = M1, servico = "nfe_saida") => ({ servico, caminho: `portal/e/${nome}`, md5, tamanho: 10 });
const registrar = async (db, c, arqs, campos = {}) => (await um(db, "select xml_entrega_registrar($1,$2,$3,$4) r",
  [c.id, c.tent, { status: "concluido", mensagem: "Coleta concluída.", qtd_xml: 1, detalhes: OK, ...campos }, JSON.stringify(arqs)])).r;
const confirmar = async (db, c, a, md5 = a.md5) => (await um(db, "select xml_entrega_confirmar($1,$2,$3,$4) r", [c.id, c.tent, a.caminho, md5])).r;
const anotar = async (db, c, m, caminho = null) => (await um(db, "select xml_entrega_anotar($1,$2,$3,$4) r", [c.id, c.tent, m, caminho])).r;
const autorizar = async (db, c) => (await um(db, "select xml_entrega_autorizar($1,$2) r", [c.id, c.tent])).r;
const motivo = async (db, c) => (await um(db, "select xml_tarefa_motivo_recusa($1,$2) r", [c.id, c.tent])).r;
const tarefa = (db, c) => um(db, "select * from xml_tarefas where id=$1", [c.id]);
const entrega = (db, a) => um(db, "select * from xml_entregas where caminho=$1 and md5=$2", [a.caminho, a.md5]);
const caso = (nome, f) => test(nome, async () => { const db = await banco(); try { await f(db); } finally { await db.close(); } });

test("o schema.sql contém a migração e ela pode ser reaplicada", async () => {
  assert.ok(schema.includes(migracao));
  const db = await banco();
  try { await db.exec(migracao); } finally { await db.close(); }
});

caso("conflito não prende a pasta: a coleta nova substitui e a tarefa antiga termina como substituída, sem nova coleta", async (db) => {
  const velha = await coletar(db);
  await registrar(db, velha, [arq("n.xml", M1)]);
  assert.equal(await confirmar(db, velha, arq("n.xml", M1), "9".repeat(32)), false);
  assert.deepEqual([(await entrega(db, arq("n.xml"))).estado, (await entrega(db, arq("n.xml"))).md5_observado], ["conflito", "9".repeat(32)]);
  const nova = await coletar(db);
  assert.ok(nova.id, "a coleta nova foi reservada mesmo com o conflito aberto");
  assert.equal(await registrar(db, nova, [arq("n.xml", M2)]), true);
  assert.deepEqual([(await entrega(db, arq("n.xml", M1))).estado, (await entrega(db, arq("n.xml", M1))).motivo], ["cancelada", "substituida"]);
  assert.equal(await confirmar(db, velha, arq("n.xml", M1)), false, "o substituído não é dado como entregue");
  const t = await tarefa(db, velha);
  assert.deepEqual([t.status, t.detalhes.nfe_saida.situacao], ["erro", "superado"]);
  assert.deepEqual((await um(db, "select xml_tipos_com_erro($1,$2,$3) r", [t.status, t.tipos, t.detalhes])).r, [], "não pede nova consulta ao ATF");
  assert.equal(await confirmar(db, nova, arq("n.xml", M2)), true);
  assert.equal((await tarefa(db, nova)).status, "concluido");
});

caso("conflito resolvido no Drive: a conferência seguinte confirma", async (db) => {
  const c = await coletar(db);
  await registrar(db, c, [arq("n.xml")]);
  await confirmar(db, c, arq("n.xml"), "");
  assert.equal((await entrega(db, arq("n.xml"))).estado, "conflito");
  assert.equal(await confirmar(db, c, arq("n.xml")), true);
  const e = await entrega(db, arq("n.xml"));
  assert.ok(e.confirmada_em); assert.equal(e.md5_observado, null);
  assert.equal((await tarefa(db, c)).status, "concluido");
});

caso("arquivo local alterado fica em conflito com aviso, nunca entregue; os outros serviços aparecem prontos", async (db) => {
  const c = await coletar(db, ["nfe_saida", "nfe_entrada"]);
  const detalhes = { ...OK, nfe_entrada: { situacao: "concluido", arquivos: 1 } };
  await registrar(db, c, [arq("s.xml"), arq("e.xml", M1, "nfe_entrada")], { detalhes });
  let t = await tarefa(db, c);
  assert.deepEqual([t.detalhes.nfe_saida.situacao, t.detalhes.nfe_entrada.situacao, t.concluido_em], ["aguardando_drive", "aguardando_drive", null]);
  await anotar(db, c, "arquivo alterado", "portal/e/s.xml");
  await confirmar(db, c, arq("e.xml"));
  t = await tarefa(db, c);
  assert.equal(t.status, "entregando");
  assert.deepEqual([t.detalhes.nfe_saida.mensagem, t.detalhes.nfe_entrada.situacao], ["arquivo alterado", "concluido"]);
  assert.equal((await entrega(db, arq("s.xml"))).motivo, "arquivo_local_indisponivel");
});

caso("resultado parcial da coleta: a entrega concluída não transforma o erro em sucesso", async (db) => {
  const c = await coletar(db, ["nfe_saida", "nfe_entrada"]);
  const detalhes = { ...OK, nfe_entrada: { situacao: "erro", mensagem: "ATF fora" } };
  await registrar(db, c, [arq("s.xml")], { status: "erro", mensagem: "NF-e de entrada: ATF fora", detalhes });
  await confirmar(db, c, arq("s.xml"));
  const t = await tarefa(db, c);
  assert.deepEqual([t.status, t.mensagem, t.detalhes], ["erro", "NF-e de entrada: ATF fora", detalhes]);
});

caso("sem arquivo a enviar, a tarefa termina no registro", async (db) => {
  const c = await coletar(db);
  assert.equal(await registrar(db, c, []), true);
  assert.equal((await tarefa(db, c)).status, "concluido");
});

caso("resposta da última confirmação perdida: repetir devolve true e o motivo é 'entregue'", async (db) => {
  const c = await coletar(db);
  await registrar(db, c, [arq("n.xml")]);
  await confirmar(db, c, arq("n.xml"));
  const antes = await tarefa(db, c);
  assert.equal(await confirmar(db, c, arq("n.xml")), true);
  assert.equal(await registrar(db, c, [arq("n.xml")]), true);
  assert.equal(await autorizar(db, c), false);
  assert.equal(await motivo(db, c), "entregue");
  assert.deepEqual(await tarefa(db, c), antes);
});

caso("a confirmação do Drive vale 1 hora: depois disso, uma coleta nova confere o arquivo de novo", async (db) => {
  const c = await coletar(db);
  await registrar(db, c, [arq("n.xml")]); await confirmar(db, c, arq("n.xml"));
  await db.query("update xml_entregas set confirmada_em = now() - interval '61 minutes'");
  // a tarefa terminou junto com a confirmação; a janela do pedido concluído conta do término (PO-78-29)
  await db.query("update xml_tarefas set concluido_em = now() - interval '61 minutes' where agendamento_id = $1", [c.ag]);
  const d = await coletar(db);
  await registrar(db, d, [arq("n.xml")]);
  assert.equal((await entrega(db, arq("n.xml"))).estado, "pendente");
  assert.equal((await tarefa(db, d)).status, "entregando");
  await confirmar(db, d, arq("n.xml"));
  assert.equal((await tarefa(db, d)).status, "concluido");
});

caso("suspenso: nada é registrado, autorizado nem confirmado; liberado, conclui", async (db) => {
  const c = await coletar(db);
  await registrar(db, c, [arq("n.xml")]);
  await db.query("update organizacoes set ativo=false where id=$1", [A]);
  assert.deepEqual([await autorizar(db, c), await confirmar(db, c, arq("n.xml")), await anotar(db, c, "x"), await motivo(db, c)], [false, false, false, "escritorio_inativo"]);
  assert.equal((await entrega(db, arq("n.xml"))).estado, "pendente");
  await db.query("update organizacoes set ativo=true where id=$1", [A]);
  assert.equal(await autorizar(db, c), true);
  assert.equal(await motivo(db, c), null);
  assert.equal(await confirmar(db, c, arq("n.xml")), true);
  assert.equal((await tarefa(db, c)).status, "concluido");
});

caso("registro gravado, resposta perdida e escritório suspenso em seguida: repetir devolve true e a entrega segue após a liberação", async (db) => {
  const c = await coletar(db);
  await registrar(db, c, [arq("n.xml")]);
  await db.query("update organizacoes set ativo=false where id=$1", [A]);
  assert.equal(await registrar(db, c, [arq("n.xml")]), true);
  assert.equal(await autorizar(db, c), false, "o registro repetido não autoriza envio");
  await db.query("update organizacoes set ativo=true where id=$1", [A]);
  assert.equal(await autorizar(db, c), true);
});

caso("suspenso antes do primeiro registro: recusado, sem criar entrega", async (db) => {
  const c = await coletar(db);
  await db.query("update organizacoes set ativo=false where id=$1", [A]);
  assert.equal(await registrar(db, c, [arq("n.xml")]), false);
  assert.equal(await entrega(db, arq("n.xml")), undefined);
});

caso("empresa apagada e recriada com a mesma inscrição: a coleta nova espera a entrega da mesma pasta", async (db) => {
  const c = await coletar(db);
  await registrar(db, c, [arq("n.xml")]);
  await db.query("delete from xml_empresas");
  await db.exec(`insert into xml_empresas(org_id,ie,cnpj,nome,acesso_id,tipos)
    select '${A}','160100001','11222333000181','Emp 1',id,array['nfe_saida'] from xml_acessos`);
  assert.equal((await coletar(db)).id, undefined);
  await confirmar(db, c, arq("n.xml"));
  assert.ok((await um(db, "select id from xml_atf_reservar_lote('r', '', 15)"))?.id);
});

caso("pedido apagado: a entrega que ninguém mais exige não fica pendente", async (db) => {
  const c = await coletar(db);
  await registrar(db, c, [arq("n.xml")]);
  await db.query("delete from xml_agendamentos where id=$1", [c.ag]);
  const e = await entrega(db, arq("n.xml"));
  assert.deepEqual([e.estado, e.motivo], ["cancelada", "sem_tarefa"]);
});

caso("pedido igual durante a entrega continua barrado nos 30 minutos", async (db) => {
  const c = await coletar(db);
  await registrar(db, c, [arq("n.xml")]);
  await db.query("update xml_agendamentos set criado_em = now()");
  await assert.rejects(coletar(db), /Pedido repetido/);
});

caso("permissões: cada escritório lê só as suas; ninguém escreve direto; cancelar não alcança outro escritório", async (db) => {
  const c = await coletar(db);
  await registrar(db, c, [arq("n.xml")]);
  await db.exec("grant usage on schema public to authenticated, service_role; grant select on public.perfis, public.organizacoes to authenticated;");
  const como = async (papel, uid, sql, p = []) => {
    await db.query("select set_config('t.uid', $1, false)", [uid]);
    await db.exec(`set role ${papel}`);
    try { return (await db.query(sql, p)).rows; } finally { await db.exec("reset role"); }
  };
  const conta = "select (select count(*) from xml_entregas)::int + (select count(*) from xml_entrega_tarefas)::int n";
  assert.equal((await como("authenticated", UA, conta))[0].n, 2);
  assert.equal((await como("authenticated", UB, conta))[0].n, 0);
  for (const papel of ["authenticated", "service_role"])
    await assert.rejects(como(papel, UA, "update xml_entregas set estado='confirmada', confirmada_em=now()"), /permission denied/);
  await assert.rejects(como("authenticated", UA, "select xml_entrega_confirmar($1,$2,'portal/e/n.xml',$3)", [c.id, c.tent, M1]), /permission denied/);
  await assert.rejects(como("service_role", "", "select xml_entrega_fechar($1)", [c.id]), /permission denied/);
  assert.equal((await como("authenticated", UB, "select xml_cancelar_agendamento($1) n", [c.ag]))[0].n, 0);
  assert.equal((await tarefa(db, c)).status, "entregando");
  assert.equal((await como("authenticated", UA, "select xml_cancelar_agendamento($1) n", [c.ag]))[0].n, 1);
  assert.equal(await motivo(db, c), "cancelada");
});

caso("faturamento MEI da NFS-e: gravado em 'entregando' com a hora da consulta, sem regravar na entrega", async (db) => {
  await db.exec(`insert into xml_nfse_empresas(org_id,cnpj,nome,tipos) values('${A}','11222333000181','Emp N',array['nfse_emitidas'])`);
  const ag = (await um(db, `select xml_agendar_periodo('${A}', null, date_trunc('month', now())::date, date_trunc('month', now())::date, now(), 'nfse', 'x',
    (select jsonb_agg(jsonb_build_object('id', id, 'tipos', array['nfse_emitidas'])) from xml_nfse_empresas), null) r`)).r[0];
  const mes = (await um(db, "select date_trunc('month', now())::date::text d")).d;
  const det = { mei_nfse: { meses: [{ competencia: mes, valor: 10, quantidade: 1 }] } };
  await db.query("update xml_tarefas set status='entregando', detalhes=$2 where agendamento_id=$1", [ag, det]);
  const antes = await um(db, "select valor, consultado_em from xml_mei_nfse_meses");
  assert.equal(Number(antes.valor), 10);
  await db.query("update xml_tarefas set status='concluido', concluido_em=now() + interval '3 hours' where agendamento_id=$1", [ag]);
  assert.deepEqual(await um(db, "select valor, consultado_em from xml_mei_nfse_meses"), antes);
});
