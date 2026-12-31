// PO-78-47: o que a tela entende como número ou chave de nota, e o que ela diz de cada resultado. Dados fictícios.
const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs'), path = require('node:path'), ts = require('typescript');
const raiz = path.join(__dirname, '..');
function carregar(arquivo) {
  const modulo = { exports: {} };
  const js = ts.transpileModule(fs.readFileSync(arquivo, 'utf8'), { compilerOptions: { module: 'CommonJS', target: 'ES2022' } }).outputText;
  new Function('module', 'exports', 'require', js)(modulo, modulo.exports, (nome) => nome === 'server-only' ? {}
    : carregar(nome.startsWith('@/') ? path.join(raiz, `${nome.slice(2)}.ts`) : path.join(path.dirname(arquivo), `${nome}.ts`)));
  return modulo.exports;
}
const { RECUSAS_BUSCA, buscaParada, lerChaveRecebida, lerNumero, linkDaNota, resultadoBusca } = carregar(path.join(raiz, 'lib/busca-nota.ts'));
const { dvChave } = carregar(path.join(raiz, 'lib/nfce.ts'));
const { avisosDaNumeracao, semAvulsas } = carregar(path.join(raiz, 'lib/nfce-dados.ts'));
const CNPJ = '11222333000181', OUTRO = '99999999000191';
const chave = (n, { serie = '001', doc = CNPJ, mod = '55' } = {}) => { const b = `242611${doc}${mod}${serie}${String(n).padStart(9, '0')}112345678`; return b + dvChave(b); };

test('número da nota: só dígitos, com a série do filtro ou a única da empresa', () => {
  assert.deepEqual(lerNumero(' 1.234 ', '', ['001'], CNPJ, '65'), { serie: '001', numero: 1234 });
  assert.deepEqual(lerNumero('1234', '2', ['001', '002'], CNPJ, '65'), { serie: '002', numero: 1234 });
  assert.deepEqual(lerNumero('1234', '', ['001', '002'], CNPJ, '65'), { serie: null, numero: 1234 }, 'com duas séries, a tela pergunta');
  assert.deepEqual(lerNumero('1234', '', [], CNPJ, '65'), { serie: null, numero: 1234 });
  for (const t of ['01122233', '11222333', '222333000', '01.122.233']) assert.equal(lerNumero(t, '', ['001'], CNPJ, '65').pedaco, true, t);
  for (const t of ['1122233', '000112223', '000.112.223']) assert.equal(lerNumero(t, '', ['001'], CNPJ, '65').pedaco, undefined, t);
  for (const t of ['', 'padaria', '12a', '0', '000', '1234567890', '11222333000181']) assert.equal(lerNumero(t, '', ['001'], CNPJ, '65'), null, t);
});

test('chave da própria empresa no campo Buscar vira a série e o número; de outra empresa ou modelo, não', () => {
  assert.deepEqual(lerNumero(chave(77, { serie: '007' }), '1', ['001'], CNPJ, '55'), { serie: '007', numero: 77 });
  assert.equal(lerNumero(chave(77), '', ['001'], CNPJ, '65'), null);
  assert.equal(lerNumero(chave(77, { doc: OUTRO }), '', ['001'], CNPJ, '55'), null);
  const c = chave(77); assert.equal(lerNumero(c.slice(0, 43) + (Number(c[43]) + 1) % 10, '', ['001'], CNPJ, '55'), null);
});

test('chave da recebida é conferida antes de gastar consulta', () => {
  const boa = chave(5, { doc: OUTRO });
  assert.deepEqual(lerChaveRecebida(boa.replace(/(.{4})/g, '$1 '), CNPJ), { chave: boa });
  assert.match(lerChaveRecebida('1', CNPJ).erro, /tem 1 dígito\. São 44/);
  assert.match(lerChaveRecebida(boa.slice(0, 43) + (Number(boa[43]) + 1) % 10, CNPJ).erro, /não existe/);
  assert.match(lerChaveRecebida(chave(5, { doc: OUTRO, mod: '65' }), CNPJ).erro, /não é de NF-e/);
  assert.equal(lerChaveRecebida(chave(5), CNPJ).erro, RECUSAS_BUSCA.propria);
});

const AGORA = Date.parse('2026-12-30T15:00:00Z');
const b = (o = {}) => ({ id: 'b', serie: '001', numero: 5, chave: null, pedida_em: '2026-12-30T12:00:00Z', pedida_nome: 'Ana', tentativas: 0, encerrada_em: null, resultado: '', nota: null, emissao: null, na_lista: true, ...o });
const diz = (busca, o = {}) => resultadoBusca(busca, { agora: AGORA, proxima: '2026-12-30T15:20:00Z', status: 'ok', origem: 'nfce_monitor', avulsa: false, ...o });

test('cada resultado do banco tem frase própria, sem repetir', () => {
  const sql = fs.readFileSync(path.join(raiz, 'supabase/migrations/20261231180000_monitores_busca.sql'), 'utf8');
  const lista = sql.match(/desfecho in \(([^)]*)\)/)[1].match(/'[a-z_]+'/g).map((x) => x.slice(1, -1));
  assert.ok(lista.length >= 9);
  const frases = [...lista, 'achada'].map((resultado) => diz(b({ resultado, emissao: resultado === 'achada' ? '2026-11-10T12:00:00Z' : null, encerrada_em: '2026-12-30T14:00:00Z' })));
  assert.equal(new Set(frases).size, frases.length);
  for (const f of frases) assert.doesNotMatch(f, /^Na fila|undefined|null/);
  const recusas = new Set([...sql.matchAll(/return '([a-z_]+)'/g)].map((m) => m[1]).filter((x) => x !== 'ok'));
  for (const r of recusas) assert.ok(RECUSAS_BUSCA[r], `sem texto para ${r}`);
});

test('em andamento: diz quando o robô consulta, e avisa quando ele não responde', () => {
  assert.equal(diz(b()), 'Na fila. Próxima consulta do robô: 30/12/2026, 12:20.');
  assert.equal(diz(b(), { proxima: '2026-12-30T14:59:00Z' }), 'Na fila. O robô consulta em alguns minutos.');
  assert.equal(diz(b(), { status: 'processando' }), 'Na fila. O robô está consultando a empresa agora.');
  assert.match(diz(b({ tentativas: 2 })), /ainda não respondeu sobre esta nota\. O robô tenta de novo/);
  const velha = b({ pedida_em: '2026-12-29T13:59:00Z' });
  assert.ok(buscaParada(velha, AGORA, 'ok') && !buscaParada({ ...velha, tentativas: 1 }, AGORA, 'ok') && !buscaParada(b({ pedida_em: '2026-12-29T14:01:00Z' }), AGORA, 'ok'));
  assert.match(diz(velha), /não respondeu a esta busca em mais de um dia/);
});

test('sem certificado, sem referência ou com a SEFAZ fora do ar, a culpa não é do robô', () => {
  const velha = b({ pedida_em: '2026-12-28T12:00:00Z' });
  for (const [status, texto] of [['certificado', /certificado A1 válido/], ['referencia', /nota de referência/], ['erro', /consulta desta empresa falhou\. O robô tenta de novo\. Próxima consulta/]]) {
    assert.match(diz(velha, { status }), texto); assert.equal(buscaParada(velha, AGORA, status), false);
  }
});

test('recebida de que só chegou o cancelamento', () => {
  assert.match(diz(b({ resultado: 'achada' }), { origem: 'nfe_recebidas' }), /Só o cancelamento dela chegou/);
  assert.equal(diz(b({ resultado: 'achada' })), 'Achada.');
});

test('achada: o mês, o aviso da avulsa e a nota que aparece em outra empresa', () => {
  const achada = b({ resultado: 'achada', emissao: '2026-08-01T01:00:00Z' });
  assert.equal(diz(achada), 'Achada. É de 07/2026.', 'mês de Brasília');
  assert.match(diz(achada, { avulsa: true }), /fora da numeração que o robô acompanha/);
  assert.match(diz({ ...achada, na_lista: false }), /lista de outra empresa do escritório/);
});

test('o endereço da nota abre a tela no mês dela', () => {
  assert.equal(linkDaNota('/m/x', 'nfce_monitor', { emissao: '2026-02-10T12:00:00Z', numero: 5, serie: '001' }), '/m/x?de=2026-02-01&ate=2026-02-28&serie=1&q=5');
  assert.equal(linkDaNota('/m/x', 'nfe_recebidas', { emissao: '2026-02-10T12:00:00Z', numero: '5', serie: '1' }), '/m/x?mes=2026-02');
  assert.equal(linkDaNota('/m/x', 'nfce_monitor', { emissao: null, numero: 5, serie: '001' }), null);
});

test('a nota avulsa não cria aviso de trecho não procurado', async () => {
  const nota = (numero) => ({ serie: '001', numero, emissao: '2026-12-10T12:00:00.000Z', reaproveitada: false });
  const todas = [...Array.from({ length: 200 }, (_, i) => nota(i + 1)), nota(9000)];
  const banco = { from: () => {
    let l = [...todas];
    const q = { select: () => q, eq: () => q, not: (k, _op, v) => { const fora = v.slice(1, -1).split(',').map(Number); l = l.filter((x) => !fora.includes(x[k])); return q; },
      lt: (k, v) => { l = l.filter((x) => x[k] < v); return q; }, gte: (k, v) => { l = l.filter((x) => x[k] >= v); return q; }, lte: (k, v) => { l = l.filter((x) => x[k] <= v); return q; },
      limit: (n) => { l = l.slice(0, n); return q; }, order: (k, o) => { l.sort((a, c) => (a[k] - c[k]) * (o?.ascending === false ? -1 : 1)); return q; }, then: (ok) => Promise.resolve({ data: l, error: null }).then(ok) };
    return q;
  } };
  const aviso = async (avulsas) => (await avisosDaNumeracao(banco, 'xml_nfce_notas', { org_id: 'o', cnpj: 'c' }, '2026-12-01', [{ serie: '001', menor_consultado: 1, vagos: [] }], todas, avulsas))['001'].naoProcurado;
  assert.deepEqual(await aviso([]), [201, 8999]);
  assert.equal(await aviso([{ serie: '001', numero: 9000 }]), null);
  // a avulsa de um mês anterior não diz onde a numeração deste mês começa
  todas.length = 0; todas.push({ serie: '001', numero: 50, emissao: '2026-11-10T12:00:00.000Z', reaproveitada: false }, ...Array.from({ length: 5 }, (_, i) => nota(1000 + i)));
  const doMes = todas.slice(1), antiga = async (avulsas) => (await avisosDaNumeracao(banco, 'xml_nfce_notas', { org_id: 'o', cnpj: 'c' }, '2026-12-01', [{ serie: '001', menor_consultado: 1, vagos: [] }], doMes, avulsas))['001'].naoProcurado;
  assert.deepEqual(await antiga([]), [51, 999]);
  assert.equal(await antiga([{ serie: '001', numero: 50 }]), null);
  todas.length = 0; todas.push(...Array.from({ length: 200 }, (_, i) => nota(i + 1)), nota(9000));
  assert.equal(semAvulsas(todas, [{ serie: '002', numero: 9000 }]).length, 201);
});
