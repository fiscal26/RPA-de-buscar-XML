import "server-only";
import type { SupabaseClient } from "@supabase/supabase-js";
import type { AcervoBusca } from "./busca-nota";
import type { OrigemMonitor } from "./entrega-monitor";

/** A nota procurada no acervo inteiro da empresa e as últimas buscas. `null`: o banco ainda não tem a busca. */
export async function carregarBusca(supabase: SupabaseClient, empresa: { org_id: string; cnpj: string }, origem: OrigemMonitor,
  alvo: { serie?: string | null; numero?: number | null; chave?: string | null } | null): Promise<AcervoBusca | "falha" | null> {
  const { data, error } = await supabase.rpc("xml_monitor_procurar", { p_org: empresa.org_id, p_origem: origem, p_cnpj: empresa.cnpj,
    p_serie: alvo?.serie ?? null, p_numero: alvo?.numero ?? null, p_chave: alvo?.chave ?? null });
  if (error) return error.code === "PGRST202" ? null : "falha";
  return data as AcervoBusca | null;
}
