"use server";

import { revalidatePath } from "next/cache";
import { contexto } from "@/lib/sessao";
import { clienteAdmin } from "@/lib/supabase/admin";
import { empresasComCnpj } from "@/lib/cadastro-nfse";
import { cnpjValido, soDigitos } from "@/lib/documentos";
import { UF_NFE_EMITIDAS, conferirChaveNfe, lerXmlNfe, type ReferenciaNfe, type XmlNfeLido } from "@/lib/nfe-emitidas";

export type EstadoEmitidas = { ok?: string; erro?: string; campo?: string } | undefined;

const MAX_XML = 1024 * 1024;
const BASE = "/painel/monitor/emitidas";
const revalidar = (id?: string) => {
  revalidatePath(BASE);
  if (id) revalidatePath(`${BASE}/${id}`);
};

type Referencia = ReferenciaNfe & { xml?: string; lido?: XmlNfeLido };

/** Lê as chaves digitadas e os XML enviados; devolve uma referência por série (a última informada vale). */
async function lerReferencias(form: FormData, cnpj: string): Promise<{ refs?: Referencia[]; erro?: string; campo?: string }> {
  const refs = new Map<string, Referencia>();
  for (const texto of form.getAll("chave").map(String).filter((c) => soDigitos(c))) {
    const r = conferirChaveNfe(texto, cnpj);
    if (r.erro) return { erro: r.erro, campo: "chave" };
    refs.set(r.ok!.serie, r.ok!);
  }
  for (const arquivo of form.getAll("xml")) {
    if (!(arquivo instanceof File) || arquivo.size === 0) continue;
    if (arquivo.size > MAX_XML) return { erro: `O arquivo ${arquivo.name} passa de 1 MB. Envie o XML de uma única NF-e.`, campo: "xml" };
    const texto = await arquivo.text();
    const lido = lerXmlNfe(texto);
    if (lido.erro) return { erro: `${arquivo.name}: ${lido.erro}`, campo: "xml" };
    if (lido.ok!.cnpj !== cnpj) return { erro: `${arquivo.name} foi emitido pelo CNPJ ${lido.ok!.cnpj}, não por esta empresa.`, campo: "xml" };
    const r = conferirChaveNfe(lido.ok!.chave, cnpj);
    if (r.erro) return { erro: `${arquivo.name}: ${r.erro}`, campo: "xml" };
    refs.set(r.ok!.serie, { ...r.ok!, xml: texto, lido: lido.ok });
  }
  const lista = [...refs.values()];
  if (lista.some((s) => s.cuf !== lista[0].cuf)) return { erro: "As notas são de estados diferentes. Confira o CNPJ e as chaves.", campo: "chave" };
  return { refs: lista };
}

/**
 * Liga a captura de NF-e emitidas de uma empresa (ou acrescenta séries numa que já está). Só gestor ou administrador.
 * Sem nota de referência a empresa entra, mas fica em "Falta nota de referência" até receber uma por série.
 */
export async function salvarEmitidas(_: EstadoEmitidas, form: FormData): Promise<EstadoEmitidas> {
  const { supabase, user, perfil, admin } = await contexto();
  if (!admin && perfil.papel !== "gestor") return { erro: "Só o gestor do escritório liga a captura de NF-e emitidas." };
  const db = clienteAdmin();

  const id = String(form.get("id") ?? "");
  let orgId: string, cnpj: string;
  let atual: { id: string; nome: string; ie: string } | null = null;
  if (id) {
    // a leitura do usuário confere o escritório da empresa
    const { data } = await supabase.from("xml_nfe_emit_monitor").select("id, org_id, cnpj, nome, ie").eq("id", id).maybeSingle();
    if (!data) return { erro: "Empresa não encontrada nas NF-e emitidas." };
    orgId = data.org_id; cnpj = data.cnpj; atual = data;
  } else {
    orgId = admin ? String(form.get("org_id") ?? "") || perfil.org_id || "" : perfil.org_id ?? "";
    if (!orgId) return { erro: "Escolha a organização.", campo: "org_id" };
    cnpj = soDigitos(String(form.get("cnpj") ?? ""));
    if (!cnpjValido(cnpj)) return { erro: "CNPJ inválido: confira os 14 dígitos.", campo: "cnpj" };
    const { data } = await db.from("xml_nfe_emit_monitor").select("id, nome, ie").eq("org_id", orgId).eq("cnpj", cnpj).maybeSingle();
    atual = data;
  }

  const lidas = await lerReferencias(form, cnpj);
  if (lidas.erro) return { erro: lidas.erro, campo: lidas.campo };
  const refs = lidas.refs!;
  if (id && !refs.length) return { erro: "Informe a chave de uma NF-e emitida ou envie o XML dela.", campo: "chave" };

  const doXml = refs.find((r) => r.lido)?.lido;
  let nome = atual?.nome ?? "";
  let codigo: string | undefined;
  if (!atual) {
    const cadastro = (await empresasComCnpj(supabase, orgId)).find((e) => e.cnpj === cnpj);
    nome = cadastro?.nome || doXml?.nome || `CNPJ ${cnpj}`;
    codigo = cadastro?.codigo ?? "";
  }
  const cuf = refs[0]?.cuf;
  const { data: salvo, error } = await db.from("xml_nfe_emit_monitor").upsert({
    org_id: orgId, cnpj, nome, ...(codigo !== undefined ? { codigo } : {}), ...(cuf ? { uf: UF_NFE_EMITIDAS[cuf], cuf } : {}),
    ...(doXml?.ie ? { ie: doXml.ie } : {}), ativo: true, status: "fila", mensagem: "",
    ...(id ? {} : { baixar_xml: form.get("baixar_xml") === "on" }),
    proxima_consulta: new Date().toISOString(), ...(atual ? {} : { adicionado_por: user.id }),
  }, { onConflict: "org_id,cnpj" }).select("id").single();
  if (error || !salvo) return { erro: `Não consegui salvar: ${error?.message ?? "sem resposta do banco"}` };

  if (refs.length) {
    const { error: erroSeries } = await db.from("xml_nfe_emit_series").upsert(
      refs.map((s) => ({ monitor_id: salvo.id, serie: s.serie, chave_referencia: s.chave, ativa: true, atualizado_em: new Date().toISOString() })),
      { onConflict: "monitor_id,serie" },
    );
    if (erroSeries) return { erro: `A empresa foi salva, mas as séries não: ${erroSeries.message}` };
    // o XML enviado já é uma nota autorizada da empresa: entra na listagem e o robô só salva na pasta
    const comXml = refs.filter((r) => r.lido && r.xml);
    if (comXml.length) {
      const { error: erroNotas } = await db.from("xml_nfe_emit_notas").upsert(comXml.map((r) => ({
        org_id: orgId, chave: r.chave, cnpj, serie: r.serie, numero: r.numero, emissao: r.lido!.emissao || null,
        valor: r.lido!.valor, situacao: "autorizada", protocolo: r.lido!.protocolo, autorizacao: r.lido!.autorizacao || null,
        destinatario_doc: r.lido!.destinatarioDoc, destinatario_nome: r.lido!.destinatarioNome.slice(0, 120),
        natureza: r.lido!.natureza.slice(0, 120), xml: r.xml,
      })), { onConflict: "org_id,chave", ignoreDuplicates: true });
      if (erroNotas) return { erro: `As séries foram salvas, mas o XML não entrou na listagem: ${erroNotas.message}` };
      // a nota que o robô já tinha achado, ainda sem arquivo, também recebe o XML enviado
      for (const r of comXml) {
        const { error: erroXml } = await db.from("xml_nfe_emit_notas").update({
          xml: r.xml, valor: r.lido!.valor, ...(r.lido!.emissao ? { emissao: r.lido!.emissao, emissao_estimada: false } : {}),
          destinatario_doc: r.lido!.destinatarioDoc, destinatario_nome: r.lido!.destinatarioNome.slice(0, 120),
          natureza: r.lido!.natureza.slice(0, 120),
        }).eq("org_id", orgId).eq("chave", r.chave).eq("arquivos", false).is("xml", null);
        if (erroXml) return { erro: `As séries foram salvas, mas o XML não entrou na listagem: ${erroXml.message}` };
      }
    }
  }
  revalidar(salvo.id);
  const series = refs.map((s) => Number(s.serie)).join(", ");
  if (!refs.length) return { ok: `${nome} entrou nas NF-e emitidas. Falta a nota de referência de cada série para a busca começar.` };
  return { ok: `${nome}: ${refs.length === 1 ? "série" : "séries"} ${series} ${atual ? "salva" + (refs.length > 1 ? "s" : "") : "ligada" + (refs.length > 1 ? "s" : "")}. `
    + "A busca começa assim que o robô pegar a fila." };
}

/** Liga ou desliga a captura de uma série (o histórico da série continua). */
export async function alternarSerie(form: FormData) {
  const { supabase, perfil, admin } = await contexto();
  if (!admin && perfil.papel !== "gestor") return;
  const id = String(form.get("id") ?? "");
  const serie = soDigitos(String(form.get("serie") ?? "")).padStart(3, "0").slice(-3);
  const { data } = await supabase.from("xml_nfe_emit_monitor").select("id").eq("id", id).maybeSingle();
  if (!data) return;
  await clienteAdmin().from("xml_nfe_emit_series").update({ ativa: form.get("ativa") === "1", atualizado_em: new Date().toISOString() })
    .eq("monitor_id", id).eq("serie", serie);
  revalidar(id);
}

export async function consultarAgoraEmitidas(form: FormData) {
  const { supabase } = await contexto();
  const id = String(form.get("id") ?? "");
  await supabase.rpc("xml_nfe_emit_consultar_agora", { p_id: id });
  revalidar(id);
}

export async function reconsultarEmitidas(form: FormData) {
  const { supabase } = await contexto();
  const id = String(form.get("id") ?? "");
  await supabase.rpc("xml_nfe_emit_pedir_reconsulta", { p_id: id });
  revalidar(id);
}

/** Desliga a captura da empresa (só gestor ou administrador). As notas já encontradas continuam no histórico. */
export async function removerEmitidas(form: FormData) {
  const { perfil, admin } = await contexto();
  if (!admin && perfil.papel !== "gestor") return;
  const id = String(form.get("id") ?? "");
  const consulta = clienteAdmin().from("xml_nfe_emit_monitor").delete().eq("id", id);
  await (admin ? consulta : consulta.eq("org_id", perfil.org_id ?? ""));
  revalidar();
}
