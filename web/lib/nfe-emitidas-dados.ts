import "server-only";
import type { SupabaseClient } from "@supabase/supabase-js";
import { COLUNAS_EMPRESA_EMITIDAS, COLUNAS_NOTA_EMITIDA, type EmpresaEmitidas, type NotaEmitida, type SerieEmitidas } from "./nfe-emitidas";

/** Tabelas ainda não criadas no banco (migração pendente): a tela mostra o aviso, sem erro. */
const semTabela = (codigo?: string) => codigo === "42P01" || codigo === "PGRST205" || codigo === "PGRST202";

export type ResumoEmpresaEmitidas = { org_id: string; cnpj: string; notas: number; valor: number; canceladas: number; sem_xml: number;
  ultima: string | null; series: string[] };

export async function carregarEmpresasEmitidas(supabase: SupabaseClient): Promise<{ dados: EmpresaEmitidas[]; pendente: boolean }> {
  const empresas: EmpresaEmitidas[] = [];
  for (;;) {
    const { data, error } = await supabase.from("xml_nfe_emit_monitor").select(COLUNAS_EMPRESA_EMITIDAS)
      .order("nome").order("id").range(empresas.length, empresas.length + 499);
    if (error) {
      if (semTabela(error.code)) return { dados: [], pendente: true };
      throw new Error(`Empresas das NF-e emitidas: ${error.message}`);
    }
    empresas.push(...((data ?? []) as unknown as EmpresaEmitidas[]));
    if (!data || data.length < 500) return { dados: empresas, pendente: false };
  }
}

export async function carregarEmpresaEmitidas(supabase: SupabaseClient, id: string): Promise<EmpresaEmitidas | null> {
  const { data, error } = await supabase.from("xml_nfe_emit_monitor").select(COLUNAS_EMPRESA_EMITIDAS).eq("id", id).maybeSingle();
  if (error?.code === "22P02") return null;
  if (error && !semTabela(error.code)) throw new Error(`Empresa das NF-e emitidas: ${error.message}`);
  return (data as unknown as EmpresaEmitidas) ?? null;
}

export async function carregarResumoEmitidas(supabase: SupabaseClient, inicio: string, fim: string): Promise<Map<string, ResumoEmpresaEmitidas>> {
  const { data, error } = await supabase.rpc("xml_nfe_emit_resumo", { p_inicio: inicio, p_fim: fim });
  if (error) {
    if (semTabela(error.code)) return new Map();
    throw new Error(`Resumo das NF-e emitidas: ${error.message}`);
  }
  return new Map(((data ?? []) as ResumoEmpresaEmitidas[]).map((r) => [`${r.org_id}:${r.cnpj}`, { ...r, valor: Number(r.valor) }]));
}

/** Notas emitidas entre `de` e `ate` (AAAA-MM-DD, horário de Brasília) da empresa. */
export async function carregarNotasEmitidas(supabase: SupabaseClient, de: string, ate: string,
  empresa: { org_id: string; cnpj: string }): Promise<NotaEmitida[]> {
  const inicio = new Date(`${de}T00:00:00-03:00`).toISOString();
  const fim = new Date(new Date(`${ate}T00:00:00-03:00`).getTime() + 86_400_000).toISOString();
  const notas: NotaEmitida[] = [];
  for (;;) {
    const { data, error } = await supabase.from("xml_nfe_emit_notas").select(COLUNAS_NOTA_EMITIDA)
      .eq("org_id", empresa.org_id).eq("cnpj", empresa.cnpj).gte("emissao", inicio).lt("emissao", fim)
      .order("emissao", { ascending: false }).order("chave").range(notas.length, notas.length + 999);
    if (error) {
      if (semTabela(error.code)) return notas;
      throw new Error(`Notas emitidas: ${error.message}`);
    }
    notas.push(...((data ?? []) as unknown as NotaEmitida[]));
    if (!data || data.length < 1000) break;
  }
  return notas.filter((n) => n.emissao && n.emissao >= inicio && n.emissao < fim);
}

export async function carregarSeriesEmitidas(supabase: SupabaseClient, monitorId: string): Promise<SerieEmitidas[]> {
  const { data, error } = await supabase.from("xml_nfe_emit_series")
    .select("monitor_id, serie, chave_referencia, ativa, maior_numero, menor_consultado, vagos, vagos_estado, atualizado_em")
    .eq("monitor_id", monitorId).order("serie");
  if (error) {
    if (semTabela(error.code)) return [];
    throw new Error(`Séries das NF-e emitidas: ${error.message}`);
  }
  return (data ?? []) as SerieEmitidas[];
}
