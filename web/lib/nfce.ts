// Monitor Fiscal · NFC-e (65): cupons de venda emitidos pela empresa.
// O robô descobre as notas pela numeração de cada série (consulta de protocolo da SVRS com o A1 do emitente),
// confere a situação, baixa o DANFE da consulta pública da SEFAZ e monta o XML de importação para o sistema contábil.

export type EmpresaNfce = {
  id: string; org_id: string; cnpj: string; nome: string; codigo: string; uf: string; ativo: boolean;
  status: string; mensagem: string; ultima_consulta: string | null; proxima_consulta: string; ultima_nota_em: string | null;
  organizacoes?: { nome: string } | null;
};

export type SerieNfce = {
  monitor_id: string; serie: string; maior_numero: number | null; menor_consultado: number | null;
  vagos: number[]; atualizado_em: string | null;
};

export type NotaNfce = {
  org_id: string; cnpj: string; chave: string; serie: string; numero: number; emissao: string | null;
  valor: number | null; situacao: string; protocolo: string; autorizacao: string | null;
  consumidor_doc: string; consumidor_nome: string;
  pdf_sefaz: boolean; danfce: boolean; xml_importacao: boolean; conferencia: string; reaproveitada: boolean;
};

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
    if (n.situacao === "autorizada" && (!n.xml_importacao || !!n.conferencia)) r.pendentes++;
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
