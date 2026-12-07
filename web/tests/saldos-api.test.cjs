const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const ts = require('typescript');
require.extensions['.ts'] = (m, file) => m._compile(ts.transpileModule(fs.readFileSync(file, 'utf8'), {
  compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 },
}).outputText, file);
const { cartaoDoisCaptcha, cartaoMeuDanfe, cartaoBrevo, lerBrevo, cartoesComAlerta } = require('../lib/saldos-api.ts');

const agora = new Date('2026-12-06T15:00:00Z');
const linha = (extra) => ({ servico: '2captcha', saldo: 4.2, unidade: 'USD', uso_mes: 0, mes: '2026-12', aviso: '', aviso_em: null,
  atualizado_em: '2026-12-06T14:40:00Z', saldo_lido_em: '2026-12-06T14:40:00Z', ...extra });

test('2Captcha: saldo bom, baixo, acabado, chave recusada e sem leitura', () => {
  const ok = cartaoDoisCaptcha(linha(), agora);
  assert.equal(ok.nivel, 'ok'); assert.match(ok.valor, /US\$\s?4,20/);
  assert.equal(cartaoDoisCaptcha(linha({ saldo: 1.5 }), agora).nivel, 'baixo');
  assert.equal(cartaoDoisCaptcha(linha({ saldo: 0.01 }), agora).nivel, 'acabou');
  const recusada = cartaoDoisCaptcha(linha({ saldo: null, aviso: 'o 2Captcha recusou a chave da API' }), agora);
  assert.equal(recusada.nivel, 'problema'); assert.match(recusada.detalhe, /recusou a chave/);
  const velha = cartaoDoisCaptcha(linha({ saldo_lido_em: '2026-12-06T10:00:00Z' }), agora);
  assert.equal(velha.nivel, 'sem-leitura'); assert.match(velha.detalhe, /Última leitura/); assert.match(velha.valor, /4,20/);
  const nunca = cartaoDoisCaptcha(undefined, agora);
  assert.equal(nunca.nivel, 'sem-leitura'); assert.match(nunca.detalhe, /config\.json/);
});

test('2Captcha: falha recente mantém o último saldo com o horário válido e não exibe texto do provedor', () => {
  const falha = cartaoDoisCaptcha(linha({
    atualizado_em: '2026-12-06T14:55:00Z', aviso: 'falha com detalhe que não deve chegar ao painel',
  }), agora);
  assert.equal(falha.nivel, 'problema');
  assert.match(falha.valor, /4,20/);
  assert.match(falha.detalhe, /11:40/);
  assert.match(falha.detalhe, /11:55/);
  assert.doesNotMatch(falha.detalhe, /não deve chegar/);
  assert.equal(cartaoDoisCaptcha(linha({ saldo_lido_em: null }), agora).nivel, 'sem-leitura');
});

test('Meu Danfe: uso do mês em reais, créditos esgotados e API Key recusada', () => {
  const md = (extra) => linha({ servico: 'meudanfe', saldo: null, unidade: 'BRL', uso_mes: 40, ...extra });
  const ok = cartaoMeuDanfe(md(), agora);
  assert.equal(ok.nivel, 'ok'); assert.match(ok.valor, /R\$\s?1,20/); assert.match(ok.detalhe, /40 XML/); assert.match(ok.detalhe, /Área do Cliente/);
  assert.match(cartaoMeuDanfe(md({ mes: '2026-11' }), agora).detalhe, /0 XML/); // virou o mês e o robô ainda não baixou
  const acabou = cartaoMeuDanfe(md({ aviso: 'acabaram os créditos do Meu Danfe; adicione créditos', aviso_em: '2026-12-06T14:00:00Z' }), agora);
  assert.equal(acabou.nivel, 'acabou'); assert.match(acabou.titulo, /esgotados/); assert.match(acabou.detalhe, /^Acabaram/);
  assert.equal(cartaoMeuDanfe(md({ aviso: 'o Meu Danfe recusou a API Key' }), agora).nivel, 'problema');
  assert.equal(cartaoMeuDanfe(undefined, agora).nivel, 'sem-leitura');
});

test('Brevo: envios restantes, pouco, nenhum, sem chave e erro de leitura', () => {
  assert.equal(cartaoBrevo({ creditos: 280 }).nivel, 'ok');
  assert.match(cartaoBrevo({ creditos: 280 }).valor, /280 envios/);
  assert.equal(cartaoBrevo({ creditos: 20 }).nivel, 'baixo');
  assert.equal(cartaoBrevo({ creditos: 0 }).nivel, 'acabou');
  assert.match(cartaoBrevo({ creditos: null, erro: 'sem-chave' }).detalhe, /BREVO_API_KEY/);
  const erro = cartaoBrevo({ creditos: null, erro: 'HTTP 401' });
  assert.equal(erro.nivel, 'problema'); assert.match(erro.detalhe, /HTTP 401/);
});

test('lerBrevo conta apenas os envios de e-mail e não chama a API sem chave', async () => {
  let pedido;
  const buscar = async (url, init) => { pedido = { url, init }; return { ok: true, status: 200, json: async () => ({ plan: [
    { type: 'free', creditsType: 'sendLimit', credits: 250 }, { type: 'sms', creditsType: 'sendLimit', credits: 30 }, { type: 'x', creditsType: 'outro', credits: 9 }] }) }; };
  assert.deepEqual(await lerBrevo('chave-teste', buscar), { creditos: 250 });
  assert.equal(pedido.url, 'https://api.brevo.com/v3/account'); assert.equal(pedido.init.headers['api-key'], 'chave-teste');
  let chamou = false;
  assert.deepEqual(await lerBrevo('', async () => { chamou = true; }), { creditos: null, erro: 'sem-chave' });
  assert.equal(chamou, false);
  assert.deepEqual(await lerBrevo('k', async () => ({ ok: false, status: 401, json: async () => ({}) })), { creditos: null, erro: 'HTTP 401' });
  assert.deepEqual(await lerBrevo('k', async () => { throw new Error('detalhe externo'); }), { creditos: null, erro: 'falha de conexão' });
});

test('Brevo distingue zero confirmado de resposta sem saldo de e-mail', async () => {
  const sms = { type: 'sms', creditsType: 'sendLimit', credits: 120 };
  const ler = (plan) => lerBrevo('ficticia', async () => ({ ok: true, status: 200, json: async () => ({ plan }) }));
  assert.equal(cartaoBrevo(await ler([{ type: 'free', creditsType: 'sendLimit', credits: 0 }, sms])).nivel, 'acabou');
  assert.equal(cartaoBrevo(await ler([sms])).nivel, 'problema');
  assert.equal(cartaoBrevo(await ler([null])).nivel, 'problema');
  assert.equal(cartaoBrevo(await ler([{ type: 'subscription', creditsType: 'sendLimit', credits: -1 }, sms])).nivel, 'problema');
});

test('cartoesComAlerta lista só os que exigem ação', () => {
  const c = [cartaoBrevo({ creditos: 280 }), cartaoBrevo({ creditos: 0 }), cartaoDoisCaptcha(linha({ saldo: 1 }), agora)];
  assert.deepEqual(cartoesComAlerta(c).map((x) => x.nivel), ['acabou', 'baixo']);
});
