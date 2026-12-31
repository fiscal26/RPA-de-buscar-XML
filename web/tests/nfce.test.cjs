const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const ts = require('typescript');
require.extensions['.ts'] = (m, file) => m._compile(ts.transpileModule(fs.readFileSync(file, 'utf8'), {
  compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 },
}).outputText, file);
const { conferirChave, dvChave, lerXmlReferencia, resumir, pastaNfce } = require('../lib/nfce.ts');
const { zipar, crc32 } = require('../lib/zip.ts');

const cnpj = '11222333000181';
const hoje = new Date('2026-12-06T12:00:00-03:00');
const chave = (num, serie = '001', doc = cnpj, mod = '65', aamm = '2611') => { const b = `24${aamm}${doc}${mod}${serie}${String(num).padStart(9, '0')}112345678`; return b + dvChave(b); };

test('dígito verificador da chave confere com o exemplo do manual', () => {
  const k = '52060433009911002506550120000007800267301615';
  assert.equal(dvChave(k.slice(0, 43)), k[43]);
});

test('conferência da chave de referência: tamanho, dígito, modelo e CNPJ', () => {
  assert.deepEqual(conferirChave(chave(2581), cnpj, hoje).ok, { chave: chave(2581), serie: '001', numero: 2581, cuf: '24' });
  assert.match(conferirChave(chave(2581).slice(0, 43), cnpj).erro, /43 dígitos/);
  const errada = chave(2581).slice(0, 43) + String((Number(chave(2581)[43]) + 1) % 10);
  assert.match(conferirChave(errada, cnpj).erro, /dígito verificador/);
  assert.match(conferirChave(chave(1, '001', cnpj, '55'), cnpj).erro, /modelo 55/);
  assert.match(conferirChave(chave(1, '001', '99999999000191'), cnpj).erro, /outro CNPJ/);
  assert.ok(conferirChave(chave(1).replace(/(\d{4})/g, '$1 '), cnpj, hoje).ok, 'aceita a chave com espaços');
  assert.match(conferirChave(chave(1, '001', cnpj, '65', '2601'), cnpj, hoje).erro, /01\/2026.*emitida nos últimos 30 dias/);
});

test('XML de referência: emitente, modelo 65 e protocolo', () => {
  const xml = (mod, prot = true) => `<nfeProc xmlns="http://www.portalfiscal.inf.br/nfe"><NFe><infNFe><ide><mod>${mod}</mod></ide>
    <emit><CNPJ>${cnpj}</CNPJ><xNome>LOJA EXEMPLO</xNome></emit><dest><CNPJ>99999999000191</CNPJ></dest></infNFe></NFe>${prot ? '<protNFe/>' : ''}</nfeProc>`;
  assert.deepEqual(lerXmlReferencia(xml('65')), { cnpj, nome: 'LOJA EXEMPLO' });
  assert.match(lerXmlReferencia(xml('55')).erro, /modelo 55/);
  assert.match(lerXmlReferencia(xml('65', false)).erro, /protocolo/);
  assert.match(lerXmlReferencia('<retConsSitNFe/>').erro, /não é um XML/);
  for (const ruim of [xml('65').slice(0, -5), xml('65') + 'x', xml('65') + '</outro>', xml('65').replace(/<\/nfeProc>$/, '')])
    assert.match(lerXmlReferencia(ruim).erro, /incompleto/, ruim.slice(-30));
  assert.equal(lerXmlReferencia(`<?xml version="1.0"?>\n${xml('65')}\n`).erro, undefined);
});

test('resumo conta só autorizadas no valor e pendências sem XML pronto', () => {
  const n = (situacao, valor, xml_pronto) => ({ situacao, valor, xml_pronto });
  assert.deepEqual(resumir([n('autorizada', 10, true), n('autorizada', 5, false), n('cancelada', 99, false)]),
    { notas: 3, valor: 15, canceladas: 1, pendentes: 1 });
  assert.equal(pastaNfce('2026-11-30T23:30:00-03:00'), '112026/NFC-e Emitidas');
});

test('ZIP sem compressão com CRC certo e nomes em UTF-8', () => {
  assert.equal(crc32(new TextEncoder().encode('123456789')), 0xcbf43926);
  const zip = zipar([{ nome: 'a.xml', conteudo: '<a/>' }, { nome: 'nota é.xml', conteudo: 'çã' }], new Date(2026, 10, 30, 10, 0, 0));
  const v = new DataView(zip.buffer);
  assert.equal(v.getUint32(0, true), 0x04034b50);
  const fim = zip.length - 22;
  assert.equal(v.getUint32(fim, true), 0x06054b50);
  assert.equal(v.getUint16(fim + 10, true), 2);
  const inicioCentral = v.getUint32(fim + 16, true);
  assert.equal(v.getUint32(inicioCentral, true), 0x02014b50);
});
