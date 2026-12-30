import { competenciaBR } from "@/lib/documentos";

/** A entrega das notas do Monitor Fiscal na pasta que a Domínio importa (PO-78-42 e 45). */
export type OrigemMonitor = "nfe_recebidas" | "nfe_emitidas" | "nfce_monitor";
export const NOME_ORIGEM: Record<string, string> = { nfe_recebidas: "NF-e recebidas", nfe_emitidas: "NF-e emitidas", nfce_monitor: "NFC-e emitidas" };
export const TELA_ORIGEM: Record<string, string> = { nfe_recebidas: "/painel/monitor", nfe_emitidas: "/painel/monitor/emitidas", nfce_monitor: "/painel/monitor/nfce" };

export type PedidoEntrega = {
  id: string; competencia: string; criado_em: string; pedido_nome: string; encerrado_em: string | null; desfecho: "" | "atendido" | "parou";
  entregues: number; pendentes: number; no_atf: number; nao_voltaram: number; incompleto: boolean;
};
/** De xml_monitor_entrega. `situacao` vazia: dá para pedir. */
export type EntregaMonitor = { situacao: string; pastas: string[]; sem_pasta: string[]; pedidos: PedidoEntrega[] };

/** Por que não dá para pedir agora, e o que a tela diz para cada recusa de xml_monitor_pedir. */
export const RECUSAS_ENTREGA: Record<string, string> = {
  suspenso: "O serviço deste escritório está suspenso. Nada é entregue até a liberação.",
  pausada: "A entrega no Drive está pausada pela LotiVisse. Quando ela voltar, peça de novo o mês que faltar.",
  desligada: "A entrega do Monitor Fiscal na pasta da empresa ainda não foi ligada neste escritório.",
  sem_pasta: "A empresa ainda não tem pasta confirmada. Confirme em Empresas, Pastas no Drive.",
  ja_pedido: "Este mês já foi pedido e ainda está em andamento.",
  sem_empresa: "Esta empresa não está mais neste monitor. Atualize a página.",
  invalido: "Escolha um mês até o atual.",
};

const n = (quantas: number, uma: string, varias: string) => `${quantas.toLocaleString("pt-BR")} ${quantas === 1 ? uma : varias}`;

/** O robô encerra todo pedido em 24 horas, até o que falhou. Passou disso, ele está parado ou desatualizado. */
export const semResposta = (p: PedidoEntrega, agora: number) => !p.desfecho && agora - Date.parse(p.criado_em) > 25 * 3_600_000;

/** O que aconteceu com um pedido, em frases curtas. */
export function resultadoPedido(p: PedidoEntrega, agora: number): string[] {
  if (semResposta(p, agora)) return ["O robô não respondeu a este pedido em mais de um dia. Fale com a LotiVisse."];
  if (!p.desfecho) return ["Em andamento. O robô entrega em alguns minutos; um mês grande leva mais."];
  if (p.desfecho === "parou") return ["Interrompido, porque a entrega foi pausada ou o escritório foi suspenso. Peça de novo quando voltar."];
  return [
    p.entregues ? `${n(p.entregues, "nota entregue", "notas entregues")}.` : p.pendentes || p.no_atf || p.nao_voltaram ? "Nenhuma nota entregue." : p.incompleto ? "Nenhuma nota entregue." : "Não havia nota nova nem apagada para entregar. Se faltava DANFE ou carta de correção, já voltou.",
    ...(p.pendentes ? [`${n(p.pendentes, "nota não entrou", "notas não entraram")}. O motivo está em Pastas no Drive.`] : []),
    ...(p.no_atf ? [`${n(p.no_atf, "nota apagada veio", "notas apagadas vieram")} da coleta do ATF. Para ${p.no_atf === 1 ? "ela voltar" : "elas voltarem"}, peça a coleta de ${competenciaBR(p.competencia)}.`] : []),
    ...(p.nao_voltaram ? [`${n(p.nao_voltaram, "arquivo não pôde voltar", "arquivos não puderam voltar")}. Fale com a LotiVisse.`] : []),
    ...(p.incompleto ? ["Parte do mês não pôde ser conferida em 24 horas. Se ainda faltar algo na pasta, peça de novo."] : []),
  ];
}

export type InscricaoMonitor = { ie: string; pasta: string | null; indicada: boolean };
/** Linha de xml_monitor_pendencias_portal. Na origem "retirada", `exemplos` são pastas; nas outras, chaves. */
export type PendenciaMonitor = {
  org_id: string; escritorio: string; origem: string; cnpj: string; empresa: string; competencia: string; motivo: string;
  quantidade: number; exemplos: string[]; desde: string; inscricoes: InscricaoMonitor[];
};

type Motivo = { quem: "escritorio" | "lotivisse" | "sistema"; oQueHouve: string; oQueFazer: string; tecnico?: string };
const MOTIVOS: Record<string, Motivo> = {
  sem_pasta: { quem: "escritorio", oQueHouve: "A empresa está sem pasta confirmada.", oQueFazer: "Confirme a pasta na lista desta página." },
  sem_xml: { quem: "escritorio", oQueHouve: "Falta o XML de referência da empresa, ou o que foi enviado não serve.",
    oQueFazer: "Envie uma NFC-e recente dela em Monitor Fiscal, NFC-e, Adicionar empresa." },
  conta_nao_fechou: { quem: "escritorio", oQueHouve: "A soma dos itens não bate com o total da NFC-e.",
    oQueFazer: "Abra a nota no monitor e use Ler o PDF de novo. Se repetir, peça a coleta do ATF, se a empresa é da Paraíba, ou fale com a LotiVisse." },
  zip_perdido: { quem: "escritorio", oQueHouve: "Chegou uma versão mais completa de uma nota que está num ZIP do ATF, e o sistema não tem mais esse ZIP.",
    oQueFazer: "Peça a coleta deste mês." },
  monitor_inscricao: { quem: "lotivisse", oQueHouve: "A empresa tem mais de uma inscrição estadual, e a nota não diz de qual é ou traz uma que não está no cadastro.",
    oQueFazer: "A LotiVisse indica a pasta. Se a inscrição da nota é nova, basta cadastrá-la em Empresas." },
  sem_arquivo: { quem: "lotivisse", oQueHouve: "O sistema não conseguiu entregar.", oQueFazer: "A LotiVisse precisa conferir.", tecnico: "O monitor registrou a nota, mas o arquivo não está no servidor." },
  nao_abre: { quem: "lotivisse", oQueHouve: "O sistema não conseguiu entregar.", oQueFazer: "A LotiVisse precisa conferir.", tecnico: "O arquivo da nota não abre ou traz outra nota dentro." },
  fora_da_tabela: { quem: "lotivisse", oQueHouve: "O sistema não conseguiu entregar.", oQueFazer: "A LotiVisse precisa conferir.", tecnico: "O arquivo está no servidor há mais de 3 dias, mas o monitor não registrou a nota." },
  recusada: { quem: "sistema", oQueHouve: "A entrega falhou.", oQueFazer: "O sistema tenta de novo sozinho." },
  falhou: { quem: "sistema", oQueHouve: "A entrega falhou.", oQueFazer: "O sistema tenta de novo sozinho." },
};
const RETIRADA: Motivo = { quem: "lotivisse", oQueHouve: "Há nota cancelada que o sistema não conseguiu tirar da pasta. Confira antes de importar.", oQueFazer: "O sistema tenta de novo, e a LotiVisse acompanha." };
export const eRetirada = (p: Pick<PendenciaMonitor, "origem">) => p.origem === "retirada";
export const motivoPendencia = (p: Pick<PendenciaMonitor, "origem" | "motivo">): Motivo => (eRetirada(p) ? RETIRADA : MOTIVOS[p.motivo] ?? MOTIVOS.falhou);

/** O selo da linha: de quem é o próximo passo, para quem está olhando. */
export function vezDe(p: Pick<PendenciaMonitor, "origem" | "motivo">, admin: boolean) {
  const { quem } = motivoPendencia(p);
  if (eRetirada(p)) return { nome: "Nota cancelada na pasta", classe: "st-erro" };
  if (quem === "sistema") return { nome: "Tentando de novo", classe: "st-fila" };
  const minha = (quem === "lotivisse") === admin;
  return minha ? { nome: "Falta sua ação", classe: "st-erro" } : { nome: admin ? "Com o escritório" : "Com a LotiVisse", classe: "st-alerta" };
}

export const quantasNotas = (p: Pick<PendenciaMonitor, "origem" | "quantidade">) =>
  eRetirada(p) ? n(p.quantidade, "pasta", "pastas") : n(p.quantidade, "nota", "notas");

/** "chave inscrição" ou só a chave, como o robô grava. */
export function exemploPendencia(texto: string): { chave: string; ie: string } {
  const [chave = "", ie = ""] = texto.split(" ");
  return { chave, ie };
}

export type EmpresaPendente = { chave: string; empresa: string; cnpj: string; escritorio: string; org_id: string; linhas: PendenciaMonitor[]; inscricoes: InscricaoMonitor[] };
/** Uma ficha por empresa, da pendência mais antiga à mais nova. A cancelada que continua na pasta vem primeiro. */
export function porEmpresa(pendencias: PendenciaMonitor[]): EmpresaPendente[] {
  const grupos = new Map<string, EmpresaPendente>();
  for (const p of pendencias) {  // a retirada não traz CNPJ
    const chave = `${p.org_id}|${p.cnpj}`;
    const g = grupos.get(chave) ?? { chave, empresa: eRetirada(p) ? "Retirada de notas canceladas" : p.empresa, cnpj: p.cnpj, escritorio: p.escritorio, org_id: p.org_id, linhas: [], inscricoes: [] };
    g.linhas.push(p);
    if (p.inscricoes.length) g.inscricoes = p.inscricoes;
    grupos.set(chave, g);
  }
  return [...grupos.values()].sort((a, b) => Number(eRetirada(b.linhas[0])) - Number(eRetirada(a.linhas[0])));
}

/** As que o sino mostra: as que esperam quem está olhando. A falha que o sistema repete sozinho só depois de um dia, e só para a LotiVisse. */
export function pendenciasDoSino(pendencias: PendenciaMonitor[], admin: boolean, agora: number): PendenciaMonitor[] {
  return pendencias.filter((p) => {
    const { quem } = motivoPendencia(p);
    if (eRetirada(p)) return true;
    return quem === "sistema" ? admin && agora - Date.parse(p.desde) > 86_400_000 : (quem === "lotivisse") === admin;
  });
}

export const RECUSAS_INDICAR: Record<string, string> = {
  sem_empresa: "Esta inscrição não está mais no cadastro da empresa. Atualize a página.",
  sem_pasta: "Esta inscrição ainda não tem pasta confirmada. Confirme na lista acima e indique de novo.",
};
