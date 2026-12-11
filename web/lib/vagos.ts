// Números vagos e cobertura da competência (Monitor NFC-e e NF-e emitidas). Regras da PO (PO-78-17):
// o número sem nota fica "pendente de reconsulta": o robô confere uma vez por dia, até o fim da competência em que foi
// visto (visto nos dias 29 a 31: até o dia 2 do mês seguinte, mesmo que não seja dia útil); depois fica "encerrado".

export type EstadoVago = { visto?: string; ultima?: string; encerrado?: boolean };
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

/** Separa os vagos que ainda serão reconsultados dos encerrados. Sem registro (vago antigo) conta como pendente. */
export function classificarVagos(vagos: number[], estado: EstadoVagos | null | undefined, hoje: string):
  { pendentes: number[]; encerrados: number[] } {
  const pendentes: number[] = [], encerrados: number[] = [];
  for (const n of [...vagos].sort((a, b) => a - b)) {
    const e = estado?.[String(n)];
    const prazo = e?.visto ? prazoDoVago(e.visto) : "";
    (e?.encerrado || (prazo && hoje > prazo) ? encerrados : pendentes).push(n);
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

/** Data de hoje (AAAA-MM-DD) no horário de Brasília. */
export const hojeBR = (agora = new Date()) => agora.toLocaleDateString("sv-SE", { timeZone: "America/Sao_Paulo" });

export const rotuloVagos = (pendentes: number[], encerrados: number[]) => {
  const partes: string[] = [];
  if (pendentes.length) partes.push(pendentes.length === 1 ? `nº ${pendentes[0]} pendente de reconsulta` : `${pendentes.length} números pendentes de reconsulta`);
  if (encerrados.length) partes.push(encerrados.length === 1 ? `nº ${encerrados[0]} encerrado` : `${encerrados.length} números encerrados`);
  return partes.join(" · ");
};
