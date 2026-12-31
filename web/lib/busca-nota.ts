import { competenciaBR, dataHoraBR } from "@/lib/documentos";
import type { OrigemMonitor } from "@/lib/entrega-monitor";
import { dvChave, limitesMes, mesDe } from "@/lib/nfce";

/** Procurar na SEFAZ uma nota que não consta no acervo (PO-78-47): pela série e o número, ou pela chave nas recebidas. */
export type NotaDoAcervo = { chave: string; serie: string; numero: string; emissao: string | null; situacao: string; na_lista: boolean };
export type BuscaNota = {
  id: string; serie: string | null; numero: number | null; chave: string | null; pedida_em: string; pedida_nome: string; tentativas: number;
  encerrada_em: string | null; resultado: string; nota: string | null; emissao: string | null; na_lista: boolean;
};
/** De xml_monitor_procurar. `avulsas`: achadas pela busca, fora da numeração que o robô acompanha. */
export type AcervoBusca = { notas: NotaDoAcervo[]; outras: string[]; avulsas: { serie: string; numero: number }[]; buscas: BuscaNota[] };

/** O que a tela diz para cada recusa de xml_monitor_buscar. */
export const RECUSAS_BUSCA: Record<string, string> = {
  ja_pedida: "Esta nota já está sendo procurada.",
  ja_consta: "Esta nota já consta no acervo. Procure de novo, com a série dela, para ver em que mês está.",
  sem_empresa: "Esta empresa não está mais neste monitor. Atualize a página.",
  suspenso: "O serviço deste escritório está suspenso. Nenhuma nota é procurada até a liberação.",
  invalido: "Confira a série e o número, ou a chave de acesso.",
  propria: "Esta nota foi emitida pela própria empresa. Procure em NF-e emitidas.",
  sem_certificado: "Falta um certificado A1 válido desta empresa. Envie em Certificados e peça de novo.",
  sem_referencia: "Falta a nota de referência desta empresa. Informe uma nota recente e peça de novo.",
  limite: "Esta empresa já teve 20 notas procuradas nas últimas 24 horas. Tente amanhã.",
};
export const FALHA_BUSCA = "Não foi possível pedir a busca. Atualize a página e tente de novo.";

export const nomeNota = (serie: string | null, numero: number | string | null) => `nota ${numero}${serie ? `, série ${Number(serie)}` : ""}`;

/** Lê a série e o número do campo Buscar: um número de nota ou a chave de uma nota da empresa. Outro texto não é busca de nota. */
export function lerNumero(termo: string, serie: string, series: string[], cnpj: string, modelo: "55" | "65"): { serie: string | null; numero: number; pedaco?: boolean } | null {
  const texto = termo.trim().replace(/[\s.]/g, "");
  if (!/^\d+$/.test(texto)) return null;
  if (texto.length === 44) {
    return texto.slice(6, 20) === cnpj && texto.slice(20, 22) === modelo && dvChave(texto.slice(0, 43)) === texto[43] ? { serie: texto.slice(22, 25), numero: Number(texto.slice(25, 34)) } : null;
  }
  if (texto.length > 9 || !Number(texto)) return null;
  const escolhida = serie ? serie.padStart(3, "0") : new Set(series).size === 1 ? series[0] : null;
  // 8 dígitos, com ou sem zero na frente, é a raiz de um CNPJ; 9 com zeros é o número como sai no DANFE
  const pedaco = texto.length === 8 || Number(texto) >= 10_000_000;
  return { serie: escolhida, numero: Number(texto), ...(pedaco && { pedaco }) };
}

/** Confere a chave de uma NF-e recebida antes de gastar uma consulta da SEFAZ. */
export function lerChaveRecebida(texto: string, cnpj: string): { chave?: string; erro?: string } {
  const chave = texto.replace(/\D/g, "");
  if (chave.length !== 44) return { erro: `A chave tem ${chave.length} ${chave.length === 1 ? "dígito" : "dígitos"}. São 44.` };
  if (dvChave(chave.slice(0, 43)) !== chave[43]) return { erro: "Esta chave não existe. Confira os números." };
  if (chave.slice(20, 22) !== "55") return { erro: "Esta chave não é de NF-e." };
  if (chave.slice(6, 20) === cnpj) return { erro: RECUSAS_BUSCA.propria };
  return { chave };
}

/** Sem nenhuma resposta em mais de um dia, com a empresa em dia: o robô está parado ou desatualizado. */
export const buscaParada = (b: BuscaNota, agora: number, status: string) => !["certificado", "referencia", "erro"].includes(status) && !b.resultado && !b.tentativas && agora - Date.parse(b.pedida_em) > 25 * 3_600_000;

/** O evento de cancelamento chega sozinho, sem número nem data, quando a SEFAZ não entregou a nota antes. */
export const SO_O_CANCELAMENTO = "Esta nota foi cancelada. Só o cancelamento dela chegou, sem o XML.";

const mes = (iso: string | null) => (iso ? competenciaBR(mesDe(iso)) : "");

/** O que aconteceu com uma busca, em frases curtas. `proxima`: quando o robô consulta a empresa de novo. */
export function resultadoBusca(b: BuscaNota, o: { agora: number; proxima: string | null; status: string; origem: OrigemMonitor; avulsa: boolean }): string {
  const em = b.encerrada_em ? ` (${dataHoraBR(b.encerrada_em)})` : "";
  switch (b.resultado) {
    case "achada":
      if (!b.emissao && o.origem === "nfe_recebidas") return SO_O_CANCELAMENTO;
      return `Achada${b.emissao ? `. É de ${mes(b.emissao)}` : ""}.` + (b.na_lista ? "" : " Ela aparece na lista de outra empresa do escritório que também recebeu esta nota.")
        + (o.avulsa ? " Ela está fora da numeração que o robô acompanha: as notas vizinhas não são buscadas sozinhas. Procure cada uma pelo número." : "");
    case "nao_existe":
      return o.origem === "nfe_recebidas" ? `A SEFAZ não encontrou esta nota${em}. Confira a chave com o fornecedor.`
        : `A SEFAZ respondeu que esta nota não existe${em}. Se ela foi emitida em contingência, pode chegar depois: peça de novo.`;
    case "sem_chave": return `A nota existe, mas a SEFAZ não informou a chave dela${em}. Peça a chave ou o XML a quem emitiu.`;
    case "prazo": return "A nota existe, mas passou do prazo de 90 dias em que a SEFAZ entrega o XML. Peça o arquivo ao fornecedor.";
    case "sem_acesso": return "A SEFAZ só entrega a nota a quem faz parte dela, e esta empresa não aparece na nota. Confira a chave.";
    case "cancelada": return "Esta nota foi cancelada, e a SEFAZ não entrega mais o arquivo.";
    case "denegada": return "O uso desta nota foi denegado, e a SEFAZ não entrega o arquivo.";
    case "recusada": return `A SEFAZ recusou a consulta desta nota${em}. Confira os dados. Se estiverem certos, fale com a LotiVisse.`;
    case "ilegivel": return `A SEFAZ entregou a nota, mas o arquivo não pôde ser lido ou guardado${em}. Fale com a LotiVisse.`;
    case "sem_resposta": return `A SEFAZ não respondeu sobre esta nota em três consultas${em}. A nota pode existir: confira com quem emitiu ou peça de novo.`;
    case "parou": return "Interrompida, porque o escritório foi suspenso ou a empresa saiu do monitor. Peça de novo quando voltar.";
  }
  if (o.status === "certificado") return "Esperando um certificado A1 válido desta empresa. Envie em Certificados.";
  if (o.status === "referencia") return "Esperando uma nota de referência desta empresa.";
  if (buscaParada(b, o.agora, o.status)) return "O robô não respondeu a esta busca em mais de um dia. Fale com a LotiVisse.";
  const quando = o.status === "processando" ? "O robô está consultando a empresa agora." : o.proxima && Date.parse(o.proxima) > o.agora + 60_000 ? `Próxima consulta do robô: ${dataHoraBR(o.proxima)}.` : "O robô consulta em alguns minutos.";
  if (o.status === "erro") return `A última consulta desta empresa falhou. O robô tenta de novo. ${quando}`;
  return b.tentativas ? `A SEFAZ ainda não respondeu sobre esta nota. O robô tenta de novo. ${quando}` : `Na fila. ${quando}`;
}

/** Endereço da tela com a nota do acervo à vista, no mês dela. */
export function linkDaNota(base: string, origem: OrigemMonitor, n: { emissao: string | null; numero: number | string | null; serie: string | null }): string | null {
  if (!n.emissao) return null;
  const m = mesDe(n.emissao);
  if (origem === "nfe_recebidas") return `${base}?mes=${m}`;
  const [de, ate] = limitesMes(m);
  return `${base}?de=${de}&ate=${ate}&serie=${Number(n.serie)}&q=${Number(n.numero)}`;
}
