// PO-78-37: o salto da numeração fica no sino até o escritório confirmar a ciência. Dados fictícios.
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

// toda consulta devolve vazio; a função do banco devolve os saltos dados
const cliente = (saltos, error = null) => ({
  rpc: async (nome) => (nome === 'xml_saltos_numeracao' ? { data: saltos, error } : { data: null, error: null }),
  from() {
    const resultado = { data: [], error: null };
    const cadeia = new Proxy({}, {
      get(_, nome) {
        if (nome === 'then') return (ok, erro) => Promise.resolve(resultado).then(ok, erro);
        return () => cadeia;
      },
    });
    return cadeia;
  },
});

const salto = { modelo: '65', monitor_id: 'm1', nome: 'Loja', serie: '001', de: 201, ate: 1899, ciente_nome: null, ciente_em: null, pode_confirmar: true };
const avisos = async (saltos, erro) => (await carregarNotificacoes(cliente(saltos, erro), false)).filter((n) => n.id.startsWith('salto:'));

test('salto sem ciência aparece no sino e leva à empresa', async () => {
  const [nfce, nfe] = await avisos([salto, { ...salto, modelo: '55', monitor_id: 'm2' }]);
  assert.equal(nfce.titulo, 'Salto na numeração de Loja');
  assert.equal(nfce.texto, 'NFC-e, série 1: pulou do nº 201 ao nº 1.899. Confira e confirme que está ciente.');
  assert.deepEqual([nfce.link, nfe.link], ['/painel/monitor/nfce/m1', '/painel/monitor/emitidas/m2']);
});

test('ciência confirmada, ou de outro escritório: nada no sino', async () => {
  assert.deepEqual(await avisos([{ ...salto, ciente_em: '2026-12-23T12:00:00Z' }, { ...salto, pode_confirmar: false }]), []);
});

test('falha na consulta dos saltos não derruba os outros avisos', async () => {
  assert.deepEqual(await avisos(null, { code: 'XX000', message: 'falha' }), []);
});
