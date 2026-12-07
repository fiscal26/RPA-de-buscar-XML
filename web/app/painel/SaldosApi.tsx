import Icone from "@/components/Icones";
import { contexto } from "@/lib/sessao";
import { cartaoBrevo, cartaoDoisCaptcha, cartaoMeuDanfe, cartoesComAlerta, lerBrevo, type CartaoSaldo, type LinhaSaldo,
  type Nivel } from "@/lib/saldos-api";
import css from "./visao-geral.module.css";

const ESTADO: Record<Nivel, string> = { ok: "st-ok", baixo: "st-alerta", acabou: "st-erro", problema: "st-erro", "sem-leitura": "st-neutro" };
const semTabela = (codigo?: string) => codigo === "42P01" || codigo === "PGRST205";
const COLUNAS_SALDO = "servico, saldo, unidade, uso_mes, mes, aviso, aviso_em, atualizado_em";

export type Saldos = { cartoes: CartaoSaldo[]; alertas: CartaoSaldo[]; erro: "" | "sem-tabela" | "leitura" };

/** Lê o que o robô gravou (2Captcha, Meu Danfe) e o saldo do Brevo, no servidor. */
export async function carregarSaldos(supabase: Awaited<ReturnType<typeof contexto>>["supabase"]): Promise<Saldos> {
  const carregarDoBanco = async () => {
    const resultado = await supabase.from("xml_api_saldos").select(`${COLUNAS_SALDO}, saldo_lido_em`);
    if (resultado.error?.code === "42703" || resultado.error?.code === "PGRST204") {
      // Entre a publicação web e a migração, mostrar o saldo anterior sem afirmar a idade.
      return supabase.from("xml_api_saldos").select(COLUNAS_SALDO);
    }
    return resultado;
  };
  const [{ data, error }, brevo] = await Promise.all([
    carregarDoBanco(),
    lerBrevo(process.env.BREVO_API_KEY, fetch),
  ]);
  const agora = new Date();
  const linhas = new Map(((data ?? []) as LinhaSaldo[]).map((l) => [l.servico, l]));
  const cartoes = [cartaoMeuDanfe(linhas.get("meudanfe"), agora), cartaoDoisCaptcha(linhas.get("2captcha"), agora), cartaoBrevo(brevo)];
  return { cartoes, alertas: cartoesComAlerta(cartoes), erro: !error ? "" : semTabela(error.code) ? "sem-tabela" : "leitura" };
}

export const textoAlerta = (n: number) => (n === 1 ? "1 serviço pago precisa de atenção" : `${n} serviços pagos precisam de atenção`);

/** Saldos das APIs pagas (só o administrador): quando um saldo acaba, aquela parte do processo para. */
export default function SaldosApi({ saldos: { cartoes, alertas, erro } }: { saldos: Saldos }) {
  return (
    <section className={css.secao} id="saldos" aria-labelledby="titulo-saldos">
      <div className={css.secaoTopo}>
        <h2 id="titulo-saldos">Saldos das APIs pagas</h2>
        {alertas.length > 0 && <span className={css.contagem}><Icone nome="alerta" tamanho={16} />{textoAlerta(alertas.length)}</span>}
      </div>
      {erro && (
        <p className="faixa alerta" role="status">
          {erro === "sem-tabela"
            ? <>O painel de saldos ainda não foi ativado neste banco: rode a migração <code>20261207130000_saldos_api.sql</code> no Supabase.</>
            : "Não foi possível ler os saldos gravados pelo robô agora. Atualize a página em alguns minutos."}
        </p>
      )}
      <ul className={css.saldos}>
        {cartoes.map((c) => (
          <li key={c.servico} className={css.saldo} data-nivel={c.nivel}>
            <div className={css.saldoTopo}>
              <div>
                <h3>{c.nome}</h3>
                <p className={css.saldoUso}>{c.uso}</p>
              </div>
              <span className={`status ${ESTADO[c.nivel]}`}>{c.titulo}</span>
            </div>
            <p className={css.saldoValor}>{c.valor}</p>
            <p className={css.saldoDetalhe}>{c.detalhe}</p>
            <a className={css.saldoRecarga} href={c.recarga.href} target="_blank" rel="noopener noreferrer">
              {c.recarga.rotulo}<Icone nome="externo" tamanho={15} /><span className="sr"> (abre em nova aba)</span>
            </a>
          </li>
        ))}
      </ul>
    </section>
  );
}
