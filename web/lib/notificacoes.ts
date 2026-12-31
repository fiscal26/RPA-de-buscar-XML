import "server-only";
import { createHash } from "node:crypto";
import { carregarLembretesCadastroMei } from "@/lib/mei-sugestoes";
import type { SupabaseClient } from "@supabase/supabase-js";
import { competenciaBR, formatarDocumento, formatarIe, dataHoraBR } from "@/lib/documentos";
import {
  avisoDaCopia, avisosEntregaParada, COLUNAS_ENTREGA_PARADA, COLUNAS_SEM_NOTICIA, SEM_NOTICIA_HORAS, semNoticia, type EntregaParada,
} from "@/lib/entrega-parada";
import { NIVEIS, pct } from "@/lib/mei";
import { carregarMeis } from "@/lib/mei-dados";
import { situacaoValidade } from "@/lib/nfse";
import { consultaDriveFalhaDesde, copiaDriveParadaDesde } from "@/lib/suspensao";
import { expandirTipos, nomeTipo, ROBO_ONLINE_SEGUNDOS } from "@/lib/xml";
import { carregarSaltos } from "@/lib/nfce-dados";
import { notasTratadas, type ConferenciaResumo, type PastaEmpresa } from "@/lib/pastas";
import { eRetirada, motivoPendencia, pendenciasDoSino, type PendenciaMonitor } from "@/lib/entrega-monitor";
import { carregarBloqueadas, resumirConferencias, temRota, carregarPendenciasMonitor } from "@/lib/pastas-dados";
import { resumoPainel, type AgendamentoPainel, type TarefaPainel } from "@/lib/painel";

export type Notificacao = {
  id: string;                      // estável: o navegador lembra quais já foram vistas
  tipo: "acao" | "mei" | "certificado" | "robo" | "monitor" | "nfe";
  gravidade: "erro" | "alerta";
  titulo: string;
  texto: string;
  link: string;
  quando: string | null;
};

type ConferenciaXml = {
  competencia: string;
  servicos: Record<string, {
    quantidade: number; assinatura: string; aviso_gravado: boolean; copias_destacadas: boolean; pdf_incompleto?: boolean;
    pdfs_danificados_retirados?: number; a_conferir?: string[];
  }>;
};
type TarefaComConferencia = {
  org_id: string; agendamento_id: string; ie: string; nome: string; status: string;
  detalhes: unknown; concluido_em: string | null; criado_em: string;
};
const LIMITE_CONFERENCIAS = 500;

function lerConferenciaXml(detalhes: unknown): ConferenciaXml | null {
  const valor = (detalhes as { conferencia_xml?: ConferenciaXml } | null)?.conferencia_xml;
  if (!valor || !/^\d{4}-(0[1-9]|1[0-2])$/.test(valor.competencia) || !valor.servicos) return null;
  return valor;
}

/** O arquivo sumiu antes da entrega (xml_entrega_encerrar): a competência precisa ser pedida de novo, com ou sem conferência. */
const arquivoPerdido = (detalhes: unknown, tipo: string) =>
  Boolean((detalhes as Record<string, { mensagem?: string } | undefined> | null)?.[tipo]?.mensagem?.includes("se perdeu antes de chegar ao Drive"));

/** `tratada`: a nota já está na conferência da pasta, que tem o próprio aviso. `mostrados`: os serviços citados aqui. */
function avisosConferenciaXml(tarefas: TarefaComConferencia[], tratada: ReturnType<typeof notasTratadas>, mostrados: Set<string>): Notificacao[] {
  const avisos: Notificacao[] = [];
  const vistos = new Set<string>();
  // Retentativas da mesma empresa/competência/serviço atualizam o destino do aviso, sem duplicá-lo.
  for (const t of tarefas) {
    const conferencia = lerConferenciaXml(t.detalhes);
    if (!conferencia) continue;
    const { competencia, servicos } = conferencia;
    for (const [tipo, dados] of Object.entries(servicos)) {
      if (!Number.isSafeInteger(dados?.quantidade) || dados.quantidade <= 0 || !/^[a-f0-9]{64}$/.test(dados.assinatura)) continue;
      const chave = JSON.stringify([t.org_id, t.ie, competencia, tipo]);
      if (vistos.has(chave)) continue;
      vistos.add(chave);
      // sem a cópia destacada, a versão nova não chega à pasta: só o pedido sabe dela
      const entregue = t.status !== "entregando" && dados.copias_destacadas;
      const n = dados.quantidade - (dados.a_conferir ?? []).filter((c) => tratada(t.org_id, t.ie, competencia, c, entregue)).length;
      if (n <= 0) continue;
      mostrados.add(chave);
      const quantas = n === 1 ? "Uma chave fiscal tem" : `${n} chaves fiscais têm`;
      // na entrega por empresa não há aviso na raiz da pasta: o robô já escreve no serviço onde conferir
      const noPortal = (t.detalhes as Record<string, { mensagem?: string } | undefined>)[tipo]?.mensagem?.includes("Pastas no Drive");
      const comoConferir = noPortal ? "As versões aparecem em Empresas, Pastas no Drive, quando a entrega terminar." : dados.aviso_gravado && dados.copias_destacadas
        ? "Abra Aviso do Sistema.txt na raiz da empresa e confira os XMLs antes de importar."
        : "Parte dos arquivos de conferência ficou indisponível. Fale com a LotiVisse antes de importar.";
      const pdfIncompleto = dados.pdf_incompleto ? " O PDF das notas sem divergência ainda está incompleto." : "";
      const pdfDanificado = dados.pdfs_danificados_retirados
        ? " PDFs danificados anteriores foram retirados da pasta ativa." : "";
      avisos.push({ id: `xml-conferencia:${chave}:${dados.assinatura}`, tipo: "acao", gravidade: "erro",
        titulo: `XMLs divergentes em ${t.nome || "Empresa"}`,
        texto: `${nomeTipo(tipo)} de ${competenciaBR(competencia)}. ${quantas} versões diferentes. ${comoConferir}${pdfIncompleto}${pdfDanificado}`,
        link: `/painel/agendamentos/${encodeURIComponent(t.agendamento_id)}`, quando: t.concluido_em ?? t.criado_em });
    }
  }
  return avisos;
}

type TarefaComPdf = TarefaComConferencia & { id: string; agendamento_id: string };
type DetalhePdf = { competencia?: string; pdf?: { pendentes?: number; refeitos?: unknown[] } };

/** PDF que o robô não conseguiu gerar ou refez por estar danificado. Vale a execução mais recente de cada
 *  empresa/competência/serviço. Se o aviso de conferência do serviço foi mostrado, é ele que informa a falta de PDF. */
function avisosPdf(tarefas: TarefaComPdf[], conferenciasMostradas: Set<string>): Notificacao[] {
  const avisos: Notificacao[] = [];
  const vistos = new Set<string>();
  for (const t of tarefas) {
    const conferencia = lerConferenciaXml(t.detalhes);
    for (const [tipo, d] of Object.entries((t.detalhes ?? {}) as Record<string, DetalhePdf | null>)) {
      if (tipo === "conferencia_xml" || !d || typeof d !== "object" || !/^\d{4}-(0[1-9]|1[0-2])$/.test(d.competencia ?? "")) continue;
      const chave = JSON.stringify([t.org_id, t.ie, d.competencia, tipo]);
      if (vistos.has(chave)) continue;
      vistos.add(chave);
      const emConferencia = conferencia && conferencia.competencia === d.competencia && Boolean(conferencia.servicos[tipo]) && conferenciasMostradas.has(chave);
      const pendentes = !emConferencia && Number.isSafeInteger(d.pdf?.pendentes) ? (d.pdf?.pendentes as number) : 0;
      const refeitos = Array.isArray(d.pdf?.refeitos) ? d.pdf.refeitos.length : 0;
      const retirados = conferencia?.competencia === d.competencia && !conferenciasMostradas.has(chave) ? conferencia?.servicos[tipo]?.pdfs_danificados_retirados ?? 0 : 0;
      if (pendentes <= 0 && refeitos <= 0 && retirados <= 0) continue;
      const partes = [`${nomeTipo(tipo)} de ${competenciaBR(d.competencia as string)}.`];
      if (pendentes > 0) {
        partes.push(`O PDF de ${pendentes === 1 ? "uma nota" : `${pendentes} notas`} ainda não foi gerado. Os XML estão completos. O robô tenta de novo na próxima execução; abra o aviso do sistema na pasta do serviço.`);
      }
      if (refeitos > 0) {
        partes.push(`${refeitos === 1 ? "Um PDF estava danificado e foi refeito" : `${refeitos} PDFs estavam danificados e foram refeitos`} a partir dos XML. Abra de novo o que já tinha aberto. Se acontecer de novo, fale com a LotiVisse.`);
      }
      if (retirados > 0) partes.push("PDFs danificados anteriores foram retirados da pasta ativa.");
      avisos.push({ id: `xml-pdf:${chave}:${pendentes}:${refeitos}`, tipo: "acao", gravidade: pendentes > 0 ? "erro" : "alerta",
        titulo: `PDF das notas de ${t.nome || "Empresa"} precisa de atenção`, texto: partes.join(" "),
        link: `/painel/agendamentos/${encodeURIComponent(t.agendamento_id)}`, quando: t.concluido_em ?? t.criado_em });
    }
  }
  return avisos;
}

type MesRefeito = { competencia: string; sairam: number; entraram: number };
const DIAS_NFSE_REFEITA = 30;

/** PO-78-39 e 40: NFS-e cancelada ou atrasada mudou um mês já entregue. O pedido pode ter sido de outro mês. */
function avisosNfseRefeita(tarefas: (TarefaComConferencia & { id: string })[]): Notificacao[] {
  const contar = (n: number, um: string, varios: string) => (n === 0 ? [] : [n === 1 ? `${um} 1 nota` : `${varios} ${n} notas`]);
  return tarefas.flatMap((t) => {
    const refeitos = (t.detalhes as { nfse_refeitos?: { meses?: unknown; aviso?: unknown } } | null)?.nfse_refeitos;
    const lidos = refeitos?.meses;
    // na entrega por empresa, a pasta tem também o aviso das notas da SEFAZ
    const aviso = typeof refeitos?.aviso === "string" ? refeitos.aviso : "Aviso do Sistema.txt";
    const meses = (Array.isArray(lidos) ? lidos as MesRefeito[] : []).filter((m) => /^\d{4}-(0[1-9]|1[0-2])$/.test(m?.competencia)
      && Number.isSafeInteger(m.sairam) && Number.isSafeInteger(m.entraram));
    const quando = t.concluido_em ?? t.criado_em;
    if (!meses.length || Date.now() - Date.parse(quando) > DIAS_NFSE_REFEITA * 86_400_000) return [];
    const partes = meses.slice(0, 3).map((m) => `${competenciaBR(m.competencia)}: ${[...contar(m.sairam, "saiu", "saíram"),
      ...contar(m.entraram, "entrou", "entraram")].join(" e ") || "sem nota a mais nem a menos"}.`);
    const resto = meses.length - partes.length;
    if (resto > 0) partes.push(`E mais ${resto === 1 ? "1 mês, listado" : `${resto} meses, listados`} no pedido.`);
    return [{ id: `nfse-refeita:${t.id}`, tipo: "acao" as const, gravidade: "erro" as const, titulo: `NFS-e já entregue mudou em ${t.nome || "Empresa"}`,
      texto: `${partes.join(" ")} Se você já importou, abra o ${aviso} na pasta ${meses.length === 1 ? "do mês" : "de cada mês"} e confira.`,
      link: `/painel/agendamentos/${encodeURIComponent(t.agendamento_id)}`, quando }];
  });
}

/** O mês mudou e o robô não pôde refazer (o Portal Nacional não devolveu tudo, ou há duas pastas do mês): só a LotiVisse resolve. */
function avisosNfseNaoRefeita(tarefas: (TarefaComConferencia & { id: string })[]): Notificacao[] {
  const vistos = new Set<string>();
  return tarefas.flatMap((t) => {
    const lidos = (t.detalhes as { nfse_nao_refeitos?: { meses?: unknown } } | null)?.nfse_nao_refeitos?.meses;
    const meses = (Array.isArray(lidos) ? lidos : []).filter((m): m is string => typeof m === "string" && /^\d{4}-(0[1-9]|1[0-2])$/.test(m));
    const empresa = `${t.org_id}:${t.ie}`;
    const conferiu = Boolean((t.detalhes as { mei_nfse?: unknown } | null)?.mei_nfse);
    if (!conferiu || vistos.has(empresa)) return [];
    vistos.add(empresa);  // o pedido mais recente já conferiu todos os meses
    if (!meses.length) return [];
    return [{ id: `nfse-nao-refeita:${empresa}:${meses.join()}`, tipo: "robo" as const, gravidade: "alerta" as const,
      titulo: `NFS-e de ${t.nome || "Empresa"} não pôde ser atualizada`,
      texto: `${meses.map(competenciaBR).join(", ")}: o robô não conseguiu conferir ou refazer o que já foi entregue. Os arquivos foram mantidos. `
        + "Confira a pasta da empresa no servidor. Só o administrador vê este aviso.",
      link: `/painel/agendamentos/${encodeURIComponent(t.agendamento_id)}`, quando: t.concluido_em ?? t.criado_em }];
  });
}

/** Entrega na pasta de cada empresa: pedidos parados por falta de pasta e notas à espera da versão que vale. */
function avisosPastas(bloqueadas: PastaEmpresa[], conferencias: ConferenciaResumo[], admin: boolean): Notificacao[] {
  const agrupar = <T,>(linhas: T[], chave: (x: T) => string) => {
    const grupos = new Map<string, T[]>();
    for (const x of linhas) grupos.set(chave(x), [...(grupos.get(chave(x)) ?? []), x]);
    return [...grupos.values()];
  };
  const link = "/painel/empresas/pastas";
  const semPasta = agrupar(bloqueadas.filter((p) => !p.codigo && p.esperando > 0), (p) => p.org_id).map((g): Notificacao => {
    const pedidos = g.reduce((n, p) => n + p.esperando, 0);
    const repetidas = g.filter((p) => p.codigo_de);
    const semCodigoNfse = g.filter((p) => p.nfse?.problema);
    const quantas = (n: number) => (n === 1 ? "1 empresa está" : `${n} empresas estão`);
    const oQueFazer = g.length > 1
      ? [g.length > semCodigoNfse.length && "Confirme o código e o apelido de cada pasta, como estão na Domínio.",
        repetidas.length > 0 && `${quantas(repetidas.length)} com código repetido.`,
        semCodigoNfse.length > 0 && `${quantas(semCodigoNfse.length)} com o código da NFS-e a corrigir na planilha.`].filter(Boolean).join(" ")
      : semCodigoNfse.length ? "Corrija a coluna ID da planilha da NFS-e e peça a NFS-e de novo."
      : repetidas.length ? `O código ${g[0].codigo_cadastro} já é da pasta ${g[0].codigo_de}. Confira na Domínio o código de cada empresa.`
        : "Confirme o código e o apelido da pasta, como estão na Domínio.";
    const quais = createHash("sha256").update(g.map((p) => p.ie).sort().join()).digest("hex").slice(0, 16);
    return { id: `pasta:${g[0].org_id}:${quais}`, tipo: "acao", gravidade: "erro", link, quando: null,
      titulo: g.length === 1 ? `${g[0].empresa || "Empresa"} está sem pasta no Drive` : `${g.length} empresas estão sem pasta no Drive`,
      texto: `${admin ? `${g[0].escritorio}. ` : ""}${pedidos === 1 ? "1 pedido está parado" : `${pedidos} pedidos estão parados`}. ${oQueFazer}` };
  });
  const versoes = agrupar(conferencias.filter((c) => !c.vale), (c) => `${c.pasta_id}|${c.competencia}`).map((g): Notificacao => {
    const quando = g.map((c) => c.criado_em).sort().at(-1) ?? null;
    return { id: `versoes:${g[0].pasta_id}:${g[0].competencia}:${quando}`, tipo: "acao", gravidade: g[0].pode_escolher ? "erro" : "alerta", link, quando,
      titulo: `Nota em mais de uma versão em ${g[0].empresa || "Empresa"}`,
      texto: `${admin ? `${g[0].escritorio}. ` : ""}${g.length === 1 ? "1 nota" : `${g.length} notas`} de ${competenciaBR(g[0].competencia)}. `
        + (g[0].pode_escolher ? "Compare as versões e escolha a que vale." : "A LotiVisse confere qual versão vale.") };
  });
  return [...semPasta, ...versoes];
}

/** Notas do Monitor Fiscal que não entraram na pasta: um aviso por escritório e motivo, para quem resolve. */
function avisosMonitor(pendencias: PendenciaMonitor[], admin: boolean): Notificacao[] {
  const grupos = new Map<string, PendenciaMonitor[]>();
  for (const p of pendenciasDoSino(pendencias, admin, Date.now())) {
    const chave = `${p.org_id}:${eRetirada(p) ? "retirada" : p.motivo}`;
    grupos.set(chave, [...(grupos.get(chave) ?? []), p]);
  }
  return [...grupos].map(([chave, g]): Notificacao => {
    const m = motivoPendencia(g[0]), empresas = [...new Set(g.map((p) => p.cnpj))], retirada = eRetirada(g[0]);
    const quais = createHash("sha256").update(g.map((p) => `${p.origem}${p.cnpj}${p.competencia}`).sort().join()).digest("hex").slice(0, 16);
    return { id: `monitor-pasta:${chave}:${quais}`, tipo: "acao", gravidade: retirada ? "erro" : "alerta", link: "/painel/empresas/pastas", quando: g.map((p) => p.desde).sort()[0],
      titulo: retirada ? "Nota cancelada continua na pasta" : `Notas do Monitor Fiscal fora da pasta em ${empresas.length === 1 ? g[0].empresa || "uma empresa" : `${empresas.length} empresas`}`,
      texto: `${admin ? `${g[0].escritorio}. ` : ""}${admin && m.tecnico ? m.tecnico : `${m.oQueHouve} ${m.oQueFazer}`}` };
  });
}

/** Tudo o que pede atenção do escritório: empresas que dependem de um ajuste, MEIs perto ou acima do limite,
 *  certificados vencendo e (para o administrador) o robô desligado. Do mais grave ao mais leve. */
export async function carregarNotificacoes(supabase: SupabaseClient, admin: boolean, podeCadastrarMei = true): Promise<Notificacao[]> {
  const ano = new Date().getFullYear();
  const ontem = new Date(Date.now() - 86_400_000).toISOString();
  const [{ data: agendamentos }, { data: tarefas }, { data: certificados }, meis, robos, { data: monitores }, { data: novasNfe }, lembretesMei,
    { data: conferencias, error: erroConferencias }, saltos, bloqueadas, conferenciasPasta,
    { data: paradas, error: erroParadas }, { data: semResposta, error: erroSemResposta }, pendenciasMonitor] = await Promise.all([
    supabase.from("xml_agendamentos").select("id, competencia, criado_em, origem").order("criado_em", { ascending: false }).limit(50),
    supabase.from("xml_tarefas")
      .select("id, org_id, agendamento_id, ie, nome, status, mensagem, tipos, detalhes, criado_em, concluido_em, xml_empresas(xml_acessos(login))")
      .order("criado_em", { ascending: false }).limit(5000),
    supabase.from("xml_nfse_certificados").select("id, nome, cnpj, validade"),
    carregarMeis(supabase, ano).then((r) => r.erros.length ? [] : r.meis).catch(() => []),
    admin ? supabase.from("xml_robos").select("id, ultimo_sinal, info").order("ultimo_sinal", { ascending: false }).then((r) => r.data ?? [])
          : Promise.resolve([] as { id: string; ultimo_sinal: string; info: unknown }[]),
    supabase.from("xml_nfe_monitor").select("id, org_id, cnpj, nome, status, mensagem, ultima_consulta").eq("ativo", true),
    supabase.from("xml_nfe_notas").select("org_id, cnpj, encontrada_em").gte("encontrada_em", ontem).limit(5000),
    carregarLembretesCadastroMei(supabase, podeCadastrarMei).catch(() => []),
    // Usa a mesma sessão/RLS do sino e busca conferências independentemente dos 50 agendamentos recentes.
    supabase.from("xml_tarefas").select("org_id, agendamento_id, ie, nome, status, detalhes, concluido_em, criado_em")
      .not("detalhes->conferencia_xml", "is", null).neq("status", "cancelado")
      .order("criado_em", { ascending: false }).order("id", { ascending: false }).limit(LIMITE_CONFERENCIAS + 1),
    // só o escritório confirma a ciência: a LotiVisse vê o salto na tela da empresa
    admin ? [] : carregarSaltos(supabase).catch(() => []),
    carregarBloqueadas(supabase).catch(() => null),
    // sem esta resposta, o aviso tirado do pedido aparece inteiro
    resumirConferencias(supabase).catch(() => null),
    supabase.from("xml_tarefas").select(COLUNAS_ENTREGA_PARADA).eq("status", "entregando").not("entrega_falha", "is", null)
      .order("entrega_falha_desde").limit(1000),
    supabase.from("xml_tarefas").select(COLUNAS_SEM_NOTICIA).eq("status", "entregando").is("entrega_falha", null)
      .lt("entrega_vista_em", new Date(Date.now() - SEM_NOTICIA_HORAS * 3_600_000).toISOString()).order("entrega_vista_em").limit(1000),
    carregarPendenciasMonitor(supabase).catch(() => null),
  ]);
  const recorteConferencias = erroConferencias
    ? (tarefas ?? []).filter((t) => t.status !== "cancelado")
    : (conferencias ?? []).slice(0, LIMITE_CONFERENCIAS);
  const mostrados = new Set<string>();
  const lista: Notificacao[] = [...lembretesMei, ...avisosPastas(bloqueadas ?? [], conferenciasPasta ?? [], admin), ...avisosMonitor(pendenciasMonitor ?? [], admin),
    ...avisosConferenciaXml(recorteConferencias as TarefaComConferencia[], notasTratadas(conferenciasPasta ?? []), mostrados),
    ...avisosNfseRefeita((tarefas ?? []).filter((t) => t.status !== "cancelado")),
    ...(admin ? avisosNfseNaoRefeita(tarefas ?? []) : []),
    ...avisosPdf((tarefas ?? []).filter((t) => t.status !== "cancelado") as unknown as TarefaComPdf[], mostrados)];
  lista.push(...avisosEntregaParada([...(paradas ?? []) as unknown as EntregaParada[],
    ...((semResposta ?? []) as unknown as Parameters<typeof semNoticia>[0][]).map(semNoticia)], admin, Date.now()));
  if (erroParadas || erroSemResposta) {
    lista.push({ id: "entrega:consulta-parcial", tipo: "acao", gravidade: "alerta", titulo: "Entregas ao Drive não conferidas",
      texto: "Não foi possível conferir se há entrega parada. Reabra o sino para tentar novamente.", link: "/painel/agendamentos", quando: null });
  }
  if (erroConferencias || (conferencias?.length ?? 0) > LIMITE_CONFERENCIAS) {
    lista.push({ id: "xml-conferencia:consulta-parcial", tipo: "acao", gravidade: "alerta",
      titulo: "Conferência de XMLs com consulta parcial",
      texto: erroConferencias ? "A consulta ao histórico falhou. Confira os avisos recentes e reabra o sino para tentar novamente."
        : "O sino mostra as conferências mais recentes. Consulte as execuções anteriores e o aviso na pasta da empresa.",
      link: "/painel/agendamentos", quando: null });
  }
  if ((!bloqueadas || !conferenciasPasta || !pendenciasMonitor) && await temRota(supabase)) {
    lista.push({ id: "pastas:consulta-parcial", tipo: "acao", gravidade: "alerta", titulo: "Pastas no Drive com consulta parcial",
      texto: "Não foi possível conferir as empresas sem pasta, as notas em mais de uma versão e as que não entraram. Reabra o sino para tentar novamente.",
      link: "/painel/empresas/pastas", quando: null });
  }

  const outrasAcoes = ((tarefas ?? []) as unknown as TarefaPainel[]).map((t) => {
    const conferencia = lerConferenciaXml(t.detalhes);
    return conferencia ? { ...t, tipos: expandirTipos(t.tipos).filter((tipo) => !conferencia.servicos[tipo] || arquivoPerdido(t.detalhes, tipo)) } : t;
  });
  const r = resumoPainel(outrasAcoes, (agendamentos ?? []) as AgendamentoPainel[]);
  for (const a of r.acoes) {
    const doc = a.ie.length === 14 ? `CNPJ\u00a0${formatarDocumento(a.ie)}` : `IE\u00a0${formatarIe(a.ie)}`;
    lista.push({ id: `acao:${a.ie}:${a.quando ?? ""}`, tipo: "acao", gravidade: "erro", titulo: `${a.nome || "Empresa"} precisa da sua ação`,
      texto: `${doc}. ${a.motivo} ${a.oQueFazer}`, link: a.link, quando: a.quando });
  }

  for (const m of meis) {
    if (m.ano.conferirFontes) {
      lista.push({ id: `mei-fontes:${m.org}:${m.ie}:${ano}`, tipo: "mei", gravidade: "alerta", titulo: `Conferir fontes de ${m.nome}`,
        texto: "O resumo antigo do ATF precisa ser reprocessado antes de somar as NFS-e. O total mostrado é provisório.",
        link: `/painel/mei/${m.ie}?ano=${ano}&org=${m.org}`, quando: null });
      continue;
    }
    for (const medida of ["faturamento", "compras"] as const) {
      const d = m.ano[medida];
      if (!["excedeu20", "excedeu", "atencao", "ritmo"].includes(d.nivel)) continue;
      const n = NIVEIS[d.nivel];
      lista.push({ id: `mei:${m.org}:${m.ie}:${ano}:${medida}:${d.nivel}`, tipo: "mei",
        gravidade: d.nivel === "excedeu20" || d.nivel === "excedeu" ? "erro" : "alerta",
        titulo: `MEI ${m.nome || formatarIe(m.ie)}: ${n.nome.toLowerCase()}`,
        texto: `${medida === "faturamento" ? "Faturamento" : "Compras"} em ${pct(d.pct)} do limite de ${ano}. Mantida a média, chega a ${pct(d.projecao / d.limite)} em dezembro.`,
        link: `/painel/mei/${m.ie}?ano=${ano}`, quando: null });
    }
  }

  for (const c of certificados ?? []) {
    const s = situacaoValidade(c.validade as string | null);
    if (s.classe !== "st-erro" && s.classe !== "st-alerta") continue;
    lista.push({ id: `certificado:${c.id}:${s.nome}`, tipo: "certificado", gravidade: s.vencido ? "erro" : "alerta",
      titulo: `Certificado ${s.vencido ? "vencido" : "vencendo"}: ${(c.nome as string) || formatarDocumento(c.cnpj as string)}`,
      texto: `${s.nome}. Envie o certificado renovado em Certificados para a NFS-e continuar baixando.`,
      link: "/painel/certificados", quando: (c.validade as string | null) ?? null });
  }

  // Monitor Fiscal: empresa sem certificado ou com erro na consulta, e as NF-e destinadas que chegaram nas últimas 24h
  const novasPor = new Map<string, { n: number; quando: string }>();
  for (const x of novasNfe ?? []) {
    const k = `${x.org_id}:${x.cnpj}`;
    const g = novasPor.get(k) ?? { n: 0, quando: "" };
    g.n++;
    if ((x.encontrada_em as string) > g.quando) g.quando = x.encontrada_em as string;
    novasPor.set(k, g);
  }
  // PO-78-37: o aviso fica no sino até alguém do escritório confirmar a ciência na tela da empresa
  for (const s of saltos) {
    if (s.ciente_em || !s.pode_confirmar) continue;
    const trecho = `do nº ${s.de.toLocaleString("pt-BR")} ao nº ${s.ate.toLocaleString("pt-BR")}`;
    lista.push({ id: `salto:${s.monitor_id}:${s.serie}:${s.de}:${s.ate}`, tipo: "monitor", gravidade: "alerta",
      titulo: `Salto na numeração de ${s.nome || "Empresa"}`,
      texto: `${s.modelo === "65" ? "NFC-e" : "NF-e emitida"}, série ${Number(s.serie)}: pulou ${trecho}. Confira e confirme que está ciente.`,
      link: `/painel/monitor/${s.modelo === "65" ? "nfce" : "emitidas"}/${s.monitor_id}`, quando: null });
  }
  for (const m of monitores ?? []) {
    if (m.status === "certificado" || m.status === "erro") {
      // o documento que não abre é tentado todo dia, por até 90 dias: um aviso só, até a mensagem mudar (sem as contagens)
      const mensagem = (m.mensagem as string) || "";
      const marca = mensagem.includes("documento(s) ilegível(is) da SEFAZ (NSU")
        ? mensagem.split(", ").filter((p) => !/^\d+ (nota\(s\)|aguardando|cancelada)/.test(p)).join(", ") : m.ultima_consulta ?? "";
      lista.push({ id: `monitor:${m.id}:${m.status}:${marca}`, tipo: "monitor", gravidade: m.status === "certificado" ? "erro" : "alerta",
        titulo: `Monitor Fiscal: ${m.nome} ${m.status === "certificado" ? "sem certificado válido" : "com erro na consulta"}`,
        texto: (m.mensagem as string) || "Confira o certificado A1 da empresa em Certificados.",
        link: m.status === "certificado" ? "/painel/certificados" : `/painel/monitor/${m.id}`, quando: (m.ultima_consulta as string | null) ?? null });
    }
    const g = novasPor.get(`${m.org_id}:${m.cnpj}`);
    if (g) {
      lista.push({ id: `nfe:${m.id}:${g.quando}`, tipo: "nfe", gravidade: "alerta",
        titulo: `${g.n} NF-e nova${g.n > 1 ? "s" : ""} para ${m.nome}`, texto: "Notas destinadas encontradas pelo Monitor Fiscal nas últimas 24 horas.",
        link: `/painel/monitor/${m.id}`, quando: g.quando });
    }
  }

  const robo = robos[0];
  if (admin && !(robo && Date.now() - Date.parse(robo.ultimo_sinal) < ROBO_ONLINE_SEGUNDOS * 1000)) {
    lista.push({ id: `robo:${robo?.ultimo_sinal ?? "nunca"}`, tipo: "robo", gravidade: "alerta",
      titulo: robo ? "Robô desligado" : "O robô ainda não se conectou",
      texto: robo ? `Último sinal em ${dataHoraBR(robo.ultimo_sinal)}. Sem o robô, nenhum XML novo é baixado; os arquivos já baixados seguem ao Drive se o banco estiver disponível. Só o administrador vê este aviso.` : "Só o administrador vê este aviso.",
      link: "/painel/agendamentos", quando: robo?.ultimo_sinal ?? null });
  } else if (admin) {
    for (const agente of robos) {
      if (Date.now() - Date.parse(agente.ultimo_sinal) >= ROBO_ONLINE_SEGUNDOS * 1000) continue;
      const desde = copiaDriveParadaDesde(agente.info, Date.now());
      const semConsulta = consultaDriveFalhaDesde(agente.info, Date.now());
      if (!desde && semConsulta) {
        lista.push({ id: `drive-sem-consulta:${agente.id}:${semConsulta}`, tipo: "robo", gravidade: "alerta", titulo: "Envio periódico ao Drive interrompido",
          texto: `Desde ${dataHoraBR(semConsulta)} a rotina de envio não consegue conferir no banco os escritórios suspensos. `
            + "Os arquivos aguardam uma nova consulta. Chame o suporte. Só o administrador vê este aviso.",
          link: "/painel/agendamentos", quando: semConsulta });
      }
      const recusados = (agente.info as { drive_recusados?: { quantidade?: unknown; desde?: unknown; exemplos?: unknown } } | null)?.drive_recusados;
      const n = recusados?.quantidade;
      if (Number.isSafeInteger(n) && typeof recusados?.desde === "string") {
        const lugares = Array.isArray(recusados.exemplos) ? recusados.exemplos.join("; ") : "";
        lista.push({ id: `drive-recusados:${agente.id}:${recusados.desde}:${n}`, tipo: "robo", gravidade: "alerta",
          titulo: n === 1 ? "1 arquivo não foi atualizado no Drive" : `${n} arquivos não foram atualizados no Drive`,
          texto: `Desde ${dataHoraBR(recusados.desde)}. O Drive tem uma versão que o robô não reconhece, provavelmente alterada pelo escritório, e ele não a substitui. Combine retirar ou renomear essa cópia: `
            + `a atual vai no envio seguinte, se tiver até 35 dias. Onde: ${lugares}. Só o administrador vê este aviso.`,
          link: "/painel/agendamentos", quando: recusados.desde });
      }
      const copia = desde || semConsulta ? null : avisoDaCopia(agente, (paradas ?? []) as unknown as EntregaParada[], Date.now());
      if (copia) lista.push(copia);
      if (desde) {
        lista.push({ id: `drive-parado:${agente.id}:${desde}`, tipo: "robo", gravidade: "erro", titulo: "Envio ao Drive parado",
          texto: `Desde ${dataHoraBR(desde)} não foi possível conferir os escritórios suspensos no banco, e por segurança nada é enviado. `
            + "Os arquivos ficam guardados no servidor. Chame o suporte. Só o administrador vê este aviso.",
          link: "/painel/agendamentos", quando: desde });
      }
    }
  }

  const peso = (n: Notificacao) => (n.gravidade === "erro" ? 0 : 1);
  return lista.sort((a, b) => peso(a) - peso(b) || (b.quando ?? "").localeCompare(a.quando ?? ""));
}
