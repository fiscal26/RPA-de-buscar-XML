import Link from "next/link";
import AutoRefresh from "@/components/AutoRefresh";
import Icone from "@/components/Icones";
import { contexto } from "@/lib/sessao";
import { carregarEmpresasNfce, carregarResumoNfce } from "@/lib/nfce-dados";
import { competenciaBR, mesDe, reais } from "@/lib/nfce";
import TabelaEmpresasNfce, { type LinhaEmpresaNfce } from "./TabelaEmpresasNfce";
import AdicionarNfce from "./AdicionarNfce";

const numero = (n: number) => n.toLocaleString("pt-BR");

export default async function MonitorNfce() {
  const { supabase, perfil, admin } = await contexto();
  const gerencia = admin || perfil.papel === "gestor";
  const mes = mesDe();
  const [a, m] = mes.split("-").map(Number);
  const inicio = new Date(Date.UTC(a, m - 1, 1, 3)).toISOString();
  const fim = new Date(Date.UTC(a, m, 1, 3)).toISOString();
  const [{ dados: empresas, pendente }, resumo, organizacoes] = await Promise.all([
    carregarEmpresasNfce(supabase), carregarResumoNfce(supabase, inicio, fim),
    admin ? supabase.from("organizacoes").select("id, nome").eq("ativo", true).order("nome").then((r) => r.data ?? []) : Promise.resolve([]),
  ]);

  const linhas: LinhaEmpresaNfce[] = empresas.map((e) => {
    const r = resumo.get(`${e.org_id}:${e.cnpj}`);
    return { ...e, organizacao: e.organizacoes?.nome ?? "", series: (r?.series ?? []).filter(Boolean).sort(),
      notas: r?.notas ?? 0, valor: r?.valor ?? 0, canceladas: r?.canceladas ?? 0, pendentes: r?.conferir ?? 0 };
  });
  const total = linhas.reduce((t, l) => ({ notas: t.notas + l.notas, valor: t.valor + l.valor, canceladas: t.canceladas + l.canceladas,
    pendentes: t.pendentes + l.pendentes }), { notas: 0, valor: 0, canceladas: 0, pendentes: 0 });

  return (
    <>
      <AutoRefresh ativo={empresas.some((e) => e.status === "processando")} segundos={10} />
      <div className="cabeca-pagina">
        <div>
          <p className="sobretitulo">Monitor Fiscal</p>
          <h1>NFC-e (65) <span className="titulo-detalhe">· Cupons de venda</span> <span className="selo-beta" title="Em teste: confira os totais">Beta</span></h1>
          <p className="suave">
            O robô acompanha a numeração de cada série com o certificado A1 da empresa, confere a situação de cada cupom
            na SEFAZ e entrega o PDF, o DANFC-e e o XML de importação da competência.
          </p>
        </div>
        {gerencia && !pendente && <AdicionarNfce organizacoes={admin ? (organizacoes as { id: string; nome: string }[]) : undefined} />}
      </div>

      {pendente && (
        <div className="faixa alerta" role="status">
          O Monitor NFC-e ainda não foi ativado neste banco: rode a migração <code>20261202120000_monitor_nfce.sql</code> no Supabase.
        </div>
      )}

      <div className="painel-numeros nfce-numeros">
        <div className="numero-cartao">
          <span className="numero-icone"><Icone nome="empresas" /></span>
          <span className="nome">Empresas monitoradas</span>
          <span className="valor">{numero(empresas.filter((e) => e.ativo).length)}</span>
        </div>
        <div className="numero-cartao">
          <span className="numero-icone"><Icone nome="cupom" /></span>
          <span className="nome">NFC-e em {competenciaBR(mes)}</span>
          <span className="valor">{numero(total.notas)}</span>
          {total.canceladas > 0 && <span className="suave">{numero(total.canceladas)} cancelada{total.canceladas > 1 ? "s" : ""}</span>}
        </div>
        <div className="numero-cartao">
          <span className="numero-icone"><Icone nome="mei" /></span>
          <span className="nome">Vendas autorizadas em {competenciaBR(mes)}</span>
          <span className="valor valor-moeda">{reais(total.valor)}</span>
        </div>
        <div className="numero-cartao">
          <span className="numero-icone"><Icone nome="alerta" /></span>
          <span className="nome">A conferir</span>
          <span className="valor">{numero(total.pendentes)}</span>
          <span className="suave">notas sem XML de importação pronto</span>
        </div>
      </div>

      <section className={linhas.length ? "cartao cartao-solto" : "cartao"}>
        <TabelaEmpresasNfce linhas={linhas} admin={admin} vazio={
          <div className="vazio-nfce">
            <span className="vazio-icone"><Icone nome="cupom" tamanho={28} /></span>
            <h2>Nenhuma empresa no Monitor NFC-e</h2>
            <p className="suave">
              {gerencia ? "Use “Adicionar empresa”: informe o CNPJ, uma NFC-e de cada série e envie um XML autorizado da empresa."
                : "Peça ao gestor do escritório para incluir as empresas."}{" "}
              A empresa precisa do certificado A1 dela (ou da matriz) em <Link href="/painel/certificados">Certificados</Link>.
            </p>
          </div>
        } />
      </section>
    </>
  );
}
