import { notFound } from "next/navigation";
import { contexto } from "@/lib/sessao";
import { clienteAdmin } from "@/lib/supabase/admin";
import { carregarEmpresaEmitidas } from "@/lib/nfe-emitidas-dados";

// XML autorizado (nfeProc) de uma NF-e emitida pela empresa.
export async function GET(pedido: Request, { params }: { params: Promise<{ id: string }> }) {
  const { supabase } = await contexto();
  const empresa = await carregarEmpresaEmitidas(supabase, (await params).id); // a leitura do usuário confere o escritório
  if (!empresa) notFound();
  const chave = (new URL(pedido.url).searchParams.get("chave") ?? "").replace(/\D/g, "");
  if (chave.length !== 44) notFound();
  const { data } = await clienteAdmin().from("xml_nfe_emit_notas").select("xml")
    .eq("org_id", empresa.org_id).eq("cnpj", empresa.cnpj).eq("chave", chave).maybeSingle();
  if (!data?.xml) notFound();
  return new Response(data.xml, {
    headers: { "Content-Type": "application/xml; charset=utf-8", "Content-Disposition": `attachment; filename="${chave}.xml"`,
      "Cache-Control": "private, no-store" },
  });
}
