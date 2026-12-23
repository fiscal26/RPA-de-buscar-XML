import { notFound } from "next/navigation";
import { contexto } from "@/lib/sessao";
import { clienteAdmin } from "@/lib/supabase/admin";
import { carregarEmpresaEmitidas } from "@/lib/nfe-emitidas-dados";
import { zipar } from "@/lib/zip";

// XML autorizados da competência (NF-e emitidas e autorizadas), para a importação no sistema contábil.
export async function GET(pedido: Request, { params }: { params: Promise<{ id: string }> }) {
  const { supabase } = await contexto();
  const empresa = await carregarEmpresaEmitidas(supabase, (await params).id);
  if (!empresa) notFound();
  const mes = new URL(pedido.url).searchParams.get("mes") ?? "";
  if (!/^\d{4}-(0[1-9]|1[0-2])$/.test(mes)) notFound();
  const [a, m] = mes.split("-").map(Number);
  const inicio = new Date(Date.UTC(a, m - 1, 1, 3)).toISOString();
  const fim = new Date(Date.UTC(a, m, 1, 3)).toISOString();
  const arquivos: { nome: string; conteudo: string }[] = [];
  for (;;) {
    const { data, error } = await clienteAdmin().from("xml_nfe_emit_notas").select("chave, xml")
      .eq("org_id", empresa.org_id).eq("cnpj", empresa.cnpj).eq("situacao", "autorizada").eq("xml_pronto", true)
      .gte("emissao", inicio).lt("emissao", fim).order("serie").order("numero").range(arquivos.length, arquivos.length + 199);
    if (error) throw new Error(`Pacote NF-e emitidas: ${error.message}`);
    for (const n of data ?? []) if (n.xml) arquivos.push({ nome: `${n.chave}.xml`, conteudo: n.xml });
    if (!data || data.length < 200) break;
  }
  if (!arquivos.length) notFound();
  const zip = zipar(arquivos);
  return new Response(new Blob([zip as BlobPart], { type: "application/zip" }), {
    headers: { "Content-Disposition": `attachment; filename="NF-e emitidas ${mes}.zip"`, "Cache-Control": "private, no-store" },
  });
}
