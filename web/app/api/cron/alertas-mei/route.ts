import { timingSafeEqual } from "node:crypto";
import { NextResponse, type NextRequest } from "next/server";
import { avisarSuportePdf } from "@/lib/alertas-pdf";
import { verificarAlertasMei } from "@/lib/alertas-mei";

export const dynamic = "force-dynamic";
export const maxDuration = 60;

// Chamado todo dia pela Vercel (vercel.json > crons), com o CRON_SECRET no cabeçalho Authorization.
export async function GET(request: NextRequest) {
  const segredo = process.env.CRON_SECRET;
  const recebido = Buffer.from(request.headers.get("authorization") ?? "");
  const esperado = Buffer.from(`Bearer ${segredo ?? ""}`);
  // comparação em tempo constante: não dá para descobrir o segredo pelo tempo de resposta
  if (!segredo || recebido.length !== esperado.length || !timingSafeEqual(recebido, esperado)) {
    return NextResponse.json({ erro: "não autorizado" }, { status: 401 });
  }
  const [resumo, pdf] = await Promise.all([
    verificarAlertasMei(),
    avisarSuportePdf().catch(() => ({ erro: "Falha ao processar avisos de PDF." })),
  ]);
  if (pdf.erro) console.error(pdf.erro);
  return NextResponse.json({ ...resumo, pdf, erros: resumo.erros.slice(0, 20) });
}
