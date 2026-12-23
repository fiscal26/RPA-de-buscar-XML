import "server-only";
import type { SupabaseClient } from "@supabase/supabase-js";
import { COLUNAS_EMPRESA, COLUNAS_NOTA, type EmpresaNfce, type NotaNfce, type SerieNfce } from "./nfce";

/** Tabelas ainda não criadas no banco (migração pendente): a tela mostra o aviso, sem erro. */
const semTabela = (codigo?: string) => codigo === "42P01" || codigo === "PGRST205" || codigo === "PGRST202";

export type Carga<T> = { dados: T; pendente: boolean };
export type ResumoEmpresaNfce = { org_id: string; cnpj: string; notas: number; valor: number; canceladas: number; conferir: number;
  ultima: string | null; series: string[] };

export async function carregarEmpresasNfce(supabase: SupabaseClient): Promise<Carga<EmpresaNfce[]>> {
  const empresas: EmpresaNfce[] = [];
  for (;;) {
    const { data, error } = await supabase.from("xml_nfce_monitor").select(COLUNAS_EMPRESA)
      .order("nome").order("id").range(empresas.length, empresas.length + 499);
    if (error) {
      if (semTabela(error.code)) return { dados: [], pendente: true };
      throw new Error(`Empresas do Monitor NFC-e: ${error.message}`);
    }
    empresas.push(...((data ?? []) as unknown as EmpresaNfce[]));
    if (!data || data.length < 500) return { dados: empresas, pendente: false };
  }
}

export async function carregarEmpresaNfce(supabase: SupabaseClient, id: string): Promise<EmpresaNfce | null> {
  const { data, error } = await supabase.from("xml_nfce_monitor").select(COLUNAS_EMPRESA).eq("id", id).maybeSingle();
  if (error?.code === "22P02") return null; // endereço com id que não é uuid
  if (error && !semTabela(error.code)) throw new Error(`Empresa do Monitor NFC-e: ${error.message}`);
  return (data as unknown as EmpresaNfce) ?? null;
}

/** Totais do mês por empresa (função do banco, sob as regras de acesso das notas). */
export async function carregarResumoNfce(supabase: SupabaseClient, inicio: string, fim: string): Promise<Map<string, ResumoEmpresaNfce>> {
  const { data, error } = await supabase.rpc("xml_nfce_resumo", { p_inicio: inicio, p_fim: fim });
  if (error) {
    if (semTabela(error.code)) return new Map();
    throw new Error(`Resumo do Monitor NFC-e: ${error.message}`);
  }
  return new Map(((data ?? []) as ResumoEmpresaNfce[]).map((r) => [`${r.org_id}:${r.cnpj}`, { ...r, valor: Number(r.valor) }]));
}

/** Notas emitidas entre `de` e `ate` (AAAA-MM-DD, horário de Brasília) da empresa. */
export async function carregarNotasNfce(supabase: SupabaseClient, de: string, ate: string,
  empresa: { org_id: string; cnpj: string }): Promise<NotaNfce[]> {
  const inicio = new Date(`${de}T00:00:00-03:00`).toISOString();
  const fim = new Date(new Date(`${ate}T00:00:00-03:00`).getTime() + 86_400_000).toISOString();
  const notas: NotaNfce[] = [];
  for (;;) {
    const { data, error } = await supabase.from("xml_nfce_notas").select(COLUNAS_NOTA)
      .eq("org_id", empresa.org_id).eq("cnpj", empresa.cnpj).gte("emissao", inicio).lt("emissao", fim)
      .order("emissao", { ascending: false }).order("chave").range(notas.length, notas.length + 999);
    if (error) {
      if (semTabela(error.code)) return notas;
      throw new Error(`Notas do Monitor NFC-e: ${error.message}`);
    }
    notas.push(...((data ?? []) as unknown as NotaNfce[]));
    if (!data || data.length < 1000) break;
  }
  // o filtro também roda aqui: a conta fica igual em qualquer cliente do banco
  return notas.filter((n) => n.emissao && n.emissao >= inicio && n.emissao < fim);
}

export async function carregarSeriesNfce(supabase: SupabaseClient, monitorId: string): Promise<SerieNfce[]> {
  const { data, error } = await supabase.from("xml_nfce_series")
    .select("monitor_id, serie, maior_numero, menor_consultado, vagos, vagos_estado, atualizado_em").eq("monitor_id", monitorId).order("serie");
  if (error) {
    if (semTabela(error.code)) return [];
    throw new Error(`Séries do Monitor NFC-e: ${error.message}`);
  }
  return (data ?? []) as SerieNfce[];
}

/** Das séries dadas, as que têm nota conhecida de antes do dia `de` (AAAA-MM-DD, Brasília). */
export async function seriesComNotaAnterior(supabase: SupabaseClient, tabela: "xml_nfce_notas" | "xml_nfe_emit_notas",
  empresa: { org_id: string; cnpj: string }, de: string, series: string[]): Promise<Set<string>> {
  const inicio = new Date(`${de}T00:00:00-03:00`).toISOString();
  const achadas = await Promise.all(series.map(async (serie) => {
    const { data, error } = await supabase.from(tabela).select("serie").eq("org_id", empresa.org_id).eq("cnpj", empresa.cnpj)
      .eq("serie", serie).lt("emissao", inicio).limit(1);
    if (error && !semTabela(error.code)) throw new Error(`Notas anteriores da série ${serie}: ${error.message}`);
    return data?.length ? serie : "";
  }));
  return new Set(achadas.filter(Boolean));
}
