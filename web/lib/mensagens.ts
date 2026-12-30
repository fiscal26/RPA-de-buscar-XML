/**
 * Mensagens do robô para a tela. O robô às vezes devolve o erro técnico inteiro (HTTPSConnectionPool, SSLError,
 * caminho do serviço, número do erro). Nesses casos a tela mostra só uma mensagem de erro curta, dizendo com quem
 * não houve contato; o texto original vai para "Detalhes técnicos", recolhido, para o suporte.
 */
const TECNICO = /HTTPSConnectionPool|HTTPConnectionPool|SSLError|SSLCertVerification|CERTIFICATE_VERIFY_FAILED|Traceback|Max retries|Caused by|\[Errno|\[WinError|urllib3|requests\.exceptions|NewConnectionError|ConnectTimeout|ReadTimeout|NameResolutionError|\.asmx|_ssl\.c|Exception:/i;

/** Falha ao gravar ou ler um arquivo do robô (disco cheio, arquivo aberto): traz o caminho entre aspas e não é problema da SEFAZ. */
const ARQUIVO = /\[(?:Errno|WinError) \d+\][^:]*: ['"]|\[Errno 28\]/;

/** Com quem o robô tentou falar, pelo texto do erro (o primeiro que casar). */
const SERVICOS: [RegExp, string][] = [
  [/ambiente nacional da nf-?e|nfe\.fazenda\.gov\.br/i, "o Ambiente Nacional da NF-e"],
  [/portal nacional|nfse\.gov\.br|adn\./i, "o Portal Nacional da NFS-e"],
  [/sefaz|svrs|receita\.pb|atf/i, "a SEFAZ"],
];

export type MensagemTela = { texto: string; tecnico: string | null };

export function mensagemParaTela(bruta: string | null | undefined): MensagemTela {
  const original = (bruta ?? "").trim();
  if (!original || !TECNICO.test(original)) return { texto: original, tecnico: null };
  if (ARQUIVO.test(original) && !/HTTPS?ConnectionPool/.test(original)) {
    return { texto: "O robô não conseguiu gravar os arquivos. Agende de novo; se repetir, fale com a LotiVisse.", tecnico: original };
  }
  const servico = SERVICOS.find(([re]) => re.test(original))?.[1] ?? "o serviço consultado";
  return { texto: `Não foi possível contato com ${servico}.`, tecnico: original };
}
