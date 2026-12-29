import type { Notificacao } from "@/lib/notificacoes";
import { dataHoraBR } from "@/lib/documentos";

/** Spec 04: a entrega que está parada, com o motivo e o início que o robô gravou na tarefa. */
export type EntregaParada = {
  org_id: string; agendamento_id: string; ie: string; nome: string; entrega_falha: string; entrega_falha_desde: string;
  organizacoes: { nome: string; ativo: boolean } | null;
};
export const COLUNAS_ENTREGA_PARADA = "org_id, agendamento_id, ie, nome, entrega_falha, entrega_falha_desde, organizacoes(nome, ativo)";
/** Entrega sem motivo e sem notícia do robô há tanto tempo: só a LotiVisse descobre o que houve. */
export const SEM_NOTICIA_HORAS = 24;
export const COLUNAS_SEM_NOTICIA = "org_id, agendamento_id, ie, nome, entrega_vista_em, organizacoes(nome, ativo)";
export const semNoticia = (t: Omit<EntregaParada, "entrega_falha" | "entrega_falha_desde"> & { entrega_vista_em: string }): EntregaParada =>
  ({ ...t, entrega_falha: "sem_noticia", entrega_falha_desde: t.entrega_vista_em });

/** Só quem usa a pasta resolve. */
const DO_ESCRITORIO: Record<string, string> = {
  conflito: "O Drive já tem um arquivo com o mesmo nome e outro conteúdo. Mova ou renomeie o que está lá, e o novo segue sozinho.",
  arquivo_perdido: "Um arquivo coletado se perdeu antes do envio. Peça esta competência de novo.",
};
/** Param a entrega de todos: só a LotiVisse resolve. */
const DA_INSTALACAO: Record<string, { titulo: string; oQueFazer: string }> = {
  sem_destino: { titulo: "Falta configurar a pasta do Google Drive", oQueFazer: "Configure a pasta no servidor." },
  sem_espaco: { titulo: "Google Drive sem espaço", oQueFazer: "Libere espaço na conta que recebe os arquivos. Se ainda sobra espaço, ela chegou ao limite de itens e é preciso apagar arquivos." },
  sem_autorizacao: { titulo: "Google Drive recusou o acesso", oQueFazer: "Refaça no servidor a conexão com o Google Drive e confira a permissão da pasta." },
  drive_fora: { titulo: "Google Drive não responde", oQueFazer: "O robô continua tentando. Se demorar, confira o registro do robô no servidor." },
  destino_mudou: { titulo: "A pasta do Google Drive foi trocada", oQueFazer: "Estes pedidos usavam a pasta anterior. Volte a ela até eles terminarem." },
  destino_ausente: { titulo: "A pasta configurada não aparece no Google Drive", oQueFazer: "Confira no servidor o nome da pasta e, no Drive, se a conta do robô ainda tem acesso a ela." },
  danfe_pendente: { titulo: "PDFs à espera de troca no Google Drive", oQueFazer: "A cópia automática troca os PDFs antigos pelos novos. Confira no servidor o registro dela (drive.log)." },
  original_ausente: { titulo: "Arquivo já coletado não está no servidor", oQueFazer: "Veja no registro do robô qual é e devolva o arquivo à pasta do escritório no servidor." },
  sem_noticia: { titulo: "Entrega sem notícia do robô", oQueFazer: "Confira o robô e o registro dele no servidor." },
  inesperada: { titulo: "Falha do robô na entrega ao Drive", oQueFazer: "Confira o registro do robô no servidor." },
};
/** Só da cópia automática, que leva ao Drive o que ainda não tem confirmação por pedido. */
const DA_COPIA: Record<string, { titulo: string; oQueFazer: string }> = {
  copia_conflito: { titulo: "Arquivos diferentes no Drive", oQueFazer: "O Drive tem outro conteúdo em arquivos com o mesmo nome, e o robô não substitui. Os outros arquivos seguem. "
    + "Os nomes estão no registro da cópia no servidor (drive.log)." },
  copia_parada: { titulo: "A cópia automática ao Drive não começou", oQueFazer: "Confira no servidor a rotina de envio ao Drive." },
};
/** Pode passar sozinha: só vira aviso depois deste tempo. */
const ESPERA_MINUTOS = 30;
const PODE_PASSAR = ["drive_fora", "inesperada", "copia_parada", "danfe_pendente"];

/** O mesmo motivo, na tela do pedido. O que só a LotiVisse resolve aparece para o escritório como atraso, igual ao sino. */
const NO_PEDIDO: Record<string, string> = {
  ...DO_ESCRITORIO,
  sem_pasta: "Falta confirmar o código e o apelido da pasta.",
  codigo_nfse: "O código da empresa na planilha da NFS-e não aponta uma inscrição estadual só.",
};
/** Tentar de novo não resolve: o caminho é outro. */
const OUTRO_CAMINHO: Record<string, { href: string; rotulo: string } | null> = {
  sem_destino: null, destino_mudou: null, original_ausente: null, sem_noticia: null,
  arquivo_perdido: { href: "/painel/agendar", rotulo: "Fazer um novo pedido" },
  sem_pasta: { href: "/painel/empresas/pastas", rotulo: "Abrir Pastas no Drive" },
  codigo_nfse: { href: "/painel/empresas/pastas", rotulo: "Abrir Pastas no Drive" },
};
/** Quem é, enquanto couber na linha. */
const quais = (nomes: string[]) => (nomes.length <= 3 && nomes.every(Boolean) ? nomes.join(", ") : contar(nomes.length, "empresa", "empresas"));
const INTERVALO_MS = 60_000; // o mesmo do banco (xml_entrega_tentar_agora)

type TarefaDoPedido = { nome: string; status: string; entrega_vista_em?: string | null; entrega_falha?: string | null; entrega_falha_desde?: string | null; entrega_tentar_em?: string | null };

/** O que está parado neste pedido, por motivo, e se dá para tentar agora. Nulo: nada parado. */
export function entregaParadaDoPedido(tarefas: TarefaDoPedido[], admin: boolean, agora: number) {
  const calada = (t: TarefaDoPedido) => !t.entrega_falha && Boolean(t.entrega_vista_em) && agora - Date.parse(t.entrega_vista_em as string) > SEM_NOTICIA_HORAS * 3_600_000;
  const paradas = tarefas.map((t) => (calada(t) ? { ...t, entrega_falha: "sem_noticia", entrega_falha_desde: t.entrega_vista_em } : t)).filter((t) => t.status === "entregando" && t.entrega_falha && (NO_PEDIDO[t.entrega_falha] || DA_INSTALACAO[t.entrega_falha]));
  if (!paradas.length) return null;
  const grupo = (codigo: string) => (admin || NO_PEDIDO[codigo] ? codigo : "atraso");
  const texto = (codigo: string) => NO_PEDIDO[codigo] ?? (codigo === "atraso" ? "A LotiVisse está cuidando do atraso. Não precisa pedir de novo."
    : `${DA_INSTALACAO[codigo].titulo}. ${DA_INSTALACAO[codigo].oQueFazer}`);
  const codigos = [...new Set(paradas.map((t) => grupo(t.entrega_falha as string)))];
  const tentaveis = paradas.filter((t) => !((t.entrega_falha as string) in OUTRO_CAMINHO));
  const pedidaHaPouco = (t: TarefaDoPedido) => Boolean(t.entrega_tentar_em) && agora - Date.parse(t.entrega_tentar_em as string) < INTERVALO_MS;
  return {
    empresas: paradas.length, quem: paradas.length === 1 ? quais([paradas[0].nome]) : contar(paradas.length, "empresa", "empresas"), faltaArquivo: paradas.some((t) => ["arquivo_perdido", "original_ausente"].includes(t.entrega_falha as string)),
    desde: paradas.map((t) => t.entrega_falha_desde ?? "").filter(Boolean).sort()[0] ?? null,
    motivos: codigos.map((c) => {
      const nomes = paradas.filter((t) => grupo(t.entrega_falha as string) === c).map((t) => t.nome);
      return { codigo: c, empresas: nomes.length, quem: quais(nomes), texto: texto(c), caminho: OUTRO_CAMINHO[c] ?? null };
    }),
    tentar: !tentaveis.length ? "nao" as const : tentaveis.every(pedidaHaPouco) ? "pedido" as const : "sim" as const,
  };
}

const maisAntiga = (g: EntregaParada[]) => g.map((t) => t.entrega_falha_desde).sort()[0];
const distintos = (g: EntregaParada[], chave: (t: EntregaParada) => string) => new Set(g.map(chave)).size;
const empresas = (g: EntregaParada[]) => distintos(g, (t) => `${t.org_id}:${t.ie}`);
const contar = (n: number, um: string, varios: string) => (n === 1 ? `1 ${um}` : `${n} ${varios}`);
const link = (g: EntregaParada[]) =>
  (distintos(g, (t) => t.agendamento_id) === 1 ? `/painel/agendamentos/${encodeURIComponent(g[0].agendamento_id)}` : "/painel/agendamentos");

/** O sino da LotiVisse para a cópia automática. Nulo: sem falha, pode passar sozinha, ou as tarefas já contam o mesmo motivo. */
export function avisoDaCopia(robo: { id: string; info: unknown }, tarefas: { entrega_falha: string }[], agora: number): Notificacao | null {
  const c = (robo.info as { copia_drive?: { codigo?: unknown; desde?: unknown; diferentes?: unknown } } | null)?.copia_drive;
  const codigo = String(c?.codigo ?? ""), o = DA_COPIA[codigo] ?? DA_INSTALACAO[codigo], inicio = Date.parse(String(c?.desde));
  if (!o || Number.isNaN(inicio) || (PODE_PASSAR.includes(codigo) && agora - inicio < ESPERA_MINUTOS * 60_000)
    || tarefas.some((t) => t.entrega_falha === codigo)) return null;
  const desde = String(c?.desde), n = Number(c?.diferentes);
  const quantos = codigo === "copia_conflito" && n > 0 ? ` ${contar(n, "arquivo.", "arquivos.")}` : "";
  return { id: `drive-copia:${robo.id}:${codigo}:${desde}`, tipo: "robo", gravidade: codigo === "copia_conflito" ? "alerta" : "erro", titulo: codigo in DA_COPIA ? o.titulo : `Cópia ao Drive: ${o.titulo}`,
    texto: `Desde ${dataHoraBR(desde)}.${quantos} ${o.oQueFazer} Só o administrador vê este aviso.`, link: "/painel/agendamentos", quando: desde };
}

/** O e-mail à LotiVisse. Não cita escritório nem empresa: quem é aparece no portal, depois de entrar. */
export function emailEntregaParada(codigo: string, desde: string, quantas: number) {
  const { titulo, oQueFazer } = DA_INSTALACAO[codigo] ?? DA_COPIA[codigo]
    ?? { titulo: "Entrega parada em um escritório", oQueFazer: `${DO_ESCRITORIO[codigo] ?? "Veja o motivo no portal."} O escritório já tem este aviso no portal.` };
  return { assunto: `LotiVisse: ${titulo}`, titulo, paragrafos: [
    quantas === 0 ? `Desde ${dataHoraBR(desde)}, na cópia automática ao Drive.` : `Desde ${dataHoraBR(desde)}, ${contar(quantas, "empresa está com arquivos à espera", "empresas estão com arquivos à espera")}.`, oQueFazer,
    "O que já foi coletado continua guardado e segue quando o problema for resolvido. Este aviso não se repete enquanto a falha for a mesma."] };
}

export function avisosEntregaParada(tarefas: EntregaParada[], admin: boolean, agora: number): Notificacao[] {
  const grupos = new Map<string, EntregaParada[]>();
  for (const t of tarefas) {
    if (t.organizacoes?.ativo === false) continue; // suspenso: a entrega espera a liberação
    if (PODE_PASSAR.includes(t.entrega_falha) && agora - Date.parse(t.entrega_falha_desde) < ESPERA_MINUTOS * 60_000) continue;
    const chave = t.entrega_falha in DO_ESCRITORIO ? `${t.entrega_falha}:${t.org_id}`
      : !(t.entrega_falha in DA_INSTALACAO) ? null // sem pasta ou sem código da NFS-e: avisosPastas já mostra
      : admin ? t.entrega_falha : `atraso:${t.org_id}`;
    if (chave) grupos.set(chave, [...(grupos.get(chave) ?? []), t]);
  }
  return [...grupos].map(([chave, g]): Notificacao => {
    const desde = maisAntiga(g), quantas = contar(empresas(g), "empresa", "empresas");
    const comum = { id: `entrega:${chave}:${desde}`, link: link(g), quando: desde };
    const acao = DO_ESCRITORIO[g[0].entrega_falha];
    if (acao) {
      return { ...comum, tipo: "acao", gravidade: "erro", titulo: `Entrega parada em ${empresas(g) === 1 ? g[0].nome || "1 empresa" : quantas}`,
        texto: `${admin && g[0].organizacoes ? `${g[0].organizacoes.nome}. ` : ""}Desde ${dataHoraBR(desde)}. ${acao}` };
    }
    if (!admin) {
      return { ...comum, tipo: "acao", gravidade: "alerta", titulo: "Entrega ao Drive atrasada",
        texto: `Os arquivos de ${quantas} já foram coletados e esperam desde ${dataHoraBR(desde)}. A LotiVisse recebeu o aviso. Não precisa pedir de novo.` };
    }
    const { titulo, oQueFazer } = DA_INSTALACAO[g[0].entrega_falha];
    return { ...comum, tipo: "robo", gravidade: "erro", titulo,
      texto: `Desde ${dataHoraBR(desde)}, ${quantas} de ${contar(distintos(g, (t) => t.org_id), "escritório", "escritórios")} com arquivos à espera. ${oQueFazer} `
        + "Só o administrador vê este aviso." };
  });
}
