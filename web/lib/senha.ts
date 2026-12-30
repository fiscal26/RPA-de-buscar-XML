/** O motivo de o Supabase recusar uma senha, em português: o texto dele é técnico e em inglês. */
export function falhaDaSenha(erro: { name?: string; code?: string; message: string }): string {
  if (erro.code === "same_password") return "A senha nova precisa ser diferente da atual.";
  if (erro.code === "weak_password") return "Essa senha é fácil de descobrir. Use uma mais longa, com letras e números.";
  if (erro.name === "AuthSessionMissingError" || erro.code === "session_not_found" || erro.code === "session_expired") {
    return "O link expirou. Volte ao login e use \"Esqueci minha senha\" para receber outro.";
  }
  console.error("senha:", erro.code ?? erro.name, erro.message);
  return "Não consegui salvar a senha agora. Tente de novo em alguns minutos.";
}
