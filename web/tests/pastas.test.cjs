// Spec 03, passo 5: textos da tela Pastas no Drive e avisos do sino. Dados fictícios.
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
  const deProjeto = ['lib', 'app'].some((d) => pai?.filename?.startsWith(path.join(raiz, d)));
  if (deProjeto && pedido in falsos) return falsos[pedido];
  return carregar.call(this, deProjeto && pedido.startsWith('@/') ? path.join(raiz, pedido.slice(2)) : pedido, pai, ...resto);
};
const { carregarNotificacoes } = require('../lib/notificacoes.ts');
const { temPastas, resumirConferencias, carregarBloqueadas } = require('../lib/pastas-dados.ts');
const { documentoDoItem, rotuloCampo, valorCampo, sugerirApelido, camposDiferentes, comNfse, comMonitor, nfseDeOutroCodigo } = require('../lib/pastas.ts');

const cadeia = (data, error = null) => {
  const q = new Proxy({}, { get: (_, nome) => (nome === 'then' ? (ok, erro) => Promise.resolve({ data, error }).then(ok, erro)
    : nome === 'range' ? (de, ate) => cadeia(data && data.slice(de, ate + 1), error) : () => q) });
  return q;
};
const cliente = ({ tarefas = [], bloqueadas = [], nfse = [], conferencias = [], pendencias = [], falha = null, rota = [{ id: 'o' }] }) => ({
  rpc: (nome) => nome === 'xml_pastas_portal' ? cadeia(falha ? null : bloqueadas, falha)
    : nome === 'xml_pastas_nfse_portal' ? cadeia(falha ? null : nfse, falha)
    : nome === 'xml_monitor_pendencias_portal' ? cadeia(falha ? null : pendencias, falha)
    : nome === 'xml_conferencias_portal' ? cadeia(falha ? null : conferencias, falha) : cadeia(null),
  from: (tabela) => cadeia(tabela === 'xml_tarefas' ? tarefas : tabela === 'organizacoes' ? rota : []),
});
const avisos = (dados, admin = false) => carregarNotificacoes(cliente(dados), admin);

const [UMA, DUAS] = ['1', '2'].map((d) => d.repeat(44));
const pedido = (chaves, resto = {}, mensagem = 'XMLs divergentes.') => ({ id: 't', org_id: 'o', agendamento_id: 'ag', ie: '160000001', nome: 'Loja', status: 'erro', mensagem, tipos: ['nfe_saida'],
  criado_em: '2026-12-27T12:00:00Z', concluido_em: null, detalhes: {
    nfe_saida: { situacao: 'erro', mensagem, competencia: '2026-11', pdf: { pendentes: 1 } },
    conferencia_xml: { competencia: '2026-11', servicos: { nfe_saida: { quantidade: chaves.length, assinatura: 'a'.repeat(64), aviso_gravado: true, copias_destacadas: true, a_conferir: chaves, ...resto } } } } });
const nota = (chave, resto = {}) => ({ pasta_id: 'p', org_id: 'o', escritorio: 'Escritório', ie: '160000001', empresa: 'Loja', competencia: '2026-11-01', item: `nota:${chave}`,
  vale: null, criado_em: '2026-12-27T12:00:00Z', pode_escolher: false, ...resto });
const titulos = (l, inicio) => l.filter((n) => n.titulo.startsWith(inicio));

test('a nota que a pasta já trata não é citada também pelo pedido', async () => {
  const l = await avisos({ tarefas: [pedido([UMA])], conferencias: [nota(UMA)] });
  assert.equal(titulos(l, 'XMLs divergentes').length, 0);
  const [n] = titulos(l, 'Nota em mais de uma versão');
  assert.equal(n.texto, '1 nota de 11/2026. A LotiVisse confere qual versão vale.');
  assert.equal(titulos(l, 'PDF das notas').length, 1, 'sem o aviso do pedido, a falta de PDF tem aviso próprio');
});

test('PDF danificado retirado continua avisado quando a conferência passa a ser da pasta', async () => {
  const t = pedido([UMA], { pdfs_danificados_retirados: 1 });
  t.detalhes.nfe_saida.pdf = {};
  assert.match(titulos(await avisos({ tarefas: [t], conferencias: [nota(UMA)] }), 'PDF das notas')[0].texto, /PDFs danificados anteriores foram retirados/);
  assert.equal(titulos(await avisos({ tarefas: [t] }), 'PDF das notas').length, 0, 'o aviso da conferência já diz');
});

test('a que a pasta não trata continua no aviso do pedido, só ela', async () => {
  const l = await avisos({ tarefas: [pedido([UMA, DUAS])], conferencias: [nota(UMA)] });
  assert.match(titulos(l, 'XMLs divergentes')[0].texto, /Uma chave fiscal tem versões diferentes\. Abra Aviso do Sistema\.txt/);
  assert.equal(titulos(l, 'PDF das notas').length, 0);
});

test('a mesma chave em outra empresa ou outro mês não cala o aviso', async () => {
  for (const resto of [{ org_id: 'x' }, { ie: '160000002' }, { competencia: '2026-10-01' }, { item: `evento:${UMA}:110111:1` }]) {
    assert.equal(titulos(await avisos({ tarefas: [pedido([UMA])], conferencias: [nota(UMA, resto)] }), 'XMLs divergentes').length, 1, JSON.stringify(resto));
  }
});

test('depois da escolha os dois avisos somem, e a consulta com falha mostra o do pedido', async () => {
  const dados = { tarefas: [pedido([UMA])], conferencias: [nota(UMA, { vale: 'v' })] };
  const l = await avisos(dados);
  assert.deepEqual([titulos(l, 'XMLs divergentes').length, titulos(l, 'Nota em mais').length], [0, 0]);
  assert.equal(titulos(await avisos({ ...dados, falha: { code: '08006', message: 'x' } }), 'XMLs divergentes').length, 1);
});

test('nota resolvida que volta a divergir: o pedido avisa até a pasta receber a versão nova', async () => {
  const conferencias = [nota(UMA, { vale: 'v' })];
  const visto = async (resto, extra) => titulos(await avisos({ tarefas: [{ ...pedido([UMA], extra), ...resto }], conferencias }), 'XMLs divergentes').length;
  assert.equal(await visto({ status: 'entregando' }), 1, 'a pasta ainda não sabe da versão nova');
  assert.equal(await visto({ status: 'erro' }), 0, 'entregue: se fosse nova, a conferência teria reaberto');
  assert.equal(await visto({ status: 'erro' }, { copias_destacadas: false }), 1, 'a cópia não foi gravada e não chega à pasta');
  assert.equal(titulos(await avisos({ tarefas: [{ ...pedido([UMA]), status: 'entregando' }], conferencias: [nota(UMA)] }), 'XMLs divergentes').length, 0);
});

test('arquivo perdido antes da entrega: o sino manda pedir de novo mesmo com a nota já em conferência', async () => {
  const perdido = 'Um arquivo coletado se perdeu antes de chegar ao Drive. Peça esta competência de novo.';
  for (const vale of [null, 'v']) {
    const acao = async (mensagem) => titulos(await avisos({ tarefas: [pedido([UMA], {}, mensagem)], conferencias: [nota(UMA, { vale })] }), 'Loja precisa da sua ação');
    assert.match((await acao(`XMLs divergentes. ${perdido}`))[0].texto, /Agende de novo/);
    assert.equal((await acao('XMLs divergentes.')).length, 0, 'só a divergência já tem aviso');
  }
});

test('a falha inesperada na consulta do escritório não derruba o sino', async () => {
  const c = cliente({ falha: { code: '57014', message: 'x' }, tarefas: [pedido([UMA])] }), from = c.from;
  c.from = (t) => { if (t === 'organizacoes') throw new Error('rede'); return from(t); };
  assert.equal(titulos(await carregarNotificacoes(c, false), 'XMLs divergentes').length, 1);
});

test('consulta das pastas com falha é avisada, só para quem tem a entrega nova', async () => {
  const falha = { code: '57014', message: 'canceling statement due to statement timeout' };
  const [n] = titulos(await avisos({ falha }), 'Pastas no Drive com consulta parcial');
  assert.equal(n.gravidade, 'alerta');
  assert.ok(!/statement/.test(n.texto));
  assert.deepEqual(titulos(await avisos({ falha, rota: [] }), 'Pastas'), []);
  assert.deepEqual(titulos(await avisos({ falha: { code: 'PGRST202', message: 'x' } }), 'Pastas'), [], 'banco sem a migração');
  assert.deepEqual(titulos(await avisos({}), 'Pastas'), []);
  assert.deepEqual([await temPastas(cliente({ falha })), await temPastas(cliente({ falha, rota: [] })), await temPastas(cliente({}))], [true, false, false]);
});

test('na entrega por empresa, o aviso do pedido não manda abrir o arquivo que não existe lá', async () => {
  const [n] = titulos(await avisos({ tarefas: [pedido([UMA], {}, 'XMLs divergentes. Veja as versões em Empresas, Pastas no Drive.')] }), 'XMLs divergentes');
  assert.match(n.texto, /As versões aparecem em Empresas, Pastas no Drive/);
  assert.ok(!/Aviso do Sistema/.test(n.texto));
});

test('empresas sem pasta: um aviso por escritório, que volta quando a lista muda', async () => {
  const e = (ie, resto = {}) => ({ org_id: 'o', escritorio: 'Escritório', ie, empresa: `Loja ${ie}`, codigo: null, esperando: 1, ...resto });
  const [uma] = titulos(await avisos({ bloqueadas: [e('1', { esperando: 2 }), e('9', { esperando: 0 }), e('8', { codigo: '8' })] }), 'Loja 1');
  assert.equal(uma.titulo, 'Loja 1 está sem pasta no Drive');
  assert.equal(uma.texto, '2 pedidos estão parados. Confirme o código e o apelido da pasta, como estão na Domínio.');
  const l = titulos(await avisos({ bloqueadas: [e('1'), e('2'), e('3', { org_id: 'z', escritorio: 'Outro' })] }, true), '');
  const pastas = l.filter((n) => n.id.startsWith('pasta:'));
  assert.deepEqual(pastas.map((n) => n.titulo), ['2 empresas estão sem pasta no Drive', 'Loja 3 está sem pasta no Drive']);
  assert.match(pastas[1].texto, /^Outro\. 1 pedido está parado/);
  assert.notEqual(pastas[0].id, uma.id);
  // código repetido: o sino diz de quem é a pasta, e não manda só confirmar
  const repetido = { codigo_cadastro: '7', codigo_de: '7-Padaria' };
  const [r] = titulos(await avisos({ bloqueadas: [e('1', repetido)] }), 'Loja 1');
  assert.equal(r.texto, '1 pedido está parado. O código 7 já é da pasta 7-Padaria. Confira na Domínio o código de cada empresa.');
  const [v] = titulos(await avisos({ bloqueadas: [e('1', repetido), e('2')] }), '2 empresas');
  assert.equal(v.texto, '2 pedidos estão parados. Confirme o código e o apelido de cada pasta, como estão na Domínio. 1 empresa está com código repetido.');
});

test('NFS-e com código que não confere: o sino manda corrigir a planilha, e não confirmar a pasta', async () => {
  const e = (ie) => ({ org_id: 'o', escritorio: 'Escritório', ie, cnpj: ie, empresa: `Loja ${ie}`, codigo: null, esperando: 1 });
  const nfse = [{ org_id: 'o', cnpj: '1', ie: '1', ligada: false, problema: 'codigo', codigo: '9' }];
  const texto = async (bloqueadas, inicio) => titulos(await avisos({ bloqueadas, nfse }), inicio)[0].texto;
  assert.equal(await texto([e('1')], 'Loja 1'), '1 pedido está parado. Corrija a coluna ID da planilha da NFS-e e peça a NFS-e de novo.');
  assert.equal(await texto([e('1'), e('2')], '2 empresas'), '2 pedidos estão parados. Confirme o código e o apelido de cada pasta, como estão na Domínio. '
    + '1 empresa está com o código da NFS-e a corrigir na planilha.');
  assert.equal(await texto([{ ...e('1'), org_id: 'z' }], 'Loja 1'), '1 pedido está parado. Confirme o código e o apelido da pasta, como estão na Domínio.', 'o problema é de outro escritório');
  nfse[0].problema = '';
  assert.equal(await texto([e('1')], 'Loja 1'), '1 pedido está parado. Confirme o código e o apelido da pasta, como estão na Domínio.', 'com o código certo, falta só a pasta');
});

test('desligar a NFS-e só diz que desligou quando o banco desligou', async () => {
  let resposta;
  falsos['next/cache'] = { revalidatePath: () => {} };
  falsos['@/lib/sessao'] = { contexto: async () => ({ supabase: { rpc: async (nome) => (assert.equal(nome, 'xml_pasta_desligar_nfse'), resposta) } }) };
  const { desligarNfse } = require('../app/painel/empresas/pastas/actions.ts');
  const dizer = async (data, error = null) => { resposta = { data, error }; return desligarNfse(undefined, new FormData()); };
  assert.deepEqual(await dizer('ok'), { ok: 'NFS-e desligada da pasta.' });
  for (const [data, inicio] of [['mesmo_lugar', 'O código da NFS-e ainda aponta'], ['ocupado', 'O robô está usando'], ['sem_ligacao', 'A NFS-e já foi desligada'], ['outra', 'Não foi possível']]) {
    const r = await dizer(data);
    assert.ok(!r.ok && r.erro.startsWith(inicio), data);
  }
  assert.match((await dizer(null, { message: 'permission denied' })).erro, /^Não foi possível salvar/);
});

test('a NFS-e de cada pasta: ligação de outro código e pasta que nasceu pelo CNPJ', () => {
  const p = (ie, cnpj, resto = {}) => ({ org_id: 'o', ie, cnpj, codigo: null, apelido: null, nome_pasta: null, ...resto });
  const n = (cnpj, ie, resto = {}) => ({ org_id: 'o', cnpj, ie, ligada: true, problema: '', codigo: 'a1', ...resto });
  const feita = { codigo: 'A1', apelido: 'Loja', nome_pasta: 'A1-Loja' };
  const outro = (pasta, nfse) => nfseDeOutroCodigo(comNfse([pasta], [nfse])[0]);
  assert.equal(outro(p('1', 'c', feita), n('c', '1')), false, 'maiúscula não muda o código');
  assert.equal(outro(p('1', 'c', feita), n('c', '1', { codigo: 'b2' })), true);
  assert.equal(outro(p('1', 'c', feita), n('c', '1', { codigo: 'b2', ligada: false })), false, 'ainda não entrou');
  assert.equal(outro(p('1', 'c', feita), n('c', '1', { codigo: '' })), false);
  assert.equal(outro(p('c', 'c', feita), n('c', 'c', { codigo: 'b2' })), false, 'a pasta é só da NFS-e');
  const [nova, , alheia] = comNfse([p('1', 'c'), p('c', 'c', feita), p('2', 'd')], [n('c', 'c')]);
  assert.deepEqual([nova.pasta_da_nfse, alheia.pasta_da_nfse], [{ codigo: 'A1', apelido: 'Loja', nome: 'A1-Loja' }, undefined]);
});

test('a conferência que reabre tem aviso novo: o sino não a dá por lida', async () => {
  const id = async (criado_em) => titulos(await avisos({ conferencias: [nota(UMA, { criado_em })] }), 'Nota em mais')[0].id;
  assert.notEqual(await id('2026-12-27T12:00:00Z'), await id('2026-12-28T09:00:00Z'));
});

test('as consultas em páginas têm ordem fixa: sem ela, uma linha pode sair duas vezes e outra nenhuma', async () => {
  const ordem = {};
  const q = (nome) => new Proxy({}, { get: (_, m) => m === 'then' ? (ok) => Promise.resolve({ data: [], error: null }).then(ok)
    : (...a) => { if (m === 'order') (ordem[nome] ??= new Set()).add(a[0]); return q(nome); } });
  const cliente = { rpc: (nome) => q(nome) };
  await resumirConferencias(cliente);
  await carregarBloqueadas(cliente);
  for (const c of ['pasta_id', 'competencia', 'item']) assert.ok(ordem.xml_conferencias_portal?.has(c), c);
  for (const c of ['org_id', 'ie']) assert.ok(ordem.xml_pastas_portal?.has(c), c);
});

test('mais de 500 notas em conferência: nenhuma fica de fora da comparação', async () => {
  const muitas = Array.from({ length: 1200 }, (_, i) => nota(String(i).padStart(44, '0')));
  const l = await avisos({ tarefas: [pedido([UMA])], conferencias: [...muitas, nota(UMA)] });
  assert.equal(titulos(l, 'XMLs divergentes').length, 0);
});

test('a nota, o campo e o valor aparecem como a pessoa conhece', () => {
  const chave = `2511${'1'.repeat(16)}55001000001234` + '1'.repeat(10);
  assert.equal(documentoDoItem(`nota:${chave}`).titulo, 'NF-e nº 1.234, série 1');
  assert.equal(documentoDoItem(`evento:${chave}:110111:1`).titulo, 'Cancelamento da NF-e nº 1.234, série 1');
  assert.equal(documentoDoItem('xml:abc').titulo, 'Documento sem chave');
  const campos = { 'det/prod/vProd': 'Item 1: Valor dos produtos', 'det[12]/prod/CFOP': 'Item 12: CFOP', 'dest/enderDest/xMun': 'Destinatário: Município',
    'total/ICMSTot/vNF': 'Valor da nota', 'ide/dhEmi': 'Data de emissão', 'det[1]/imposto/PIS/PISAliq/vBC': 'Campo PISAliq/vBC', 'ide/cNF': 'Campo ide/cNF' };
  for (const [caminho, rotulo] of Object.entries(campos)) assert.equal(rotuloCampo(caminho), rotulo);
  assert.equal(valorCampo('total/ICMSTot/vNF', '1199.00').replace(/\s/g, ' '), 'R$ 1.199,00');
  assert.equal(valorCampo('det/prod/vUnCom', '1.2345'), '1.2345');
  assert.equal(valorCampo('dest/xNome', ''), 'Não informado');
  assert.deepEqual(camposDiferentes([{ campos: { a: '1' } }, {}, { campos: { a: '2', b: '' } }]), ['a', 'b']);
});

test('a sugestão de apelido é sempre um nome que o banco aceita', () => {
  assert.equal(sugerirApelido('  Bar/Café  "Sol" Ltda.  '), 'Bar Café Sol Ltda');
  assert.equal(sugerirApelido(`${'a'.repeat(59)}. b`), 'a'.repeat(59));
  assert.equal(sugerirApelido('Cafe\u0301'), 'Café');
});

const { resultadoPedido, motivoPendencia, vezDe, porEmpresa } = require('../lib/entrega-monitor.ts');
const pendencia = (motivo, resto = {}) => ({ org_id: 'o', escritorio: 'Escritório', origem: 'nfce_monitor', cnpj: 'c1', empresa: 'Loja', competencia: '2026-11-01', motivo, quantidade: 1, exemplos: [UMA],
  desde: new Date(Date.now() - 3_600_000).toISOString(), inscricoes: [], ...resto });

test('Monitor Fiscal: o sino leva cada pendência a quem resolve, e a falha que se repete sozinha só à LotiVisse e depois de um dia', async () => {
  const velha = new Date(Date.now() - 2 * 86_400_000).toISOString();
  const pendencias = [pendencia('sem_xml'), pendencia('sem_xml', { cnpj: 'c2', empresa: 'Outra' }), pendencia('nao_abre'), pendencia('falhou'), pendencia('recusada', { desde: velha }), pendencia('falhou', { origem: 'retirada', cnpj: '', empresa: '' })];
  const vistos = async (admin) => (await avisos({ pendencias }, admin)).filter((a) => a.id.startsWith('monitor-pasta:'));
  const escritorio = await vistos(false), lotivisse = await vistos(true);
  assert.deepEqual(escritorio.map((a) => a.titulo).sort(), ['Nota cancelada continua na pasta', 'Notas do Monitor Fiscal fora da pasta em 2 empresas']);
  assert.match(escritorio.find((a) => a.titulo.endsWith('2 empresas')).texto, /^Falta o XML de referência/);
  assert.equal(lotivisse.length, 3);
  assert.ok(lotivisse.some((a) => a.texto === 'Escritório. O arquivo da nota não abre ou traz outra nota dentro.'));
  assert.ok(lotivisse.every((a) => !a.id.includes('falhou')), 'a de uma hora ainda se resolve sozinha');
});

test('Monitor Fiscal: todo motivo que o robô grava tem texto próprio e diz de quem é a vez', () => {
  for (const m of ['sem_pasta', 'sem_xml', 'conta_nao_fechou', 'zip_perdido']) assert.deepEqual([vezDe(pendencia(m), false).nome, vezDe(pendencia(m), true).nome], ['Falta sua ação', 'Com o escritório'], m);
  for (const m of ['monitor_inscricao', 'sem_arquivo', 'nao_abre', 'fora_da_tabela']) assert.deepEqual([vezDe(pendencia(m), false).nome, vezDe(pendencia(m), true).nome], ['Com a LotiVisse', 'Falta sua ação'], m);
  for (const m of ['recusada', 'falhou']) assert.equal(vezDe(pendencia(m), true).nome, 'Tentando de novo');
  assert.match(motivoPendencia({ origem: 'retirada', motivo: 'falhou' }).oQueHouve, /nota cancelada/);
  const g = porEmpresa([pendencia('sem_xml'), pendencia('nao_abre'), pendencia('falhou', { origem: 'retirada', cnpj: '' })]);
  assert.deepEqual(g.map((x) => x.linhas.length), [1, 2]);
});

test('Monitor Fiscal: o resultado do pedido diz só o que houve', () => {
  const p = (r) => resultadoPedido({ competencia: '2026-11-01', desfecho: 'atendido', entregues: 0, pendentes: 0, no_atf: 0, nao_voltaram: 0, incompleto: false, criado_em: '2026-12-30T09:00:00Z', ...r }, Date.parse('2026-12-31T09:30:00Z')).join(' ');
  assert.equal(p({}), 'Não havia nota nova nem apagada para entregar. Se faltava DANFE ou carta de correção, já voltou.');
  assert.equal(p({ incompleto: true }), 'Nenhuma nota entregue. Parte do mês não pôde ser conferida em 24 horas. Se ainda faltar algo na pasta, peça de novo.');
  assert.equal(p({ entregues: 1 }), '1 nota entregue.');
  assert.equal(p({ no_atf: 1 }), 'Nenhuma nota entregue. 1 nota apagada veio da coleta do ATF. Para ela voltar, peça a coleta de 11/2026.');
  assert.match(p({ desfecho: '' }), /^Em andamento/);
  assert.equal(p({ desfecho: '', criado_em: '2026-12-30T08:00:00Z' }), 'O robô não respondeu a este pedido em mais de um dia. Fale com a LotiVisse.');
  assert.match(p({ desfecho: 'parou' }), /^Interrompido/);
});

test('Monitor Fiscal: a pasta aberta pelo CNPJ é oferecida à inscrição que apareceu depois', () => {
  const p = (ie, cnpj, resto = {}) => ({ org_id: 'o', ie, cnpj, codigo: null, ...resto });
  const CNPJ = '11222333000181';
  const [nova, daEmpresa, so] = comMonitor([p('160000001', CNPJ), p(CNPJ, CNPJ, { codigo: '5', apelido: 'Loja', nome_pasta: '5-Loja' }), p('44555666000181', '44555666000181')],
    [{ org_id: 'o', cnpj: '44555666000181', codigos: ['7'], completar: '' }]);
  assert.deepEqual(nova.pasta_da_nfse, { codigo: '5', apelido: 'Loja', nome: '5-Loja', do_monitor: true });
  assert.equal(daEmpresa.pasta_da_nfse, undefined);
  assert.deepEqual([so.monitor.codigos, nova.monitor], [['7'], undefined]);
  const daNfse = { codigo: '6', apelido: 'Loja', nome: '6-Loja' };
  assert.deepEqual(comMonitor([p('160000001', CNPJ, { pasta_da_nfse: daNfse }), p(CNPJ, CNPJ, { codigo: '5' })], [])[0].pasta_da_nfse, daNfse, 'a sugestão da NFS-e continua');
});
