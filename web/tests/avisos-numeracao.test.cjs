// SPEC 05: a tela só diz "não procurado" quando o robô não procurou mesmo. Banco em memória, dados fictícios.
const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const ts = require('typescript');

const raiz = path.resolve(__dirname, '..');
function carregar(arquivo) {
  const modulo = { exports: {} };
  const js = ts.transpileModule(fs.readFileSync(arquivo, 'utf8'), { compilerOptions: { module: 'CommonJS', target: 'ES2022' } }).outputText;
  new Function('module', 'exports', 'require', js)(modulo, modulo.exports, (nome) => nome === 'server-only' ? {}
    : carregar(nome.startsWith('@/') ? path.join(raiz, `${nome.slice(2)}.ts`) : path.join(path.dirname(arquivo), `${nome}.ts`)));
  return modulo.exports;
}
const { avisosDaNumeracao } = carregar(path.join(raiz, 'lib/nfce-dados.ts'));

const nota = (numero, mes = '12', reaproveitada = false) => ({ serie: '001', numero, emissao: `2026-${mes}-10T12:00:00.000Z`, reaproveitada });
const faixa = (a, b, f = nota) => Array.from({ length: b - a + 1 }, (_, i) => f(a + i));
async function aviso(linhas, vagos = []) {
  const banco = { from: () => {
    let l = [...linhas];
    const q = { select: () => q, eq: (k, v) => { if (k === 'serie') l = l.filter((x) => x.serie === v); return q; },
      lt: (k, v) => { l = l.filter((x) => x[k] < v); return q; }, gte: (k, v) => { l = l.filter((x) => x[k] >= v); return q; },
      lte: (k, v) => { l = l.filter((x) => x[k] <= v); return q; }, limit: (n) => { l = l.slice(0, Math.min(n, 1000)); return q; },
      order: (k, o) => { l.sort((a, b) => (a[k] - b[k]) * (o?.ascending === false ? -1 : 1)); return q; },
      then: (ok, erro) => Promise.resolve({ data: l, error: null }).then(ok, erro) };
    return q;
  } };
  const doMes = linhas.filter((x) => x.emissao.startsWith('2026-12'));
  return (await avisosDaNumeracao(banco, 'xml_nfce_notas', { org_id: 'o', cnpj: 'c' }, '2026-12-01',
    [{ serie: '001', menor_consultado: 1, vagos }], doMes))['001'].naoProcurado;
}

test('tudo procurado: notas fora da sequência ou de outro mês no meio não geram aviso', async () => {
  assert.equal(await aviso(faixa(1, 400, (n) => nota(n, '12', n % 8 === 0))), null);
  assert.equal(await aviso(faixa(1, 400, (n) => nota(n, n % 8 === 4 ? '11' : '12'))), null);
  assert.equal(await aviso([...faixa(1, 100), ...faixa(101, 3100, (n) => nota(n, '11')), ...faixa(3101, 3200)]), null);
});

test('salto que o robô não procurou inteiro aparece, sem contar os números já consultados', async () => {
  assert.deepEqual(await aviso([...faixa(1, 200), ...faixa(1000, 1100)]), [201, 999]);
  assert.deepEqual(await aviso([...faixa(1, 200), ...faixa(1000, 1100)], faixa(700, 999, (n) => n)), [201, 699]);
});
