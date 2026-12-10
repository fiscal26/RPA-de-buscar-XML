"use server";

import { criarCliente } from "@/lib/supabase/server";
import { clienteAdmin } from "@/lib/supabase/admin";
import { emailConfigurado, enderecoRecuperacao, enviarEmail, linkCriarSenha } from "@/lib/email";
import { dentroDoLimite, registrarTentativa } from "@/lib/freio";

export type EstadoEsqueci = { ok?: string; erro?: string } | undefined;

const LIMITE = "Você atingiu o limite de pedidos de link por enquanto. Confira a caixa de spam e aguarde 15 minutos. Se o link não chegou, entre em contato com o administrador do portal.";

/** Envia o link de redefinição. A resposta é a mesma exista ou não o e-mail (não revela quem tem acesso). */
export async function pedirLink(_: EstadoEsqueci, form: FormData): Promise<EstadoEsqueci> {
  const email = String(form.get("email") ?? "").trim().toLowerCase().slice(0, 254);
  if (!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email)) return { erro: "Informe um e-mail válido." };
  const resposta = { ok: `Se ${email} tiver acesso ao portal, chegará em instantes um link para criar a senha nova.` };
  const destino = enderecoRecuperacao();
  if (!destino) return { erro: "A redefinição de senha está indisponível. Fale com o suporte da LotiVisse." };
  // freio: no máximo 2 links por e-mail a cada 15 minutos. O limite conta qualquer e-mail digitado, antes de
  // consultar se há acesso, então esta mensagem é a mesma exista ou não a conta e não revela quem tem acesso.
  if (!(await dentroDoLimite("senha", email))) return { erro: LIMITE };
  await registrarTentativa("senha", email);

  const respostaFinal = emailConfigurado() ? resposta : { ok: `${resposta.ok} Abra o link neste mesmo navegador.` };
  try {
    if (!emailConfigurado()) {  // sem a Brevo: o e-mail padrão do Supabase (abre só no mesmo navegador)
      const supabase = await criarCliente();
      const envio = await supabase.auth.resetPasswordForEmail(email, { redirectTo: destino.href });
      if (envio?.error) console.error("esqueci-senha: envio nativo não confirmado.");
      return respostaFinal;
    }
    // só quem tem perfil ativo recebe; para os outros, a mesma resposta
    const { data: perfil } = await clienteAdmin().from("perfis").select("nome, ativo").eq("email", email).maybeSingle();
    if (!perfil?.ativo) return resposta;
    const link = await linkCriarSenha(email);
    if (!link) return resposta;
    const falha = await enviarEmail({
      para: { email, nome: perfil.nome }, assunto: "Crie sua senha nova na LotiVisse", titulo: "Senha nova",
      paragrafos: [`Olá, ${(perfil.nome || "").split(" ")[0] || "tudo bem"}.`,
        "Recebemos um pedido para trocar a senha do seu acesso. Use o botão abaixo; o link vale uma vez só e expira em breve.",
        "Se não foi você, ignore este e-mail: a senha atual continua valendo."],
      botao: { texto: "Criar senha nova", url: link },
    });
    if (falha) console.error("esqueci-senha:", falha);
  } catch {
    console.error("esqueci-senha: serviço de recuperação indisponível.");
  }
  return respostaFinal;
}
