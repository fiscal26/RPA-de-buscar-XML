// Monitor Fiscal · NF-e (55) emitidas: as notas de saída que a empresa emite.
// O robô descobre as notas pela numeração de cada série (consulta de protocolo da SVRS NF-e com o A1 do emitente),
// confere a situação e baixa o XML autorizado pela chave na API do Meu Danfe (robo/meudanfe.py).
import { dvChave } from "./nfce";
import { SVRS_NFE, listaUfs, ufsAtendidas } from "./ufs-svrs";

export type EmpresaEmitidas = {
  id: string; org_id: string; cnpj: string; nome: string; codigo: string; uf: string; ie?: string; ativo: boolean;
  baixar_xml?: boolean; reconsultar?: boolean; status: string; mensagem: string; ultima_consulta: string | null;
  proxima_consulta: string; ultima_nota_em: string | null; organizacoes?: { nome: string } | null;
};

export type SerieEmitidas = {
  monitor_id: string; serie: string; chave_referencia: string; ativa: boolean; maior_numero: number | null;
  menor_consultado: number | null; vagos: number[]; atualizado_em: string | null;
};

export type NotaEmitida = {
  org_id: string; cnpj: string; chave: string; serie: string; numero: number; emissao: string | null; valor: number | null;
  situacao: string; protocolo: string; autorizacao: string | null; destinatario_doc: string; destinatario_nome: string;
  natureza: string; danfe: boolean; arquivos: boolean; problema_xml: string; reaproveitada: boolean; xml_pronto: boolean;
};

/** Colunas que o navegador pode ler (o XML autorizado fica só com as rotas do servidor). */
export const COLUNAS_NOTA_EMITIDA = "org_id, chave, cnpj, serie, numero, emissao, valor, situacao, protocolo, autorizacao, "
  + "destinatario_doc, destinatario_nome, natureza, danfe, arquivos, problema_xml, reaproveitada, xml_pronto";
export const COLUNAS_EMPRESA_EMITIDAS = "id, org_id, cnpj, nome, codigo, uf, ie, ativo, baixar_xml, reconsultar, status, mensagem, "
  + "ultima_consulta, proxima_consulta, ultima_nota_em, organizacoes(nome)";

export type ResumoEmitidas = { notas: number; valor: number; canceladas: number; semXml: number };

export const SITUACAO_EMPRESA_EMITIDAS: Record<string, { nome: string; classe: string }> = {
  fila: { nome: "Na fila", classe: "st-neutro" },
  processando: { nome: "Consultando", classe: "st-fila st-vivo" },
  ok: { nome: "Em dia", classe: "st-ok" },
  erro: { nome: "Erro", classe: "st-erro" },
  certificado: { nome: "Certificado", classe: "st-erro" },
  referencia: { nome: "Falta nota de referência", classe: "st-alerta" },
};

export const SITUACAO_NOTA_EMITIDA: Record<string, { nome: string; classe: string }> = {
  pendente: { nome: "Aguardando consulta", classe: "st-fila" },
  autorizada: { nome: "Autorizada", classe: "st-ok" },
  cancelada: { nome: "Cancelada", classe: "st-erro" },
  denegada: { nome: "Denegada", classe: "st-erro" },
};

/** UF pelo código da chave: o RN e as UFs da SVRS liberadas em NFE_EMITIDAS_UFS_LIBERADAS (só no servidor). */
export const UF_NFE_EMITIDAS: Record<string, string> = ufsAtendidas(SVRS_NFE, process.env.NFE_EMITIDAS_UFS_LIBERADAS);

/** Quantos meses para trás a nota de referência pode ser: o mês atual ou os 2 anteriores. */
export const MESES_REFERENCIA = 2;

export function resumirEmitidas(notas: NotaEmitida[]): ResumoEmitidas {
  const r = { notas: 0, valor: 0, canceladas: 0, semXml: 0 };
  for (const n of notas) {
    r.notas++;
    if (n.situacao === "autorizada") r.valor += Number(n.valor ?? 0);
    if (n.situacao === "cancelada") r.canceladas++;
    if (n.situacao === "autorizada" && !n.xml_pronto) r.semXml++;
  }
  return r;
}

/** Pasta da competência na pasta da empresa, onde o robô salva XML e DANFE. */
export const pastaEmitidas = (emissao: string | null) => {
  const d = emissao ? new Date(emissao).toLocaleDateString("sv-SE", { timeZone: "America/Sao_Paulo" }) : "";
  return d ? `${d.slice(5, 7)}${d.slice(0, 4)}/NF-e Emitidas` : "NF-e Emitidas";
};

export type ReferenciaNfe = { chave: string; serie: string; numero: number; cuf: string; aamm: string };

/** Meses (AAMM) aceitos para a nota de referência, a partir do mês de Brasília de `hoje`. */
export function mesesAceitos(hoje = new Date()): string[] {
  const [a, m] = hoje.toLocaleDateString("sv-SE", { timeZone: "America/Sao_Paulo" }).slice(0, 7).split("-").map(Number);
  return Array.from({ length: MESES_REFERENCIA + 1 }, (_, i) => {
    const d = new Date(Date.UTC(a, m - 1 - i, 1));
    return `${String(d.getUTCFullYear()).slice(2)}${String(d.getUTCMonth() + 1).padStart(2, "0")}`;
  });
}

/**
 * Confere a chave de uma NF-e emitida pela empresa: 44 dígitos, dígito verificador, modelo 55, mesmo CNPJ (quando
 * informado), UF atendida e emitida no mês atual ou nos 2 anteriores (a série precisa estar em uso).
 */
export function conferirChaveNfe(texto: string, cnpj?: string, hoje = new Date(), ufs = UF_NFE_EMITIDAS): { ok?: ReferenciaNfe; erro?: string } {
  const chave = (texto || "").replace(/\D/g, "");
  const curta = chave.slice(0, 8) + "…";
  if (chave.length !== 44) return { erro: `A chave ${curta} tem ${chave.length} dígitos; precisa de 44.` };
  if (dvChave(chave.slice(0, 43)) !== chave[43]) return { erro: `A chave ${curta} tem o dígito verificador errado. Confira a digitação.` };
  const mod = chave.slice(20, 22);
  if (mod === "65") return { erro: "Esta chave é de NFC-e (65). Cadastre em Monitor Fiscal › NFC-e (65)." };
  if (mod !== "55") return { erro: `A chave ${curta} é do modelo ${mod}, não de NF-e (55).` };
  if (cnpj && chave.slice(6, 20) !== cnpj) return { erro: `A chave é de outro CNPJ (${chave.slice(6, 20)}), não da empresa.` };
  const cuf = chave.slice(0, 2);
  if (!ufs[cuf]) return { erro: `A captura de NF-e emitidas ainda não atende a UF de código ${cuf}. Hoje ela funciona para ${listaUfs(ufs)}.` };
  const aamm = chave.slice(2, 6);
  if (!mesesAceitos(hoje).includes(aamm)) {
    return { erro: `A nota é de ${aamm.slice(2)}/20${aamm.slice(0, 2)}. Use uma NF-e emitida no mês atual ou nos 2 anteriores.` };
  }
  return { ok: { chave, serie: chave.slice(22, 25), numero: Number(chave.slice(25, 34)), cuf, aamm } };
}

export type XmlNfeLido = { chave: string; cnpj: string; nome: string; ie: string; emissao: string; valor: number | null;
  destinatarioDoc: string; destinatarioNome: string; natureza: string; protocolo: string; autorizacao: string };

const tag = (texto: string, nome: string) => texto.match(new RegExp(`<(?:\\w+:)?${nome}>([^<]*)</(?:\\w+:)?${nome}>`))?.[1]?.trim() ?? "";
const bloco = (texto: string, nome: string) => texto.match(new RegExp(`<(?:\\w+:)?${nome}[\\s>][\\s\\S]*?</(?:\\w+:)?${nome}>`))?.[0] ?? "";

/** Lê o XML autorizado (nfeProc) de uma NF-e emitida: chave, emitente e os campos da listagem. */
export function lerXmlNfe(xml: string): { ok?: XmlNfeLido; erro?: string } {
  const texto = xml || "";
  if (!/<(\w+:)?(nfeProc|NFe)[\s>/]/.test(texto)) return { erro: "O arquivo não é um XML de NF-e (nfeProc)." };
  const inf = bloco(texto, "infNFe");
  const chave = inf.match(/Id="NFe(\d{44})"/)?.[1] ?? "";
  if (!chave) return { erro: "Não achei a chave de acesso no XML." };
  const mod = tag(bloco(inf, "ide"), "mod");
  if (mod === "65") return { erro: "O XML é de NFC-e (65). Cadastre em Monitor Fiscal › NFC-e (65)." };
  if (mod !== "55") return { erro: `O XML é do modelo ${mod || "?"}, não de NF-e (55).` };
  const prot = bloco(texto, "infProt");
  if (!prot) return { erro: "O XML não tem o protocolo de autorização (protNFe): envie o XML autorizado." };
  if (!["100", "150"].includes(tag(prot, "cStat")) || tag(prot, "chNFe") !== chave) {
    return { erro: "O protocolo do XML não é de autorização desta nota." };
  }
  const emit = bloco(inf, "emit");
  const dest = bloco(inf, "dest");
  const valor = Number(tag(bloco(inf, "ICMSTot"), "vNF"));
  return { ok: {
    chave, cnpj: tag(emit, "CNPJ"), nome: tag(emit, "xNome"), ie: tag(emit, "IE"),
    emissao: tag(inf, "dhEmi") || tag(inf, "dEmi"), valor: Number.isFinite(valor) && tag(bloco(inf, "ICMSTot"), "vNF") ? valor : null,
    destinatarioDoc: tag(dest, "CNPJ") || tag(dest, "CPF") || tag(dest, "idEstrangeiro"), destinatarioNome: tag(dest, "xNome"),
    natureza: tag(inf, "natOp"), protocolo: tag(prot, "nProt"), autorizacao: tag(prot, "dhRecbto"),
  } };
}

/** CPF/CNPJ com máscara (ou o texto como veio, para estrangeiro). */
export function documentoBR(doc: string): string {
  const d = (doc || "").replace(/\D/g, "");
  if (d.length === 11) return `${d.slice(0, 3)}.${d.slice(3, 6)}.${d.slice(6, 9)}-${d.slice(9)}`;
  if (d.length === 14) return `${d.slice(0, 2)}.${d.slice(2, 5)}.${d.slice(5, 8)}/${d.slice(8, 12)}-${d.slice(12)}`;
  return doc || "";
}
