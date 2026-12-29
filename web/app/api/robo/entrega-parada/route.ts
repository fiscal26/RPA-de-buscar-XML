import { NextResponse, type NextRequest } from "next/server";
import { avisarEntregaParada } from "@/lib/entrega-emails";
import { chaveDoRobo } from "@/lib/robo-chave";

export const dynamic = "force-dynamic";
export const maxDuration = 60;

// Chamado pelo robô a cada 10 minutos. Quem decide se há o que avisar é o banco.
export async function POST(request: NextRequest) {
  if (!chaveDoRobo(request.headers.get("x-robo-chave"))) return NextResponse.json({ erro: "não autorizado" }, { status: 401 });
  return NextResponse.json(await avisarEntregaParada());
}
