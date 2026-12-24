/** PO-78-28: situação do escritório na tela da equipe ("ou suspende tudo ou não suspende nada"). */
export type EstadoEscritorio = { ativo: boolean; suspensao_efetiva_em?: string | null };

export function situacaoEscritorio(e: EstadoEscritorio): { rotulo: string; classe: string; texto: string } {
  if (e.ativo) return { rotulo: "Ativo", classe: "st-ok", texto: "" };
  if (!e.suspensao_efetiva_em) {
    return {
      rotulo: "Suspensão em processamento", classe: "st-alerta",
      texto: "O acesso está bloqueado e as coletas pararam. O robô confirma a suspensão quando "
        + "terminar o envio ao Drive que já estava em andamento. Se ele estiver desligado, a confirmação espera ele voltar.",
    };
  }
  return {
    rotulo: "Suspenso", classe: "st-neutro",
    texto: "Ninguém deste escritório consegue entrar e nada novo vai ao Drive dele. Quando ele for liberado, o que já foi "
      + "coletado segue para o Drive. As coletas que não terminaram não voltam: é preciso um novo pedido.",
  };
}

/** Pedido explícito do formulário: suspender ou liberar. Repetir o envio não desfaz o pedido (não alterna). */
export function ativoPedido(acao: unknown): boolean | null {
  if (acao === "suspender") return false;
  if (acao === "liberar") return true;
  return null;
}

export const CONFIRMAR_SUSPENSAO =
  "Ninguém do escritório poderá entrar. As coletas que não terminaram serão canceladas, inclusive as da fila, e não voltam "
  + "quando ele for liberado: será preciso um novo pedido. O que já foi coletado fica guardado e vai para o Drive na "
  + "liberação. Se mantiver o escritório ativo, todos os trabalhos continuam.";

/** O que o banco grava na tarefa que a suspensão cancelou (20261224190000). */
export const CANCELADA_PELA_SUSPENSAO = "Coleta cancelada porque o escritório foi suspenso. Para continuar, faça um novo pedido.";

export const FALHA_ALTERAR_ESCRITORIO =
  "Não foi possível confirmar a alteração. Confira a situação deste escritório antes de tentar de novo.";

/** A cópia ao Drive só roda com a lista de suspensos em dia. O robô informa a hora dela e desde quando a rotina de
 *  envio não consulta o banco (PO-78-30). Robô antigo, ou sem Drive instalado, não informa: nenhum aviso. */
export const COPIA_PARADA_MINUTOS = 30;
function haMuito(info: unknown, campo: string, agora: number): string | null {
  const desde = (info as Record<string, unknown> | null)?.[campo];
  if (typeof desde !== "string" || Number.isNaN(Date.parse(desde))) return null;
  return agora - Date.parse(desde) > COPIA_PARADA_MINUTOS * 60_000 ? desde : null;
}
export const copiaDriveParadaDesde = (info: unknown, agora: number) => haMuito(info, "lista_drive_em", agora);
export const consultaDriveFalhaDesde = (info: unknown, agora: number) => haMuito(info, "consulta_drive_falha_desde", agora);
