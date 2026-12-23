import "server-only";
import { randomUUID } from "node:crypto";
import { clienteAdmin } from "@/lib/supabase/admin";
import { enviarEmail } from "@/lib/email";
import { nomeTipo } from "@/lib/xml";

type Aviso = { agendamento: string; servico: string };

/** O registro no sino independe do provedor. Falha de e-mail mantém o lote para nova tentativa. */
export async function avisarSuportePdf() {
  const db = clienteAdmin();
  const lote = randomUUID();
  const { data, error } = await db.rpc("xml_reservar_avisos_pdf", { p_lote: lote });
  if (error) return { erro: "Falha ao consultar avisos de PDF." };
  const avisos = (data ?? []) as Aviso[];
  if (!avisos.length) return { enviados: 0 };
  const email = process.env.EMAIL_SUPORTE?.trim();
  if (!email || !/^[^\s@<>,;]+@[^\s@<>,;]+\.[a-z]{2,}$/i.test(email)) {
    return { erro: "EMAIL_SUPORTE ausente ou inválido. Avisos pendentes." };
  }
  const falha = await enviarEmail({
    para: { email }, assunto: "LotiVisse • PDF danificado refeito", titulo: "PDF refeito pelo robô",
    paragrafos: [
      "O robô refez PDFs danificados. Confira os registros na central interna antes de orientar o escritório.",
      ...avisos.map(a => `${nomeTipo(a.servico)} · agendamento ${a.agendamento}`),
    ],
  });
  if (falha) return { erro: "O suporte ainda não recebeu a confirmação de envio dos avisos de PDF." };
  const { error: erroGravacao, count } = await db.from("xml_avisos_pdf_suporte")
    .update({ enviado_em: new Date().toISOString(), reservado_ate: null }, { count: "exact" })
    .eq("lote", lote).is("enviado_em", null);
  if (erroGravacao || count !== avisos.length) return { erro: "E-mail aceito. Confirmação incompleta no banco." };
  return { enviados: avisos.length };
}
