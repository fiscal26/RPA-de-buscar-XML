// PO-78-28, oráculo 7 (revisor B): o aviso "Envio ao Drive parado" aparece no sino do administrador quando o robô
// responde ao sinal mas a lista de suspensos está velha há mais de 30 min. Em a636afa, remover o aviso de
// carregarNotificacoes não derrubava nenhum teste (só copiaDriveParadaDesde era testada).
const { test } = require('node:test');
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
const falsos = {
  'server-only': {},
  '@/lib/mei-sugestoes': { carregarLembretesCadastroMei: async () => [] },
  '@/lib/mei-dados': { carregarMeis: async () => ({ erros: [], meis: [] }) },
};
const carregar = Module._load;
Module._load = function (pedido, pai, ...resto) {
  const deProjeto = pai?.filename?.startsWith(path.join(raiz, 'lib'));
  if (deProjeto && pedido in falsos) return falsos[pedido];
  return carregar.call(this, deProjeto && pedido.startsWith('@/') ? path.join(raiz, pedido.slice(2)) : pedido, pai, ...resto);
};
const { carregarNotificacoes } = require('../lib/notificacoes.ts');

// cliente fictício: toda consulta devolve vazio; xml_robos devolve o robô dado
const cliente = (robo) => ({
  from(tabela) {
    const resultado = { data: tabela === 'xml_robos' ? (Array.isArray(robo) ? robo : robo ? [robo] : []) : [], error: null };
    const cadeia = new Proxy({}, {
      get(_, nome) {
        if (nome === 'then') return (ok, erro) => Promise.resolve(resultado).then(ok, erro);
        return () => cadeia;
      },
    });
    return cadeia;
  },
});

const ha = (min) => new Date(Date.now() - min * 60_000).toISOString();
const avisoDrive = (lista) => lista.filter((n) => n.titulo === 'Envio ao Drive parado');

test('robô no ar com a lista de suspensos velha há 40 min: o administrador vê "Envio ao Drive parado"', async () => {
  const lista = await carregarNotificacoes(cliente({ id: 'vps', ultimo_sinal: ha(0.2), info: { lista_drive_em: ha(40) } }), true);
  const avisos = avisoDrive(lista);
  assert.equal(avisos.length, 1);
  assert.equal(avisos[0].gravidade, 'erro');
});

test('lista em dia, robô antigo sem a informação ou quem não é administrador: nenhum aviso de envio parado', async () => {
  assert.deepEqual(avisoDrive(await carregarNotificacoes(cliente({ id: 'vps', ultimo_sinal: ha(0.2), info: { lista_drive_em: ha(1) } }), true)), []);
  assert.deepEqual(avisoDrive(await carregarNotificacoes(cliente({ id: 'vps', ultimo_sinal: ha(0.2), info: {} }), true)), []);
  assert.deepEqual(avisoDrive(await carregarNotificacoes(cliente({ id: 'vps', ultimo_sinal: ha(0.2), info: { lista_drive_em: ha(40) } }), false)), []);
});

test('um robô saudável mais recente não esconde o aviso do segundo robô em atividade', async () => {
  const lista = await carregarNotificacoes(cliente([
    { id: 'vps1', ultimo_sinal: ha(0.1), info: { lista_drive_em: ha(1) } },
    { id: 'vps2', ultimo_sinal: ha(0.2), info: { lista_drive_em: ha(40) } },
  ]), true);
  const avisos = avisoDrive(lista);
  assert.equal(avisos.length, 1);
  assert.match(avisos[0].id, /:vps2:/);
});
