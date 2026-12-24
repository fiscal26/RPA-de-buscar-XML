// Spec 02, D4: o banco desfaz por inteiro a operação que se cruzou com outra; o portal repete, sem insistir em erro de verdade.
const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const ts = require('typescript');
const m = { exports: {} };
new Function('module', 'exports', 'require', ts.transpileModule(fs.readFileSync(path.join(__dirname, '../lib/pedido.ts'), 'utf8'), {
  compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 },
}).outputText)(m, m.exports, require);
const pedido = { orgId: 'o', usuario: 'u', competencia: '2026-10', competenciaFinal: '2026-10', executarEm: '', origem: 'sefaz', nome: '', empresas: [] };

for (const [codigos, chamadas, certo] of [[['40P01', null], 2, true], [['40001', '40P01', null], 3, true],
  [['40P01', '40P01', '40P01', null], 3, false], [['PT409', null], 1, false], [['23505', null], 1, false]]) {
  test(`agendar com respostas ${codigos.join(', ')}: ${chamadas} chamada(s)`, async (t) => {
    t.mock.method(console, 'error', () => {});
    let n = 0;
    const db = { rpc: async () => { const code = codigos[n++]; return code ? { data: null, error: { code, message: 'x' } } : { data: ['a'], error: null }; } };
    const r = await m.exports.criarPedido(db, pedido, {});
    assert.equal(n, chamadas);
    assert.equal('ids' in r, certo);
  });
}
