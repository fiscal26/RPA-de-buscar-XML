import "server-only";
import { emailConfigurado, enderecoSite, enviarEmail } from "@/lib/email";
import { emailEntregaParada } from "@/lib/entrega-parada";
import { clienteAdmin } from "@/lib/supabase/admin";

type Aviso = { id: string; codigo: string; desde: string; empresas: number };

/** Spec 04: um e-mail aos administradores da LotiVisse por falha de entrega aberta. Sem envio aceito, a próxima chamada tenta de novo. */
export async function avisarEntregaParada(): Promise<{ enviados: number; erros: string[] }> {
  if (!emailConfigurado()) return { enviados: 0, erros: ["envio de e-mail não configurado"] };
  const db = clienteAdmin();
  const { data: pessoas, error: semPessoas } = await db.from("perfis").select("email, nome").eq("papel", "admin").eq("ativo", true);
  const destinos = (pessoas ?? []).filter((p) => p.email);
  if (semPessoas || !destinos.length) return { enviados: 0, erros: ["nenhum administrador da LotiVisse com e-mail"] };
  const { data, error } = await db.rpc("xml_entrega_emails_reservar");
  if (error) return { enviados: 0, erros: ["não foi possível conferir as entregas paradas"] };
  const site = await enderecoSite();
  const resumo = { enviados: 0, erros: [] as string[] };
  for (const aviso of (data ?? []) as Aviso[]) {
    const texto = emailEntregaParada(aviso.codigo, aviso.desde, aviso.empresas);
    const falhas = await Promise.all(destinos.map((p) => enviarEmail({
      para: { email: p.email, nome: p.nome }, ...texto, botao: { texto: "Ver no portal", url: `${site}/painel/agendamentos` },
      rodape: "Você recebe este aviso por ser administrador da LotiVisse.",
    })));
    const enviado = falhas.some((f) => f === null);
    if (enviado) resumo.enviados++;
    resumo.erros.push(...falhas.filter((f): f is string => f !== null));
    const { error: semRegistro } = await db.rpc("xml_entrega_emails_concluir", { p_id: aviso.id, p_enviado: enviado });
    if (semRegistro) resumo.erros.push("o envio não ficou registrado e pode se repetir");
  }
  return { ...resumo, erros: [...new Set(resumo.erros)].slice(0, 20) };
}
