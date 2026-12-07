import { SITUACOES_ABERTAS, expandirTipos, nomeTipo, situacaoTarefa } from "@/lib/xml";
import { NIVEIS, type Nivel } from "@/lib/mei";

/** Uma empresa num agendamento (linha de xml_tarefas), com o login do ATF dela. */
export type TarefaPainel = {
  empresaChave?: string; origem?: string;
  id: string; agendamento_id: string; ie: string; nome: string; status: string; mensagem: string; tipos: string[];
  detalhes: Record<string, { situacao?: string; mensagem?: string }>; concluido_em: string | null;
  xml_empresas?: { cnpj?: string; xml_acessos?: { login: string } | null } | null;
};
export type AgendamentoPainel = { id: string; competencia: string; criado_em: string; origem?: string };

export const LIMITE_AGENDAMENTOS_PAINEL = 50;
export const LIMITE_TAREFAS_PAINEL = 5000;

/** O recorte precisa estar completo para publicar contagens ou taxa de sucesso. */
export async function lerTarefasDoPainel<T extends { id: string }>(
  buscar: (depois: string | null, limite: number) => PromiseLike<{ data: T[] | null; error: unknown }>,
): Promise<{ estado: "ok"; tarefas: T[] } | { estado: "indisponivel" | "limite" }> {
  const tarefas: T[] = [];
  let depois: string | null = null;
  while (tarefas.length <= LIMITE_TAREFAS_PAINEL) {
    const { data, error } = await buscar(depois, Math.min(500, LIMITE_TAREFAS_PAINEL + 1 - tarefas.length));
    if (error || !data) return { estado: "indisponivel" };
    if (data.length === 0) return { estado: "ok", tarefas };
    if (depois !== null && data[0].id <= depois) return { estado: "indisponivel" };
    tarefas.push(...data);
    depois = data[data.length - 1].id;
  }
  return { estado: "limite" };
}

/** O que o cliente precisa fazer para destravar uma empresa. */
export type Acao = { ie: string; nome: string; motivo: string; oQueFazer: string; link: string; botao: string; quando: string | null };

const IE_RECUSADA = /n[aã]o encontrou a ie|n[aã]o aceitou a ie|inscri[cç][aã]o estadual|\bie\b.*(inv[aá]lid|n[aã]o encontr)/i;

/** Classifica os problemas que dependem do cliente: senha do ATF, SEFAZ fora do ar, IE errada. */
function acaoDe(t: TarefaPainel): Omit<Acao, "ie" | "nome" | "quando"> | null {
  if (t.status === "senha_invalida") {
    const login = t.xml_empresas?.xml_acessos?.login;
    return { motivo: `O ATF recusou o login${login ? ` ${login}` : ""}.`,
      oQueFazer: "Envie a planilha de novo com a senha atual desse login.", link: "/painel/agendar", botao: "Atualizar a senha" };
  }
  const nfse = t.tipos.some((tipo) => tipo.startsWith("nfse"));
  const agendar = nfse ? "/painel/agendar?origem=nfse" : "/painel/agendar";
  if (t.status === "certificado") {
    return { motivo: t.mensagem || "O certificado A1 da empresa está ausente, vencido ou foi recusado.",
      oQueFazer: "Envie o certificado A1 atual da empresa (ou da matriz) e agende de novo.", link: "/painel/certificados", botao: "Enviar o certificado" };
  }
  if (t.status === "fora_do_ar") {
    return { motivo: nfse ? "O Portal Nacional da NFS-e estava fora do ar ou instável." : "A SEFAZ estava fora do ar ou instável.",
      oQueFazer: "Agende essa competência de novo daqui a algumas horas.", link: agendar, botao: "Agendar de novo" };
  }
  const tipos = expandirTipos(t.tipos);
  const erros = tipos.map((tipo) => ({ tipo, ...situacaoTarefa(t, tipo) })).filter((s) => s.chave === "erro");
  const permissao = erros.find((e) => /sem permiss[aã]o|n[aã]o tem permiss[aã]o/i.test(e.mensagem));
  if (permissao) {
    if (nfse) return { motivo: permissao.mensagem,
      oQueFazer: "Confira o acesso à empresa no Portal Nacional e agende de novo.", link: agendar, botao: "Agendar de novo" };
    const login = t.xml_empresas?.xml_acessos?.login;
    return { motivo: `O login do ATF${login ? ` ${login}` : ""} não tem permissão sobre esta empresa.`,
      oQueFazer: "Confira se o cliente autorizou o contador no ATF (ou use o login certo na planilha) e agende de novo.",
      link: agendar, botao: "Agendar de novo" };
  }
  const ie = erros.find((e) => IE_RECUSADA.test(e.mensagem));
  if (ie) {
    return { motivo: "O ATF não encontrou a inscrição estadual.",
      oQueFazer: "Confira a IE na planilha e agende de novo.", link: agendar, botao: "Corrigir a planilha" };
  }
  if (erros.length && t.status !== "pendente" && t.status !== "processando") {
    return { motivo: `${erros.map((e) => nomeTipo(e.tipo)).join(", ")} não ${erros.length > 1 ? "saíram" : "saiu"}.`,
      oQueFazer: "Agende de novo. Se o erro se repetir, fale com a LotiVisse.", link: agendar, botao: "Agendar de novo" };
  }
  return null;
}

/** Números do painel inicial (o mesmo jeito de contar da página do agendamento). */
export function resumoPainel(tarefas: TarefaPainel[], agendamentos: AgendamentoPainel[]) {
  let realizadas = 0, erros = 0, abertas = 0;
  const porAgendamento = new Map<string, { empresas: Set<string>; ok: Set<string>; realizadas: number; erros: number; abertas: number; acoes: number }>();
  for (const a of agendamentos) porAgendamento.set(a.id, { empresas: new Set(), ok: new Set(), realizadas: 0, erros: 0, abertas: 0, acoes: 0 });
  // última execução de cada empresa: é ela que diz se a empresa está em dia ou precisa de ação
  const ordem = new Map(agendamentos.map((a, i) => [a.id, i]));  // 0 = mais recente
  const origens = new Map(agendamentos.map((a) => [a.id, a.origem]));
  const ultima = new Map<string, TarefaPainel>();
  for (const t of tarefas) {
    const g = porAgendamento.get(t.agendamento_id);
    if (!g) continue;
    let erroDaEmpresa = false, abertaDaEmpresa = false;
    for (const tipo of expandirTipos(t.tipos)) {
      const { chave } = situacaoTarefa(t, tipo);
      if (chave === "cancelado") continue;
      if (SITUACOES_ABERTAS.includes(chave)) { abertas++; abertaDaEmpresa = true; g.abertas++; }
      else if (chave === "erro") { erros++; erroDaEmpresa = true; g.erros++; }
      else { realizadas++; g.realizadas++; }
    }
    if (t.status === "senha_invalida" || t.status === "fora_do_ar" || t.status === "certificado") erroDaEmpresa = true;
    if (t.status !== "cancelado") {
      g.empresas.add(t.empresaChave ?? t.ie);
      if (!erroDaEmpresa && !abertaDaEmpresa) g.ok.add(t.empresaChave ?? t.ie);
      if (acaoDe(t)) g.acoes++;
    }
    const identidade = JSON.stringify([t.empresaChave ?? t.ie, t.origem ?? origens.get(t.agendamento_id) ?? "sefaz"]);
    const atual = ultima.get(identidade);
    if (t.status !== "cancelado" && (!atual || ordem.get(t.agendamento_id)! < ordem.get(atual.agendamento_id)!)) ultima.set(identidade, t);
  }
  const acoes: Acao[] = [];
  const processadas = new Set<string>();
  const comPendencia = new Set<string>();
  const comAcao = new Set<string>();  // empresas únicas que exigem intervenção (uma empresa pode ter várias ações)
  for (const t of ultima.values()) {
    const chave = t.empresaChave ?? t.ie;
    if (t.status === "pendente" || t.status === "processando") { comPendencia.add(chave); continue; }
    processadas.add(chave);
    const a = acaoDe(t);
    if (a) {
      comPendencia.add(chave);
      comAcao.add(chave);
      acoes.push({ ie: t.ie, nome: t.nome, quando: t.concluido_em, ...a });
    }
  }
  const empresasOk = [...processadas].filter((chave) => !comPendencia.has(chave)).length;
  const finalizadas = realizadas + erros;
  return {
    empresasProcessadas: processadas.size, empresasOk, acoes, empresasComAcao: comAcao.size,
    agendamentos: agendamentos.length, realizadas, erros, abertas,
    taxa: finalizadas ? Math.round((realizadas / finalizadas) * 100) : null,
    execucoes: agendamentos.map((a) => {
      const g = porAgendamento.get(a.id)!;
      const fim = g.realizadas + g.erros;
      return { ...a, empresas: g.empresas.size, ok: g.ok.size, realizadas: g.realizadas, abertas: g.abertas, acoes: g.acoes,
        taxa: fim ? Math.round((g.realizadas / fim) * 100) : null };
    }),
  };
}


// ---------------------------------------------------------------- blocos da Visão geral
const DIA = 86_400_000;

export type CertificadoPainel = { id: string; nome: string; cnpj: string; validade: string | null };

/** Certificados por situação e os que pedem atenção primeiro (vencidos e os que vencem em até 30 dias). */
export function resumoCertificados(certs: CertificadoPainel[], agora = Date.now()) {
  const comDias = certs.map((c) => ({ ...c, dias: c.validade ? Math.floor((Date.parse(c.validade) - agora) / DIA) : null }));
  const vencidos = comDias.filter((c) => c.dias !== null && c.dias < 0).length;
  const vencendo = comDias.filter((c) => c.dias !== null && c.dias >= 0 && c.dias <= 30).length;
  const validos = comDias.filter((c) => c.dias !== null && c.dias > 30).length;
  const atencao = comDias.filter((c) => c.dias !== null && c.dias <= 30).sort((a, b) => (a.dias ?? 0) - (b.dias ?? 0));
  return { total: certs.length, vencidos, vencendo, validos, semLeitura: certs.length - vencidos - vencendo - validos,
    atencao: atencao.slice(0, 4), maisAtencao: Math.max(atencao.length - 4, 0) };
}

export type MeiPainel = { org: string; ie: string; cnpj: string; nome: string;
  ano: { ano: number; nivel: Nivel; faturamento: { pct: number; total: number; nivel: Nivel }; compras: { pct: number } } };

export function maioresFaturamentosMei(meis: MeiPainel[]) {
  return meis.filter((m) => m.ano.faturamento.nivel !== "sem_dados")
    .sort((a, b) => b.ano.faturamento.total - a.ano.faturamento.total || a.nome.localeCompare(b.nome, "pt-BR"))
    .slice(0, 5);
}
const EM_ALERTA: Nivel[] = ["excedeu20", "excedeu", "atencao", "ritmo"];

/** MEIs perto do limite ou acima dele, do mais grave para o menos grave. */
export function meisEmAlerta(meis: MeiPainel[], limite = 5) {
  const lista = meis.filter((m) => EM_ALERTA.includes(m.ano.nivel))
    .map((m) => ({ ...m, pct: Math.max(m.ano.faturamento.pct, m.ano.compras.pct),
      medida: m.ano.compras.pct > m.ano.faturamento.pct ? "compras" as const : "faturamento" as const }))
    .sort((a, b) => NIVEIS[b.ano.nivel].peso - NIVEIS[a.ano.nivel].peso || b.pct - a.pct);
  return { itens: lista.slice(0, limite), total: lista.length };
}

export type NotaPainel = { org_id: string; cnpj: string; emitente_nome: string | null; valor: number | null; encontrada_em: string };
export type MonitorPainel = { id: string; org_id: string; cnpj: string; nome: string };
export type Atividade = { id: string; tipo: "nota" | "execucao"; quando: string; titulo: string; detalhe: string; link: string };

/** Linha do tempo única: notas que o Monitor Fiscal encontrou e competências agendadas, das mais recentes para as antigas. */
export function atividadeRecente(agendamentos: AgendamentoPainel[], notas: NotaPainel[], monitores: MonitorPainel[], limite = 8): Atividade[] {
  const empresa = new Map(monitores.map((m) => [`${m.org_id}|${m.cnpj}`, m]));
  const deNotas: Atividade[] = notas.map((n, i) => {
    const m = empresa.get(`${n.org_id}|${n.cnpj}`);
    return { id: `nota-${i}-${n.encontrada_em}`, tipo: "nota", quando: n.encontrada_em, titulo: m?.nome ?? "Empresa monitorada",
      detalhe: `NF-e recebida${n.emitente_nome ? ` de ${n.emitente_nome}` : ""}`, link: m ? `/painel/monitor/${m.id}` : "/painel/monitor" };
  });
  const deExecucoes: Atividade[] = agendamentos.map((a) => ({ id: `execucao-${a.id}`, tipo: "execucao", quando: a.criado_em,
    titulo: `Competência ${a.competencia.slice(5, 7)}/${a.competencia.slice(0, 4)}`,
    detalhe: `${a.origem === "nfse" ? "NFS-e" : "SEFAZ"} agendada`, link: `/painel/agendamentos/${a.id}` }));
  return [...deNotas, ...deExecucoes].sort((a, b) => Date.parse(b.quando) - Date.parse(a.quando)).slice(0, limite);
}
