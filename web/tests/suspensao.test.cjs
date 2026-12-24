// PO-78-28: situação mostrada na tela da equipe e pedido explícito de suspender/liberar.
const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const ts = require('typescript');
require.extensions['.ts'] = (m, file) => m._compile(ts.transpileModule(fs.readFileSync(file, 'utf8'), {
  compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 },
}).outputText, file);
const { situacaoEscritorio, ativoPedido, CANCELADA_PELA_SUSPENSAO } = require('../lib/suspensao.ts');

test('três situações: ativo, suspensão em processamento e suspenso', () => {
  assert.equal(situacaoEscritorio({ ativo: true, suspensao_efetiva_em: null }).rotulo, 'Ativo');
  assert.equal(situacaoEscritorio({ ativo: true, suspensao_efetiva_em: '2026-12-21T10:00:00Z' }).rotulo, 'Ativo');
  assert.equal(situacaoEscritorio({ ativo: false, suspensao_efetiva_em: null }).rotulo, 'Suspensão em processamento');
  assert.equal(situacaoEscritorio({ ativo: false }).rotulo, 'Suspensão em processamento');
  assert.equal(situacaoEscritorio({ ativo: false, suspensao_efetiva_em: '2026-12-21T10:00:00Z' }).rotulo, 'Suspenso');
});

test('o formulário pede o estado; reenviar não alterna nem desfaz', () => {
  assert.equal(ativoPedido('suspender'), false);
  assert.equal(ativoPedido('liberar'), true);
  for (const x of [null, undefined, '', 'alternar', true]) assert.equal(ativoPedido(x), null);
});

test('cada situação tem rótulo e cor próprios, e o texto não repete o rótulo', () => {
  const [ativo, processando, suspenso] = [{ ativo: true }, { ativo: false }, { ativo: false, suspensao_efetiva_em: '2026-12-21T10:00:00Z' }]
    .map(situacaoEscritorio);
  assert.deepEqual([ativo.classe, processando.classe, suspenso.classe], ['st-ok', 'st-alerta', 'st-neutro']);
  for (const s of [processando, suspenso]) assert.ok(!s.texto.startsWith(s.rotulo), s.texto);
});

// A página do pedido reconhece o cancelamento por esta frase: ela tem de ser, letra por letra, a que o banco grava.
test('a frase da coleta cancelada pela suspensão é a mesma no banco e no portal', () => {
  const migracao = fs.readFileSync(require.resolve('../supabase/migrations/20261224190000_suspensao_cancela_coletas.sql'), 'utf8');
  assert.ok(migracao.includes(`'${CANCELADA_PELA_SUSPENSAO}'`));
});

test('suspender, cancelar e reprocessar repetem depois de um impasse, e o escritório suspenso tem mensagem própria', () => {
  const fonte = (f) => fs.readFileSync(require.resolve(`../app/painel/${f}`), 'utf8');
  assert.match(fonte('equipe/actions.ts'), /repetirSeCruzar\(\(\) => clienteAdmin\(\)\.from\("organizacoes"\)\.update\(\{ ativo \}\)/);
  assert.match(fonte('actions.ts'), /repetirSeCruzar\(\(\) => supabase\.rpc\("xml_cancelar_agendamento"/);
  assert.match(fonte('agendamentos/[id]/reprocessar.ts'), /"PT423"\) return \{ erro: "O escritório está suspenso\./);
});

test('a tela da equipe usa a confirmação e a ação explícita', () => {
  const pagina = fs.readFileSync(require.resolve('../app/painel/equipe/Formularios.tsx'), 'utf8');
  const acoes = fs.readFileSync(require.resolve('../app/painel/equipe/actions.ts'), 'utf8');
  assert.match(pagina, /<BotaoConfirmar[\s\S]*?CONFIRMAR_SUSPENSAO/);
  assert.match(pagina, /name="acao" value=\{ativo \? "suspender" : "liberar"\}/);
  assert.doesNotMatch(acoes, /ativo: !org\.ativo/);
  assert.match(acoes, /ativoPedido\(form\.get\("acao"\)\)/);
});

// Portal publicado antes da migração 20261221100000: pedir a coluna nova pelo nome faz o banco recusar a consulta
// inteira e a tela mostraria "nenhum escritório".
test('a tela da equipe não depende da coluna nova existir no banco', () => {
  const pagina = fs.readFileSync(require.resolve('../app/painel/equipe/page.tsx'), 'utf8');
  assert.doesNotMatch(pagina, /\.select\("[^"]*suspensao_efetiva_em/);
});
