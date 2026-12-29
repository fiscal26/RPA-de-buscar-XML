"use server";

import { revalidatePath } from "next/cache";
import { repetirSeCruzar } from "@/lib/pedido";
import { contexto } from "@/lib/sessao";

export type EstadoTentarAgora = { erro?: string } | undefined;

/** Encurta a espera da próxima tentativa. O banco confere de quem é o pedido e aceita uma vez por minuto. */
export async function tentarEntregaAgora(_: EstadoTentarAgora, form: FormData): Promise<EstadoTentarAgora> {
  const { supabase } = await contexto();
  const id = String(form.get("agendamento") ?? "");
  if (!/^[\da-f-]{36}$/i.test(id)) return { erro: "Agendamento inválido." };
  const { error } = await repetirSeCruzar(() => supabase.rpc("xml_entrega_tentar_agora", { p_agendamento: id }));
  if (error?.code === "PT423") return { erro: "O escritório está suspenso. A entrega continua quando ele for liberado." };
  if (error) return { erro: "Não foi possível avisar o robô. Ele continua tentando sozinho." };
  revalidatePath(`/painel/agendamentos/${id}`);
}
