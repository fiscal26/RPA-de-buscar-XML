import { notFound } from "next/navigation";
import { contexto } from "@/lib/sessao";
import { clienteAdmin } from "@/lib/supabase/admin";
import { carregarEmpresaNfce } from "@/lib/nfce-dados";

// XML de importação de uma NFC-e (nfeProc sem assinatura, montado com os dados da consulta à SEFAZ).
export async function GET(pedido: Request, { params }: { params: Promise<{ id: string }> }) {
  const { supabase } = await contexto();
  const empresa = await carregarEmpresaNfce(supabase, (await params).id); // a leitura do usuário confere o escritório
  if (!empresa) notFound();
  const chave = (new URL(pedido.url).searchParams.get("chave") ?? "").replace(/\D/g, "");
  if (chave.length !== 44) notFound();
  const { data } = await clienteAdmin().from("xml_nfce_notas").select("xml_importacao")
    .eq("org_id", empresa.org_id).eq("cnpj", empresa.cnpj).eq("chave", chave).maybeSingle();
  if (!data?.xml_importacao) notFound();
  return new Response(data.xml_importacao, {
    headers: { "Content-Type": "application/xml; charset=utf-8", "Content-Disposition": `attachment; filename="${chave}-nfce.xml"`,
      "Cache-Control": "private, no-store" },
  });
}
