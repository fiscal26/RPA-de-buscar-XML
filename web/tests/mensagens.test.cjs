const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const ts = require('typescript');
require.extensions['.ts'] = (m, file) => m._compile(ts.transpileModule(fs.readFileSync(file, 'utf8'), {
  compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 },
}).outputText, file);
const { mensagemParaTela } = require('../lib/mensagens.ts');

test('erro técnico do Monitor Fiscal vira mensagem de erro curta e o original fica para o suporte', () => {
  const bruta = "0 nota(s) com XML, 4 aguardando o XML completo, ciência da operação não registrada: sem contato com o Ambiente Nacional da NF-e: HTTPSConnectionPool(host='www.nfe.fazenda.gov.br', port=443): Max retries exceeded with url: /NFeRecepcaoEvento4/NFeRecepcaoEvento4.asmx (Caused by SSLError(SSLCertVerificationError(1, '[SSL: CERTIFICATE_VERIFY_FAILED] certificate verify failed: unable to get local issuer certificate (_ssl.c:1001)')))";
  const m = mensagemParaTela(bruta);
  assert.equal(m.texto, 'Não foi possível contato com o Ambiente Nacional da NF-e.');
  assert.equal(m.tecnico, bruta);
  assert.doesNotMatch(m.texto, /HTTPS|SSL|asmx|_ssl/);
});

test('mensagem comum continua igual e sem detalhes técnicos', () => {
  for (const t of ['Arquivos salvos na pasta da empresa.', 'O ATF não entregou o XML em Minhas Mensagens. Reprocesse este serviço após a liberação.', '']) {
    assert.deepEqual(mensagemParaTela(t), { texto: t, tecnico: null });
  }
  assert.deepEqual(mensagemParaTela(null), { texto: '', tecnico: null });
});

test('erro técnico de outro serviço diz com quem não houve contato', () => {
  const m = mensagemParaTela("HTTPSConnectionPool(host='nfe.svrs.rs.gov.br', port=443): Read timed out.");
  assert.equal(m.texto, 'Não foi possível contato com a SEFAZ.');
  assert.equal(mensagemParaTela("Traceback (most recent call last): ValueError").texto, 'Não foi possível contato com o serviço consultado.');
  assert.ok(m.tecnico);
});

test('falha ao gravar arquivo não é atribuída à SEFAZ', () => {
  for (const bruta of ["[Errno 13] Permission denied: '/home/lotivisse/xml/arquivos/portal/org/sefaz_pb/ie_1/092026/NF-e Saida.xml'",
    "[WinError 32] O arquivo já está sendo usado por outro processo: 'C:\\\\XML\\\\sefaz_pb\\\\NF-e Saida.xml'", '[Errno 28] No space left on device']) {
    const m = mensagemParaTela(bruta);
    assert.equal(m.texto, 'O robô não conseguiu gravar os arquivos. Agende de novo; se repetir, fale com a LotiVisse.');
    assert.equal(m.tecnico, bruta);
  }
  assert.match(mensagemParaTela("sem contato com a SEFAZ: HTTPSConnectionPool(host='x', port=443): [Errno 111] Connection refused: 'x'").texto, /contato com a SEFAZ/);
});
