const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const Module = require('node:module');
const ts = require('typescript');
const original = Module._resolveFilename;
Module._resolveFilename = function (name, ...args) {
  return original.call(this, name.startsWith('@/') ? path.resolve(__dirname, '..', name.slice(2)) : name, ...args);
};
require.extensions['.ts'] = (m, file) => m._compile(ts.transpileModule(fs.readFileSync(file, 'utf8'), {
  compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 },
}).outputText, file);
const { resumoPainel, resumoCertificados, meisEmAlerta, atividadeRecente, lerTarefasDoPainel, maioresFaturamentosMei, resumoPendencias } = require('../lib/painel.ts');
const { chaveEmpresa } = require('../lib/empresas.ts');
const agendamentos = [{ id: 'n', origem: 'nfse' }, { id: 's', origem: 'sefaz' }];
const chave = chaveEmpresa({org_id:'a', cnpj:'11222333000181', origem:'sefaz', id:'1'});
const tarefa = {id:'s', empresaChave:chave, agendamento_id:'s', ie:'161234567', nome:'Empresa', status:'concluido', mensagem:'', tipos:['nfe_saida'], detalhes:{nfe_saida:{situacao:'concluido'}}, concluido_em:null};
const nfse = {...tarefa, id:'n', agendamento_id:'n', ie:'11222333000181', tipos:['nfse_emitidas'], detalhes:{nfse_emitidas:{situacao:'concluido'}}};

test('empresa com SEFAZ e NFS-e conta uma vez nos indicadores', () => {
  const r = resumoPainel([nfse, tarefa], agendamentos);
  assert.equal(r.empresasProcessadas, 1);
  assert.equal(r.empresasOk, 1);
  assert.equal(r.execucoes.length, 2);
});
test('sucesso mais recente em outra origem não esconde pendência SEFAZ', () => {
  const r = resumoPainel([nfse, {...tarefa,status:'senha_invalida'}], agendamentos);
  assert.equal(r.empresasProcessadas, 1);
  assert.equal(r.empresasOk, 0);
  assert.equal(r.acoes.length, 1);
});
test('origem ainda processando impede marcar a empresa como em dia', () => {
  const r = resumoPainel([{...nfse,status:'processando',detalhes:{}}, tarefa], agendamentos);
  assert.equal(r.empresasOk, 0);
  assert.ok(r.abertas > 0);
});
test('mesmo documento em organizações distintas continua independente', () => {
  const outra = chaveEmpresa({org_id:'b',cnpj:'11222333000181',origem:'nfse',id:'2'});
  const r = resumoPainel([nfse,{...tarefa,empresaChave:outra}], agendamentos);
  assert.equal(r.empresasProcessadas, 2);
});
test('a ação de agendar de novo abre a origem da pendência', () => {
  const r = resumoPainel([{...nfse, status:'fora_do_ar'}, {...tarefa, status:'fora_do_ar'}], agendamentos);
  assert.deepEqual(r.acoes.map((acao) => acao.link), ['/painel/agendar?origem=nfse', '/painel/agendar']);
  const erro = { ...nfse, status: 'erro', detalhes: { nfse_emitidas: { situacao: 'erro', mensagem: 'Sem permissão no Portal Nacional' } } };
  const [acao] = resumoPainel([erro], agendamentos).acoes;
  assert.equal(acao.link, '/painel/agendar?origem=nfse');
  assert.match(acao.motivo, /Portal Nacional/);
});

test('empresa com pendência em duas origens conta como uma empresa e duas ações', () => {
  // Revisão do PR 64 (P2): ATF com senha recusada e NFS-e fora do ar na mesma empresa.
  const r = resumoPainel([{...nfse,status:'fora_do_ar'}, {...tarefa,status:'senha_invalida'}], agendamentos);
  assert.equal(r.acoes.length, 2);
  assert.equal(r.empresasComAcao, 1);
  assert.equal(r.empresasOk, 0);
});

test('indicadores excluem tarefas de agendamentos fora do recorte', () => {
  const recorte = Array.from({ length: 50 }, (_, i) => ({ id: `a${i}`, origem: 'sefaz' }));
  const r = resumoPainel([
    { ...tarefa, agendamento_id: 'a0' },
    { ...tarefa, id: 'antiga', agendamento_id: 'a50', status: 'fora_do_ar' },
  ], recorte);
  assert.equal(r.agendamentos, 50);
  assert.equal(r.realizadas, 1);
  assert.equal(r.erros, 0);
  assert.equal(r.acoes.length, 0);
});

test('leitura das tarefas pagina sem aceitar resultado incompleto em caso de falha ou limite', async () => {
  const linhas = Array.from({ length: 501 }, (_, i) => ({ ...tarefa, id: String(i + 1).padStart(4, '0') }));
  const buscar = async (depois, limite) => ({ data: linhas.filter(t => !depois || t.id > depois).slice(0, limite), error: null });
  assert.deepEqual(await lerTarefasDoPainel(buscar), { estado: 'ok', tarefas: linhas });
  assert.deepEqual(await lerTarefasDoPainel(async (depois, limite) =>
    depois ? { data: null, error: {} } : buscar(depois, limite)), { estado: 'indisponivel' });
  const grandes = Array.from({ length: 5001 }, (_, i) => ({ ...tarefa, id: String(i + 1).padStart(5, '0') }));
  assert.deepEqual(await lerTarefasDoPainel(async (depois, limite) =>
    ({ data: grandes.filter(t => !depois || t.id > depois).slice(0, limite), error: null })), { estado: 'limite' });
});

test('ranking anual segue o faturamento, inclusive MEI longe do limite', () => {
  const m = (nome, total, nivel) => ({ nome, ano: { faturamento: { total, nivel } } });
  assert.deepEqual(maioresFaturamentosMei([
    m('Proporcional em alerta', 9500, 'atencao'), m('Valor anual maior', 20000, 'ok'), m('Sem consulta', 0, 'sem_dados'),
  ]).map(x => x.nome), ['Valor anual maior', 'Proporcional em alerta']);
});

test('certificados por situação, com vencidos e vencendo primeiro', () => {
  const agora = Date.parse('2026-12-04T12:00:00Z'); const dia = 86400000;
  const c = (id, dias) => ({ id, nome: id, cnpj: '', validade: dias === null ? null : new Date(agora + dias * dia + 3600000).toISOString() });
  const r = resumoCertificados([c('ok', 200), c('vence', 10), c('venceu', -3), c('logo', 30), c('sem', null)], agora);
  assert.deepEqual([r.vencidos, r.vencendo, r.validos, r.semLeitura, r.total], [1, 2, 1, 1, 5]);
  assert.deepEqual(r.atencao.map((x) => x.id), ['venceu', 'vence', 'logo']);
});
test('MEIs em alerta do mais grave para o menos grave, ignorando os em dia', () => {
  const m = (nome, nivel, fat, comp = 0) => ({ org: 'o', ie: nome, cnpj: '', nome, ano: { ano: 2026, nivel, faturamento: { pct: fat }, compras: { pct: comp } } });
  const r = meisEmAlerta([m('ok', 'ok', 0.3), m('perto', 'atencao', 0.85), m('passou', 'excedeu', 1.05), m('ritmo', 'ritmo', 0.6, 0.7), m('sem', 'sem_dados', 0)]);
  assert.deepEqual(r.itens.map((x) => x.nome), ['passou', 'perto', 'ritmo']);
  assert.equal(r.itens[2].medida, 'compras');
});
test('atividade recente junta notas do Monitor e execuções em ordem de tempo', () => {
  const r = atividadeRecente([{ id: 'a', competencia: '2026-11', criado_em: '2026-12-02T10:00:00Z', origem: 'nfse' }],
    [{ org_id: 'o', cnpj: '1', emitente_nome: 'Fornecedor', valor: 10, encontrada_em: '2026-12-03T10:00:00Z' }],
    [{ id: 'm1', org_id: 'o', cnpj: '1', nome: 'Padaria' }]);
  assert.deepEqual(r.map((x) => [x.tipo, x.titulo, x.link]), [['nota', 'Padaria', '/painel/monitor/m1'], ['execucao', 'Competência 11/2026', '/painel/agendamentos/a']]);
  assert.equal(r[0].detalhe, 'NF-e recebida de Fornecedor');
});

test('população histórica inclui sucesso anterior com execução aberta posterior e não chama estado desconhecido de sucesso',()=>{
 const ags=[{id:'nova',origem:'sefaz',competencia:'2026-11'},{id:'s',origem:'sefaz',competencia:'2026-10'}];
 const r=resumoPainel([tarefa,{...tarefa,id:'nova',agendamento_id:'nova',status:'processando',detalhes:{}}],ags);
 assert.equal(r.empresasProcessadas,1);assert.equal(r.realizadas,1);assert.equal(r.abertas,1);assert.equal(r.empresasOk,0);assert.equal(r.taxa,100);
 const desconhecido=resumoPainel([{...tarefa,detalhes:{nfe_saida:{situacao:'estado_futuro'}}}],ags);
 assert.equal(desconhecido.realizadas,0);assert.equal(desconhecido.desconhecidas,1);assert.equal(desconhecido.taxa,null);
});
test('resolução operacional exige mesma competência, origem e serviço; execução aberta não resolve erro anterior',()=>{
 const ags=[{id:'nova',origem:'sefaz',competencia:'2026-11'},{id:'mesma',origem:'sefaz',competencia:'2026-10'},{id:'s',origem:'sefaz',competencia:'2026-10'}];
 const erro={...tarefa,status:'erro',tipos:['nfe_saida','nfe_entrada'],detalhes:{nfe_saida:{situacao:'erro'},nfe_entrada:{situacao:'erro'}}};
 const outra={...tarefa,id:'outra',agendamento_id:'nova'};
 assert.equal(resumoPendencias([erro,outra],ags).acoes[0].servicos.length,2);
 const parcial={...tarefa,id:'parcial',agendamento_id:'mesma'};
 assert.deepEqual(resumoPendencias([erro,outra,parcial],ags).acoes[0].servicos,['nfe_entrada']);
 const aberta={...tarefa,id:'aberta',agendamento_id:'mesma',status:'processando',detalhes:{}};
 assert.equal(resumoPendencias([erro,aberta],ags).acoes[0].servicos.length,2);
});

test('cadastros da mesma empresa na execução não deixam falha escondida pela ordem das linhas',()=>{
 const boa={...tarefa,id:'boa'};
 const ruim={...tarefa,id:'ruim',ie:'169999999',status:'erro',detalhes:{nfe_saida:{situacao:'erro'}}};
 for(const linhas of [[boa,ruim],[ruim,boa]]){
  const r=resumoPainel(linhas,agendamentos);assert.equal(r.execucoes[1].empresas,1);assert.equal(r.execucoes[1].ok,0);assert.equal(r.empresasOk,0);
 }
});
test('página com IDs repetidos ou transporte interrompido é indisponibilidade',async()=>{
 assert.deepEqual(await lerTarefasDoPainel(async()=>({data:[{id:'1'},{id:'1'}],error:null})),{estado:'indisponivel'});
 assert.deepEqual(await lerTarefasDoPainel(async()=>{throw Error('falha sintética')}),{estado:'indisponivel'});
});
