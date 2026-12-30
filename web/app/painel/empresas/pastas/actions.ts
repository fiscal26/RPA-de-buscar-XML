"use server";

import { revalidatePath } from "next/cache";
import { RECUSAS_INDICAR } from "@/lib/entrega-monitor";
import { FALHA_AO_SALVAR, RECUSAS_DESLIGAR, RECUSAS_PASTA } from "@/lib/pastas";
import { contexto } from "@/lib/sessao";

export type EstadoPasta = { erro?: string; ok?: string; assumir?: { codigo: string; apelido: string } } | undefined;
const campo = (form: FormData, nome: string) => String(form.get(nome) ?? "");
const atualizar = () => revalidatePath("/painel/empresas/pastas");

/** Confirma ou corrige o código e o apelido. O banco decide quem pode e recusa o que se repete. */
export async function nomearPasta(_: EstadoPasta, form: FormData): Promise<EstadoPasta> {
  const { supabase } = await contexto();
  const codigo = campo(form, "codigo").trim(), apelido = campo(form, "apelido").trim();
  const { data, error } = await supabase.rpc("xml_pasta_nomear", { p_org: campo(form, "org"), p_ie: campo(form, "ie"),
    p_codigo: codigo, p_apelido: apelido, p_visto: campo(form, "visto"), p_assumir: campo(form, "assumir") === "1" });
  if (error) return { erro: FALHA_AO_SALVAR };
  atualizar();
  if (data === "ok") return { ok: `Pasta confirmada: ${codigo}-${apelido}.` };
  return { erro: RECUSAS_PASTA[data as string] ?? FALHA_AO_SALVAR, assumir: data === "codigo_de_removida" ? { codigo, apelido } : undefined };
}

/** A LotiVisse avisa que já renomeou a pasta no Drive. */
export async function confirmarRenomeada(_: EstadoPasta, form: FormData): Promise<EstadoPasta> {
  const { supabase } = await contexto();
  const { data, error } = await supabase.rpc("xml_pasta_renomeada", { p_org: campo(form, "org"), p_ie: campo(form, "ie"), p_visto: campo(form, "visto") });
  if (error) return { erro: FALHA_AO_SALVAR };
  atualizar();
  return data ? { ok: "Troca do nome no Drive registrada." } : { erro: RECUSAS_PASTA.mudou };
}

/** A NFS-e entrou na pasta da inscrição errada: a LotiVisse desfaz, e a próxima entrega segue o código da planilha. */
export async function desligarNfse(_: EstadoPasta, form: FormData): Promise<EstadoPasta> {
  const { supabase } = await contexto();
  const { data, error } = await supabase.rpc("xml_pasta_desligar_nfse", { p_org: campo(form, "org"), p_cnpj: campo(form, "cnpj") });
  if (error) return { erro: FALHA_AO_SALVAR };
  atualizar();
  return data === "ok" ? { ok: "NFS-e desligada da pasta." } : { erro: RECUSAS_DESLIGAR[data as string] ?? FALHA_AO_SALVAR };
}

/** A LotiVisse diz em qual pasta entram as notas do Monitor Fiscal que não trazem uma inscrição do cadastro (PO-78-42). O banco só aceita dela. */
export async function indicarPasta(_: EstadoPasta, form: FormData): Promise<EstadoPasta> {
  const { supabase } = await contexto();
  const { data, error } = await supabase.rpc("xml_monitor_indicar_pasta", { p_org: campo(form, "org"), p_cnpj: campo(form, "cnpj"), p_ie: campo(form, "ie") });
  if (error) return { erro: FALHA_AO_SALVAR };
  atualizar();
  return data === "ok" ? { ok: "Pasta indicada. O robô entrega as notas que esperavam em cerca de uma hora." } : { erro: RECUSAS_INDICAR[data as string] ?? FALHA_AO_SALVAR };
}

/** A LotiVisse escolhe a versão que vale (PO-78-33). Leva as versões e a escolha vistas: se mudaram, o banco recusa. */
export async function escolherVersao(_: EstadoPasta, form: FormData): Promise<EstadoPasta> {
  const { supabase } = await contexto();
  const { data, error } = await supabase.rpc("xml_pasta_escolher_versao", { p_pasta: campo(form, "pasta"), p_competencia: campo(form, "competencia"),
    p_item: campo(form, "item"), p_versao: campo(form, "versao"), p_vistas: form.getAll("vista").map(String),
    p_visto: campo(form, "visto") });
  if (error) return { erro: FALHA_AO_SALVAR };
  atualizar();
  return data ? undefined : { erro: "Esta nota mudou enquanto a tela estava aberta. Confira as versões e a escolha atual antes de escolher." };
}
