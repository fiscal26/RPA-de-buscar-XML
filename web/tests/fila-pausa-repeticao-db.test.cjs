// Spec 02, D3 a D5: o que os oráculos do revisor B não cobrem. Dados fictícios, PGlite.
const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { PGlite } = require('@electric-sql/pglite');
const { pgcrypto } = require('@electric-sql/pglite/contrib/pgcrypto');
const schema = fs.readFileSync(path.join(__dirname, '../supabase/schema.sql'), 'utf8');
const migracao = fs.readFileSync(path.join(__dirname, '../supabase/migrations/20261224100000_fila_pausa_repeticao.sql'), 'utf8');
const A = '00000000-0000-4000-8000-0000000000a1', B = '00000000-0000-4000-8000-0000000000b1', U = '00000000-0000-4000-8000-00000000aa01';
const mes = (n) => { const h = new Date(); return new Date(Date.UTC(h.getUTCFullYear(), h.getUTCMonth() - n, 1)).toISOString().slice(0, 10); };

async function banco() {
  const db = new PGlite({ extensions: { pgcrypto } });
  await db.exec(`create schema auth; create table auth.users(id uuid primary key); create role anon; create role authenticated; create role service_role bypassrls;
    create function auth.uid() returns uuid language sql stable as $$select nullif(current_setting('test.uid', true), '')::uuid$$;
    grant usage on schema auth to authenticated; grant execute on function auth.uid() to authenticated;`);
  await db.exec(schema);
  await db.exec(`insert into organizacoes(id,nome) values('${A}','A'),('${B}','B'); insert into auth.users values('${U}');
    insert into perfis(id,org_id,nome,email,papel,ativo) values('${U}','${A}','G','g@ficticio.test','gestor',true);
    insert into xml_acessos(org_id,login,senha_cifrada) values('${A}','la','v1:x'),('${B}','lb','v1:x');
    insert into xml_empresas(org_id,ie,cnpj,nome,acesso_id,tipos) select c.org_id, case when c.org_id='${A}' then '16010000' else '16020000' end||i, '1122233300018'||i, 'E'||i, c.id, array['nfe_saida']
      from xml_acessos c, generate_series(1,3) i; select set_config('test.uid','${U}',false);`);
  const q = async (s, p) => (await db.query(s, p)).rows;
  const agendar = async (n, { org = A, nomes = ['E1', 'E2', 'E3'], tipos = ['nfe_saida'], confirma = false, atuais = null, acao = null, quando = null } = {}) => {
    const e = await q('select id from xml_empresas where org_id=$1 and nome=any($2) order by nome', [org, nomes]);
    return (await q(`select xml_agendar_pedido($1,null,$2,$2,$3::timestamptz,'sefaz','x',$4::jsonb,null,$5,$6::uuid[],$7) r`,
      [org, mes(n), quando, JSON.stringify(e.map((x) => ({ id: x.id, tipos }))), confirma, atuais, acao]))[0].r[0];
  };
  const reservar = (max = 15) => q("select id,tentativa_id from xml_atf_reservar_lote('r','',$1)", [max]);
  const andamento = (t, detalhes) => q('select xml_atualizar_tarefa_reservada($1,$2,$3::jsonb) r', [t.id, t.tentativa_id, JSON.stringify({ detalhes })]);
  const situacoes = async (ag) => (await q('select status from xml_tarefas where agendamento_id=$1 order by nome', [ag])).map((x) => x.status);
  return { db, q, agendar, reservar, andamento, situacoes };
}
const comBanco = (nome, fn) => test(nome, async () => { const b = await banco(); try { await fn(b); } finally { await b.db.close(); } });

comBanco('pausar ou cancelar o atual e pedir o novo valem juntos ou não valem', async ({ q, agendar, situacoes }) => {
  const atual = await agendar(1);
  await assert.rejects(agendar(1, { atuais: [atual], acao: 'pausar' }), /Pedido repetido/);
  assert.equal((await q('select pausado_em from xml_agendamentos where id=$1', [atual]))[0].pausado_em, null, 'recusado o novo, o atual não fica pausado');
  await assert.rejects(agendar(1, { atuais: [atual], acao: 'apagar' }), /Ação inválida/);
  const novo = await agendar(1, { atuais: [atual], acao: 'cancelar' });
  assert.deepEqual(await situacoes(atual), ['cancelado', 'cancelado', 'cancelado']);
  assert.deepEqual(await situacoes(novo), ['pendente', 'pendente', 'pendente']);
  const outro = await agendar(0, { atuais: [novo], acao: 'pausar' });
  assert.ok((await q('select pausado_em from xml_agendamentos where id=$1', [novo]))[0].pausado_em && outro);
});

comBanco('o pedido de um escritório não pausa nem cancela o de outro', async ({ q, agendar, situacoes }) => {
  const deB = await agendar(1, { org: B });
  await agendar(1, { atuais: [deB], acao: 'cancelar' });
  await agendar(0, { atuais: [deB], acao: 'pausar' });
  assert.deepEqual(await situacoes(deB), ['pendente', 'pendente', 'pendente']);
  assert.equal((await q('select pausado_em from xml_agendamentos where id=$1', [deB]))[0].pausado_em, null);
});

comBanco('a pausa não se engana com o andamento de uma tentativa anterior', async ({ q, agendar, reservar, andamento, situacoes }) => {
  const ag = await agendar(1);
  const [t] = await reservar(1);
  await andamento(t, { nfe_saida: { situacao: 'andamento', mensagem: 'consultando no ATF' } });
  await q("update xml_tarefas set reserva_ate=now()-interval '1 minute' where id=$1", [t.id]); // robô caiu
  await reservar(1); // tentativa nova, ainda sem consulta
  await q('select xml_pausar_agendamento($1,true)', [ag]);
  assert.deepEqual(await situacoes(ag), ['pendente', 'pendente', 'pendente']);
});

comBanco('cancelar em coleta guarda a parada até o robô confirmar; só a tentativa cancelada confirma', async ({ q, agendar, reservar }) => {
  const ag = await agendar(1);
  const ts = await reservar();
  await q('select xml_cancelar_agendamento($1)', [ag]);
  const parada = async () => (await q('select parada_tentativa p, parada_ate > now() v from xml_tarefas where id=$1', [ts[0].id]))[0];
  assert.deepEqual(await parada(), { p: ts[0].tentativa_id, v: true });
  assert.equal((await q('select xml_tarefa_confirmar_parada($1,$2) r', [ts[0].id, ts[1].tentativa_id]))[0].r, false);
  assert.equal((await q('select xml_tarefa_confirmar_parada($1,$2) r', [ts[0].id, ts[0].tentativa_id]))[0].r, true);
  assert.equal((await parada()).p, null);
});

comBanco('caixa ocupada: volta à fila por 10 minutos, solta a vaga do escritório e desiste depois de 2 horas', async ({ q, agendar, reservar }) => {
  await agendar(1, { nomes: ['E1'] });
  const [t] = await reservar();
  const adiar = async (x) => (await q("select xml_tarefa_adiar($1,$2,'caixa em uso') r", [x.id, x.tentativa_id]))[0].r;
  assert.equal(await adiar({ ...t, tentativa_id: A }), false, 'só a tentativa vigente');
  assert.equal(await adiar(t), true);
  assert.deepEqual(await reservar(), [], 'espera os 10 minutos');
  await agendar(0, { nomes: ['E2'] });
  assert.equal((await reservar()).length, 1, 'o escritório segue com outro pedido');
  await q("update xml_tarefas set status='concluido', tentativa_id=null, reserva_ate=null where status='processando'");
  await q("update xml_tarefas set tentar_novamente_em=now(), adiada_desde=now()-interval '121 minutes' where id=$1", [t.id]);
  const [de_novo] = await reservar();
  assert.equal(de_novo.id, t.id);
  assert.equal(await adiar(de_novo), false);
});

comBanco('pedidos atuais: conta o que falta e deixa de fora o pausado, o futuro, o terminado e o de outro escritório', async ({ db, q, agendar, reservar }) => {
  const primeiro = await agendar(1);
  await falhar(q, (await reservar(1))[0], 'concluido', { nfe_saida: { situacao: 'concluido' } });
  await q('select xml_pausar_agendamento($1,true)', [await agendar(2)]);
  await agendar(3, { quando: new Date(Date.now() + 3600e3).toISOString() });
  await agendar(1, { org: B });
  await db.exec('grant select on xml_agendamentos, xml_tarefas to authenticated; set role authenticated'); // permissão padrão do Supabase
  try {
    const atuais = async (org) => (await q('select xml_pedidos_atuais($1) r', [org]))[0].r;
    assert.deepEqual(await atuais(A), [{ id: primeiro, competencia: mes(1), origem: 'sefaz', faltam: 2 }]);
    assert.deepEqual(await atuais(B), [], 'a RLS esconde o outro escritório');
  } finally { await db.exec('reset role'); }
});

const erro = (motivo) => ({ nfe_saida: { situacao: 'erro', mensagem: 'x', ...(motivo ? { motivo } : {}) } });
const falhar = async (q, t, status, detalhes) => q('select xml_atualizar_tarefa_reservada($1,$2,$3::jsonb)', [t.id, t.tentativa_id, JSON.stringify({ status, detalhes })]);

comBanco('repetição automática deixa de fora o que depende de alguém; "Repetir agora" inclui tudo', async ({ q, agendar, reservar }) => {
  const ag = await agendar(1);
  const ts = await reservar();
  await falhar(q, ts[0], 'erro', erro());
  await falhar(q, ts[1], 'senha_invalida', erro());
  await falhar(q, ts[2], 'erro', erro('sem_acesso'));
  const [auto] = await q('select id,total from xml_agendamentos where reprocessamento_de=$1', [ag]);
  assert.equal(auto.total, 1);
  await q('select xml_reprocessar_erros_sefaz($1)', [ag]);
  assert.deepEqual(await q('select id,total,executar_em<=now() ja from xml_agendamentos where reprocessamento_de=$1', [ag]), [{ id: auto.id, total: 3, ja: true }]);
  assert.equal((await q("select count(*)::int n from xml_tarefas where agendamento_id=$1 and status='pendente'", [auto.id]))[0].n, 3);
  await reservar();
  await q('select xml_reprocessar_erros_sefaz($1)', [ag]);
  assert.equal((await q("select count(*)::int n from xml_tarefas where agendamento_id=$1 and status='processando'", [auto.id]))[0].n, 3, 'iniciada, não é refeita');
});

comBanco('repetição automática cancelada pode ser pedida de novo pela pessoa', async ({ q, agendar, reservar, situacoes }) => {
  const ag = await agendar(1, { nomes: ['E1'] });
  await falhar(q, (await reservar())[0], 'erro', erro());
  const [auto] = await q('select id from xml_agendamentos where reprocessamento_de=$1', [ag]);
  await q('select xml_cancelar_agendamento($1)', [auto.id]);
  assert.deepEqual(await situacoes(auto.id), ['cancelado']);
  await q('select xml_reprocessar_erros_sefaz($1)', [ag]);
  assert.deepEqual(await situacoes(auto.id), ['pendente']);
});

comBanco('pedido novo que cobre a repetição automática a substitui; se for para depois das 22h, as duas ficam', async ({ q, agendar, reservar, situacoes }) => {
  const ag = await agendar(1, { nomes: ['E1'] });
  await falhar(q, (await reservar())[0], 'erro', erro());
  const [auto] = await q('select id from xml_agendamentos where reprocessamento_de=$1', [ag]);
  await agendar(1, { nomes: ['E1', 'E2'], quando: '2099-01-01T00:00:00Z' }).catch((e) => assert.match(e.message, /repetido/));
  assert.deepEqual(await situacoes(auto.id), ['pendente'], 'recusado ou futuro, a automática fica');
  await q("update xml_agendamentos set criado_em=now()-interval '31 minutes'");
  await agendar(1, { nomes: ['E1', 'E2'] });
  assert.deepEqual(await situacoes(auto.id), ['cancelado']);
});

comBanco('cancelar o resto de um pedido que já tinha erros não agenda repetição', async ({ q, agendar, reservar }) => {
  const ag = await agendar(1);
  await falhar(q, (await reservar(1))[0], 'erro', erro());
  await q('select xml_cancelar_agendamento($1)', [ag]);
  assert.deepEqual(await q('select id from xml_agendamentos where reprocessamento_de=$1', [ag]), []);
});

comBanco('pedido concluído: a recusa informa o término; pausa e funções internas não são públicas; reaplicar a migração não muda nada', async ({ db, q, agendar, reservar }) => {
  await agendar(1, { nomes: ['E1'] });
  await falhar(q, (await reservar())[0], 'concluido', { nfe_saida: { situacao: 'concluido', arquivos: 1 } });
  await assert.rejects(agendar(1, { nomes: ['E1'] }), (e) => e.code === 'PT409' && !Number.isNaN(Date.parse(e.detail)));
  assert.ok(await agendar(1, { nomes: ['E1'], confirma: true }));
  const antes = await q('select id,repete_erros,pausado_em from xml_agendamentos order by id');
  await db.exec(migracao);
  assert.deepEqual(await q('select id,repete_erros,pausado_em from xml_agendamentos order by id'), antes);
  for (const [f, papel, pode] of [['xml_pedido_pausar(uuid,uuid)', 'authenticated', false], ['xml_pedido_cancelar(uuid,uuid)', 'authenticated', false],
    ['xml_tarefa_adiar(uuid,uuid,text)', 'authenticated', false], ['xml_tarefa_confirmar_parada(uuid,uuid)', 'anon', false],
    ['xml_pausar_agendamento(uuid,boolean)', 'authenticated', true], ['xml_pausar_agendamento(uuid,boolean)', 'anon', false],
    ['xml_criar_reprocessamento_sefaz(uuid,boolean)', 'authenticated', false]]) {
    assert.equal((await q("select has_function_privilege($1,'public.'||$2,'execute') p", [papel, f]))[0].p, pode, `${papel} ${f}`);
  }
});

// ------------------------------------------------------------ achados do revisor C na rodada 5
const OK = { nfe_saida: { situacao: 'concluido', arquivos: 1 } };
const daqui = (min) => new Date(Date.now() + min * 60e3).toISOString();
const envelhecer = (q, min) => q(`update xml_agendamentos set criado_em=criado_em-make_interval(mins => $1)`, [min]);
const automatica = async (q, ag) => (await q('select id from xml_agendamentos where reprocessamento_de=$1', [ag]))[0].id;
const nomes = async (q, ag, status) => (await q('select nome from xml_tarefas where agendamento_id=$1 and status=$2 order by nome', [ag, status])).map((x) => x.nome);
/** Um pedido em que todas as empresas falharam: a automática fica para as 22h. */
const comErros = async ({ q, agendar, reservar }, opcoes) => {
  const ag = await agendar(1, opcoes);
  for (const t of await reservar()) await falhar(q, t, 'erro', erro());
  return { ag, auto: await automatica(q, ag) };
};

comBanco('P2-1: pedido marcado para depois da repetição automática é criado na data pedida, e a automática continua', async (b) => {
  const { auto } = await comErros(b, { nomes: ['E1'] });
  const quando = daqui(10 * 1440);
  const novo = await b.agendar(1, { nomes: ['E1'], quando });
  assert.notEqual(novo, auto);
  assert.equal(new Date((await b.q('select executar_em e from xml_agendamentos where id=$1', [novo]))[0].e).toISOString(), quando);
  assert.deepEqual(await b.situacoes(auto), ['pendente']);
});

comBanco('P2-2 e P3-5: pedido que cobre parte da automática é aceito na hora e tira dela só o que ele vai coletar', async (b) => {
  const { auto } = await comErros(b);
  const novo = await b.agendar(1, { nomes: ['E1'] });
  assert.notEqual(novo, auto);
  assert.deepEqual([await nomes(b.q, auto, 'cancelado'), await nomes(b.q, auto, 'pendente')], [['E1'], ['E2', 'E3']]);
  assert.equal((await b.q('select total from xml_agendamentos where id=$1', [auto]))[0].total, 2, 'a lista conta só as que restam');
  assert.equal((await b.reservar()).length, 1, 'só a empresa pedida sai agora');
});

comBanco('P2-2 por serviço: sai da automática só o serviço pedido, inclusive o CT-e, que ela guarda em dois', async (b) => {
  const ag = await b.agendar(1, { nomes: ['E1'], tipos: ['nfe_saida', 'cte'] });
  const [t] = await b.reservar();
  await falhar(b.q, t, 'erro', { nfe_saida: { situacao: 'erro' }, cte_rem: { situacao: 'erro' }, cte_dest: { situacao: 'erro' } });
  const auto = await automatica(b.q, ag);
  await b.agendar(1, { nomes: ['E1'], tipos: ['cte'] });
  assert.deepEqual(await b.q('select tipos, status from xml_tarefas where agendamento_id=$1', [auto]), [{ tipos: ['nfe_saida'], status: 'pendente' }]);
});

comBanco('P2-3: automática antecipada conta como pedido de agora; repetir em seguida é recusado', async (b) => {
  const { auto } = await comErros(b, { nomes: ['E1'] });
  await envelhecer(b.q, 45);
  assert.equal(await b.agendar(1, { nomes: ['E1'] }), auto, 'pedido igual: a própria automática, agora');
  await assert.rejects(b.agendar(1, { nomes: ['E1'] }), /Pedido repetido/);
});

comBanco('P2-3 pelo botão: "Reprocessar agora" também conta como pedido de agora', async (b) => {
  const { ag } = await comErros(b, { nomes: ['E1'] });
  await envelhecer(b.q, 45);
  await b.q('select xml_reprocessar_erros_sefaz($1)', [ag]);
  await assert.rejects(b.agendar(1, { nomes: ['E1'] }), /Pedido repetido/);
});

comBanco('F02-N1: "Reprocessar agora" deixa de fora a empresa que já está em outro pedido em andamento', async (b) => {
  const { ag, auto } = await comErros(b);
  await b.agendar(1, { nomes: ['E1'] });
  await b.q('select xml_reprocessar_erros_sefaz($1)', [ag]);
  assert.deepEqual(await nomes(b.q, auto, 'pendente'), ['E2', 'E3']);
  await b.q("update xml_tarefas set status='cancelado' where agendamento_id=$1", [auto]);
  await b.agendar(1, { nomes: ['E2', 'E3'] });
  await assert.rejects(b.q('select xml_reprocessar_erros_sefaz($1) r', [ag]), /Aguarde o término/, 'nada a repetir: a pessoa é avisada');
  assert.deepEqual(await nomes(b.q, auto, 'pendente'), []);
});

for (const [min, pede] of [[29, true], [31, false]]) comBanco(`P2-4 (PO-78-29): pedido demorado que terminou há ${min} minutos ${pede ? 'pede' : 'não pede'} confirmação`, async (b) => {
  await b.agendar(1, { nomes: ['E1'] });
  await falhar(b.q, (await b.reservar())[0], 'concluido', OK);
  await envelhecer(b.q, 90);
  await b.q('update xml_tarefas set concluido_em=now()-make_interval(mins => $1)', [min]);
  if (pede) await assert.rejects(b.agendar(1, { nomes: ['E1'] }), (e) => e.code === 'PT409');
  else assert.ok(await b.agendar(1, { nomes: ['E1'] }));
});

comBanco('P3-6: concluído com um serviço em erro não é "integralmente concluído": repetir não pede confirmação', async (b) => {
  const tipos = ['nfe_saida', 'nfe_entrada'];
  await b.agendar(1, { nomes: ['E1'], tipos });
  await falhar(b.q, (await b.reservar())[0], 'concluido', { ...OK, nfe_entrada: { situacao: 'erro' } });
  assert.ok(await b.agendar(1, { nomes: ['E1'], tipos }));
});

comBanco('P3-4: retomar recomeça a espera pela caixa do ATF', async (b) => {
  const ag = await b.agendar(1, { nomes: ['E1'] });
  const [t] = await b.reservar();
  await b.q("select xml_tarefa_adiar($1,$2,'caixa')", [t.id, t.tentativa_id]);
  await b.q('select xml_pausar_agendamento($1,true)', [ag]);
  await b.q("update xml_tarefas set adiada_desde=now()-interval '1 day', tentar_novamente_em=null");
  await b.q('select xml_pausar_agendamento($1,false)', [ag]);
  const [r] = await b.reservar();
  assert.equal((await b.q("select xml_tarefa_adiar($1,$2,'caixa') r", [r.id, r.tentativa_id]))[0].r, true);
});

comBanco('Cancelar o atual e pedir de novo igual à repetição automática dele: vira pedido novo, e a automática é cancelada junto', async (b) => {
  const { ag, auto } = await comErros(b, { nomes: ['E1'] });
  const novo = await b.agendar(1, { nomes: ['E1'], confirma: true, atuais: [ag], acao: 'cancelar' });
  assert.notEqual(novo, auto);
  assert.deepEqual([await b.situacoes(auto), await b.situacoes(novo)], [['cancelado'], ['pendente']]);
});

comBanco('Cancelar os atuais e pedir de novo o mesmo mês com MEI: o complemento NFS-e nasce de novo; recusado o pedido, nada muda', async ({ q, agendar }) => {
  const opcoes = { nomes: ['E1'], tipos: ['nfe_saida', 'mei'] };
  await agendar(1, opcoes);
  const atuais = (await q("select id from xml_agendamentos where org_id=$1 order by origem", [A])).map((x) => x.id);
  assert.equal(atuais.length, 2, 'o pedido e o complemento');
  const complementos = async () => (await q("select t.status from xml_tarefas t join xml_agendamentos g on g.id=t.agendamento_id where g.origem='nfse' order by t.status")).map((x) => x.status);
  await assert.rejects(agendar(1, { ...opcoes, atuais: [atuais[0]], acao: 'cancelar' }), /Pedido repetido/);
  assert.deepEqual(await complementos(), ['pendente']);
  await agendar(1, { ...opcoes, atuais, acao: 'cancelar' });
  assert.deepEqual(await complementos(), ['cancelado', 'pendente']);
});
