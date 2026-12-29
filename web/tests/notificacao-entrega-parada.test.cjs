// Spec 04, item 4 (E5): entrega parada aparece no sino. O escritório vê o que ele resolve; o que é da instalação inteira vai à LotiVisse em um
// aviso só, e o escritório fica sabendo que a entrega atrasou. Dados fictícios.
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


const ha = (min) => new Date(Date.now() - min * 60_000).toISOString();
/** Um banco de papel que obedece aos filtros usados pelo sino. */
const cliente = (tarefas, erro = null, robos = []) => ({ rpc: () => consulta([]), from: (t) => (t === 'xml_tarefas' ? consulta(tarefas, erro) : consulta(t === 'xml_robos' ? robos : [])) });
function consulta(linhas, erro = null) {
  let vale = linhas, daEntrega = false;
  const q = new Proxy({}, { get: (_, nome) => {
    if (nome === 'then') return (ok, falha) => Promise.resolve(daEntrega && erro ? { data: null, error: erro } : { data: vale, error: null }).then(ok, falha);
    return (campo, a, b) => {
      if (nome === 'eq') vale = vale.filter((l) => l[campo] === a);
      if (nome === 'is') vale = vale.filter((l) => (l[campo] ?? null) === a);
      if (nome === 'lt' && campo === 'entrega_vista_em') vale = vale.filter((l) => l[campo] < a);
      if (nome === 'not' && campo === 'entrega_falha') { daEntrega = true; vale = vale.filter((l) => l[campo] !== b); }
      return q;
    };
  } });
  return q;
}
let n = 0;
const parada = (codigo, resto = {}) => ({ id: `t${++n}`, org_id: 'o1', agendamento_id: 'ag1', ie: `16000000${n % 10}`, nome: 'Padaria', status: 'entregando', mensagem: 'm',
  tipos: ['nfe_saida'], detalhes: { nfe_saida: { situacao: 'aguardando_drive', mensagem: 'm' } }, criado_em: ha(90), concluido_em: null,
  entrega_falha: codigo, entrega_falha_desde: ha(60), organizacoes: { nome: 'Escritório Um', ativo: true }, ...resto });
const avisos = async (tarefas, admin = false, erro = null) => (await carregarNotificacoes(cliente(tarefas, erro), admin)).filter((a) => a.id.startsWith('entrega:'));

const DO_ESCRITORIO = ['conflito', 'arquivo_perdido'];
const DA_INSTALACAO = ['sem_destino', 'sem_espaco', 'sem_autorizacao', 'drive_fora', 'destino_mudou', 'original_ausente', 'inesperada', 'destino_ausente', 'danfe_pendente'];

test('conflito e arquivo perdido: os dois lados veem, com o que fazer e o caminho', async () => {
  for (const codigo of DO_ESCRITORIO) for (const admin of [false, true]) {
    const [a, ...resto] = await avisos([parada(codigo)], admin);
    assert.equal(resto.length, 0);
    assert.deepEqual([a.tipo, a.gravidade, a.link], ['acao', 'erro', '/painel/agendamentos/ag1']);
    assert.match(a.titulo, /^Entrega parada em Padaria/);
    assert.match(a.texto, codigo === 'conflito' ? /mova ou renomeie/i : /peça esta competência de novo/i);
    assert.equal(a.texto.startsWith('Escritório Um. '), admin);
    assert.match(a.texto, /[Dd]esde \d{2}\/\d{2}\/\d{4}/);
  }
});

test('várias empresas do mesmo escritório viram um aviso, com o início mais antigo; outro escritório é outro aviso', async () => {
  const tarefas = [parada('conflito', { ie: '1' }), parada('conflito', { ie: '1', agendamento_id: 'ag2' }), parada('conflito', { ie: '2', agendamento_id: 'ag2', entrega_falha_desde: ha(300) })];
  const [a, ...resto] = await avisos(tarefas);
  assert.equal(resto.length, 0);
  assert.equal(a.titulo, 'Entrega parada em 2 empresas');
  assert.equal(a.link, '/painel/agendamentos');
  assert.equal(a.quando, tarefas[2].entrega_falha_desde);
  assert.equal((await avisos([...tarefas, parada('conflito', { org_id: 'o2' })], true)).length, 2);
});

test('falha da instalação: a LotiVisse vê um aviso por motivo, com o que fazer; o escritório vê só o atraso', async () => {
  for (const codigo of DA_INSTALACAO) {
    const tarefas = [parada(codigo, { ie: '1' }), parada(codigo, { ie: '2', org_id: 'o2', organizacoes: { nome: 'Escritório Dois', ativo: true } })];
    const [a, ...resto] = await avisos(tarefas, true);
    assert.equal(resto.length, 0, codigo);
    assert.deepEqual([a.tipo, a.gravidade], ['robo', 'erro']);
    assert.match(a.texto, /2 empresas de 2 escritórios/);
    assert.match(a.texto, /Só o administrador vê este aviso\.$/);
    const [e, ...mais] = await avisos([tarefas[0]]);
    assert.equal(mais.length, 0);
    assert.deepEqual([e.titulo, e.gravidade], ['Entrega ao Drive atrasada', 'alerta']);
    assert.match(e.texto, /1 empresa.*não precisa pedir de novo/i);
    assert.doesNotMatch(e.texto + e.titulo, /espaço|autoriza|servidor|robô/i, 'o escritório não resolve isso');
  }
  const titulos = await Promise.all(DA_INSTALACAO.map(async (c) => (await avisos([parada(c)], true))[0].titulo));
  assert.equal(new Set(titulos).size, DA_INSTALACAO.length);
  assert.equal((await avisos([parada('sem_espaco'), parada('sem_autorizacao', { entrega_falha_desde: ha(400) })])).length, 1, 'para o escritório, um atraso só');
});

test('queda curta não enche o sino; o que precisa de alguém aparece na hora', async () => {
  for (const admin of [false, true]) {
    for (const c of ['drive_fora', 'inesperada']) {
      assert.equal((await avisos([parada(c, { entrega_falha_desde: ha(29) })], admin)).length, 0, c);
      assert.equal((await avisos([parada(c, { entrega_falha_desde: ha(31) })], admin)).length, 1, c);
    }
    for (const c of [...DO_ESCRITORIO, 'sem_destino', 'sem_espaco', 'sem_autorizacao', 'destino_mudou']) {
      assert.equal((await avisos([parada(c, { entrega_falha_desde: ha(0) })], admin)).length, 1, c);
    }
  }
});

test('resolvida, sem falha, de escritório suspenso ou com aviso próprio: nada aparece', async () => {
  for (const t of [parada('conflito', { status: 'concluido' }), parada(null), parada('sem_espaco', { organizacoes: { nome: 'X', ativo: false } }),
    parada('conflito', { organizacoes: { nome: 'X', ativo: false } }), parada('sem_pasta'), parada('codigo_nfse')]) {
    for (const admin of [false, true]) assert.deepEqual(await avisos([t], admin), [], JSON.stringify(t));
  }
});

test('o aviso é o mesmo enquanto a falha é a mesma, e outro quando ela volta', async () => {
  const t = parada('conflito'), id = async (x) => (await avisos([x]))[0].id;
  assert.equal(await id(t), await id({ ...t }));
  assert.notEqual(await id(t), await id({ ...t, entrega_falha_desde: ha(1) }));
});

const { entregaParadaDoPedido } = require('../lib/entrega-parada.ts');
const noPedido = (...ts) => entregaParadaDoPedido(ts, true, Date.now());

test('na tela do pedido: cada motivo tem texto, e só os que tentar resolve têm o botão', () => {
  for (const c of [...DO_ESCRITORIO, ...DA_INSTALACAO, 'sem_pasta', 'codigo_nfse']) {
    const p = noPedido(parada(c)), caminho = ['arquivo_perdido', 'sem_pasta', 'codigo_nfse'].includes(c);
    const outro = caminho || ['sem_destino', 'destino_mudou', 'original_ausente'].includes(c);
    assert.ok(p.motivos[0].texto.length > 20, c);
    assert.deepEqual([p.tentar, Boolean(p.motivos[0].caminho)], [outro ? 'nao' : 'sim', caminho], c);
    assert.equal(p.faltaArquivo, ['arquivo_perdido', 'original_ausente'].includes(c), c);
  }
  assert.equal(noPedido(parada(null), parada('conflito', { status: 'concluido' })), null);
});

test('na tela do pedido: motivos diferentes separados, início mais antigo e o botão volta depois de um minuto', () => {
  const p = noPedido(parada('conflito'), parada('conflito', { entrega_falha_desde: ha(500) }), parada('arquivo_perdido'));
  assert.deepEqual([p.empresas, p.motivos.map((m) => [m.codigo, m.empresas]), p.tentar], [3, [['conflito', 2], ['arquivo_perdido', 1]], 'sim']);
  assert.ok(Date.now() - Date.parse(p.desde) > 499 * 60_000);
  assert.equal(noPedido(parada('conflito', { entrega_tentar_em: ha(0.5) }), parada('arquivo_perdido')).tentar, 'pedido');
  assert.equal(noPedido(parada('conflito', { entrega_tentar_em: ha(1.1) })).tentar, 'sim');
  assert.equal(noPedido(parada('conflito', { entrega_tentar_em: ha(0.5) }), parada('sem_espaco')).tentar, 'sim', 'falta pedir para uma');
});

test('na tela do pedido: o escritório lê o que ele resolve, e o resto é um atraso só, como no sino', () => {
  const p = entregaParadaDoPedido([parada('conflito'), parada('sem_espaco'), parada('sem_autorizacao'), parada('original_ausente')], false, Date.now());
  assert.deepEqual(p.motivos.map((m) => [m.codigo, m.empresas]), [['conflito', 1], ['atraso', 3]]);
  assert.match(p.motivos[1].texto, /LotiVisse está cuidando/);
  assert.doesNotMatch(p.motivos[1].texto, /espaço|acesso|servidor|robô/i);
});

test('na tela do pedido: diz qual empresa parou, enquanto couber', () => {
  const de = (n, motivo = 'conflito') => Array.from({ length: n }, (_, i) => parada(motivo, { nome: `E${i + 1}` }));
  assert.deepEqual([noPedido(...de(1)).quem, noPedido(...de(1)).motivos[0].quem], ['E1', 'E1']);
  assert.deepEqual([noPedido(...de(3)).quem, noPedido(...de(3)).motivos[0].quem], ['3 empresas', 'E1, E2, E3']);
  assert.equal(noPedido(...de(4)).motivos[0].quem, '4 empresas');
  assert.equal(noPedido(parada('conflito', { nome: '' })).quem, '1 empresa', 'sem nome não fica um vazio na frase');
  assert.deepEqual(noPedido(...de(1), ...de(2, 'sem_espaco')).motivos.map((m) => m.quem), ['E1', 'E1, E2']);
});

test('entrega há mais de um dia sem motivo e sem notícia do robô: a LotiVisse sabe, e o escritório vê o atraso', async () => {
  const calada = (h, resto = {}) => parada(null, { entrega_falha_desde: null, entrega_vista_em: ha(h * 60), ...resto });
  const [a, ...resto] = await avisos([calada(25), calada(30)], true);
  assert.equal(resto.length, 0);
  assert.match(a.titulo, /sem notícia do robô/);
  assert.ok(Date.now() - Date.parse(a.quando) > 29 * 3_600_000);
  assert.equal((await avisos([calada(25)]))[0].titulo, 'Entrega ao Drive atrasada');
  for (const t of [calada(23), calada(25, { status: 'concluido' }), calada(25, { organizacoes: { nome: 'X', ativo: false } })]) assert.deepEqual(await avisos([t], true), []);
});

test('na tela do pedido: a entrega sem notícia aparece como no sino, sem o botão', () => {
  const calada = (h, resto = {}) => parada(null, { entrega_falha_desde: null, entrega_vista_em: ha(h * 60), ...resto });
  const p = noPedido(calada(25), calada(30), calada(23), parada('conflito', { entrega_vista_em: ha(30 * 60) }));
  assert.deepEqual([p.motivos.map((m) => [m.codigo, m.empresas]), p.tentar], [[['sem_noticia', 2], ['conflito', 1]], 'sim']);
  assert.ok(Date.now() - Date.parse(p.desde) > 29 * 3_600_000);
  assert.equal(noPedido(calada(25)).tentar, 'nao');
  assert.equal(entregaParadaDoPedido([calada(25)], false, Date.now()).motivos[0].codigo, 'atraso');
  for (const t of [calada(23), calada(25, { status: 'concluido' }), calada(25, { entrega_vista_em: null })]) assert.equal(noPedido(t), null);
});

test('se só a consulta das entregas sem notícia falha, o sino diz que não conferiu', async () => {
  const banco = cliente([]), de = banco.from;
  banco.from = (t) => {
    const q = de(t); let calada = false;
    return t !== 'xml_tarefas' ? q : new Proxy({}, { get: (_, nome, eu) => (nome === 'then'
      ? (ok, falha) => (calada ? Promise.resolve({ data: null, error: { message: 'x' } }).then(ok, falha) : q.then(ok, falha))
      : (...a) => { if (a[0] === 'entrega_vista_em' && nome === 'lt') calada = true; q[nome](...a); return eu; }) });
  };
  assert.deepEqual((await carregarNotificacoes(banco, false)).filter((a) => a.id.startsWith('entrega:')).map((a) => a.titulo), ['Entregas ao Drive não conferidas']);
});

test('cópia automática: a LotiVisse vê o motivo uma vez; o escritório não vê', async () => {
  const sino = async (copia_drive, { admin = true, tarefas = [], info = {} } = {}) => (await carregarNotificacoes(
    cliente(tarefas, null, [{ id: 'r1', ultimo_sinal: ha(0), info: { ...info, copia_drive } }]), admin)).filter((a) => a.id.startsWith('drive-copia:'));
  const c = (codigo, min = 60) => ({ codigo, desde: ha(min), diferentes: 2 });
  for (const codigo of ['sem_espaco', 'sem_autorizacao', 'drive_fora', 'inesperada', 'copia_conflito', 'copia_parada']) {
    const [a, ...resto] = await sino(c(codigo));
    assert.equal(resto.length, 0);
    assert.match(a.texto, /^Desde \d{2}\/\d{2}\/\d{4}.*Só o administrador vê este aviso\.$/);
    assert.doesNotMatch(a.titulo + a.texto, /undefined|_/);
    assert.deepEqual(await sino(c(codigo), { admin: false }), []);
  }
  assert.match((await sino(c('copia_conflito')))[0].texto, /2 arquivos\./);
  for (const codigo of ['drive_fora', 'inesperada', 'copia_parada']) assert.deepEqual(await sino(c(codigo, 29)), [], codigo);
  assert.deepEqual(await sino(c('sem_espaco'), { tarefas: [parada('sem_espaco')] }), [], 'o aviso das tarefas já diz');
  assert.deepEqual(await sino(c('copia_parada'), { info: { lista_drive_em: ha(60) } }), [], 'o aviso da lista de suspensos já diz');
  for (const ruim of [undefined, null, {}, { codigo: 'x', desde: ha(60) }, { codigo: 'sem_espaco', desde: 'x' }]) assert.deepEqual(await sino(ruim), []);
});

test('se a consulta falha, o sino diz que não conferiu, sem mostrar o erro', async () => {
  const [a] = await avisos([], false, { code: 'XX000', message: 'detalhe interno' });
  assert.equal(a.id, 'entrega:consulta-parcial');
  assert.doesNotMatch(a.titulo + a.texto, /detalhe interno|XX000/);
});
