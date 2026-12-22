import type { SupabaseClient } from "@supabase/supabase-js";

/** O que fazer com o que já está rodando quando um pedido novo começa agora. */
export type EscolhaAtual = "aguardar" | "pausar" | "cancelar";
export type PedidoAtual = { id: string; competencia: string; origem: string; faltam: number };

/** Campos que as duas prévias (SEFAZ e NFS-e) levam ao navegador e trazem de volta na confirmação. */
export type PedidosDaPrevia = {
  atuais?: PedidoAtual[];
  escolha?: EscolhaAtual;
  /** Hora em que o mesmo pedido terminou: a tela pede a confirmação da pessoa. */
  concluidoEm?: string;
  novaCaptura?: boolean;
};

/** Pedidos do escritório na fila ou em coleta, sem os pausados e sem os marcados para depois. */
export async function pedidosAtuais(supabase: SupabaseClient, orgId: string, executarEm: string | null): Promise<PedidoAtual[]> {
  if (executarEm && Date.parse(executarEm) > Date.now()) return [];
  const { data, error } = await supabase.rpc("xml_pedidos_atuais", { p_org: orgId });
  if (error) console.error("xml_pedidos_atuais:", error.code, error.message); // sem a lista, vale o padrão: esperar
  return (data ?? []) as PedidoAtual[];
}

type Pedido = {
  orgId: string; usuario: string; competencia: string; competenciaFinal: string; executarEm: string;
  origem: "sefaz" | "nfse"; nome: string; empresas: { id: string | undefined; tipos: string[] }[]; certificadoId?: string | null;
};

/** Cria o pedido. Pausar ou cancelar os atuais vale junto: se o novo for recusado, nada muda neles. */
export async function criarPedido(db: SupabaseClient, p: Pedido, previa: PedidosDaPrevia):
  Promise<{ ids: string[] } | { erro: string; concluidoEm?: string }> {
  const agir = previa.escolha === "pausar" || previa.escolha === "cancelar" ? previa.escolha : null;
  const { data, error } = await db.rpc("xml_agendar_pedido", {
    p_org: p.orgId, p_criado_por: p.usuario, p_inicio: `${p.competencia}-01`, p_fim: `${p.competenciaFinal}-01`,
    p_executar: p.executarEm, p_origem: p.origem, p_nome: p.nome, p_empresas: p.empresas, p_certificado: p.certificadoId ?? null,
    p_nova_captura: previa.novaCaptura === true, p_acao: agir, p_atuais: agir ? (previa.atuais ?? []).map((a) => a.id) : null,
  });
  if (!error) return { ids: (data ?? []) as string[] };
  if (error.code === "PT409") return { erro: "", concluidoEm: error.details ?? "" };
  if (/Pedido repetido/.test(error.message)) {
    return { erro: "Parte deste pedido já está em andamento, feita há menos de 30 minutos. Cancele o pedido atual ou espere ele terminar." };
  }
  console.error("xml_agendar_pedido:", error.code, error.message);
  return { erro: "Não foi possível agendar. Confira os cadastros e tente de novo. Se continuar, fale com a LotiVisse." };
}
