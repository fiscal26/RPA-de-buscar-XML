import "server-only";
import { intervaloNaoProcurado, intervaloSemNotas } from "@/lib/vagos";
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

export type AvisoSerie = { semNotas: [number, number] | null; naoProcurado: [number, number] | null };

/** Por série, o que a busca deixou sem procurar na competência que começa em `de` (AAAA-MM-DD, Brasília). */
export async function avisosDaNumeracao(supabase: SupabaseClient, tabela: "xml_nfce_notas" | "xml_nfe_emit_notas",
  empresa: { org_id: string; cnpj: string }, de: string, series: { serie: string; menor_consultado: number | null; vagos: number[] }[],
  notas: { serie: string; numero: number; reaproveitada: boolean }[]): Promise<Record<string, AvisoSerie>> {
  const inicio = new Date(`${de}T00:00:00-03:00`).toISOString();
  const daSerie = (serie: string) => supabase.from(tabela).select("numero, emissao").eq("org_id", empresa.org_id).eq("cnpj", empresa.cnpj).eq("serie", serie);
  const ler = async (serie: string, consulta: PromiseLike<{ data: unknown[] | null; error: { code?: string; message: string } | null }>) => {
    const { data, error } = await consulta;
    if (error && !semTabela(error.code ?? "")) throw new Error(`Numeração da série ${serie}: ${error.message}`);
    return ((data ?? []) as { numero: number }[]).map((n) => n.numero);
  };
  const pares = await Promise.all(series.map(async (s): Promise<[string, AvisoSerie]> => {
    const doMes = notas.filter((n) => Number(n.serie) === Number(s.serie) && !n.reaproveitada).map((n) => n.numero);
    if (!doMes.length) return [s.serie, { semNotas: null, naoProcurado: null }];
    const primeira = doMes.reduce((a, b) => Math.min(a, b));
    const anterior = await ler(s.serie, daSerie(s.serie).lt("emissao", inicio).lt("numero", primeira).order("numero", { ascending: false }).limit(1));
    let conhecidos = [...anterior, ...doMes];
    let naoProcurado = intervaloNaoProcurado(conhecidos, s.vagos);
    // nota de outro mês no meio da numeração também foi procurada: confere antes de avisar
    for (let i = 0; naoProcurado && i < 20; i++) {
      const outras = await ler(s.serie, daSerie(s.serie).gte("numero", naoProcurado[0]).lte("numero", naoProcurado[1]).order("numero").limit(1000));
      if (!outras.length) break;
      conhecidos = [...conhecidos, ...outras];
      naoProcurado = intervaloNaoProcurado(conhecidos, s.vagos);
    }
    return [s.serie, { semNotas: intervaloSemNotas(s.menor_consultado, doMes, anterior.length > 0), naoProcurado }];
  }));
  return Object.fromEntries(pares);
}
