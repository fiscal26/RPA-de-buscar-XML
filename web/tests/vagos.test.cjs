const { test } = require('node:test');
const assert = require('node:assert/strict');
const { vagosQueExistem, vagosSemResposta, intervaloNaoProcurado, intervaloSemNotas, prazoDoVago, classificarVagos, parcialAteNumero, rotuloVagos } = require('../lib/vagos.ts');

test('prazo do vago: fim da competência; visto nos dias 29 a 31, dia 2 do mês seguinte', () => {
  assert.equal(prazoDoVago('2026-12-10'), '2026-12-31');
  assert.equal(prazoDoVago('2026-02-28'), '2026-03-02');
  assert.equal(prazoDoVago('2026-02-27'), '2026-02-28');
  assert.equal(prazoDoVago('2028-02-28'), '2028-02-29');
  assert.equal(prazoDoVago('2026-12-29'), '2027-01-02');
  assert.equal(prazoDoVago('2026-12-31'), '2027-01-02');
  assert.equal(prazoDoVago('2028-02-29'), '2028-03-02');
  assert.equal(prazoDoVago('lixo'), '');
});

test('vago pendente ou encerrado; vago sem registro conta como pendente', () => {
  const estado = { 10: { visto: '2026-11-10' }, 11: { visto: '2026-12-01' }, 12: { visto: '2026-12-29' }, 13: { encerrado: true } };
  assert.deepEqual(classificarVagos([13, 12, 11, 10, 14], estado, '2026-12-11'), { pendentes: [11, 12, 14], encerrados: [10, 13] });
  assert.deepEqual(classificarVagos([12], estado, '2027-01-02').pendentes, [12], 'visto no dia 29: vale até o dia 2');
  assert.deepEqual(classificarVagos([12], estado, '2027-01-03').encerrados, [12]);
  assert.deepEqual(classificarVagos([5], null, '2026-12-11'), { pendentes: [5], encerrados: [] });
});

test('cobertura parcial da competência: só quando a leitura ainda não saiu do mês', () => {
  assert.equal(parcialAteNumero(2551, [2560, 2570, 2583]), null, 'passou do começo do mês');
  assert.equal(parcialAteNumero(2560, [2560, 2570]), 2560, 'o menor conferido já é do mês: parcial até o nº 2560');
  assert.equal(parcialAteNumero(1, [1, 2]), null, 'começou no nº 1');
  assert.equal(parcialAteNumero(null, [5]), null);
  assert.equal(parcialAteNumero(2551, []), null);
});

test('rótulo dos vagos', () => {
  assert.equal(rotuloVagos([4], []), 'nº 4 pendente de reconsulta');
  assert.equal(rotuloVagos([4, 5], [9]), '2 números pendentes de reconsulta · nº 9 encerrado');
});

test('número sem resposta da SEFAZ: pendente até o dia 2 do mês seguinte; depois fica à parte, nunca encerrado', () => {
  const estado = { 10: { visto: '2026-11-12', inconclusiva: true }, 11: { visto: '2026-11-12' } };
  assert.deepEqual(vagosSemResposta([11, 10], estado, '2026-12-02'), []);
  assert.deepEqual(classificarVagos([11, 10], estado, '2026-12-02'), { pendentes: [10], encerrados: [11] });
  assert.deepEqual(vagosSemResposta([11, 10], estado, '2026-12-03'), [10]);
  assert.deepEqual(vagosSemResposta([5], null, '2026-12-03'), []);
  assert.equal(rotuloVagos([], [11], [10]), 'nº 10 sem resposta da SEFAZ · nº 11 encerrado');
});

test('intervalo sem notas antes da primeira do mês: avisa só quando nenhuma nota de mês anterior é conhecida', () => {
  assert.deepEqual(intervaloSemNotas(700, [1000, 1050, 1100], false), [700, 999]);
  assert.equal(intervaloSemNotas(700, [1000], true), null, 'a competência começa ali');
  assert.equal(intervaloSemNotas(1000, [1000], false), null, 'ainda procurando: vale o aviso de competência parcial');
  assert.equal(intervaloSemNotas(1, [1000], false), null);
  assert.equal(intervaloSemNotas(null, [1000], false), null);
  assert.equal(intervaloSemNotas(700, [], false), null);
});

test('leitura parada no 900 com a nota 899 no mesmo mês: sempre há um aviso na tela', () => {
  assert.equal(parcialAteNumero(900, [900, 901, 902]), 900, 'o 900 é nota do mês');
  // o 900 não tem nota: a primeira do mês é a 901
  assert.deepEqual(intervaloSemNotas(900, [901, 902], false), [900, 900]);
  assert.deepEqual(intervaloNaoProcurado([850, 901, 902], [900]), [851, 899], 'com nota de mês anterior conhecida');
});

test('intervalo não procurado: o maior trecho entre notas conhecidas que não é nota nem número já consultado', () => {
  assert.equal(intervaloNaoProcurado([], []), null);
  assert.equal(intervaloNaoProcurado([1, 2, 4], [3]), null);
  assert.deepEqual(intervaloNaoProcurado([200, 3000], [2998, 2999]), [201, 2997]);
  assert.deepEqual(intervaloNaoProcurado([1, 5, 100, 103], []), [6, 99]);
  assert.equal(intervaloNaoProcurado([10, 11], [5, 12]), null, 'fora da faixa conhecida não conta');
});

test('número ainda não consultado não é encerrado, mesmo depois do prazo', () => {
  assert.deepEqual(classificarVagos([7, 8], { 7: { visto: '2026-11-12', novo: true }, 8: { visto: '2026-11-12' } }, '2026-12-05'),
    { pendentes: [7], encerrados: [8] });
});

test('número de um salto não aparece como pendente nem encerrado (PO-78-37)', () => {
  const estado = { 10: { salto: true }, 11: { visto: '2026-12-01' } };
  assert.deepEqual(classificarVagos([10, 11], estado, '2026-12-11'), { pendentes: [11], encerrados: [] });
  assert.deepEqual(classificarVagos([10, 11], estado, '2027-01-11'), { pendentes: [], encerrados: [11] });
});

test('número que a SEFAZ diz existir, sem a chave, não é contado como inexistente', () => {
  const estado = { 10: { visto: '2026-11-01', ultima: '2026-11-30', existe: true, encerrado: true }, 11: { visto: '2026-11-01' } };
  assert.deepEqual(vagosQueExistem([11, 10], estado), [10]);
  assert.equal(rotuloVagos([], [11], [], [10]), 'nº 10 com nota sem chave · nº 11 encerrado');
});
