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
