// Spec 06, R59 em laboratório: convite, senha nova, reenvio, origem do link e limite de tentativas, com o Supabase e a Brevo simulados.
// Não prova o correio nem o Supabase reais. Dados fictícios.
const { test, beforeEach } = require('node:test');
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

let db, sessao, cabecalhos, correio, brevo, agora, recusar, doSupabase;
const linhas = (tabela) => (db[tabela] ??= []);
/** O pedaço do PostgREST que estas telas usam. */
function de(tabela) {
  let acao = 'ler', dados, contar = false;
  const filtros = [];
  const fim = () => {
    const passa = (l) => filtros.every((f) => f(l));
    if (acao === 'inserir') {
      if (recusar === tabela) return { data: null, error: { message: 'recusado' } };
      const novos = [dados].flat().map((d) => ({ id: d.id ?? `id-${linhas(tabela).length + 1}`, criado_em: new Date(agora).toISOString(), ...d }));
      linhas(tabela).push(...novos);
      return { data: novos, error: null };
    }
    if (acao === 'apagar') { db[tabela] = linhas(tabela).filter((l) => !passa(l)); return { data: null, error: null }; }
    const achadas = linhas(tabela).filter(passa);
    if (contar && recusar === tabela) return { count: null, error: { message: 'relation does not exist' } };
    return contar ? { count: achadas.length, error: null } : { data: achadas, error: null };
  };
  const q = {
    select: (_, o) => { contar = Boolean(o?.count); return q; },
    insert: (d) => { acao = 'inserir'; dados = d; return q; },
    delete: () => { acao = 'apagar'; return q; },
    eq: (c, v) => { filtros.push((l) => l[c] === v); return q; },
    gte: (c, v) => { filtros.push((l) => l[c] >= v); return q; },
    lt: (c, v) => { filtros.push((l) => l[c] < v); return q; },
    single: async () => ({ data: fim().data[0] ?? null, error: null }),
    maybeSingle: async () => ({ data: fim().data[0] ?? null, error: null }),
    then: (ok, falha) => Promise.resolve(fim()).then(ok, falha),
  };
  return q;
}
const contas = () => linhas('contas');
const admin = { from: de, auth: { admin: {
  createUser: async ({ email, password }) => {
    if (contas().some((c) => c.email === email)) return { data: {}, error: { message: 'User already registered' } };
    const user = { id: `u-${contas().length + 1}`, email, senha: password };
    contas().push(user);
    return { data: { user }, error: null };
  },
  deleteUser: async (id) => { db.contas = contas().filter((c) => c.id !== id); return { error: null }; },
  generateLink: async ({ type, email }) => {
    if (!contas().some((c) => c.email === email)) return { data: null, error: { message: 'User not found' } };
    const hashed_token = `ficha+${linhas('fichas').length + 1}`;
    linhas('fichas').push({ hashed_token, type, email });
    return { data: { properties: { hashed_token } }, error: null };
  },
} } };
let logado;
const publico = { auth: {
  verifyOtp: async ({ type, token_hash }) => {
    const i = linhas('fichas').findIndex((f) => f.hashed_token === token_hash && f.type === type);
    if (i < 0) return { error: { message: 'Token has expired or is invalid' } };
    logado = linhas('fichas').splice(i, 1)[0].email;  // vale uma vez
    return { error: null };
  },
  resetPasswordForEmail: async (email, { redirectTo }) => { doSupabase.push([email, redirectTo]); return { error: null }; },
  exchangeCodeForSession: async () => ({ error: { message: 'invalid' } }),
  signInWithPassword: async ({ email, password }) => {
    const ok = contas().some((c) => c.email === email && c.senha === password);
    if (ok) logado = email;
    return { error: ok ? null : { message: 'Invalid login credentials' } };
  },
  updateUser: async ({ password }) => {
    const conta = contas().find((c) => c.email === logado);
    if (!conta) return { error: { message: 'Auth session missing!', name: 'AuthSessionMissingError' } };
    if (conta.senha === password) return { error: { message: 'New password should be different from the old password.', code: 'same_password' } };
    conta.senha = password;
    return { error: null };
  },
  signOut: async () => { logado = undefined; },
} };
const falsos = {
  'server-only': {},
  'next/cache': { revalidatePath: () => {} },
  'next/headers': { headers: async () => new Headers(cabecalhos) },
  'next/navigation': { redirect: (para) => { throw Object.assign(new Error('REDIRECT'), { para }); } },
  'next/server': { NextResponse: { redirect: (url) => ({ para: String(url) }) } },
  '@/lib/sessao': { contexto: async () => sessao },
  '@/lib/supabase/admin': { clienteAdmin: () => admin },
  '@/lib/supabase/server': { criarCliente: async () => publico },
};
const carregar = Module._load;
Module._load = function (pedido, pai, ...resto) {
  const deProjeto = ['app', 'lib', 'components'].some((p) => pai?.filename?.startsWith(path.join(raiz, p)));
  if (deProjeto && pedido in falsos) return falsos[pedido];
  return carregar.call(this, deProjeto && pedido.startsWith('@/') ? path.join(raiz, pedido.slice(2)) : pedido, pai, ...resto);
};
const { pedirLink } = require('../app/esqueci-senha/actions.ts');
const { entrar } = require('../app/login/actions.ts');
const { salvarSenhaNova } = require('../app/redefinir-senha/actions.ts');
const { criarPessoa } = require('../app/painel/equipe/actions.ts');
const { trocarMinhaSenha } = require('../app/painel/perfil/actions.ts');
const { GET } = require('../app/auth/confirmar/route.ts');

const form = (dados) => { const f = new FormData(); for (const [k, v] of Object.entries(dados)) f.set(k, v); return f; };
const link = () => /href="([^"]*\/auth\/confirmar[^"]*)"/.exec(correio.at(-1).htmlContent)[1].replaceAll('&amp;', '&');
const abrir = (endereco) => { const nextUrl = new URL(endereco); nextUrl.clone = () => new URL(nextUrl); return GET({ nextUrl }); };
const indoPara = async (f) => { try { return await f(); } catch (e) { if (!e.para) throw e; return e.para; } };

beforeEach((t) => {
  db = {}; correio = []; recusar = undefined; doSupabase = []; logado = undefined; agora = Date.parse('2026-12-30T12:00:00Z');
  brevo = () => new Response('{}', { status: 201 });
  cabecalhos = { host: 'xml.exemplo.com.br', 'x-real-ip': '10.0.0.1' };
  sessao = { admin: false, perfil: { id: 'g', papel: 'gestor', org_id: 'org-1' } };
  Object.assign(process.env, { BREVO_API_KEY: 'chave-ficticia', EMAIL_REMETENTE: 'nao-responda@exemplo.com.br', NEXT_PUBLIC_SITE_URL: 'https://xml.exemplo.com.br/' });
  t.mock.method(Date, 'now', () => agora);
  t.mock.method(globalThis, 'fetch', async (url, o) => {
    assert.match(String(url), /^https:\/\/api\.brevo\.com\//, 'só a Brevo simulada');
    const r = brevo();
    if (r.ok) correio.push(JSON.parse(o.body));
    return r;
  });
  linhas('organizacoes').push({ id: 'org-1', nome: 'Contábil Um' });
});
const convidar = (email = 'ana@exemplo.com.br') => criarPessoa(undefined, form({ nome: 'Ana Souza', email }));

test('convite: o link abre a sessão uma vez só, a pessoa cria a senha e entra com ela', async () => {
  assert.match((await convidar()).ok, /Enviamos para ana@exemplo\.com\.br/);
  assert.deepEqual(correio[0].to, [{ email: 'ana@exemplo.com.br', name: 'Ana Souza' }]);
  const convite = link();
  assert.equal((await abrir(convite)).para, 'https://xml.exemplo.com.br/redefinir-senha');
  assert.deepEqual(await salvarSenhaNova(undefined, form({ nova: 'curta', repetida: 'curta' })), { erro: 'A senha precisa de pelo menos 8 caracteres.' });
  assert.equal(await indoPara(() => salvarSenhaNova(undefined, form({ nova: 'senha-da-ana', repetida: 'senha-da-ana' }))), '/login?senha=nova');
  assert.equal(await indoPara(() => entrar(undefined, form({ email: 'ANA@exemplo.com.br ', senha: 'senha-da-ana' }))), '/painel');
  assert.equal((await abrir(convite)).para, 'https://xml.exemplo.com.br/login?erro=link', 'o link usado não vale de novo');
  assert.match((await convidar()).erro, /Já existe um acesso/);
});

test('o gestor só convida para o próprio escritório e como colaborador', async () => {
  await criarPessoa(undefined, form({ nome: 'Bia', email: 'bia@exemplo.com.br', org_id: 'org-2', papel: 'gestor' }));
  assert.deepEqual(linhas('perfis').map((p) => [p.org_id, p.papel]), [['org-1', 'usuario']]);
  sessao = { admin: false, perfil: { id: 'c', papel: 'usuario', org_id: 'org-1' } };
  assert.match((await convidar('caio@exemplo.com.br')).erro, /Só o gestor/);
  assert.equal(contas().length, 1);
});

test('reenvio: quem perdeu o convite recebe outro por "esqueci minha senha"; a resposta não diz quem tem acesso', async () => {
  await convidar();
  await convidar('desligado@exemplo.com.br');
  linhas('perfis').find((p) => p.email.startsWith('desligado')).ativo = false;
  correio.length = 0;
  const respostas = [];
  for (const email of ['ana@exemplo.com.br', 'desligado@exemplo.com.br', 'ninguem@exemplo.com.br']) {
    respostas.push(JSON.stringify(await pedirLink(undefined, form({ email }))).replace(email, 'X'));
  }
  assert.equal(new Set(respostas).size, 1);
  assert.deepEqual(correio.map((c) => c.to[0].email), ['ana@exemplo.com.br']);
  assert.equal((await abrir(link())).para, 'https://xml.exemplo.com.br/redefinir-senha');
});

test('o link aponta para o endereço fixado do portal, não para o que o pedido informa', async () => {
  await convidar();
  cabecalhos = { ...cabecalhos, host: 'outro-site.example', 'x-forwarded-host': 'outro-site.example' };
  await pedirLink(undefined, form({ email: 'ana@exemplo.com.br' }));
  assert.ok(link().startsWith('https://xml.exemplo.com.br/auth/confirmar?token_hash=ficha%2B2&'), link());
  assert.ok(!JSON.stringify(correio.at(-1)).includes('outro-site'));
});

test('depois do link, só se vai a páginas do próprio portal', async () => {
  for (const [proximo, certo] of [['/redefinir-senha', '/redefinir-senha'], ['//outro-site.example', '/painel'], ['/\\outro-site.example', '/painel'],
    ['https://outro-site.example', '/painel'], ['/painel?x=1', '/painel'], ['javascript:alert(1)', '/painel']]) {
    linhas('fichas').push({ hashed_token: 'f', type: 'recovery', email: 'ana@exemplo.com.br' });
    const { para } = await abrir(`https://xml.exemplo.com.br/auth/confirmar?token_hash=f&type=recovery&proximo=${encodeURIComponent(proximo)}`);
    assert.equal(para, `https://xml.exemplo.com.br${certo}`, proximo);
  }
  assert.equal((await abrir('https://xml.exemplo.com.br/auth/confirmar')).para, 'https://xml.exemplo.com.br/login?erro=link');
});

test('senha nova: dois links por e-mail e dez por endereço de rede a cada 15 minutos, com a mesma resposta', async () => {
  await convidar();
  correio.length = 0;
  const pedir = (email = 'ana@exemplo.com.br') => pedirLink(undefined, form({ email }));
  const [um, , tres] = [await pedir(), await pedir(), await pedir()];
  assert.deepEqual(tres, um);
  assert.equal(correio.length, 2);
  agora += 15 * 60_000 + 1;
  await pedir();
  assert.equal(correio.length, 3, 'passado o prazo, volta a enviar');
  for (let i = 0; i < 9; i++) await pedir(`pessoa${i}@exemplo.com.br`);
  await pedir();
  assert.equal(correio.length, 3, 'o endereço de rede já pediu dez');
  cabecalhos['x-real-ip'] = '10.0.0.2';
  await pedir();
  assert.equal(correio.length, 4);
});

test('login: cinco senhas erradas travam por 15 minutos, mesmo com a senha certa; acertar antes zera a conta', async () => {
  await convidar();
  contas()[0].senha = 'senha-da-ana';
  const tentar = (senha) => indoPara(() => entrar(undefined, form({ email: 'ana@exemplo.com.br', senha })));
  for (const _ of ['antes', 'depois de zerar']) {
    for (let i = 0; i < 4; i++) assert.deepEqual(await tentar('errada'), { erro: 'E-mail ou senha incorretos.' });
    assert.equal(await tentar('senha-da-ana'), '/painel');
  }
  for (let i = 0; i < 5; i++) await tentar('errada');
  assert.match((await tentar('senha-da-ana')).erro, /Aguarde 15 minutos/);
  agora += 15 * 60_000 + 1;
  assert.equal(await tentar('senha-da-ana'), '/painel');
});

test('com o correio fora do ar, o convite diz o que fazer e a recuperação não revela nada', async (t) => {
  const registro = t.mock.method(console, 'error', () => {});
  brevo = () => new Response('erro interno', { status: 500 });
  const { ok } = await convidar();
  assert.match(ok, /o e-mail não foi enviado/);
  assert.match(ok, /Esqueci minha senha/);
  const fora = await pedirLink(undefined, form({ email: 'ana@exemplo.com.br' }));
  const ninguem = await pedirLink(undefined, form({ email: 'eva@exemplo.com.br' }));
  assert.equal(fora.ok.replace('ana@', '@'), ninguem.ok.replace('eva@', '@'));
  assert.ok(!registro.mock.calls.some((c) => /ficha|token/.test(c.arguments.join(' '))), 'o link não vai para o registro');
});

test('senha nova recusada: a pessoa entende o motivo, sem texto técnico', async (t) => {
  t.mock.method(console, 'error', () => {});
  await convidar();
  await abrir(link());
  contas()[0].senha = 'senha-antiga';
  const salvar = (nova) => salvarSenhaNova(undefined, form({ nova, repetida: nova }));
  assert.deepEqual(await salvar('senha-antiga'), { erro: 'A senha nova precisa ser diferente da atual.' });
  t.mock.method(publico.auth, 'updateUser', async () => ({ error: { message: 'Password is known to be weak', code: 'weak_password' } }), { times: 1 });
  assert.match((await salvar('12345678')).erro, /fácil de descobrir/);
  t.mock.method(publico.auth, 'updateUser', async () => ({ error: { message: 'Session not found', code: 'session_not_found' } }), { times: 1 });
  assert.match((await salvar('senha-nova-1')).erro, /O link expirou/);
  t.mock.method(admin.auth.admin, 'createUser', async () => ({ data: {}, error: { message: 'Password is known to be weak', code: 'weak_password' } }), { times: 1 });
  assert.match((await criarPessoa(undefined, form({ nome: 'Bia', email: 'bia@exemplo.com.br', senha: '12345678' }))).erro, /fácil de descobrir/);
  logado = undefined;
  assert.deepEqual(await salvar('senha-nova-1'), { erro: 'O link expirou. Volte ao login e use "Esqueci minha senha" para receber outro.' });
});

test('se o perfil não é gravado, a conta criada é desfeita e o convite pode ser repetido', async (t) => {
  t.mock.method(console, 'error', () => {});
  recusar = 'perfis';
  assert.deepEqual(await convidar(), { erro: 'Não consegui criar o acesso agora. Tente de novo em alguns minutos.' });
  assert.equal(contas().length, 0);
  assert.equal(correio.length, 0);
  recusar = undefined;
  assert.ok((await convidar()).ok);
});

test('trocar a própria senha exige a atual', async () => {
  await convidar();
  contas()[0].senha = 'senha-atual';
  sessao = { supabase: publico, perfil: { id: contas()[0].id, email: 'ana@exemplo.com.br' } };
  logado = 'ana@exemplo.com.br';
  const trocar = (atual) => trocarMinhaSenha(undefined, form({ atual, nova: 'senha-nova-1', repetida: 'senha-nova-1' }));
  assert.deepEqual(await trocar('chute'), { erro: 'A senha atual não confere.' });
  assert.equal(contas()[0].senha, 'senha-atual');
  assert.ok((await trocar('senha-atual')).ok);
  assert.equal(contas()[0].senha, 'senha-nova-1');
});

test('criada a senha pelo link, a sessão do link termina', async () => {
  await convidar();
  await abrir(link());
  await indoPara(() => salvarSenhaNova(undefined, form({ nova: 'senha-da-ana', repetida: 'senha-da-ana' })));
  assert.equal(logado, undefined);
});

test('sem a Brevo: o convite exige senha provisória de 8 letras e a recuperação vai pelo e-mail do Supabase', async () => {
  delete process.env.BREVO_API_KEY;
  assert.match((await convidar()).erro, /senha provisória/);
  const com = (senha) => criarPessoa(undefined, form({ nome: 'Ana Souza', email: 'ana@exemplo.com.br', senha }));
  assert.match((await com('curta')).erro, /8 caracteres/);
  assert.match((await com('provisoria-1')).ok, /já pode entrar/);
  await pedirLink(undefined, form({ email: 'ana@exemplo.com.br' }));
  assert.deepEqual(doSupabase, [['ana@exemplo.com.br', 'https://xml.exemplo.com.br/auth/confirmar?proximo=/redefinir-senha']]);
  assert.equal(correio.length, 0);
});

test('chave da Brevo quebrada: nem a tela nem o registro mostram a chave', async (t) => {
  const registro = t.mock.method(console, 'error', () => {});
  t.mock.method(globalThis, 'fetch', async () => { throw new TypeError('Headers.append: "chave-ficticia" is an invalid header value.'); });
  const { ok } = await convidar();
  assert.match(ok, /o e-mail não foi enviado/);
  assert.ok(!(ok + JSON.stringify(registro.mock.calls.map((c) => c.arguments))).includes('chave-ficticia'));
});

test('sem a tabela do freio, ninguém fica preso para fora', async () => {
  await convidar();
  contas()[0].senha = 'senha-da-ana';
  recusar = 'xml_tentativas';
  assert.equal(await indoPara(() => entrar(undefined, form({ email: 'ana@exemplo.com.br', senha: 'senha-da-ana' }))), '/painel');
});
