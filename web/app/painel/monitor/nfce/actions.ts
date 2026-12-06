"use server";

import { revalidatePath } from "next/cache";
import { contexto } from "@/lib/sessao";
import { clienteAdmin } from "@/lib/supabase/admin";
import { empresasComCnpj } from "@/lib/cadastro-nfse";
import { cnpjValido, soDigitos } from "@/lib/documentos";
import { UF_NFCE, conferirChave, lerXmlReferencia, type ChaveReferencia } from "@/lib/nfce";
import { listaUfs } from "@/lib/ufs-svrs";

export type EstadoNfce = { ok?: string; erro?: string; campo?: string } | undefined;

const MAX_XML = 512 * 1024;
const revalidar = (id?: string) => {
  revalidatePath("/painel/monitor/nfce");
  if (id) revalidatePath(`/painel/monitor/nfce/${id}`);
};

/**
 * Inclui a empresa no Monitor NFC-e (ou atualiza as séries e o XML de referência de uma que já está).
 * Só gestor ou administrador. A primeira consulta sai assim que o robô pegar a fila.
 */
export async function adicionarEmpresaNfce(_: EstadoNfce, form: FormData): Promise<EstadoNfce> {
  const { supabase, user, perfil, admin } = await contexto();
  if (!admin && perfil.papel !== "gestor") return { erro: "Só o gestor do escritório inclui empresas no Monitor NFC-e." };
  const orgId = admin ? String(form.get("org_id") ?? "") || perfil.org_id || "" : perfil.org_id ?? "";
  if (!orgId) return { erro: "Escolha a organização.", campo: "org_id" };

  const cnpj = soDigitos(String(form.get("cnpj") ?? ""));
  if (!cnpjValido(cnpj)) return { erro: "CNPJ inválido: confira os 14 dígitos.", campo: "cnpj" };

  const chaves = form.getAll("chave").map((c) => String(c)).filter((c) => soDigitos(c));
  if (!chaves.length) return { erro: "Informe a chave de uma NFC-e de cada série.", campo: "chave" };
  const series: ChaveReferencia[] = [];
  for (const texto of chaves) {
    const r = conferirChave(texto, cnpj);
    if (r.erro) return { erro: r.erro, campo: "chave" };
    if (series.some((s) => s.serie === r.ok!.serie)) return { erro: `Duas chaves da série ${r.ok!.serie}: basta uma por série.`, campo: "chave" };
    series.push(r.ok!);
  }
  const cuf = series[0].cuf;
  if (series.some((s) => s.cuf !== cuf)) return { erro: "As chaves são de estados diferentes. Confira o CNPJ e as notas.", campo: "chave" };
  if (!UF_NFCE[cuf]) return { erro: `A busca de NFC-e ainda não atende a UF de código ${cuf}. Hoje ela funciona para ${listaUfs(UF_NFCE)}.`, campo: "chave" };

  const db = clienteAdmin();
  const { data: atual } = await db.from("xml_nfce_monitor").select("id, xml_referencia").eq("org_id", orgId).eq("cnpj", cnpj).maybeSingle();

  let xmlReferencia: string | null = atual?.xml_referencia ?? null;
  let nomeXml = "";
  const arquivo = form.get("xml");
  if (arquivo instanceof File && arquivo.size > 0) {
    if (arquivo.size > MAX_XML) return { erro: "O XML passa de 512 KB. Envie o XML de uma única NFC-e.", campo: "xml" };
    const texto = await arquivo.text();
    const lido = lerXmlReferencia(texto);
    if (lido.erro) return { erro: lido.erro, campo: "xml" };
    if (lido.cnpj !== cnpj) return { erro: `O XML enviado é do CNPJ ${lido.cnpj}, não desta empresa.`, campo: "xml" };
    xmlReferencia = texto;
    nomeXml = lido.nome ?? "";
  }
  if (!xmlReferencia) return { erro: "Envie o XML autorizado de uma NFC-e da empresa: ele é o modelo do XML de importação.", campo: "xml" };

  const cadastro = (await empresasComCnpj(supabase, orgId)).find((e) => e.cnpj === cnpj);
  const nome = cadastro?.nome || nomeXml || `CNPJ ${cnpj}`;
  const { data: salvo, error } = await db.from("xml_nfce_monitor").upsert({
    org_id: orgId, cnpj, nome, codigo: cadastro?.codigo ?? "", uf: UF_NFCE[cuf], cuf, ativo: true,
    danfe: form.get("danfe") === "on", xml_referencia: xmlReferencia, status: "fila", mensagem: "",
    proxima_consulta: new Date().toISOString(), ...(atual ? {} : { adicionado_por: user.id }),
  }, { onConflict: "org_id,cnpj" }).select("id").single();
  if (error || !salvo) return { erro: `Não consegui incluir: ${error?.message ?? "sem resposta do banco"}` };

  const { error: erroSeries } = await db.from("xml_nfce_series").upsert(
    series.map((s) => ({ monitor_id: salvo.id, serie: s.serie, chave_referencia: s.chave, atualizado_em: new Date().toISOString() })),
    { onConflict: "monitor_id,serie" },
  );
  if (erroSeries) return { erro: `A empresa entrou, mas as séries não foram salvas: ${erroSeries.message}` };
  revalidar(salvo.id);
  return { ok: `${nome} ${atual ? "atualizada" : "incluída"} no Monitor NFC-e com ${series.length === 1 ? "a série" : "as séries"} `
    + `${series.map((s) => s.serie).join(", ")}. A busca começa assim que o robô pegar a fila.` };
}

/** Antecipa a consulta da empresa. */
export async function consultarAgoraNfce(form: FormData) {
  const { supabase } = await contexto();
  const id = String(form.get("id") ?? "");
  await supabase.rpc("xml_nfce_consultar_agora", { p_id: id });
  revalidar(id);
}

/** Pede ao robô que consulte de novo a situação das notas (as dos últimos 120 dias). */
export async function reconsultarNfce(form: FormData) {
  const { supabase } = await contexto();
  const id = String(form.get("id") ?? "");
  await supabase.rpc("xml_nfce_pedir_reconsulta", { p_id: id });
  revalidar(id);
}

/** Pede ao robô que leia de novo o PDF da SEFAZ de uma nota (a conferência das contas não fechou). */
export async function relerNfce(form: FormData) {
  const { supabase } = await contexto();
  const id = String(form.get("id") ?? "");
  await supabase.rpc("xml_nfce_pedir_releitura", { p_id: id, p_chave: soDigitos(String(form.get("chave") ?? "")) });
  revalidar(id);
}

/** Tira a empresa do Monitor NFC-e (só gestor ou administrador). As notas encontradas continuam no histórico. */
export async function removerNfce(form: FormData) {
  const { perfil, admin } = await contexto();
  if (!admin && perfil.papel !== "gestor") return;
  const id = String(form.get("id") ?? "");
  const consulta = clienteAdmin().from("xml_nfce_monitor").delete().eq("id", id);
  await (admin ? consulta : consulta.eq("org_id", perfil.org_id ?? ""));
  revalidar();
}
