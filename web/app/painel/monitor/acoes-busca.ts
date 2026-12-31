"use server";

import { revalidatePath } from "next/cache";
import { FALHA_BUSCA, RECUSAS_BUSCA, lerChaveRecebida, nomeNota } from "@/lib/busca-nota";
import { TELA_ORIGEM } from "@/lib/entrega-monitor";
import { contexto } from "@/lib/sessao";

export type EstadoBusca = { ok?: string; erro?: string } | undefined;

/** Procurar na SEFAZ a nota que não consta no acervo (PO-78-47). O banco confere o escritório, a empresa e o limite de buscas. */
export async function buscarNota(_: EstadoBusca, form: FormData): Promise<EstadoBusca> {
  const campo = (nome: string) => String(form.get(nome) ?? "").trim();
  const { supabase } = await contexto();
  const origem = campo("origem"), cnpj = campo("cnpj");
  if (!TELA_ORIGEM[origem]) return { erro: RECUSAS_BUSCA.invalido };
  let alvo: { p_serie: string; p_numero: number } | { p_chave: string }, nome: string;
  if (origem === "nfe_recebidas") {
    const { chave, erro } = lerChaveRecebida(campo("chave"), cnpj);
    if (!chave) return { erro };
    alvo = { p_chave: chave }; nome = "nota";
  } else {
    const serie = campo("serie"), numero = campo("numero");
    if (!/^\d{1,3}$/.test(serie)) return { erro: "Informe a série da nota." };
    if (!/^\d{1,9}$/.test(numero) || !Number(numero)) return { erro: RECUSAS_BUSCA.invalido };
    alvo = { p_serie: serie.padStart(3, "0"), p_numero: Number(numero) }; nome = nomeNota(serie, Number(numero));
  }
  const { data, error } = await supabase.rpc("xml_monitor_buscar", { p_org: campo("org"), p_origem: origem, p_cnpj: cnpj, ...alvo });
  if (error) return { erro: FALHA_BUSCA };
  revalidatePath(TELA_ORIGEM[origem], "layout");
  return data === "ok" ? { ok: `Busca da ${nome} pedida. O resultado aparece em Notas procuradas.` } : { erro: RECUSAS_BUSCA[data as string] ?? FALHA_BUSCA };
}
