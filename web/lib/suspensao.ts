/** PO-78-28: situação do escritório na tela da equipe ("ou suspende tudo ou não suspende nada"). */
export type EstadoEscritorio = { ativo: boolean; suspensao_efetiva_em?: string | null };

export function situacaoEscritorio(e: EstadoEscritorio): { rotulo: string; texto: string } {
  if (e.ativo) return { rotulo: "Ativo", texto: "Acesso liberado." };
  if (!e.suspensao_efetiva_em) {
    return {
      rotulo: "Suspensão em processamento",
      texto: "Suspensão em processamento: ninguém deste escritório consegue entrar e nenhum trabalho novo começa. "
        + "O envio ao Drive que já estava em andamento termina, e o robô confirma a suspensão. "
        + "Se o robô estiver desligado, a confirmação só aparece quando ele voltar.",
    };
  }
  return {
    rotulo: "Suspenso",
    texto: "Suspenso: ninguém deste escritório consegue entrar e nada novo vai ao Drive dele. "
      + "Os arquivos ficam guardados e seguem para o Drive se o escritório for liberado.",
  };
}

/** Pedido explícito do formulário: suspender ou liberar. Repetir o envio não desfaz o pedido (não alterna). */
export function ativoPedido(acao: unknown): boolean | null {
  if (acao === "suspender") return false;
  if (acao === "liberar") return true;
  return null;
}

export const CONFIRMAR_SUSPENSAO =
  "Ninguém do escritório consegue entrar e nada novo vai ao Drive dele. O envio que já estiver em andamento termina; "
  + "enquanto isso o escritório aparece como “Suspensão em processamento”. Os arquivos ficam guardados e seguem para "
  + "o Drive se o escritório for liberado. Se você voltar, nada muda e todos os trabalhos continuam.";

export const FALHA_ALTERAR_ESCRITORIO =
  "Não consegui alterar a situação do escritório. Confira abaixo como ele está e tente de novo.";

/** A cópia ao Drive só roda com a lista de suspensos em dia (o robô a refaz a cada 30 s). Robô antigo não informa. */
export const COPIA_PARADA_MINUTOS = 30;
export function copiaDriveParadaDesde(info: unknown, agora: number): string | null {
  const desde = (info as { lista_drive_em?: unknown } | null)?.lista_drive_em;
  if (typeof desde !== "string" || Number.isNaN(Date.parse(desde))) return null;
  return agora - Date.parse(desde) > COPIA_PARADA_MINUTOS * 60_000 ? desde : null;
}
