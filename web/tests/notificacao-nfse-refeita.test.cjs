// PO-78-39 e 40: a NFS-e de um mês já entregue mudou. O escritório vê no sino, mesmo que o pedido tenha sido de outro mês.
// E o arquivo que alguém alterou no Drive, que o robô não troca, aparece só para a LotiVisse.
const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const Module = require('node:module');
const ts = require('typescript');

const raiz = path.join(__dirname, '..');
for (const ext of ['.ts', '.tsx']) {
  require.extensions[ext] = (m, file) => m._compile(ts.transpileModule(fs.readFileSync(file, 'utf8'), {
    compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022, jsx: ts.JsxEmit.ReactJSX, esModuleInterop: true },
  }).outputText, file);
}
const falsos = {
  'server-only': {},
  '@/lib/mei-sugestoes': { carregarLembretesCadastroMei: async () => [] },
  '@/lib/mei-dados': { carregarMeis: async () => ({ erros: [], meis: [] }) },
};
const carregar = Module._load;
Module._load = function (pedido, pai, ...resto) {
  const deProjeto = pai?.filename?.startsWith(path.join(raiz, 'lib'));
  if (deProjeto && pedido in falsos) return falsos[pedido];
  return carregar.call(this, deProjeto && pedido.startsWith('@/') ? path.join(raiz, pedido.slice(2)) : pedido, pai, ...resto);
};
const { carregarNotificacoes } = require('../lib/notificacoes.ts');

const cadeia = (data) => {
  const q = new Proxy({}, { get: (_, nome) => (nome === 'then' ? (ok, erro) => Promise.resolve({ data, error: null }).then(ok, erro) : () => q) });
  return q;
};
const cliente = (tabelas) => ({ rpc: () => cadeia([]), from: (t) => cadeia(tabelas[t] ?? []) });
const dias = (n) => new Date(Date.now() - n * 86_400_000).toISOString();
const tarefa = (meses, resto = {}) => ({ id: 't1', org_id: 'o', agendamento_id: 'ag', ie: '11222333000181', nome: 'Prestadora', status: 'sem_notas', mensagem: '',
  tipos: ['nfse_emitidas'], criado_em: dias(1), concluido_em: dias(1),
  detalhes: { nfse_emitidas: { situacao: 'sem_movimento', mensagem: 'x', sem_notas: true }, nfse_refeitos: { meses } }, ...resto });
const refeitas = async (...tarefas) => (await carregarNotificacoes(cliente({ xml_tarefas: tarefas }), false)).filter((n) => n.id.startsWith('nfse-refeita:'));

test('diz qual mês mudou, quantas notas e onde conferir', async () => {
  const [n, ...resto] = await refeitas(tarefa([{ competencia: '2026-09', sairam: 1, entraram: 2 }]));
  assert.equal(resto.length, 0);
  assert.equal(n.titulo, 'NFS-e já entregue mudou em Prestadora');
  assert.equal(n.texto, '09/2026: saiu 1 nota e entraram 2 notas. Se você já importou, abra o Aviso do Sistema.txt na pasta do mês e confira.');
  assert.equal(n.link, '/painel/agendamentos/ag');
  assert.equal(n.gravidade, 'erro');
});

test('na entrega por empresa a pasta tem dois avisos: o sino diz qual abrir', async () => {
  const t = tarefa([{ competencia: '2026-09', sairam: 1, entraram: 0 }]);
  t.detalhes.nfse_refeitos.aviso = 'Aviso do Sistema - NFS-e.txt';
  assert.match((await refeitas(t))[0].texto, /abra o Aviso do Sistema - NFS-e\.txt na pasta do mês e confira\.$/);
});

test('vários meses em um aviso só, sem lista sem fim', async () => {
  const mes = (m, sairam = 1) => ({ competencia: `2026-0${m}`, sairam, entraram: 0 });
  const [dois] = await refeitas(tarefa([mes(1), mes(2, 0)]));
  assert.equal(dois.texto, '01/2026: saiu 1 nota. 02/2026: sem nota a mais nem a menos. Se você já importou, abra o Aviso do Sistema.txt na pasta de cada mês e confira.');
  const [muitos] = await refeitas(tarefa([1, 2, 3, 4, 5].map((m) => mes(m))));
  assert.match(muitos.texto, /^01\/2026: .* 03\/2026: saiu 1 nota\. E mais 2 meses, listados no pedido\. /);
});

test('some depois de 30 dias, e dado inesperado não derruba o sino', async () => {
  const mes = [{ competencia: '2026-09', sairam: 1, entraram: 0 }];
  assert.equal((await refeitas(tarefa(mes, { criado_em: dias(31), concluido_em: dias(31) }))).length, 0);
  assert.equal((await refeitas(tarefa(mes, { status: 'cancelado' }))).length, 0);
  for (const meses of [null, {}, [], [{ competencia: 'x', sairam: 1 }], [{ competencia: '2026-09', sairam: '1', entraram: null }]]) {
    assert.equal((await refeitas(tarefa(meses))).length, 0);
  }
});

test('mês que o robô não pôde refazer: só a LotiVisse vê, e some quando um pedido mais novo confere tudo', async () => {
  const t = (id, meses) => tarefa([], { id, detalhes: { mei_nfse: { meses: [] }, ...(meses && { nfse_nao_refeitos: { meses } }) } });
  const ver = async (tarefas, admin = true) => (await carregarNotificacoes(cliente({ xml_tarefas: tarefas }), admin)).filter((n) => n.id.startsWith('nfse-nao-refeita:'));
  const [n, ...resto] = await ver([t('2', ['2026-08', '2026-09']), t('1', ['2026-08'])]);
  assert.equal(resto.length, 0);
  assert.match(n.texto, /^08\/2026, 09\/2026: .* Só o administrador vê este aviso\.$/);
  assert.equal((await ver([t('2', ['2026-09'])], false)).length, 0);
  assert.equal((await ver([t('2'), t('1', ['2026-09'])])).length, 0);
  const semConferir = tarefa([], { id: '3', status: 'fora_do_ar', detalhes: {} });
  assert.equal((await ver([semConferir, t('1', ['2026-09'])])).length, 1, 'pedido que não chegou a conferir não apaga o aviso');
});

test('arquivo que o robô não pôde trocar no Drive: só a LotiVisse vê, com quantidade, data e lugar', async () => {
  const robo = { id: 'vps', ultimo_sinal: new Date().toISOString(),
    info: { drive_recusados: { quantidade: 2, desde: '2026-12-27T12:00:00+00:00', exemplos: ['org_1--Escritório/cnpj_1--Loja/092026/NFS-e Emitidas 092026.xml'] } } };
  const ver = async (info, admin) => (await carregarNotificacoes(cliente({ xml_robos: [{ ...robo, info }] }), admin)).filter((n) => n.id.startsWith('drive-recusados:'));
  const [n] = await ver(robo.info, true);
  assert.equal(n.titulo, '2 arquivos não foram atualizados no Drive');
  assert.match(n.texto, /versão que o robô não reconhece.*NFS-e Emitidas 092026\.xml.*Só o administrador vê este aviso\.$/);
  assert.equal((await ver(robo.info, false)).length, 0);
  assert.equal((await ver({}, true)).length, 0);
  assert.equal((await ver({ drive_recusados: { quantidade: 'x' } }, true)).length, 0);
});
