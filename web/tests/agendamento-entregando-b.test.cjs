// Spec 02 / D2, revisor B: a tela do agendamento com empresas em 'entregando' (coleta feita, esperando o Drive).
// Contadores, botão de cancelar (que agora alcança quem espera o Drive) e "Reprocessar erros".
const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const Module = require('node:module');
const ts = require('typescript');
const React = require('react');
const { renderToStaticMarkup } = require('react-dom/server');

const raiz = path.join(__dirname, '..');
for (const ext of ['.ts', '.tsx']) {
  require.extensions[ext] = (m, file) => m._compile(ts.transpileModule(fs.readFileSync(file, 'utf8'), {
    compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022, jsx: ts.JsxEmit.ReactJSX, esModuleInterop: true },
  }).outputText, file);
}
let tarefas = [];
const h = React.createElement;
const consulta = (tabela) => {
  const filtros = {};
  const resultado = () => {
    if (tabela === 'xml_tarefas') return { data: tarefas, error: null };
    if (filtros.reprocessamento_de) return { data: null, error: null };
    return { data: { id: 'ag-1', nome_arquivo: '', competencia: '2026-11-01', executar_em: '2026-12-01T10:00:00Z',
      criado_em: '2026-12-01T10:00:00Z', origem: 'sefaz' }, error: null };
  };
  const b = { select: () => b, order: () => b, eq: (c, v) => { filtros[c] = v; return b; },
    maybeSingle: async () => resultado(), then: (ok, erro) => Promise.resolve(resultado()).then(ok, erro) };
  return b;
};
const falsos = {
  'server-only': {},
  'next/navigation': { notFound: () => { throw new Error('404'); } },
  'next/link': { __esModule: true, default: ({ href, children, ...r }) => h('a', { href, ...r }, children) },
  '@/lib/sessao': { contexto: async () => ({ supabase: { from: consulta } }) },
  '../../actions': { cancelarAgendamento: { bind: () => 'cancelar' } },
  './ReprocessarErros': { __esModule: true, default: ({ empresas }) => h('span', { 'data-reprocessar': empresas }) },
  './GradeTarefas': { __esModule: true, default: () => null },
  '@/components/AutoRefresh': { __esModule: true, default: ({ ativo }) => h('i', { 'data-refresh': String(ativo) }) },
  '@/components/ui/BotaoConfirmar': { __esModule: true, default: ({ texto, children }) => h('button', { 'data-texto': texto }, children) },
};
const carregar = Module._load;
Module._load = function (pedido, pai, ...resto) {
  const deProjeto = ['app', 'lib', 'components'].some((d) => pai?.filename?.startsWith(path.join(raiz, d)));
  if (deProjeto && pedido in falsos) return falsos[pedido];
  return carregar.call(this, deProjeto && pedido.startsWith('@/') ? path.join(raiz, pedido.slice(2)) : pedido, pai, ...resto);
};
const { default: Detalhe } = require('../app/painel/agendamentos/[id]/page.tsx');
const render = async () => renderToStaticMarkup(await Detalhe({ params: Promise.resolve({ id: 'ag-1' }), searchParams: Promise.resolve({}) }));
const tarefa = (id, status, detalhes) => ({ id, empresa_id: `e-${id}`, ie: '160100001', nome: `Emp ${id}`, codigo: '1',
  tipos: ['nfe_saida', 'nfe_entrada'], status, mensagem: '', detalhes, concluido_em: null });

test('em entregando: contador do Drive, cancelar avisa quem deixa de esperar e o erro de coleta pode ser reprocessado', async () => {
  tarefas = [
    tarefa('1', 'entregando', { nfe_saida: { situacao: 'aguardando_drive' }, nfe_entrada: { situacao: 'erro', mensagem: 'ATF fora' } }),
    tarefa('2', 'concluido', { nfe_saida: { situacao: 'concluido' }, nfe_entrada: { situacao: 'concluido' } }),
  ];
  const html = await render();
  assert.match(html, /filtro=aguardando_drive[^>]*>[^<]*: 1</, 'contador de quem espera o Drive');
  assert.match(html, /filtro=erro[^>]*>[^<]*: 1</);
  assert.match(html, /data-texto="1 empresa deixa de esperar o Drive/, 'cancelar alcança quem espera o Drive');
  assert.match(html, /data-reprocessar="1"/, 'o erro de coleta não espera o Drive para ser reprocessado');
  assert.match(html, /data-refresh="true"/, 'a tela continua se atualizando enquanto espera o Drive');
});

test('entregando com outra empresa coletando e outra na fila: o texto do cancelar conta cada uma e o reprocessar espera', async () => {
  tarefas = [
    tarefa('1', 'entregando', { nfe_saida: { situacao: 'aguardando_drive' }, nfe_entrada: { situacao: 'sem_movimento' } }),
    tarefa('2', 'processando', {}),
    tarefa('3', 'pendente', {}),
    tarefa('4', 'entregando', { nfe_saida: { situacao: 'aguardando_drive' }, nfe_entrada: { situacao: 'aguardando_drive' } }),
  ];
  const html = await render();
  // D4: cancelar alcança também a empresa em coleta (antes: "A coleta em andamento termina normalmente.")
  assert.match(html, /data-texto="1 empresa não será coletada, 1 empresa em coleta será interrompida e 2 empresas deixam de esperar o Drive\. O que já foi salvo não é apagado e ainda pode ir para o Drive pela cópia automática\."/);
  assert.match(html, /filtro=aguardando_drive[^>]*>[^<]*: 3</);
  assert.match(html, /filtro=fila[^>]*>[^<]*: 4</);
  assert.doesNotMatch(html, /data-reprocessar/, 'sem erro e com coleta em curso: nada a reprocessar');
});

test('lacuna (revisor B): serviço sem detalhes numa tarefa em entregando aparece como Erro e conta para reprocessar', async () => {
  tarefas = [tarefa('1', 'entregando', {})];
  const html = await render();
  // comportamento atual registrado, não aprovado: o registro de entrega sempre grava detalhes dos serviços com arquivo,
  // então o caso só aparece se a coleta não informar um serviço sem arquivo
  assert.match(html, /filtro=erro[^>]*>[^<]*Erro: 2</);
  assert.match(html, /data-reprocessar="1"/);
});
