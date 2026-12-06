/**
 * UFs cuja autorizadora é a SEFAZ Virtual do RS (SVRS), pelo código da chave. NF-e e NFC-e têm listas diferentes
 * (BA, MA e PE autorizam a NF-e fora da SVRS, mas a NFC-e na SVRS). Fontes em docs/APIS-E-REQUISITOS.md.
 * Mesmas listas do robô (robo/nfce.py).
 */
export const SVRS_NFE: Record<string, string> = {
  "12": "AC", "27": "AL", "16": "AP", "23": "CE", "53": "DF", "32": "ES", "15": "PA", "25": "PB",
  "22": "PI", "33": "RJ", "24": "RN", "11": "RO", "14": "RR", "42": "SC", "28": "SE", "17": "TO",
};

export const SVRS_NFCE: Record<string, string> = {
  ...SVRS_NFE, "29": "BA", "21": "MA", "26": "PE",
};

/** O RN já foi testado com nota real; as demais UFs da SVRS só entram quando liberadas. */
const TESTADAS: Record<string, string> = { "24": "RN" };

/**
 * UFs atendidas: o RN e as siglas liberadas (texto separado por vírgula, espaço ou ponto e vírgula, vindo da
 * variável de ambiente). Sigla que não é da SVRS fica de fora, porque a consulta da numeração só existe lá.
 */
export function ufsAtendidas(svrs: Record<string, string>, liberadas: string | undefined): Record<string, string> {
  const pedidas = new Set((liberadas ?? "").toUpperCase().split(/[\s,;]+/).filter(Boolean));
  const extras = Object.entries(svrs).filter(([, sigla]) => pedidas.has(sigla));
  return { ...TESTADAS, ...Object.fromEntries(extras) };
}

/** "o RN" ou "CE, PB e RN", para as mensagens de UF não atendida. */
export function listaUfs(ufs: Record<string, string>): string {
  const siglas = Object.values(ufs).sort();
  if (siglas.length === 1) return `o ${siglas[0]}`;
  return `${siglas.slice(0, -1).join(", ")} e ${siglas[siglas.length - 1]}`;
}
