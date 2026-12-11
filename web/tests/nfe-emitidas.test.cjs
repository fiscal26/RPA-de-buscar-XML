const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const ts = require('typescript');
require.extensions['.ts'] = (m, file) => m._compile(ts.transpileModule(fs.readFileSync(file, 'utf8'), {
  compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 },
}).outputText, file);
const { conferirChaveNfe, lerXmlNfe, mesesAceitos, resumirEmitidas, pastaEmitidas } = require('../lib/nfe-emitidas.ts');
const { dvChave } = require('../lib/nfce.ts');

const cnpj = '11222333000181';
const hoje = new Date('2026-12-06T12:00:00-03:00');
const chave = (num, aamm = '2611', mod = '55', doc = cnpj, uf = '24') => { const b = `${uf}${aamm}${doc}${mod}001${String(num).padStart(9, '0')}112345678`; return b + dvChave(b); };
const proc = (ch, extra = {}) => `<?xml version="1.0"?><nfeProc xmlns="http://www.portalfiscal.inf.br/nfe"><NFe><infNFe Id="NFe${ch}"><ide><mod>${extra.mod ?? '55'}</mod><natOp>VENDA</natOp><dhEmi>2026-11-30T10:15:00-03:00</dhEmi></ide>`
  + `<emit><CNPJ>${ch.slice(6, 20)}</CNPJ><xNome>EMPRESA EXEMPLO</xNome><IE>200123456</IE></emit><dest><CPF>12345678909</CPF><xNome>João</xNome></dest>`
  + `<total><ICMSTot><vNF>3257.74</vNF></ICMSTot></total></infNFe></NFe>${extra.semProt ? '' : `<protNFe><infProt><chNFe>${ch}</chNFe><dhRecbto>2026-11-30T10:16:00-03:00</dhRecbto><nProt>224260000006998</nProt><cStat>${extra.cstat ?? '100'}</cStat></infProt></protNFe>`}</nfeProc>`;

test('meses aceitos para a nota de referência: o atual e o anterior, nota dos últimos 30 dias (virada de ano incluída)', () => {
  assert.deepEqual(mesesAceitos(hoje), ['2612', '2611']);
  assert.deepEqual(mesesAceitos(new Date('2027-01-10T12:00:00-03:00')), ['2701', '2612']);
});

test('chave de referência: dígito, modelo, CNPJ, UF e janela de meses', () => {
  assert.deepEqual(conferirChaveNfe(chave(6998), cnpj, hoje).ok, { chave: chave(6998), serie: '001', numero: 6998, cuf: '24', aamm: '2611' });
  assert.match(conferirChaveNfe(chave(6998).slice(0, 43) + '0', cnpj, hoje).erro ?? conferirChaveNfe(chave(6998).slice(0, 43) + '1', cnpj, hoje).erro, /dígito verificador/);
  assert.match(conferirChaveNfe(chave(1, '2611', '65'), cnpj, hoje).erro, /NFC-e \(65\)/);
  assert.match(conferirChaveNfe(chave(1, '2611', '55', '99999999000191'), cnpj, hoje).erro, /outro CNPJ/);
  assert.match(conferirChaveNfe(chave(1, '2611', '55', cnpj, '25'), cnpj, hoje).erro, /UF de código 25/);
  assert.match(conferirChaveNfe(chave(1, '2609'), cnpj, hoje).erro, /09\/2026.*emitida nos últimos 30 dias/);
  assert.match(conferirChaveNfe('123', cnpj, hoje).erro, /precisa de 44/);
});

test('XML autorizado: lê chave, emitente, IE, destinatário e protocolo; recusa sem protocolo ou NFC-e', () => {
  const lido = lerXmlNfe(proc(chave(6998))).ok;
  assert.equal(lido.chave, chave(6998));
  assert.equal(lido.cnpj, cnpj);
  assert.equal(lido.ie, '200123456');
  assert.equal(lido.valor, 3257.74);
  assert.equal(lido.destinatarioDoc, '12345678909');
  assert.equal(lido.protocolo, '224260000006998');
  assert.match(lerXmlNfe(proc(chave(6998), { semProt: true })).erro, /protocolo/);
  assert.match(lerXmlNfe(proc(chave(6998), { cstat: '204' })).erro, /não é de autorização/);
  assert.match(lerXmlNfe(proc(chave(6998), { mod: '65' })).erro, /NFC-e/);
  assert.match(lerXmlNfe('<html/>').erro, /não é um XML de NF-e/);
});

test('resumo conta valor só das autorizadas e as que esperam o XML', () => {
  const n = (situacao, valor, xml_pronto) => ({ situacao, valor, xml_pronto });
  assert.deepEqual(resumirEmitidas([n('autorizada', 100, true), n('autorizada', null, false), n('cancelada', 50, true)]),
    { notas: 3, valor: 100, canceladas: 1, semXml: 1 });
  assert.equal(pastaEmitidas('2026-11-30T13:15:00Z'), '112026/NF-e Emitidas');
});
