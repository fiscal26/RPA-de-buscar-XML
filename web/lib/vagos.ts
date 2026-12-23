// Números vagos e cobertura da competência (Monitor NFC-e e NF-e emitidas). Regras da PO (PO-78-17):
// o número sem nota fica "pendente de reconsulta": o robô confere uma vez por dia, até o fim da competência em que foi
// visto (visto nos dias 29 a 31: até o dia 2 do mês seguinte, mesmo que não seja dia útil); depois fica "encerrado".

export type EstadoVago = { visto?: string; ultima?: string; encerrado?: boolean; inconclusiva?: boolean; novo?: boolean; salto?: boolean; existe?: boolean };
export type EstadoVagos = Record<string, EstadoVago>;

const dia = /^\d{4}-\d{2}-\d{2}$/;
const doisDigitos = (n: number) => String(n).padStart(2, "0");

/** Última data (AAAA-MM-DD) em que o vago visto em `visto` é reconsultado. */
export function prazoDoVago(visto: string): string {
  if (!dia.test(visto)) return "";
  const [a, m, d] = visto.split("-").map(Number);
  const fim = new Date(Date.UTC(a, m, 0)).getUTCDate();
  if (d >= 29 || d === fim) {  // dias 29 a 31, ou o último dia de fevereiro
    const proximo = new Date(Date.UTC(a, m, 2)); // dia 2 do mês seguinte
    return `${proximo.getUTCFullYear()}-${doisDigitos(proximo.getUTCMonth() + 1)}-02`;
  }
  return `${a}-${doisDigitos(m)}-${doisDigitos(fim)}`;
}

/** Números que a SEFAZ nunca respondeu (erro dela, não "não existe") e cuja última consulta, no dia 2 do mês seguinte,
 * já passou. Não são inutilizados: precisam de conferência. */
export function vagosSemResposta(vagos: number[], estado: EstadoVagos | null | undefined, hoje: string): number[] {
  return [...vagos].sort((a, b) => a - b).filter((n) => {
    const e = estado?.[String(n)];
    if (!e?.inconclusiva || !e.visto || !dia.test(e.visto)) return false;
    const [a, m] = e.visto.split("-").map(Number);
    return hoje > new Date(Date.UTC(a, m, 2)).toISOString().slice(0, 10);
  });
}

/** Números que a SEFAZ diz existir, sem informar a chave: o robô não tem como buscar a nota sem ela. */
export const vagosQueExistem = (vagos: number[], estado: EstadoVagos | null | undefined) =>
  [...vagos].sort((a, b) => a - b).filter((n) => estado?.[String(n)]?.existe && !estado[String(n)].inconclusiva);

/** Separa os vagos que ainda serão reconsultados dos encerrados. Sem registro (vago antigo) conta como pendente. O número
 * de um salto fica fora: é consultado uma vez e tem aviso próprio, com a ciência do escritório (PO-78-37). */
export function classificarVagos(vagos: number[], estado: EstadoVagos | null | undefined, hoje: string):
  { pendentes: number[]; encerrados: number[] } {
  const pendentes: number[] = [], encerrados: number[] = [];
  for (const n of [...vagos].sort((a, b) => a - b)) {
    const e = estado?.[String(n)];
    if (e?.salto) continue;
    const prazo = e?.visto ? prazoDoVago(e.visto) : "";
    (!e?.inconclusiva && !e?.novo && (e?.encerrado || (prazo && hoje > prazo)) ? encerrados : pendentes).push(n);
  }
  return { pendentes, encerrados };
}

/**
 * Cobertura da competência de uma série: "parcial até o nº X" quando a leitura para trás ainda não saiu do mês (o menor
 * número conferido é igual ou maior que o da nota mais antiga da competência) e há números antes dela por conferir.
 * Só avisa; não bloqueia nada. Devolve X, ou null quando a competência está coberta ou não há notas para comparar.
 */
export function parcialAteNumero(menorConsultado: number | null, numerosDaCompetencia: number[]): number | null {
  if (!menorConsultado || menorConsultado <= 1 || !numerosDaCompetencia.length) return null;
  return menorConsultado >= Math.min(...numerosDaCompetencia) ? menorConsultado : null;
}

/**
 * Intervalo procurado, sem nenhuma nota, logo antes da primeira nota da competência: [do nº, ao nº]. A busca para trás
 * termina depois de muitos números vazios; se a série pulou a numeração no meio do mês, há notas antes disso. Null
 * quando não há intervalo, ou quando se conhece nota de mês anterior (a competência começa mesmo ali).
 */
export function intervaloSemNotas(menorConsultado: number | null, numerosDaCompetencia: number[], temNotaAnterior: boolean): [number, number] | null {
  if (!menorConsultado || menorConsultado <= 1 || temNotaAnterior || !numerosDaCompetencia.length) return null;
  const primeira = numerosDaCompetencia.reduce((a, b) => Math.min(a, b));
  return menorConsultado < primeira ? [menorConsultado, primeira - 1] : null;
}

/**
 * Maior intervalo que o robô não procurou entre duas notas conhecidas. Número consultado sem nota fica em `vagos`; o que
 * não é nota nem vago nunca foi consultado (a busca para depois de muitos números vazios). Null quando não falta nenhum.
 */
export function intervaloNaoProcurado(conhecidos: number[], vagos: number[]): [number, number] | null {
  if (!conhecidos.length) return null;
  const ordem = [...conhecidos].sort((a, b) => a - b);
  const todos = [...new Set([...ordem, ...vagos])].filter((n) => n >= ordem[0] && n <= ordem[ordem.length - 1]).sort((a, b) => a - b);
  let maior: [number, number] | null = null;
  for (let i = 1; i < todos.length; i++) {
    const de = todos[i - 1] + 1, ate = todos[i] - 1;
    if (ate >= de && (!maior || ate - de > maior[1] - maior[0])) maior = [de, ate];
  }
  return maior;
}

/** Data de hoje (AAAA-MM-DD) no horário de Brasília. */
export const hojeBR = (agora = new Date()) => agora.toLocaleDateString("sv-SE", { timeZone: "America/Sao_Paulo" });

export const rotuloVagos = (pendentes: number[], encerrados: number[], semResposta: number[] = [], existem: number[] = []) => {
  const partes: string[] = [];
  if (existem.length) partes.push(existem.length === 1 ? `nº ${existem[0]} com nota sem chave` : `${existem.length} números com nota sem chave`);
  if (semResposta.length) partes.push(semResposta.length === 1 ? `nº ${semResposta[0]} sem resposta da SEFAZ` : `${semResposta.length} números sem resposta da SEFAZ`);
  if (pendentes.length) partes.push(pendentes.length === 1 ? `nº ${pendentes[0]} pendente de reconsulta` : `${pendentes.length} números pendentes de reconsulta`);
  if (encerrados.length) partes.push(encerrados.length === 1 ? `nº ${encerrados[0]} encerrado` : `${encerrados.length} números encerrados`);
  return partes.join(" · ");
};
