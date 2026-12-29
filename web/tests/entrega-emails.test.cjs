// Spec 04, item 5: quem recebe o e-mail de entrega parada, o que ele diz e o que acontece quando o envio falha. Nenhum envio de verdade.
const { test, beforeEach } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const Module = require('node:module');
const ts = require('typescript');

const raiz = path.join(__dirname, '..');
require.extensions['.ts'] = (m, file) => m._compile(ts.transpileModule(fs.readFileSync(file, 'utf8'), {
  compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022, esModuleInterop: true } }).outputText, file);
let e;
const falsos = {
  'server-only': {}, 'next/headers': { headers: async () => new Map() },
  'next/server': { NextResponse: { json: (dados, o) => ({ dados, status: o?.status ?? 200 }) } },
  '@/lib/alertas-mei': { verificarAlertasMei: async () => { e.mei++; return { verificados: 0, enviados: 0, erros: [] }; } },
  '@/lib/supabase/admin': { clienteAdmin: () => ({
    from: () => { const filtros = {}; const q = { select: () => q, eq: (c, v) => { filtros[c] = v; return q; },
      then: (ok) => ok({ data: e.perfis.filter((p) => Object.entries(filtros).every(([c, v]) => p[c] === v)), error: null }) }; return q; },
    rpc: async (nome, p) => { e.rpc.push([nome, p]); if (e.quebra) throw new Error('detalhe interno');
      return nome === 'xml_entrega_emails_reservar' ? { data: e.avisos, error: e.erro } : { data: null, error: null }; } }) },
};
const carregar = Module._load;
Module._load = function (pedido, pai, ...r) {
  if (pedido in falsos) return falsos[pedido];
  return carregar.call(this, pedido.startsWith('@/') ? path.join(raiz, pedido.slice(2)) : pedido, pai, ...r);
};
const { avisarEntregaParada } = require('../lib/entrega-emails.ts');
const { emailEntregaParada } = require('../lib/entrega-parada.ts');
const { POST } = require('../app/api/robo/entrega-parada/route.ts');
const { GET } = require('../app/api/cron/alertas-mei/route.ts');

const pessoa = (nome, resto = {}) => ({ nome, email: `${nome}@ficticio.test`, papel: 'admin', ativo: true, ...resto });
beforeEach(() => {
  Object.assign(process.env, { BREVO_API_KEY: 'ficticia', EMAIL_REMETENTE: 'avisos@ficticio.test', NEXT_PUBLIC_SITE_URL: 'https://ficticio.test', SUPABASE_SERVICE_ROLE_KEY: 'segredo', CRON_SECRET: 'cron' });
  e = { mei: 0, rpc: [], enviados: [], recusar: () => false, erro: null, quebra: false, avisos: [{ id: 'x1', codigo: 'sem_espaco', desde: '2026-12-29T12:00:00Z', empresas: 3 }],
    perfis: [pessoa('ana'), pessoa('bia'), pessoa('saiu', { ativo: false }), pessoa('escritorio', { papel: 'gestor' })] };
  global.fetch = async (_, o) => { const c = JSON.parse(o.body); if (e.recusar(c)) return { ok: false, status: 500, text: async () => 'fora' }; e.enviados.push(c); return { ok: true, status: 201 }; };
});
const concluidos = () => e.rpc.filter(([n]) => n.endsWith('concluir')).map(([, p]) => p);

test('vai aos administradores ativos da LotiVisse, e a ninguém do escritório', async () => {
  assert.deepEqual(await avisarEntregaParada(), { enviados: 1, erros: [] });
  assert.deepEqual(e.enviados.map((m) => m.to[0].email), ['ana@ficticio.test', 'bia@ficticio.test']);
  assert.deepEqual(concluidos(), [{ p_id: 'x1', p_enviado: true }]);
  assert.match(e.enviados[0].textContent, /https:\/\/ficticio\.test\/painel\/agendamentos/);
});

test('um envio aceito basta; todos recusados deixam o aviso para a próxima vez', async () => {
  e.recusar = (m) => m.to[0].email.startsWith('ana');
  assert.equal((await avisarEntregaParada()).enviados, 1);
  e.recusar = () => true;
  const r = await avisarEntregaParada();
  assert.equal(r.enviados, 0); assert.equal(r.erros.length, 1);
  assert.deepEqual(concluidos().map((c) => c.p_enviado), [true, false]);
});

test('sem e-mail configurado ou sem administrador, nada é reservado', async () => {
  e.perfis = [pessoa('escritorio', { papel: 'gestor' })];
  assert.equal((await avisarEntregaParada()).erros.length, 1);
  delete process.env.BREVO_API_KEY; e.perfis = [pessoa('ana')];
  assert.equal((await avisarEntregaParada()).erros.length, 1);
  assert.deepEqual([e.rpc, e.enviados], [[], []]);
});

test('todo motivo tem assunto e o que fazer, sem código interno', () => {
  const assuntos = new Set();
  for (const c of ['sem_destino', 'sem_espaco', 'sem_autorizacao', 'drive_fora', 'destino_mudou', 'original_ausente', 'sem_noticia', 'inesperada', 'conflito', 'arquivo_perdido', 'destino_ausente', 'danfe_pendente']) {
    const m = emailEntregaParada(c, '2026-12-29T12:00:00Z', 1), tudo = [m.assunto, ...m.paragrafos].join(' ');
    assert.match(tudo, /Desde 29\/12\/2026, 09:00, 1 empresa está/, c);
    assert.doesNotMatch(tudo, /undefined|_/, c);
    assuntos.add(m.assunto + m.paragrafos[1]);
  }
  assert.equal(assuntos.size, 12);
});

test('na cópia automática não há empresa a contar', () => {
  for (const c of ['copia_conflito', 'copia_parada', 'sem_espaco']) {
    const m = emailEntregaParada(c, '2026-12-29T12:00:00Z', 0), tudo = [m.assunto, ...m.paragrafos].join(' ');
    assert.match(tudo, /Desde 29\/12\/2026, 09:00, na cópia automática ao Drive\./, c);
    assert.doesNotMatch(tudo, /empresa|undefined|_/, c);
  }
});

test('a rota do robô exige a chave dele', async () => {
  const pedir = (chave) => POST({ headers: { get: () => chave } });
  for (const chave of [null, '', 'errada', 'segredX']) assert.equal((await pedir(chave)).status, 401);
  assert.deepEqual(e.rpc, []);
  assert.deepEqual((await pedir('segredo')).dados, { enviados: 1, erros: [] });
});

test('o agendamento diário também avisa, e a falha dele não impede o alerta do MEI', async () => {
  const diario = () => GET({ headers: { get: () => 'Bearer cron' } });
  assert.equal((await diario()).dados.entregas.enviados, 1);
  e.quebra = true;
  const { dados } = await diario();
  assert.equal(e.mei, 2); assert.doesNotMatch(JSON.stringify(dados), /detalhe interno/);
});
