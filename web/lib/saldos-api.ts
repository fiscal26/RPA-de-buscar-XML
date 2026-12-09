// Saldos das APIs pagas, para o painel do administrador. O processo para quando o saldo acaba:
// - 2Captcha: o robô lê o saldo a cada 30 minutos (getbalance) e grava em xml_api_saldos;
// - Meu Danfe: não tem consulta de saldo; o robô grava os XML baixados no mês e o aviso de créditos/API Key;
// - Brevo: o portal lê créditos por modalidade e período da conta (GET /v3/account) com a BREVO_API_KEY, só no servidor.

export type Nivel = "ok" | "baixo" | "acabou" | "problema" | "sem-leitura";
export type Servico = "2captcha" | "meudanfe" | "brevo";

export type LinhaSaldo = {
  servico: "2captcha" | "meudanfe"; saldo: number | null; unidade: string; uso_mes: number; mes: string;
  aviso: string; aviso_em: string | null; atualizado_em: string; saldo_lido_em?: string | null;
};

export type CartaoSaldo = {
  servico: Servico; nome: string; uso: string; nivel: Nivel; titulo: string; valor: string; detalhe: string;
  recarga: { rotulo: string; href: string };
};

export type PlanoBrevo = { tipo: string; creditos: number; inicio?: string; fim?: string };
export type LeituraBrevo = { planos?: PlanoBrevo[]; erro?: string };

export const DOISCAPTCHA_BAIXO = 3;        // dólares: ~3 mil captchas
export const DOISCAPTCHA_ACABOU = 0.05;
export const BREVO_BAIXO = 50;             // envios
export const PRECO_MEUDANFE = 0.03;        // referência para estimativa; não é débito conciliado
const LEITURA_VELHA_MS = 2 * 60 * 60 * 1000; // o robô lê a cada 30 min; 2 h sem leitura = robô parado

const TITULOS: Record<Nivel, string> = {
  ok: "Saldo suficiente", baixo: "Saldo baixo", acabou: "Saldo esgotado", problema: "Precisa de atenção", "sem-leitura": "Sem leitura recente",
};

const dolar = (v: number) => v.toLocaleString("pt-BR", { style: "currency", currency: "USD" });
const real = (v: number) => v.toLocaleString("pt-BR", { style: "currency", currency: "BRL" });
const dataHora = (iso: string) =>
  new Date(iso).toLocaleString("pt-BR", { timeZone: "America/Sao_Paulo", dateStyle: "short", timeStyle: "short" });
const mesAtual = (agora: Date) =>
  new Intl.DateTimeFormat("en-CA", { timeZone: "America/Sao_Paulo", year: "numeric", month: "2-digit" }).format(agora);
const frase = (t: string) => t.charAt(0).toUpperCase() + t.slice(1);
const mesBR = (aaaaMm: string) => `${aaaaMm.slice(5, 7)}/${aaaaMm.slice(0, 4)}`;

export function cartaoDoisCaptcha(l: LinhaSaldo | undefined, agora: Date): CartaoSaldo {
  const base = { servico: "2captcha" as const, nome: "2Captcha", uso: "Captcha da consulta pública da NFC-e",
    recarga: { rotulo: "Adicionar saldo no 2Captcha", href: "https://2captcha.com/pay" } };
  if (!l) {
    return { ...base, nivel: "sem-leitura", titulo: TITULOS["sem-leitura"], valor: "—",
      detalhe: "O robô lê o saldo a cada 30 minutos quando a chave do 2Captcha está no config.json." };
  }
  const numeroSaldo = l.saldo === null ? NaN : Number(l.saldo);
  const saldo = Number.isFinite(numeroSaldo) && numeroSaldo >= 0 ? numeroSaldo : null;
  const valor = saldo === null ? "—" : dolar(saldo);
  const horario = l.saldo_lido_em;
  const leitura = Date.parse(horario ?? "");
  const ultima = horario && Number.isFinite(leitura)
    ? `Última leitura válida em ${dataHora(horario)}.`
    : "Horário da última leitura válida indisponível.";
  if (l.aviso || saldo === null) {
    const falha = /recusou a chave/i.test(l.aviso) ? "O 2Captcha recusou a chave." : "O robô não conseguiu ler o saldo.";
    return { ...base, nivel: "problema", titulo: TITULOS.problema, valor,
      detalhe: `${falha} Tentativa em ${dataHora(l.atualizado_em)}. ${ultima}` };
  }
  if (!Number.isFinite(leitura) || leitura > agora.getTime() || agora.getTime() - leitura > LEITURA_VELHA_MS) {
    return { ...base, nivel: "sem-leitura", titulo: TITULOS["sem-leitura"], valor,
      detalhe: `${ultima} Confira se o robô está ligado.` };
  }
  const nivel: Nivel = saldo <= DOISCAPTCHA_ACABOU ? "acabou" : saldo < DOISCAPTCHA_BAIXO ? "baixo" : "ok";
  const detalhe = nivel === "ok" ? ultima
    : `${ultima} Sem saldo, a NFC-e fica sem o DANFE da consulta pública.`;
  return { ...base, nivel, titulo: TITULOS[nivel], valor, detalhe };
}

export function cartaoMeuDanfe(l: LinhaSaldo | undefined, agora: Date): CartaoSaldo {
  const base = { servico: "meudanfe" as const, nome: "Meu Danfe", uso: "XML das NF-e emitidas",
    recarga: { rotulo: "Comprar créditos no Meu Danfe", href: "https://meudanfe.com.br" } };
  if (!l) {
    return { ...base, nivel: "sem-leitura", titulo: TITULOS["sem-leitura"], valor: "—",
      detalhe: "Ainda não houve download pelo Meu Danfe. O uso aparece aqui depois da primeira rodada." };
  }
  const mes = mesAtual(agora);
  const usos = l.uso_mes;
  const periodo = l.mes === mes ? "no mês" : `em ${mesBR(l.mes)} (último registro)`;
  const valor = `Estimativa: ${real(usos * PRECO_MEUDANFE)} ${periodo}`;
  const estimativa = `Referência de ${real(PRECO_MEUDANFE)} por XML reportado; não é cobrança confirmada nem saldo disponível.`;
  if (l.aviso) {
    const creditos = /cr[ée]dito/i.test(l.aviso);
    return { ...base, nivel: creditos ? "acabou" : "problema", titulo: creditos ? "Créditos esgotados" : TITULOS.problema, valor,
      detalhe: `${frase(l.aviso)}${l.aviso_em ? ` (desde ${dataHora(l.aviso_em)})` : ""}. Os XML das NF-e emitidas ficam parados até resolver. ${estimativa}` };
  }
  return { ...base, nivel: l.mes === mes ? "ok" : "sem-leitura", titulo: l.mes === mes ? "Uso informado" : "Sem uso informado no mês atual", valor,
    detalhe: `${usos} XML baixados em ${mesBR(l.mes)}. O Meu Danfe não informa o saldo pela API: confira na Área do Cliente. ${estimativa}` };
}

const MODALIDADES: Record<string, string> = { free: "Gratuito", payAsYouGo: "Pré-pago", subscription: "Assinatura" };
const periodoBrevo = (p: PlanoBrevo) => {
  const data = (s?: string) => {
    if (!s) return null;
    const n = Number(s);
    const d = new Date(Number.isFinite(n) ? n * 1000 : s);
    return Number.isFinite(d.getTime()) ? d.toLocaleDateString("pt-BR", { timeZone: "America/Sao_Paulo" }) : null;
  };
  return `início ${data(p.inicio) ?? "não informado"}, fim ${data(p.fim) ?? "não informado"}`;
};

export function cartaoBrevo(r: LeituraBrevo): CartaoSaldo {
  const base = { servico: "brevo" as const, nome: "Brevo", uso: "Créditos de e-mail informados pela conta",
    recarga: { rotulo: "Ver plano no Brevo", href: "https://app.brevo.com/billing" } };
  if (!r.planos?.length) {
    return { ...base, nivel: r.erro === "sem-chave" ? "sem-leitura" : "problema", titulo: "Créditos indisponíveis", valor: "—",
      detalhe: r.erro === "sem-chave" ? "Falta a BREVO_API_KEY nas variáveis de ambiente da Vercel."
        : `Não foi possível ler os créditos de e-mail agora (${r.erro ?? "sem resposta"}).` };
  }
  return { ...base, nivel: r.planos.every((p) => p.creditos === 0) ? "baixo" : "sem-leitura", titulo: "Créditos por modalidade",
    valor: r.planos.map((p) => `${MODALIDADES[p.tipo]}: ${p.creditos.toLocaleString("pt-BR")} créditos`).join(" · "),
    detalhe: r.planos.map((p) => `${MODALIDADES[p.tipo]}: ${periodoBrevo(p)}.`).join(" ")
      + " Modalidades e períodos não são somados. Estes dados não confirmam a cota disponível para envio transacional; confira o plano na Brevo." };
}

type Buscar = (url: string, init: { headers: Record<string, string>; cache: "no-store"; redirect: "error"; signal: AbortSignal }) =>
  Promise<{ ok: boolean; status: number; json: () => Promise<unknown> }>;

/** Planos de e-mail do GET /v3/account. SMS também usa sendLimit, em outra unidade. */
const PLANOS_EMAIL = new Set(["free", "payAsYouGo", "subscription"]);

export async function lerBrevo(chave: string | undefined, buscar: Buscar): Promise<LeituraBrevo> {
  if (!chave) return { erro: "sem-chave" };
  try {
    const r = await buscar("https://api.brevo.com/v3/account", {
      headers: { "api-key": chave, accept: "application/json" }, cache: "no-store", redirect: "error", signal: AbortSignal.timeout(4000),
    });
    if (!r.ok) return { erro: `HTTP ${r.status}` };
    const dados = await r.json() as { plan?: unknown } | null;
    const planos: unknown[] = Array.isArray(dados?.plan) ? dados.plan : [];
    const planosEmail: PlanoBrevo[] = [];
    for (const plano of planos) {
      if (!plano || typeof plano !== "object") continue;
      const p = plano as { type?: unknown; creditsType?: unknown; credits?: unknown; startDate?: unknown; endDate?: unknown };
      if (typeof p.type !== "string" || !PLANOS_EMAIL.has(p.type) || p.creditsType !== "sendLimit") continue;
      if (typeof p.credits !== "number" || !Number.isSafeInteger(p.credits) || p.credits < 0) {
        return { erro: "saldo de e-mail inválido" };
      }
      planosEmail.push({ tipo: p.type, creditos: p.credits,
        ...(typeof p.startDate === "string" ? { inicio: p.startDate } : {}),
        ...(typeof p.endDate === "string" ? { fim: p.endDate } : {}) });
    }
    return planosEmail.length ? { planos: planosEmail } : { erro: "saldo de e-mail indisponível" };
  } catch {
    return { erro: "falha de conexão" };
  }
}

export const cartoesComAlerta = (cartoes: CartaoSaldo[]) => cartoes.filter((c) => c.nivel === "acabou" || c.nivel === "baixo" || c.nivel === "problema");
