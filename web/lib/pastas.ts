import { dataHoraBR, formatarDocumento } from "@/lib/documentos";
import { reais } from "@/lib/nfce";

/** A pasta de uma empresa no Drive do escritório. Vem da função xml_pastas_portal, que já filtra quem pode ver. */
export type PastaEmpresa = {
  org_id: string; escritorio: string; ie: string; cnpj: string; empresa: string; no_cadastro: boolean; codigo_cadastro: string;
  codigo: string | null; apelido: string | null; nome_pasta: string | null; renomear_de: string; confirmada_nome: string | null;
  confirmada_em: string | null; entregue: boolean; esperando: number; codigo_de: string | null; codigo_de_removida: boolean; pode_mudar: boolean;
  /** A NFS-e que entra nesta pasta, quando o escritório tem a entrega nova da NFS-e. */
  nfse?: NfseDaPasta;
  /** A pasta que esta empresa já tem, criada só para a NFS-e: confirmar com o código dela continua a mesma. */
  pasta_da_nfse?: { codigo: string; apelido: string; nome: string; do_monitor?: boolean };
  /** Empresa que só está no Monitor Fiscal. `codigos`: os que os monitores dizem. `completar`: a do cadastro que deve ser a mesma, e está sem CNPJ. */
  monitor?: MonitorDaPasta;
};

/** Linha de xml_pastas_monitor_portal. */
export type MonitorDaPasta = { org_id: string; cnpj: string; codigos: string[]; completar: string };

const chavePasta = (org: string, ie: string) => `${org}|${ie}`;
/** Marca as empresas que só têm monitor, e a pasta delas para a inscrição que apareceu depois. */
export function comMonitor(pastas: PastaEmpresa[], monitor: MonitorDaPasta[]): PastaEmpresa[] {
  const doMonitor = new Map(monitor.map((m) => [chavePasta(m.org_id, m.cnpj), m]));
  const peloCnpj = new Map(pastas.filter((p) => p.codigo && p.ie.length === 14).map((p) => [chavePasta(p.org_id, p.ie), p]));
  return pastas.map((p) => {
    const anterior = !p.codigo && !p.pasta_da_nfse ? peloCnpj.get(chavePasta(p.org_id, p.cnpj)) : undefined;
    return { ...p, monitor: doMonitor.get(chavePasta(p.org_id, p.ie)),
      ...(anterior && { pasta_da_nfse: { codigo: anterior.codigo ?? "", apelido: anterior.apelido ?? "", nome: anterior.nome_pasta ?? "", do_monitor: true } }) };
  });
}

/** Linha de xml_pastas_nfse_portal. `ie`: a da pasta em que a NFS-e entra, ou o próprio CNPJ. `codigo`: o da planilha da NFS-e. */
export type NfseDaPasta = { org_id: string; cnpj: string; ie: string; ligada: boolean; problema: string; codigo: string };

/** Junta as duas consultas da tela. A pasta criada só para a NFS-e tem o CNPJ no lugar da inscrição estadual. */
export function comNfse(pastas: PastaEmpresa[], nfse: NfseDaPasta[]): PastaEmpresa[] {
  if (!nfse.length) return pastas;
  const porPasta = new Map(nfse.map((n) => [chavePasta(n.org_id, n.ie), n]));
  const existentes = new Map(pastas.filter((p) => p.codigo).map((p) => [chavePasta(p.org_id, p.ie), p]));
  return pastas.map((p) => {
    const anterior = !p.codigo ? existentes.get(chavePasta(p.org_id, p.cnpj)) : undefined;
    return { ...p, nfse: porPasta.get(chavePasta(p.org_id, p.ie)),
      pasta_da_nfse: anterior && { codigo: anterior.codigo ?? "", apelido: anterior.apelido ?? "", nome: anterior.nome_pasta ?? "" } };
  });
}

/** A planilha da NFS-e mudou o código depois que ela já entrou nesta pasta: pode estar na pasta errada. */
export const nfseDeOutroCodigo = (p: PastaEmpresa) =>
  Boolean(p.nfse?.ligada && p.ie !== p.nfse.cnpj && p.nfse.codigo && p.codigo && p.nfse.codigo.toLowerCase() !== p.codigo.toLowerCase());

export type VersaoNota = {
  versao: string; servico: string; situacao: string; recebido_em: string; qualidade: number; arquivo: string;
  indisponivel?: boolean; campos?: Record<string, string>;
};

/** Uma nota que chegou em mais de uma versão (xml_conferencias_portal). */
export type Conferencia = {
  pasta_id: string; org_id: string; escritorio: string; ie: string; empresa: string; competencia: string; item: string;
  versoes: VersaoNota[]; na_pasta: string | null; vale: string | null; aplicada: boolean; escolhida_nome: string | null;
  escolhida_em: string | null; criado_em: string; pode_escolher: boolean;
};
export type ConferenciaResumo = Pick<Conferencia, "pasta_id" | "org_id" | "escritorio" | "ie" | "empresa" | "competencia" | "item" | "vale" | "criado_em" | "pode_escolher">;

/** O que a tela diz para cada resposta de xml_pasta_nomear. */
export const RECUSAS_PASTA: Record<string, string> = {
  sem_empresa: "Esta empresa não está mais na lista. Atualize a página.",
  invalido: "O código vai até 20 caracteres e o apelido, até 60. Não use < > : \" / \\ | ? * nem termine o apelido com ponto.",
  mudou: "Outra pessoa mudou esta pasta enquanto a tela estava aberta. Confira o nome atual e tente de novo.",
  so_lotivisse: "O robô já entregou notas nesta pasta. Agora só a LotiVisse pode mudar o nome.",
  ocupado: "O robô está usando as pastas deste escritório. Tente de novo em alguns minutos.",
  codigo_repetido: "Outra empresa do escritório já usa este código. Confira o código na Domínio.",
  codigo_de_removida: "Este código é da pasta de uma empresa que saiu do cadastro. Se é a mesma empresa com inscrição estadual nova, passe a pasta para ela.",
  nome_repetido: "Outra pasta do escritório já tem este nome.",
  aguarda_renomear: "Outra pasta ainda tem este código ou nome no Drive. Ela precisa ser renomeada lá antes.",
};
/** O que a tela diz para cada resposta de xml_pasta_desligar_nfse. */
export const RECUSAS_DESLIGAR: Record<string, string> = {
  sem_ligacao: "A NFS-e já foi desligada desta pasta. Atualize a página.",
  mesmo_lugar: "O código da NFS-e ainda aponta para esta pasta. Corrija a coluna ID da planilha antes de desligar.",
  ocupado: RECUSAS_PASTA.ocupado,
};
export const FALHA_AO_SALVAR = "Não foi possível salvar agora. Tente de novo em alguns minutos.";

/** Sugestão de apelido a partir do nome da empresa, sem o que o Windows recusa em nome de pasta. */
export function sugerirApelido(nome: string) {
  return nome.normalize("NFC").replace(/[<>:"/\\|?*\u0000-\u001f\u007f-\u009f]/g, " ").replace(/\s+/g, " ").trim().slice(0, 60).replace(/[ .]+$/, "");
}

const MODELOS: Record<string, string> = { "55": "NF-e", "65": "NFC-e", "57": "CT-e", "67": "CT-e OS" };
const EVENTOS: Record<string, string> = { "110111": "Cancelamento", "110112": "Cancelamento por substituição", "110110": "Carta de correção" };

/** "nota:<chave>" ou "evento:<chave>:<tipo>:<sequência>" como a pessoa conhece. */
export function documentoDoItem(item: string): { titulo: string; chave: string } {
  const [especie, chave = "", tipo = ""] = item.split(":");
  if (!/^\d{44}$/.test(chave)) return { titulo: "Documento sem chave", chave: "" };
  const nota = `${MODELOS[chave.slice(20, 22)] ?? "Nota"} nº ${Number(chave.slice(25, 34)).toLocaleString("pt-BR")}, série ${Number(chave.slice(22, 25))}`;
  return { titulo: especie === "evento" ? `${EVENTOS[tipo] ?? "Evento"} da ${nota}` : nota, chave };
}

const SITUACOES: Record<string, string> = {
  "100": "Autorizada", "150": "Autorizada fora do prazo", "101": "Cancelada", "151": "Cancelada fora do prazo",
  "135": "Evento registrado", "136": "Evento registrado", "155": "Cancelamento registrado fora do prazo",
  "110": "Denegada", "301": "Denegada", "302": "Denegada", "303": "Denegada",
};
export const situacaoVersao = (v: VersaoNota) => (v.situacao ? SITUACOES[v.situacao] ?? `Código ${v.situacao}` : "Sem protocolo da SEFAZ");

const GRUPOS: Record<string, string> = { emit: "Emitente", dest: "Destinatário", rem: "Remetente", receb: "Recebedor", exped: "Expedidor", total: "Total", transp: "Transporte" };
const CAMPOS: Record<string, string> = {
  natOp: "Natureza da operação", dhEmi: "Data de emissão", dhSaiEnt: "Data de saída ou entrada", tpNF: "Entrada ou saída", finNFe: "Finalidade",
  CNPJ: "CNPJ", CPF: "CPF", IE: "Inscrição estadual", xNome: "Nome", xFant: "Nome fantasia", xLgr: "Rua", nro: "Número", xBairro: "Bairro",
  xMun: "Município", UF: "UF", CEP: "CEP", cProd: "Código do produto", xProd: "Produto", NCM: "NCM", CEST: "CEST", CFOP: "CFOP", CST: "CST", CSOSN: "CSOSN",
  uCom: "Unidade", qCom: "Quantidade", vUnCom: "Valor unitário", vProd: "Valor dos produtos", vDesc: "Desconto", vFrete: "Frete", vSeg: "Seguro",
  vOutro: "Outras despesas", vBC: "Base do ICMS", pICMS: "Alíquota do ICMS", vICMS: "Valor do ICMS", vBCST: "Base do ICMS ST", vST: "Valor do ICMS ST",
  vIPI: "Valor do IPI", vPIS: "Valor do PIS", vCOFINS: "Valor da COFINS", vNF: "Valor da nota", vTPrest: "Valor do serviço", vRec: "Valor a receber",
  infCpl: "Informações complementares", infAdFisco: "Informações ao fisco", xJust: "Justificativa", xCorrecao: "Correção", dhEvento: "Data do evento",
};

/** "det[2]/prod/vProd" vira "Item 2: Valor dos produtos". O que não está na lista aparece com o nome do próprio XML. */
export function rotuloCampo(caminho: string) {
  const partes = caminho.split("/");
  const nome = partes[partes.length - 1].replace(/\[\d+\]$/, "");
  // PIS, COFINS e IPI também têm base (vBC): só o ICMS e o total têm o rótulo da lista
  const rotulo = nome === "vBC" && partes.some((p) => /^(PIS|COFINS|IPI|II)/.test(p)) ? undefined : CAMPOS[nome];
  if (!rotulo) return `Campo ${partes.slice(-2).join("/")}`;
  const item = /^det(?:\[(\d+)\])?$/.exec(partes[0]);
  const grupo = item ? `Item ${item[1] ?? 1}` : partes.length > 1 ? GRUPOS[partes[0]] : undefined;
  return grupo && partes[0] !== "total" ? `${grupo}: ${rotulo}` : rotulo;
}

export function valorCampo(caminho: string, valor: string) {
  const nome = caminho.split("/").pop() ?? "";
  if (!valor) return "Não informado";
  if (/^v[A-Z]/.test(nome) && nome !== "vUnCom" && /^\d+\.\d{2}$/.test(valor)) return reais(Number(valor));
  if (/^dh[A-Z]/.test(nome) && !Number.isNaN(Date.parse(valor))) return dataHoraBR(valor);
  if (nome === "CNPJ" || nome === "CPF") return formatarDocumento(valor);
  return valor;
}

/** Os campos que diferem, na ordem em que o robô os leu. Vazio: não há o que comparar. */
export const camposDiferentes = (versoes: VersaoNota[]) => [...new Set(versoes.flatMap((v) => Object.keys(v.campos ?? {})))];
/** Limite do robô (selecao.diferencas): acima dele a tela avisa que há mais. */
export const LIMITE_CAMPOS = 30;

const chaveTratada = (org: string, ie: string, competencia: string, chave: string) => JSON.stringify([org, ie, competencia.slice(0, 7), chave]);

/** As notas em conferência que a pasta já trata: o aviso tirado do pedido não as cita de novo. `entregue`: a pasta já recebeu o
 *  que o pedido trouxe. Antes disso, a nota resolvida que voltou a divergir só aparece no pedido. */
export function notasTratadas(conferencias: ConferenciaResumo[]) {
  const chaves = new Map(conferencias.map((c) => [chaveTratada(c.org_id, c.ie, c.competencia, c.item.replace(/^nota:/, "")), !c.vale]));
  return (org: string, ie: string, competencia: string, chave: string, entregue: boolean) => {
    const aberta = chaves.get(chaveTratada(org, ie, competencia, chave));
    return aberta === true || (aberta === false && entregue);
  };
}
