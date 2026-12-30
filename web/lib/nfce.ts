// Monitor Fiscal · NFC-e (65): cupons de venda emitidos pela empresa.
// O robô descobre as notas pela numeração de cada série (consulta de protocolo da SVRS com o A1 do emitente),
// confere a situação, baixa o DANFE da consulta pública da SEFAZ e monta o XML de importação para o sistema contábil.

import type { EstadoVagos } from "./vagos";

export type EmpresaNfce = {
  id: string; org_id: string; cnpj: string; nome: string; codigo: string; uf: string; ativo: boolean; danfe?: boolean;
  reconsultar?: boolean; status: string; mensagem: string; ultima_consulta: string | null; proxima_consulta: string;
  ultima_nota_em: string | null; organizacoes?: { nome: string } | null;
};

export type SerieNfce = {
  monitor_id: string; serie: string; chave_referencia?: string; maior_numero: number | null; menor_consultado: number | null;
  vagos: number[]; vagos_estado?: EstadoVagos | null; atualizado_em: string | null;
};

export type NotaNfce = {
  org_id: string; cnpj: string; chave: string; serie: string; numero: number; emissao: string | null; emissao_estimada?: boolean;
  valor: number | null; situacao: string; protocolo: string; autorizacao: string | null;
  consumidor_doc: string; consumidor_nome: string;
  pdf_sefaz: boolean; danfce: boolean; xml_pronto: boolean; conferencia: string; reaproveitada: boolean; reler?: boolean;
};

/** Colunas que o navegador pode ler (o XML de importação fica só com as rotas do servidor). */
export const COLUNAS_NOTA = "org_id, chave, cnpj, serie, numero, emissao, emissao_estimada, valor, situacao, protocolo, autorizacao, consumidor_doc, "
  + "consumidor_nome, pdf_sefaz, danfce, xml_pronto, conferencia, reaproveitada, reler";
export const COLUNAS_EMPRESA = "id, org_id, cnpj, nome, codigo, uf, ativo, danfe, reconsultar, status, mensagem, ultima_consulta, "
  + "proxima_consulta, ultima_nota_em, organizacoes(nome)";

export type ResumoNfce = { notas: number; valor: number; canceladas: number; pendentes: number };

export const SITUACAO_EMPRESA_NFCE: Record<string, { nome: string; classe: string }> = {
  fila: { nome: "Na fila", classe: "st-neutro" },
  processando: { nome: "Consultando", classe: "st-fila st-vivo" },
  ok: { nome: "Em dia", classe: "st-ok" },
  erro: { nome: "Erro", classe: "st-erro" },
  certificado: { nome: "Certificado", classe: "st-erro" },
  referencia: { nome: "Falta nota de referência", classe: "st-alerta" },
};

export const SITUACAO_NFCE: Record<string, { nome: string; classe: string }> = {
  pendente: { nome: "Aguardando consulta", classe: "st-fila" },
  autorizada: { nome: "Autorizada", classe: "st-ok" },
  cancelada: { nome: "Cancelada", classe: "st-erro" },
  denegada: { nome: "Denegada", classe: "st-erro" },
};

export const reais = (v: number) => v.toLocaleString("pt-BR", { style: "currency", currency: "BRL" });

/** "2026-12" -> "12/2026". */
export const competenciaBR = (aaaamm: string) => `${aaaamm.slice(5, 7)}/${aaaamm.slice(0, 4)}`;

/** Mês de Brasília (AAAA-MM) de uma data ISO, ou de agora. */
export function mesDe(iso?: string | null): string {
  const d = iso ? new Date(iso) : new Date();
  return d.toLocaleDateString("sv-SE", { timeZone: "America/Sao_Paulo" }).slice(0, 7);
}

export function mesAnterior(aaaamm: string): string {
  const [a, m] = aaaamm.split("-").map(Number);
  return m === 1 ? `${a - 1}-12` : `${a}-${String(m - 1).padStart(2, "0")}`;
}

/** Primeiro e último dia (AAAA-MM-DD) do mês. */
export function limitesMes(aaaamm: string): [string, string] {
  const [a, m] = aaaamm.split("-").map(Number);
  const fim = new Date(Date.UTC(a, m, 0)).getUTCDate();
  return [`${aaaamm}-01`, `${aaaamm}-${String(fim).padStart(2, "0")}`];
}

/** Dia (AAAA-MM-DD) de Brasília de uma data ISO. */
export const diaDe = (iso: string | null) => (iso ? new Date(iso).toLocaleDateString("sv-SE", { timeZone: "America/Sao_Paulo" }) : "");

export function resumir(notas: NotaNfce[]): ResumoNfce {
  const r = { notas: 0, valor: 0, canceladas: 0, pendentes: 0 };
  for (const n of notas) {
    r.notas++;
    if (n.situacao === "autorizada") r.valor += Number(n.valor ?? 0);
    if (n.situacao === "cancelada") r.canceladas++;
    if (n.situacao === "autorizada" && !n.xml_pronto) r.pendentes++;
  }
  return r;
}

/** CPF/CNPJ com máscara, ou o texto de consumidor não identificado. */
export function consumidor(doc: string): string {
  const d = (doc || "").replace(/\D/g, "");
  if (d.length === 11) return `${d.slice(0, 3)}.${d.slice(3, 6)}.${d.slice(6, 9)}-${d.slice(9)}`;
  if (d.length === 14) return `${d.slice(0, 2)}.${d.slice(2, 5)}.${d.slice(5, 8)}/${d.slice(8, 12)}-${d.slice(12)}`;
  return "";
}

/** Chave em grupos de 4 dígitos, como no DANFC-e. */
export const chaveEmGrupos = (chave: string) => chave.replace(/(\d{4})(?=\d)/g, "$1 ");

/** Pasta da competência na pasta da empresa (no Google Drive do escritório), onde o robô salva os arquivos. */
export const pastaNfce = (emissao: string | null) => {
  const d = emissao ? new Date(emissao).toLocaleDateString("sv-SE", { timeZone: "America/Sao_Paulo" }) : "";
  return d ? `${d.slice(5, 7)}${d.slice(0, 4)}/NFC-e Emitidas` : "NFC-e Emitidas";
};

// ---------------------------------------------------------------- conferência do cadastro
export function dvChave(c43: string): string {
  let soma = 0, peso = 2;
  for (let i = 42; i >= 0; i--) { soma += Number(c43[i]) * peso; peso = peso === 9 ? 2 : peso + 1; }
  const r = soma % 11;
  return r < 2 ? "0" : String(11 - r);
}

export type ChaveReferencia = { chave: string; serie: string; numero: number; cuf: string };

/** Quantos meses para trás a nota de referência pode ser: o mês atual ou o anterior (nota emitida nos últimos 30 dias). */
export const MESES_REFERENCIA = 1;

/** Meses (AAMM) aceitos para a nota de referência, a partir do mês de Brasília de `hoje`. */
export function mesesAceitos(hoje = new Date()): string[] {
  const [a, m] = hoje.toLocaleDateString("sv-SE", { timeZone: "America/Sao_Paulo" }).slice(0, 7).split("-").map(Number);
  return Array.from({ length: MESES_REFERENCIA + 1 }, (_, i) => {
    const d = new Date(Date.UTC(a, m - 1 - i, 1));
    return `${String(d.getUTCFullYear()).slice(2)}${String(d.getUTCMonth() + 1).padStart(2, "0")}`;
  });
}

/** Mensagem única para nota de referência velha: a série precisa estar em uso, então a nota é de até 30 dias atrás. */
export const erroReferenciaVelha = (aamm: string) =>
  `A nota é de ${aamm.slice(2)}/20${aamm.slice(0, 2)}. Use uma nota emitida nos últimos 30 dias, para a série estar em uso.`;

/** Confere uma chave de NFC-e da empresa: 44 dígitos, dígito verificador, modelo 65, o mesmo CNPJ e emissão recente. */
export function conferirChave(texto: string, cnpj: string, hoje = new Date()): { ok?: ChaveReferencia; erro?: string } {
  const chave = (texto || "").replace(/\D/g, "");
  const curta = chave.slice(0, 8) + "…";
  if (chave.length !== 44) return { erro: `A chave ${curta} tem ${chave.length} dígitos; precisa de 44.` };
  if (dvChave(chave.slice(0, 43)) !== chave[43]) return { erro: `A chave ${curta} tem o dígito verificador errado. Confira a digitação.` };
  if (chave.slice(20, 22) !== "65") return { erro: `A chave ${curta} é do modelo ${chave.slice(20, 22)}, não de NFC-e (65).` };
  if (chave.slice(6, 20) !== cnpj) return { erro: `A chave ${curta} é de outro CNPJ (${chave.slice(6, 20)}), não da empresa.` };
  if (!mesesAceitos(hoje).includes(chave.slice(2, 6))) return { erro: erroReferenciaVelha(chave.slice(2, 6)) };
  return { ok: { chave, serie: chave.slice(22, 25), numero: Number(chave.slice(25, 34)), cuf: chave.slice(0, 2) } };
}

/** UF pelo código da chave (só as atendidas pela consulta da SVRS e pela consulta pública já testada). */
export const UF_NFCE: Record<string, string> = { "24": "RN" };

/** Lê do XML autorizado de referência o emitente e o modelo, sem interpretar o resto. */
export function lerXmlReferencia(xml: string): { cnpj?: string; nome?: string; erro?: string } {
  const texto = xml || "";
  if (!/<(\w+:)?(nfeProc|NFe)[\s>/]/.test(texto)) return { erro: "O arquivo não é um XML de NF-e/NFC-e (nfeProc)." };
  // cortado no fim ou com sobra depois do fim: o robô não consegue abrir
  const raiz = texto.match(/<([A-Za-z_][\w.:-]*)/)?.[1];
  if (texto.trimEnd().match(/<\/([\w.:-]+)\s*>$/)?.[1] !== raiz) return { erro: "O XML está incompleto. Baixe o arquivo de novo e envie outra vez." };
  const emit = texto.match(/<(?:\w+:)?emit>([\s\S]*?)<\/(?:\w+:)?emit>/)?.[1] ?? "";
  const cnpj = emit.match(/<(?:\w+:)?CNPJ>(\d{14})</)?.[1];
  const nome = emit.match(/<(?:\w+:)?xNome>([^<]*)</)?.[1]?.trim();
  const mod = texto.match(/<(?:\w+:)?mod>(\d{2})</)?.[1];
  if (!cnpj) return { erro: "Não achei o CNPJ do emitente no XML." };
  if (mod !== "65") return { erro: `O XML é do modelo ${mod ?? "?"}, não de NFC-e (65).` };
  if (!/<(?:\w+:)?protNFe[\s>/]/.test(texto)) return { erro: "O XML não tem o protocolo de autorização (protNFe): envie o XML autorizado." };
  return { cnpj, nome };
}
