"use server";

import { revalidatePath } from "next/cache";
import { contexto } from "@/lib/sessao";

export type EstadoSalto = { erro?: string } | undefined;

/** PO-78-37: o usuário do escritório confirma que está ciente do salto. O banco confere quem confirma e se o salto existe. */
export async function confirmarSalto(_: EstadoSalto, form: FormData): Promise<EstadoSalto> {
  const { supabase } = await contexto();
  const { data, error } = await supabase.rpc("xml_salto_ciente", {
    p_monitor: String(form.get("monitor") ?? ""), p_serie: String(form.get("serie") ?? ""),
    p_de: Number(form.get("de")), p_ate: Number(form.get("ate")),
  });
  if (error || !data) return { erro: "Não foi possível registrar. Atualize a página e tente de novo." };
  revalidatePath("/painel/monitor", "layout");
  return undefined;
}
