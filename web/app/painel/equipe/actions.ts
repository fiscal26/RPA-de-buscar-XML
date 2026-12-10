"use server";

import { revalidatePath } from "next/cache";
import { contexto } from "@/lib/sessao";
import { clienteAdmin } from "@/lib/supabase/admin";
import { corrigirNome } from "@/lib/nomes";
import { consultarLimite, registrarTentativa } from "@/lib/freio";
import { enderecoRecuperacao, enderecoSite, enviarEmail, linkCriarSenha, problemaEnvio } from "@/lib/email";

export type EstadoEquipe = { ok?: string; aviso?: string; erro?: string } | undefined;

const EMAIL = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;

function campos(form: FormData) {
  return {
    nome: corrigirNome(String(form.get("nome") ?? ""), 80),
    email: String(form.get("email") ?? "").trim().toLowerCase(),
    senha: String(form.get("senha") ?? ""),
  };
}

function conferir({ nome, email, senha }: ReturnType<typeof campos>): string | null {
  if (!nome) return "Informe o nome.";
  if (!EMAIL.test(email)) return "Informe um e-mail válido.";
  if (senha && senha.length < 8) return "A senha provisória precisa de pelo menos 8 caracteres.";
  if (!senha) {
    const problema = conferirConvite();
    if (problema) return `${problema} Defina uma senha provisória ou corrija a configuração antes de cadastrar.`;
  }
  return null;
}

function conferirConvite(): string | null {
  if (!enderecoRecuperacao()) return "O convite está indisponível: configure a origem HTTPS do portal (NEXT_PUBLIC_SITE_URL).";
  return problemaEnvio();
}

/** Cria o login (já confirmado) e o perfil. Se o perfil falhar, o login é desfeito. */
async function criarAcesso(dados: ReturnType<typeof campos>, orgId: string, papel: "gestor" | "usuario"): Promise<string | null> {
  const db = clienteAdmin();
  // sem senha provisória, a pessoa cria a própria senha pelo link do e-mail de boas-vindas
  const senha = dados.senha || Array.from(crypto.getRandomValues(new Uint8Array(24)), (b) => b.toString(36)).join("");
  const { data, error } = await db.auth.admin.createUser({ email: dados.email, password: senha, email_confirm: true });
  if (error || !data.user) {
    return /already|registered|exists/i.test(error?.message ?? "")
      ? `Já existe um acesso com o e-mail ${dados.email}.`
      : `Não consegui criar o acesso: ${error?.message ?? "erro desconhecido"}.`;
  }
  const { error: erroPerfil } = await db.from("perfis")
    .insert({ id: data.user.id, org_id: orgId, nome: dados.nome, email: dados.email, papel, ativo: true });
  if (erroPerfil) {
    await db.auth.admin.deleteUser(data.user.id);
    return `Não consegui salvar o perfil: ${erroPerfil.message}.`;
  }
  return null;
}

/** Resultado do envio separado do cadastro: falha de convite não desfaz um acesso persistido. */
async function boasVindas(dados: ReturnType<typeof campos>, escritorio: string, gestor: boolean): Promise<NonNullable<EstadoEquipe>> {
  const acesso = dados.senha
    ? `${dados.nome} já pode entrar com ${dados.email} e a senha provisória. Passe a senha por outro meio.`
    : `Cadastro de ${dados.nome} salvo. Se a pessoa ainda não tem senha, precisa concluir a ativação.`;
  const retomar = gestor
    ? 'Na lista da equipe, use "Reenviar convite" para tentar novamente ou "Senha" para definir uma senha provisória.'
    : 'Na lista da equipe, use "Senha" para definir uma senha provisória, ou peça que a pessoa use "Esqueci minha senha" na tela de entrada.';
  const problema = conferirConvite();
  if (problema) return { aviso: `${acesso} Convite não enviado. ${problema} ${retomar}` };
  // Não expor erros brutos do gerador de tokens nem transformar uma falha de envio em falha de cadastro.
  let falha: string | null;
  try {
    const link = await linkCriarSenha(dados.email);
    falha = link ? await enviarEmail({
      para: { email: dados.email, nome: dados.nome }, assunto: "Seu acesso à LotiVisse", titulo: "Seu acesso foi criado",
      paragrafos: [`Olá, ${dados.nome.split(" ")[0]}.`,
        `Você agora tem acesso ao portal da LotiVisse${escritorio ? ` pelo escritório ${escritorio}` : ""}. Para começar, crie a sua senha pelo botão abaixo.`,
        `Depois, entre sempre por ${await enderecoSite()}/login com o e-mail ${dados.email}. Se o link expirar, use "Esqueci minha senha" na tela de login.`],
      botao: { texto: "Criar minha senha", url: link },
    }) : "Não foi possível gerar o link de criação da senha.";
  } catch {
    falha = "O serviço de convite está indisponível no momento.";
  }
  return falha
    ? { aviso: `${acesso} O envio do convite não foi confirmado. ${falha} ${retomar}` }
    : { ok: `Convite enviado para ${dados.email}. Para criar a senha, a pessoa deve abrir o link.${dados.senha ? ` ${acesso}` : ""}` };
}

/** Admin: novo escritório e o gestor dele. */
export async function criarEscritorio(_: EstadoEquipe, form: FormData): Promise<EstadoEquipe> {
  const { admin } = await contexto();
  if (!admin) return { erro: "Só o administrador cria escritórios." };
  const escritorio = corrigirNome(String(form.get("escritorio") ?? ""), 120);
  const documento = String(form.get("documento") ?? "").replace(/\D/g, "").slice(0, 14);
  const gestor = campos(form);
  if (!escritorio) return { erro: "Informe o nome do escritório." };
  const problema = conferir(gestor);
  if (problema) return { erro: problema };
  const db = clienteAdmin();
  const { data: org, error } = await db.from("organizacoes").insert({ nome: escritorio, documento }).select("id").single();
  if (error || !org) return { erro: `Não consegui criar o escritório: ${error?.message}.` };
  const falha = await criarAcesso(gestor, org.id, "gestor");
  if (falha) {
    await db.from("organizacoes").delete().eq("id", org.id);
    return { erro: falha };
  }
  revalidatePath("/painel/equipe");
  const convite = await boasVindas(gestor, escritorio, false);
  return convite.aviso
    ? { aviso: `Escritório ${escritorio} criado. ${convite.aviso}` }
    : { ok: `Escritório ${escritorio} criado. ${convite.ok}` };
}

/** Admin: pessoa em qualquer escritório (gestor ou colaborador). Gestor: colaborador do próprio escritório. */
export async function criarPessoa(_: EstadoEquipe, form: FormData): Promise<EstadoEquipe> {
  const { perfil, admin } = await contexto();
  if (!admin && perfil.papel !== "gestor") return { erro: "Só o gestor do escritório cadastra a equipe." };
  const orgId = admin ? String(form.get("org_id") ?? "") : perfil.org_id;
  const papel = admin && form.get("papel") === "gestor" ? "gestor" : "usuario";
  if (!orgId) return { erro: "Escolha o escritório." };
  const dados = campos(form);
  const problema = conferir(dados);
  if (problema) return { erro: problema };
  const falha = await criarAcesso(dados, orgId, papel);
  if (falha) return { erro: falha };
  revalidatePath("/painel/equipe");
  const { data: org } = await clienteAdmin().from("organizacoes").select("nome").eq("id", orgId).maybeSingle();
  return boasVindas(dados, org?.nome ?? "", !admin);
}

type Alvo = { id: string; org_id: string | null; papel: string; ativo: boolean; nome: string; email: string };
type Consulta = { alvo: Alvo; escritorio: string } | { negado: true } | { indisponivel: true };

/**
 * Quem pede pode mexer nessa pessoa? Admin: qualquer uma; gestor: só os colaboradores do escritório.
 * Com `soGestor`, só o gestor passa (o administrador não). Separa "não pode" (ou não existe) de
 * "não consegui consultar", que não prova nada sobre a permissão. O escritório vem do contexto da sessão,
 * que já encerra o acesso de escritório suspenso.
 */
async function consultarAlvo(id: string, soGestor = false): Promise<Consulta> {
  const { perfil, admin, org } = await contexto();
  const podePedir = soGestor ? perfil.papel === "gestor" : admin || perfil.papel === "gestor";
  if (!podePedir || !id || id === perfil.id) return { negado: true };  // ninguém desativa nem troca a própria senha por aqui
  const { data: alvo, error } = await clienteAdmin().from("perfis").select("id, org_id, papel, ativo, nome, email").eq("id", id).maybeSingle<Alvo>();
  if (error) {
    console.error("equipe: leitura do cadastro indisponível.");
    return { indisponivel: true };
  }
  if (!alvo) return { negado: true };
  if (admin || (alvo.org_id === perfil.org_id && alvo.papel === "usuario")) return { alvo, escritorio: org?.nome ?? "" };
  return { negado: true };
}

async function alvoPermitido(id: string) {
  const consulta = await consultarAlvo(id);
  return "alvo" in consulta ? consulta.alvo : null;
}

const SEM_CONSULTA = "Não consegui consultar o cadastro agora e nada foi enviado. Tente de novo em instantes.";
const SEM_CONTROLE = 'Não consegui conferir o limite de envios agora e nada foi enviado. Tente de novo em instantes ou defina uma senha provisória em "Senha".';

/**
 * Gestor reenvia o convite de um colaborador do próprio escritório que ainda não entrou no portal
 * (por exemplo, o link venceu). Não recria usuário nem altera a senha. Quem já entrou troca a senha
 * em "Senha" ou pelo "Esqueci minha senha".
 */
export async function reenviarConvite(_: EstadoEquipe, form: FormData): Promise<EstadoEquipe> {
  const consulta = await consultarAlvo(String(form.get("id") ?? ""), true);
  if ("indisponivel" in consulta) return { erro: SEM_CONSULTA };
  if ("negado" in consulta) return { erro: "Você não pode reenviar o convite dessa pessoa." };
  const { alvo, escritorio } = consulta;
  if (!alvo.ativo) return { erro: "Reative o acesso antes de reenviar o convite." };
  // "Já entrou" vem do login (auth.users.last_sign_in_at), sem estado novo no banco. Sem leitura, não afirma nada.
  const { data: conta, error: erroConta } = await clienteAdmin().auth.admin.getUserById(alvo.id);
  if (erroConta || !conta?.user) {
    console.error("equipe: leitura do acesso indisponível.");
    return { erro: SEM_CONSULTA };
  }
  if (conta.user.last_sign_in_at) return { erro: `${alvo.nome || "Essa pessoa"} já entrou no portal, então não há convite a reenviar. Para trocar a senha, use "Senha"; a própria pessoa também pode usar "Esqueci minha senha" na tela de entrada.` };
  const problema = conferirConvite();
  if (problema) return { erro: `${problema} Você também pode definir uma senha provisória em "Senha".` };
  // Controle de limite compartilhado com "esqueci minha senha". Aqui, sem prova do limite, nada é enviado.
  let limite: Awaited<ReturnType<typeof consultarLimite>> = "indisponivel";
  try {
    limite = await consultarLimite("senha", alvo.email);
  } catch {
    console.error("equipe: controle de limite indisponível.");
  }
  if (limite === "indisponivel") return { erro: SEM_CONTROLE };
  if (limite === "excedido") return { erro: 'Aguarde 15 minutos antes de reenviar. Se precisar liberar a entrada agora, defina uma senha provisória em "Senha".' };
  const registrada = await registrarTentativa("senha", alvo.email).catch(() => false);
  if (!registrada) return { erro: SEM_CONTROLE };
  return boasVindas({ nome: alvo.nome, email: alvo.email, senha: "" }, escritorio, true);
}

export async function alternarAcesso(form: FormData) {
  const alvo = await alvoPermitido(String(form.get("id") ?? ""));
  if (!alvo) return;
  await clienteAdmin().from("perfis").update({ ativo: !alvo.ativo }).eq("id", alvo.id);
  revalidatePath("/painel/equipe");
}

export async function trocarSenha(_: EstadoEquipe, form: FormData): Promise<EstadoEquipe> {
  const alvo = await alvoPermitido(String(form.get("id") ?? ""));
  if (!alvo) return { erro: "Você não pode trocar a senha dessa pessoa." };
  const senha = String(form.get("senha") ?? "");
  if (senha.length < 8) return { erro: "A senha provisória precisa de pelo menos 8 caracteres." };
  const { error } = await clienteAdmin().auth.admin.updateUserById(alvo.id, { password: senha });
  if (error) return { erro: `Não consegui trocar a senha: ${error.message}.` };
  return { ok: `Senha provisória de ${alvo.nome} definida.` };
}

export async function alternarEscritorio(form: FormData) {
  const { admin } = await contexto();
  if (!admin) return;
  const id = String(form.get("id") ?? "");
  const { data: org } = await clienteAdmin().from("organizacoes").select("ativo").eq("id", id).maybeSingle();
  if (!org) return;
  await clienteAdmin().from("organizacoes").update({ ativo: !org.ativo }).eq("id", id);
  revalidatePath("/painel/equipe");
}

/** Exclui o acesso de vez (o login some e a pessoa não entra mais). Admin: qualquer pessoa; gestor: só colaboradores. */
export async function excluirPessoa(_: EstadoEquipe, form: FormData): Promise<EstadoEquipe> {
  const alvo = await alvoPermitido(String(form.get("id") ?? ""));
  if (!alvo) return { erro: "Você não pode excluir essa pessoa." };
  // apagar o login apaga o perfil junto; o que ela agendou ou lançou fica, sem o autor
  const { error } = await clienteAdmin().auth.admin.deleteUser(alvo.id);
  if (error) return { erro: `Não consegui excluir: ${error.message}.` };
  revalidatePath("/painel/equipe");
  return { ok: `${alvo.nome || "Acesso"} excluído.` };
}

/**
 * Admin: exclui o escritório inteiro — pessoas, empresas, logins do ATF, agendamentos e o Monitoramento MEI.
 * Pede o nome do escritório digitado como confirmação. Os arquivos já baixados no PC do robô não são apagados.
 */
export async function excluirEscritorio(_: EstadoEquipe, form: FormData): Promise<EstadoEquipe> {
  const { admin } = await contexto();
  if (!admin) return { erro: "Só o administrador exclui escritórios." };
  const id = String(form.get("id") ?? "");
  const db = clienteAdmin();
  const { data: org } = await db.from("organizacoes").select("id, nome").eq("id", id).maybeSingle();
  if (!org) return { erro: "Escritório não encontrado." };
  const digitado = String(form.get("confirmacao") ?? "").trim().toLocaleLowerCase("pt-BR");
  if (digitado !== org.nome.trim().toLocaleLowerCase("pt-BR")) return { erro: `Para excluir, digite o nome exato: ${org.nome}.` };

  const { data: pessoas } = await db.from("perfis").select("id").eq("org_id", id);
  for (const p of pessoas ?? []) {
    const { error } = await db.auth.admin.deleteUser(p.id);
    if (error) return { erro: `Não consegui excluir um dos acessos (${error.message}); nada mais foi apagado.` };
  }
  const { error } = await db.from("organizacoes").delete().eq("id", id);  // o resto sai em cascata
  if (error) return { erro: `Não consegui excluir o escritório: ${error.message}.` };
  revalidatePath("/painel", "layout");
  return { ok: `Escritório ${org.nome} excluído.` };
}
