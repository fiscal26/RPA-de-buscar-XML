const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const ts = require('typescript');
require.extensions['.ts'] = (m, file) => m._compile(ts.transpileModule(fs.readFileSync(file, 'utf8'), {
  compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 },
}).outputText, file);
const { mensagemParaTela } = require('../lib/mensagens.ts');

test('erro técnico do Monitor Fiscal vira frase simples e o original fica para o suporte', () => {
  const bruta = "0 nota(s) com XML, 4 aguardando o XML completo, ciência da operação não registrada: sem contato com o Ambiente Nacional da NF-e: HTTPSConnectionPool(host='www.nfe.fazenda.gov.br', port=443): Max retries exceeded with url: /NFeRecepcaoEvento4/NFeRecepcaoEvento4.asmx (Caused by SSLError(SSLCertVerificationError(1, '[SSL: CERTIFICATE_VERIFY_FAILED] certificate verify failed: unable to get local issuer certificate (_ssl.c:1001)')))";
  const m = mensagemParaTela(bruta);
  assert.equal(m.texto, '0 nota(s) com XML, 4 aguardando o XML completo, a ciência da operação ainda não pôde ser registrada (sem contato com o Ambiente Nacional da NF-e). O robô tenta de novo na próxima consulta.');
  assert.equal(m.tecnico, bruta);
  assert.doesNotMatch(m.texto, /HTTPS|SSL|asmx|_ssl/);
});

test('mensagem comum continua igual e sem detalhes técnicos', () => {
  for (const t of ['Arquivos salvos na pasta da empresa.', 'O ATF não entregou o XML em Minhas Mensagens. Reprocesse este serviço após a liberação.', '']) {
    assert.deepEqual(mensagemParaTela(t), { texto: t, tecnico: null });
  }
  assert.deepEqual(mensagemParaTela(null), { texto: '', tecnico: null });
});

test('erro técnico sem texto antes ganha uma frase genérica', () => {
  const m = mensagemParaTela("HTTPSConnectionPool(host='nfe.svrs.rs.gov.br', port=443): Read timed out.");
  assert.equal(m.texto, 'A consulta não conseguiu falar com o serviço da SEFAZ. O robô tenta de novo na próxima consulta.');
  assert.ok(m.tecnico);
});
