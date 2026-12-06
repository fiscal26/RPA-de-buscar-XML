/**
 * Mensagens do robô para a tela. O robô às vezes devolve o erro técnico inteiro (HTTPSConnectionPool, SSLError,
 * caminho do serviço, número do erro). Na tela fica só o que a pessoa precisa saber, em português simples;
 * o texto original vai para "Detalhes técnicos", recolhido, para o suporte.
 */
const TECNICO = /HTTPSConnectionPool|HTTPConnectionPool|SSLError|SSLCertVerification|CERTIFICATE_VERIFY_FAILED|Traceback|Max retries|Caused by|\[Errno|urllib3|requests\.exceptions|NewConnectionError|ConnectTimeout|ReadTimeout|NameResolutionError|\.asmx|_ssl\.c|Exception:/i;

/** Trechos conhecidos que viram frases simples (antes dos dois-pontos de cada parte). */
const TRECHOS: [RegExp, string][] = [
  [/ci[eê]ncia da opera[cç][aã]o n[aã]o registrada/i, "a ciência da operação ainda não pôde ser registrada"],
  [/sem contato com o ambiente nacional/i, "sem contato com o Ambiente Nacional da NF-e"],
  [/sem contato com a sefaz/i, "sem contato com a SEFAZ"],
];

export type MensagemTela = { texto: string; tecnico: string | null };

export function mensagemParaTela(bruta: string | null | undefined): MensagemTela {
  const original = (bruta ?? "").trim();
  if (!original || !TECNICO.test(original)) return { texto: original, tecnico: null };
  const antes = original.slice(0, original.search(TECNICO));
  const partes: string[] = [];
  for (const parte of antes.split(/,\s+(?=\S)/)) {
    // cada parte pode ser "rótulo: causa: causa"; ficam as frases conhecidas ou só o rótulo
    for (const pedaco of parte.split(/:\s*/)) {
      const p = pedaco.trim().replace(/[.;]+$/, "");
      if (!p) continue;
      const conhecido = TRECHOS.find(([re]) => re.test(p));
      const frase = conhecido ? conhecido[1] : p;
      if (!partes.includes(frase)) partes.push(frase);
      if (!conhecido) break; // de um rótulo desconhecido, fica só o começo (antes dos dois-pontos)
    }
  }
  let texto = partes.join(", ");
  // "a ciência ..., sem contato com ..." lê melhor como causa entre parênteses
  texto = texto.replace(/(a ciência da operação ainda não pôde ser registrada), (sem contato com [^,]+)/, "$1 ($2)");
  if (!texto) texto = "A consulta não conseguiu falar com o serviço da SEFAZ";
  texto = texto.charAt(0).toUpperCase() + texto.slice(1);
  return { texto: `${texto}. O robô tenta de novo na próxima consulta.`, tecnico: original };
}
