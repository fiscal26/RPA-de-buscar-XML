"use server";

import { revalidatePath } from "next/cache";
import { competenciaBR } from "@/lib/documentos";
import { RECUSAS_ENTREGA, TELA_ORIGEM } from "@/lib/entrega-monitor";
import { FALHA_AO_SALVAR } from "@/lib/pastas";
import { contexto } from "@/lib/sessao";

export type EstadoEntrega = { ok?: string; erro?: string } | undefined;

/** "Entregar este mês" (PO-78-45). Qualquer usuário do escritório pode pedir. O banco confere o escritório, a empresa e a rota. */
export async function entregarMes(_: EstadoEntrega, form: FormData): Promise<EstadoEntrega> {
  const campo = (nome: string) => String(form.get(nome) ?? "");
  const { supabase } = await contexto();
  const origem = campo("origem"), mes = campo("mes");
  if (!TELA_ORIGEM[origem] || !/^\d{4}-(0[1-9]|1[0-2])$/.test(mes)) return { erro: RECUSAS_ENTREGA.invalido };
  const { data, error } = await supabase.rpc("xml_monitor_pedir", { p_org: campo("org"), p_origem: origem, p_cnpj: campo("cnpj"), p_mes: `${mes}-01` });
  if (error) return { erro: FALHA_AO_SALVAR };
  revalidatePath(TELA_ORIGEM[origem], "layout");
  return data === "ok" ? { ok: `Entrega de ${competenciaBR(mes)} pedida. O resultado aparece em Últimos pedidos.` } : { erro: RECUSAS_ENTREGA[data as string] ?? FALHA_AO_SALVAR };
}
