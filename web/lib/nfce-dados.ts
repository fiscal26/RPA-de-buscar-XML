import "server-only";
import type { SupabaseClient } from "@supabase/supabase-js";
import type { EmpresaNfce, NotaNfce, SerieNfce } from "./nfce";

/** Tabelas ainda não criadas no banco (a migração da NFC-e vem com o robô): a tela mostra o aviso, sem erro. */
const semTabela = (codigo?: string) => codigo === "42P01" || codigo === "PGRST205" || codigo === "PGRST202";

export type Carga<T> = { dados: T; pendente: boolean };

export async function carregarEmpresasNfce(supabase: SupabaseClient): Promise<Carga<EmpresaNfce[]>> {
  const { data, error } = await supabase.from("xml_nfce_monitor")
    .select("id, org_id, cnpj, nome, codigo, uf, ativo, status, mensagem, ultima_consulta, proxima_consulta, ultima_nota_em, organizacoes(nome)")
    .order("nome").order("id").range(0, 999);
  if (error) {
    if (semTabela(error.code)) return { dados: [], pendente: true };
    throw new Error(`Empresas do Monitor NFC-e: ${error.message}`);
  }
  return { dados: (data ?? []) as unknown as EmpresaNfce[], pendente: false };
}

export async function carregarEmpresaNfce(supabase: SupabaseClient, id: string): Promise<EmpresaNfce | null> {
  const { data, error } = await supabase.from("xml_nfce_monitor")
    .select("id, org_id, cnpj, nome, codigo, uf, ativo, status, mensagem, ultima_consulta, proxima_consulta, ultima_nota_em, organizacoes(nome)")
    .eq("id", id).maybeSingle();
  if (error && !semTabela(error.code)) throw new Error(`Empresa do Monitor NFC-e: ${error.message}`);
  return (data as unknown as EmpresaNfce) ?? null;
}

/** Notas emitidas entre `de` e `ate` (AAAA-MM-DD, horário de Brasília), da empresa ou de todas. */
export async function carregarNotasNfce(supabase: SupabaseClient, de: string, ate: string,
  empresa?: { org_id: string; cnpj: string }): Promise<NotaNfce[]> {
  const inicio = new Date(`${de}T00:00:00-03:00`).toISOString();
  const fim = new Date(new Date(`${ate}T00:00:00-03:00`).getTime() + 86_400_000).toISOString();
  const notas: NotaNfce[] = [];
  for (;;) {
    let q = supabase.from("xml_nfce_notas").select("*").gte("emissao", inicio).lt("emissao", fim);
    if (empresa) q = q.eq("org_id", empresa.org_id).eq("cnpj", empresa.cnpj);
    const { data, error } = await q.order("emissao", { ascending: false }).order("chave").range(notas.length, notas.length + 999);
    if (error) {
      if (semTabela(error.code)) return notas;
      throw new Error(`Notas do Monitor NFC-e: ${error.message}`);
    }
    if (!data?.length) break;
    notas.push(...(data as NotaNfce[]));
    if (data.length < 1000) break;
  }
  // o filtro de período também roda aqui: as datas do banco já vêm no fuso certo, e a conta fica igual em qualquer cliente
  return notas.filter((n) => n.emissao && n.emissao >= inicio && n.emissao < fim);
}

export async function carregarSeriesNfce(supabase: SupabaseClient, monitorId: string): Promise<SerieNfce[]> {
  const { data, error } = await supabase.from("xml_nfce_series").select("*").eq("monitor_id", monitorId).order("serie");
  if (error) {
    if (semTabela(error.code)) return [];
    throw new Error(`Séries do Monitor NFC-e: ${error.message}`);
  }
  return (data ?? []) as SerieNfce[];
}
