import { notFound } from "next/navigation";
import { contexto } from "@/lib/sessao";
import { clienteAdmin } from "@/lib/supabase/admin";
import { carregarEmpresaNfce } from "@/lib/nfce-dados";
import { zipar } from "@/lib/zip";

// Pacote da competência para o sistema contábil: um XML de importação por NFC-e autorizada cujas contas fecharam.
export async function GET(pedido: Request, { params }: { params: Promise<{ id: string }> }) {
  const { supabase } = await contexto();
  const empresa = await carregarEmpresaNfce(supabase, (await params).id); // a leitura do usuário confere o escritório
  if (!empresa) notFound();
  const mes = new URL(pedido.url).searchParams.get("mes") ?? "";
  if (!/^\d{4}-(0[1-9]|1[0-2])$/.test(mes)) notFound();
  const [a, m] = mes.split("-").map(Number);
  const inicio = new Date(Date.UTC(a, m - 1, 1, 3)).toISOString();
  const fim = new Date(Date.UTC(a, m, 1, 3)).toISOString();
  const arquivos: { nome: string; conteudo: string }[] = [];
  for (;;) {
    const { data, error } = await clienteAdmin().from("xml_nfce_notas").select("chave, numero, xml_importacao")
      .eq("org_id", empresa.org_id).eq("cnpj", empresa.cnpj).eq("situacao", "autorizada").eq("xml_pronto", true)
      .gte("emissao", inicio).lt("emissao", fim).order("serie").order("numero").range(arquivos.length, arquivos.length + 499);
    if (error) throw new Error(`Pacote NFC-e: ${error.message}`);
    for (const n of data ?? []) if (n.xml_importacao) arquivos.push({ nome: `${n.chave}-nfce.xml`, conteudo: n.xml_importacao });
    if (!data || data.length < 500) break;
  }
  if (!arquivos.length) notFound();
  const zip = zipar(arquivos);
  return new Response(new Blob([zip as BlobPart], { type: "application/zip" }), {
    headers: { "Content-Disposition": `attachment; filename="NFC-e ${mes} importacao.zip"`, "Cache-Control": "private, no-store" },
  });
}
