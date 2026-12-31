"use server";

import { revalidatePath } from "next/cache";
import { contexto } from "@/lib/sessao";

export type EstadoPausa = { erro?: string } | undefined;

/** Pausa ou retoma a coleta. O banco confere se o pedido é do escritório de quem pede. */
export async function alterarPausa(_: EstadoPausa, form: FormData): Promise<EstadoPausa> {
  const { supabase } = await contexto();
  const id = String(form.get("agendamento") ?? "");
  if (!/^[\da-f-]{36}$/i.test(id)) return { erro: "Agendamento inválido." };
  const pausar = form.get("pausar") === "1";
  const { error } = await supabase.rpc("xml_pausar_agendamento", { p_id: id, p_pausar: pausar });
  if (error) return { erro: `Não foi possível ${pausar ? "pausar" : "retomar"} o agendamento. Tente de novo.` };
  revalidatePath(`/painel/agendamentos/${id}`);
  revalidatePath("/painel/agendamentos");
}
