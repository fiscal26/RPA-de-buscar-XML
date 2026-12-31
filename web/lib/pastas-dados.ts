import "server-only";
import type { SupabaseClient } from "@supabase/supabase-js";
import { lerTodosMei as lerTodos } from "@/lib/mei-acompanhamento";
import type { EntregaMonitor, OrigemMonitor, PendenciaMonitor } from "@/lib/entrega-monitor";
import { comMonitor, comNfse, type Conferencia, type ConferenciaResumo, type MonitorDaPasta, type NfseDaPasta, type PastaEmpresa } from "@/lib/pastas";

export const LIMITE_CONFERENCIAS_TELA = 50;
const semFuncao = (codigo?: string) => codigo === "PGRST202" || codigo === "42883";

function conferir(onde: string, error: { code?: string; message: string } | null) {
  if (error && !semFuncao(error.code)) throw new Error(`${onde}: ${error.message}`);
}

/** Em qual pasta entra a NFS-e de cada CNPJ. Vazio enquanto o escritório não tem a entrega nova da NFS-e. */
async function carregarNfse(supabase: SupabaseClient): Promise<NfseDaPasta[]> {
  const { data, error } = await lerTodos<NfseDaPasta>(supabase.rpc("xml_pastas_nfse_portal").select("*").order("org_id").order("cnpj"));
  conferir("NFS-e nas pastas do Drive", error);
  return data ?? [];
}

async function carregarMonitor(supabase: SupabaseClient): Promise<MonitorDaPasta[]> {
  const { data, error } = await lerTodos<MonitorDaPasta>(supabase.rpc("xml_pastas_monitor_portal").select("*").order("org_id").order("cnpj"));
  conferir("Empresas do Monitor Fiscal nas pastas do Drive", error);
  return data ?? [];
}

/** O que os monitores não conseguiram pôr na pasta. */
export async function carregarPendenciasMonitor(supabase: SupabaseClient): Promise<PendenciaMonitor[]> {
  const { data, error } = await lerTodos<PendenciaMonitor>(supabase.rpc("xml_monitor_pendencias_portal").select("*")
    .order("desde").order("org_id").order("cnpj").order("competencia").order("origem").order("motivo"));
  conferir("Notas do Monitor Fiscal fora da pasta", error);
  return data ?? [];
}

/** Nulo: a entrega na pasta não está ligada para este monitor. A falha é dita na tela, que segue sem o quadro. */
export async function carregarEntrega(supabase: SupabaseClient, org: string, origem: OrigemMonitor, cnpj: string): Promise<EntregaMonitor | "falha" | null> {
  const { data, error } = await supabase.rpc("xml_monitor_entrega", { p_org: org, p_origem: origem, p_cnpj: cnpj });
  const entrega = data as EntregaMonitor | null;
  if (error) return "falha";
  return !entrega || entrega.situacao === "desligada" ? null : entrega;
}

/** Só devolve linhas para escritório com a entrega nova: nos demais, a página e o atalho não aparecem. */
export async function carregarPastas(supabase: SupabaseClient): Promise<PastaEmpresa[]> {
  const [{ data, error }, nfse, monitor] = await Promise.all([
    lerTodos<PastaEmpresa>(supabase.rpc("xml_pastas_portal").select("*").order("escritorio").order("empresa").order("org_id").order("ie")),
    carregarNfse(supabase), carregarMonitor(supabase)]);
  conferir("Pastas no Drive", error);
  return comMonitor(comNfse(data, nfse), monitor);
}

/** Há escritório com a entrega nova entre os que a pessoa vê. Não depende das funções da tela: serve para saber o que dizer
 *  quando elas falham. Sem resposta, é como se não houvesse. */
export async function temRota(supabase: SupabaseClient): Promise<boolean> {
  try {
    const { data } = await supabase.from("organizacoes").select("id").not("drive_rotas->>sefaz_pb", "is", null).limit(1);
    return Boolean(data?.length);
  } catch { return false; } // o sino e a tela Empresas não caem por causa disto
}

export async function temPastas(supabase: SupabaseClient): Promise<boolean> {
  const { data, error } = await supabase.rpc("xml_pastas_portal").select("*").limit(1);
  // com a consulta fora do ar, o atalho continua: é a página que explica a falha
  if (error && !semFuncao(error.code)) return temRota(supabase);
  return Boolean(data?.length);
}

/** Empresas com pedido parado porque ninguém confirmou a pasta. */
export async function carregarBloqueadas(supabase: SupabaseClient): Promise<PastaEmpresa[]> {
  const [{ data, error }, nfse] = await Promise.all([
    lerTodos<PastaEmpresa>(supabase.rpc("xml_pastas_portal").select("*").is("codigo", null).gt("esperando", 0).order("org_id").order("ie")),
    carregarNfse(supabase)]);
  conferir("Empresas sem pasta", error);
  return comNfse(data, nfse);
}

/** As abertas que cabem na tela e as últimas resolvidas. `mais`: há abertas além das mostradas. */
export async function carregarConferencias(supabase: SupabaseClient): Promise<{ abertas: Conferencia[]; resolvidas: Conferencia[]; mais: boolean }> {
  const consulta = (aplicada: boolean, limite: number) => supabase.rpc("xml_conferencias_portal").select("*").eq("aplicada", aplicada)
    .order("criado_em", { ascending: false }).order("item").limit(limite);
  const [a, r] = await Promise.all([consulta(false, LIMITE_CONFERENCIAS_TELA + 1), consulta(true, 20)]);
  conferir("Notas em duas versões", a.error ?? r.error);
  const abertas = (a.data ?? []) as Conferencia[];
  return { abertas: abertas.slice(0, LIMITE_CONFERENCIAS_TELA), resolvidas: (r.data ?? []) as Conferencia[], mais: abertas.length > LIMITE_CONFERENCIAS_TELA };
}

/** Todas, sem o conteúdo das versões: o que o sino precisa. */
export async function resumirConferencias(supabase: SupabaseClient): Promise<ConferenciaResumo[]> {
  const colunas: string = "pasta_id, org_id, escritorio, ie, empresa, competencia, item, vale, criado_em, pode_escolher";
  const { data, error } = await lerTodos<ConferenciaResumo>(supabase.rpc("xml_conferencias_portal").select<string, ConferenciaResumo>(colunas)
    .order("pasta_id").order("competencia").order("item") as unknown as Parameters<typeof lerTodos<ConferenciaResumo>>[0]);
  conferir("Notas em duas versões", error);
  return data;
}
