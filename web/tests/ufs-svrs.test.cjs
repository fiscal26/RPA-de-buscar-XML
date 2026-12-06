const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const ts = require('typescript');
require.extensions['.ts'] = (m, file) => m._compile(ts.transpileModule(fs.readFileSync(file, 'utf8'), {
  compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 },
}).outputText, file);
const { SVRS_NFE, SVRS_NFCE, ufsAtendidas, listaUfs } = require('../lib/ufs-svrs.ts');
const { conferirChaveNfe } = require('../lib/nfe-emitidas.ts');
const { dvChave } = require('../lib/nfce.ts');

const cnpj = '11222333000181';
const hoje = new Date('2026-12-06T12:00:00-03:00');
const chave = (uf) => { const b = `${uf}2611${cnpj}55001000000001112345678`; return b + dvChave(b); };

test('sem nada liberado, só o RN (o que já foi testado)', () => {
  assert.deepEqual(ufsAtendidas(SVRS_NFE, undefined), { 24: 'RN' });
  assert.deepEqual(ufsAtendidas(SVRS_NFCE, ''), { 24: 'RN' });
});

test('libera as UFs da SVRS informadas, sem diferenciar maiúsculas e com espaços', () => {
  assert.deepEqual(ufsAtendidas(SVRS_NFE, ' pb, CE ;SC'), { 24: 'RN', 25: 'PB', 23: 'CE', 42: 'SC' });
});

test('UF que não é autorizada pela SVRS não é liberada', () => {
  assert.deepEqual(ufsAtendidas(SVRS_NFE, 'SP,BA,MA,PE'), { 24: 'RN' }); // SP e BA próprias; MA na SVAN; PE própria
  assert.deepEqual(ufsAtendidas(SVRS_NFCE, 'BA,PE,MG,SP'), { 24: 'RN', 29: 'BA', 26: 'PE' }); // NFC-e: BA e PE na SVRS
});

test('as listas da SVRS são diferentes para NF-e e NFC-e', () => {
  assert.equal(Object.keys(SVRS_NFE).length, 16);
  assert.equal(Object.keys(SVRS_NFCE).length, 19);
  assert.ok(!SVRS_NFE['29'] && SVRS_NFCE['29'] === 'BA');
  assert.ok(!SVRS_NFE['21'] && SVRS_NFCE['21'] === 'MA');
});

test('texto das UFs atendidas para as mensagens', () => {
  assert.equal(listaUfs({ 24: 'RN' }), 'o RN');
  assert.equal(listaUfs({ 24: 'RN', 25: 'PB', 23: 'CE' }), 'CE, PB e RN');
});

test('chave de NF-e de UF liberada passa; a de UF não liberada diz quais estados funcionam', () => {
  const ufs = ufsAtendidas(SVRS_NFE, 'PB');
  assert.equal(conferirChaveNfe(chave('25'), cnpj, hoje, ufs).ok.cuf, '25');
  assert.match(conferirChaveNfe(chave('23'), cnpj, hoje, ufs).erro, /UF de código 23\. Hoje ela funciona para PB e RN\./);
});
