// PO-78-28: a tela da equipe não esconde falha: ao suspender/liberar e ao carregar os escritórios.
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

let resposta, sessao;
const gravacoes = [];
const vazio = () => null;
const falsos = {
  'server-only': {},
  'next/cache': { revalidatePath: vazio },
  'next/navigation': { redirect: (para) => { throw Object.assign(new Error('REDIRECT'), { para }); } },
  '@/lib/sessao': { contexto: async () => sessao },
  '@/lib/email': {},
  '@/lib/supabase/admin': { clienteAdmin: () => ({ from: () => ({ update: (dados) => ({ eq: (_, id) => ({
    select: async () => { gravacoes.push([id, dados]); return resposta; } }) }) }) }) },
  './actions': { alternarAcesso: vazio, alternarEscritorio: vazio },
  './Formularios': { ExcluirEscritorio: vazio, ExcluirPessoa: vazio, FormEscritorio: vazio, FormPessoa: vazio, FormSenha: vazio },
};
const carregar = Module._load;
Module._load = function (pedido, pai, ...resto) {
  const deProjeto = pai?.filename?.startsWith(path.join(raiz, 'app')) || pai?.filename?.startsWith(path.join(raiz, 'lib'))
    || pai?.filename?.startsWith(path.join(raiz, 'components'));
  if (deProjeto && pedido in falsos) return falsos[pedido];
  return carregar.call(this, deProjeto && pedido.startsWith('@/') ? path.join(raiz, pedido.slice(2)) : pedido, pai, ...resto);
};
const { alternarEscritorio } = require('../app/painel/equipe/actions.ts');
const { default: Equipe } = require('../app/painel/equipe/page.tsx');
const { consultaDriveFalhaDesde, copiaDriveParadaDesde } = require('../lib/suspensao.ts');

const pedir = async (acao) => {
  const form = new FormData();
  form.set('id', 'org-1');
  form.set('acao', acao);
  try { await alternarEscritorio(form); } catch (e) { if (e.message !== 'REDIRECT') throw e; return e.para; }
};

test('suspender: gravado volta para a equipe; erro ou escritório inexistente volta com a falha', async (t) => {
  t.mock.method(console, 'error', () => {});
  sessao = { admin: true };
  resposta = { data: [{ id: 'org-1' }], error: null };
  assert.equal(await pedir('suspender'), '/painel/equipe');
  assert.deepEqual(gravacoes.at(-1), ['org-1', { ativo: false }]);
  resposta = { data: null, error: { message: 'banco fora' } };
  assert.equal(await pedir('suspender'), '/painel/equipe?falha=situacao');
  resposta = { data: [], error: null };
  assert.equal(await pedir('liberar'), '/painel/equipe?falha=situacao');
});

test('quem não é administrador não altera o escritório', async () => {
  sessao = { admin: false };
  const antes = gravacoes.length;
  await pedir('suspender');
  assert.equal(gravacoes.length, antes);
});

const pagina = async (organizacoes, falha) => {
  const consulta = (r) => ({ select: () => ({ order: async () => r }) });
  sessao = { admin: true, perfil: { id: 'p', papel: 'admin', org_id: null }, org: null,
    supabase: { from: (t) => consulta(t === 'organizacoes' ? organizacoes : { data: [], error: null }) } };
  return renderToStaticMarkup(React.createElement(React.Fragment, null, await Equipe({ searchParams: Promise.resolve({ falha }) })));
};

test('a tela mostra a falha ao carregar os escritórios e a falha ao alterar; sem falha, nenhum aviso', async () => {
  const boa = { data: [{ id: 'org-1', nome: 'Escritório Um', documento: '', ativo: false }], error: null };
  const normal = await pagina(boa);
  assert.match(normal, /Escritório Um/);
  assert.match(normal, /Suspensão em processamento/);
  assert.doesNotMatch(normal, /role="alert"/);
  assert.match(await pagina({ data: null, error: { message: 'x' } }), /role="alert"[^>]*>Não consegui carregar/);
  assert.match(await pagina(boa, 'situacao'), /role="alert"[^>]*>Não consegui alterar a situação/);
});

test('envio ao Drive parado: só depois de 30 min sem lista; robô antigo, que não informa, não gera aviso', () => {
  const agora = Date.parse('2026-12-22T12:00:00Z');
  const ha = (min) => ({ lista_drive_em: new Date(agora - min * 60_000).toISOString() });
  assert.equal(copiaDriveParadaDesde(ha(30), agora), null);
  assert.equal(copiaDriveParadaDesde(ha(31), agora), ha(31).lista_drive_em);
  for (const info of [null, {}, { lista_drive_em: null }, { lista_drive_em: 'x' }]) assert.equal(copiaDriveParadaDesde(info, agora), null);
});

test('rotina de envio sem consultar o banco: avisa depois de 30 min, sem confundir com o envio parado', () => {
  const agora = Date.parse('2026-12-22T12:00:00Z');
  const quando = new Date(agora - 31 * 60_000).toISOString();
  const info = { lista_drive_em: new Date(agora).toISOString(), consulta_drive_falha_desde: quando };
  assert.equal(copiaDriveParadaDesde(info, agora), null);
  assert.equal(consultaDriveFalhaDesde(info, agora), quando);
  assert.equal(consultaDriveFalhaDesde({ consulta_drive_falha_desde: null }, agora), null);
});
