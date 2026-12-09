import { SITUACOES_ABERTAS, expandirTipos, nomeTipo, situacaoTarefa } from "@/lib/xml";
import { NIVEIS, type Nivel } from "@/lib/mei";

/** Uma empresa num agendamento (linha de xml_tarefas), com o login do ATF dela. */
export type TarefaPainel = {
  empresaChave?: string; origem?: string;
  id: string; org_id?: string; agendamento_id: string; ie: string; nome: string; status: string; mensagem: string; tipos: string[];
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
    const limite = Math.min(500, LIMITE_TAREFAS_PAINEL + 1 - tarefas.length);
    let pagina;
    try { pagina = await buscar(depois, limite); } catch { return { estado: "indisponivel" }; }
    const { data, error } = pagina;
    if (error || !data) return { estado: "indisponivel" };
    if (data.length === 0) return { estado: "ok", tarefas };
    if (data.length > limite || data.some((t, i) => !t.id || (i ? t.id <= data[i - 1].id : depois !== null && t.id <= depois))) return { estado: "indisponivel" };
    tarefas.push(...data);
    depois = data[data.length - 1].id;
  }
  return { estado: "limite" };
}

/** O que o cliente precisa fazer para destravar uma empresa. */
export type Acao = { ie: string; nome: string; motivo: string; oQueFazer: string; link: string; botao: string; quando: string | null; competencia?: string; origem?: string; servicos?: string[]; execucao?: string };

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

const situacaoObservada = (t: TarefaPainel, tipo: string) => ["senha_invalida", "fora_do_ar", "certificado"].includes(t.status)
  ? { chave: "erro", mensagem: t.mensagem } : situacaoTarefa(t, tipo);
const SUCESSOS = new Set(["concluido", "sem_movimento"]);

/** Uma pendência só se resolve com resultado posterior do mesmo escritório/empresa/origem/competência/serviço. */
export function resumoPendencias(tarefas: TarefaPainel[], agendamentos: AgendamentoPainel[]) {
  const ags = new Map(agendamentos.map((a, i) => [a.id, { ...a, ordem: i }]));
  const instante = (t: TarefaPainel) => Date.parse(t.concluido_em ?? ags.get(t.agendamento_id)?.criado_em ?? "") || 0;
  const ordenadas = [...tarefas].sort((a, b) => instante(b) - instante(a)
    || (ags.get(a.agendamento_id)?.ordem ?? 0) - (ags.get(b.agendamento_id)?.ordem ?? 0) || b.id.localeCompare(a.id));
  const decididos = new Set<string>();
  const grupos = new Map<string, { tarefa: TarefaPainel; tipos: string[]; ag: AgendamentoPainel; origem: string }>();
  let desconhecidas = 0;
  for (const t of ordenadas) {
    const ag = ags.get(t.agendamento_id);
    if (!ag || t.status === "cancelado") continue;
    const origem = t.origem ?? ag.origem ?? "sefaz";
    for (const tipo of expandirTipos(t.tipos)) {
      const identidade = JSON.stringify([t.org_id ?? "", t.empresaChave ?? t.ie, origem, ag.competencia, tipo]);
      if (decididos.has(identidade)) continue;
      const { chave } = situacaoObservada(t, tipo);
      if (SITUACOES_ABERTAS.includes(chave) || chave === "cancelado" || ((t.status === "processando" || t.status === "pendente") && chave === "erro")) continue;
      if (!SUCESSOS.has(chave) && chave !== "erro") { desconhecidas++; continue; }
      decididos.add(identidade);
      if (SUCESSOS.has(chave)) continue;
      const grupo = grupos.get(t.id) ?? { tarefa: t, tipos: [], ag, origem };
      grupo.tipos.push(tipo); grupos.set(t.id, grupo);
    }
  }
  const acoes: Acao[] = [];
  const empresas = new Set<string>();
  for (const { tarefa: t, tipos, ag, origem } of grupos.values()) {
    const acao = acaoDe({ ...t, tipos });
    if (!acao) continue;
    empresas.add(t.empresaChave ?? JSON.stringify([t.org_id ?? "", origem, t.ie]));
    acoes.push({ ...acao, ie: t.ie, nome: t.nome, quando: t.concluido_em, competencia: ag.competencia,
      origem, servicos: tipos, execucao: `/painel/agendamentos/${encodeURIComponent(ag.id)}` });
  }
  return { acoes, empresasComAcao: empresas.size, desconhecidas };
}

/** Histórico de serviços no recorte: cada empresa × serviço × execução é uma observação. */
export function resumoPainel(tarefas: TarefaPainel[], agendamentos: AgendamentoPainel[]) {
  type Grupo = { empresas: Set<string>; ok: Set<string>; problemas: Set<string>; realizadas: number; erros: number; abertas: number; desconhecidas: number; acoes: number };
  let realizadas = 0, erros = 0, abertas = 0, desconhecidas = 0;
  const porAgendamento = new Map<string, Grupo>(agendamentos.map((a) => [a.id,
    { empresas: new Set(), ok: new Set(), problemas: new Set(), realizadas: 0, erros: 0, abertas: 0, desconhecidas: 0, acoes: 0 }]));
  const empresas = new Map<string, { finalizada: boolean; problema: boolean }>();
  for (const t of tarefas) {
    const g = porAgendamento.get(t.agendamento_id);
    if (!g || t.status === "cancelado") continue;
    const identidade = t.empresaChave ?? JSON.stringify([t.org_id ?? "", t.ie]);
    const empresa = empresas.get(identidade) ?? { finalizada: false, problema: false };
    let problema = false, finalizadaDaEmpresa = false;
    const tipos = expandirTipos(t.tipos);
    if (!tipos.length) { desconhecidas++; g.desconhecidas++; problema = true; }
    for (const tipo of tipos) {
      const { chave } = situacaoObservada(t, tipo);
      if (chave === "cancelado") continue;
      if (SITUACOES_ABERTAS.includes(chave)) { abertas++; g.abertas++; problema = true; }
      else if (chave === "erro") { erros++; g.erros++; problema = true; empresa.finalizada = true; finalizadaDaEmpresa = true; }
      else if (SUCESSOS.has(chave)) { realizadas++; g.realizadas++; empresa.finalizada = true; finalizadaDaEmpresa = true; }
      else { desconhecidas++; g.desconhecidas++; problema = true; }
    }
    empresa.problema ||= problema; empresas.set(identidade, empresa);
    g.empresas.add(identidade);
    if (problema) { g.problemas.add(identidade); g.ok.delete(identidade); }
    else if (finalizadaDaEmpresa && !g.problemas.has(identidade)) g.ok.add(identidade);
    if (acaoDe(t)) g.acoes++;
  }
  const processadas = [...empresas.values()].filter((e) => e.finalizada);
  const operacionais = resumoPendencias(tarefas, agendamentos);
  const finalizadas = realizadas + erros;
  return {
    empresasProcessadas: processadas.length, empresasOk: processadas.filter((e) => !e.problema).length,
    ...operacionais, desconhecidas, agendamentos: agendamentos.length, realizadas, erros, abertas,
    taxa: finalizadas ? Math.round((realizadas / finalizadas) * 100) : null,
    execucoes: agendamentos.map((a) => {
      const g = porAgendamento.get(a.id)!;
      const fim = g.realizadas + g.erros;
      return { ...a, empresas: g.empresas.size, ok: g.ok.size, realizadas: g.realizadas, abertas: g.abertas, acoes: g.acoes,
        taxa: fim ? Math.round((g.realizadas / fim) * 100) : null };
    }),
  };
}

export type TarefaHistorica = TarefaPainel & { org_id: string;
  xml_agendamentos: AgendamentoPainel | AgendamentoPainel[] | null };

/** Leitura operacional independente da janela dos indicadores, limitada explicitamente por orçamento. */
export async function lerPendenciasDoPainel(buscar: (depois: string | null, limite: number) =>
  PromiseLike<{ data: TarefaHistorica[] | null; error: unknown }>, identificar: (t: TarefaHistorica, origem: string) => string) {
  const leitura = await lerTarefasDoPainel(buscar);
  if (leitura.estado !== "ok") return leitura;
  const ags = new Map<string, AgendamentoPainel>();
  const tarefas: TarefaPainel[] = [];
  for (const t of leitura.tarefas) {
    const ag = Array.isArray(t.xml_agendamentos) ? t.xml_agendamentos[0] : t.xml_agendamentos;
    if (!ag?.id || !ag.competencia || !ag.criado_em || !ag.origem || !t.org_id || !t.ie || (!Array.isArray(t.tipos) || !t.tipos.length)) {
      return { estado: "indisponivel" as const };
    }
    ags.set(ag.id, ag);
    tarefas.push({ ...t, origem: ag.origem, empresaChave: identificar(t, ag.origem) });
  }
  const resumo = resumoPendencias(tarefas, [...ags.values()].sort((a, b) => b.criado_em.localeCompare(a.criado_em) || b.id.localeCompare(a.id)));
  return { estado: "ok" as const, ...resumo };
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
  ano: { ano: number; nivel: Nivel; conferirFontes?: boolean; faturamento: { pct: number; total: number; nivel: Nivel }; compras: { pct: number } } };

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
