import Link from "next/link";
import AutoRefresh from "@/components/AutoRefresh";
import Icone from "@/components/Icones";
import { contexto } from "@/lib/sessao";
import { carregarEmpresasEmitidas, carregarResumoEmitidas } from "@/lib/nfe-emitidas-dados";
import { competenciaBR, mesDe, reais } from "@/lib/nfce";
import { UF_NFE_EMITIDAS } from "@/lib/nfe-emitidas";
import { listaUfs } from "@/lib/ufs-svrs";
import AbasNfe from "../AbasNfe";
import AdicionarEmitidas from "./AdicionarEmitidas";
import TabelaEmpresasEmitidas, { type LinhaEmpresaEmitidas } from "./TabelaEmpresasEmitidas";

const numero = (n: number) => n.toLocaleString("pt-BR");

export default async function NfeEmitidas() {
  const { supabase, perfil, admin } = await contexto();
  const gerencia = admin || perfil.papel === "gestor";
  const mes = mesDe();
  const [a, m] = mes.split("-").map(Number);
  const inicio = new Date(Date.UTC(a, m - 1, 1, 3)).toISOString();
  const fim = new Date(Date.UTC(a, m, 1, 3)).toISOString();
  const [{ dados: empresas, pendente }, resumo, organizacoes] = await Promise.all([
    carregarEmpresasEmitidas(supabase), carregarResumoEmitidas(supabase, inicio, fim),
    admin ? supabase.from("organizacoes").select("id, nome").eq("ativo", true).order("nome").then((r) => r.data ?? []) : Promise.resolve([]),
  ]);

  const linhas: LinhaEmpresaEmitidas[] = empresas.map((e) => {
    const r = resumo.get(`${e.org_id}:${e.cnpj}`);
    return { ...e, organizacao: e.organizacoes?.nome ?? "", series: (r?.series ?? []).filter(Boolean).sort(),
      notas: r?.notas ?? 0, valor: r?.valor ?? 0, canceladas: r?.canceladas ?? 0, semXml: r?.sem_xml ?? 0 };
  });
  const total = linhas.reduce((t, l) => ({ notas: t.notas + l.notas, valor: t.valor + l.valor, semXml: t.semXml + l.semXml }),
    { notas: 0, valor: 0, semXml: 0 });
  const semReferencia = empresas.filter((e) => e.ativo && e.status === "referencia").length;

  return (
    <>
      <AutoRefresh ativo={empresas.some((e) => e.status === "processando")} segundos={10} />
      <div className="cabeca-pagina">
        <div>
          <p className="sobretitulo">Monitor Fiscal</p>
          <h1>NF-e (55) <span className="titulo-detalhe">· Emitidas</span></h1>
          <p className="suave">
            A partir de uma nota de referência por série, o robô acompanha a numeração com o certificado A1 da empresa, confere a situação
            de cada NF-e na SEFAZ e traz o XML autorizado e o DANFE.
          </p>
        </div>
        {gerencia && !pendente && <AdicionarEmitidas organizacoes={admin ? (organizacoes as { id: string; nome: string }[]) : undefined} />}
      </div>
      <AbasNfe atual="emitidas" />

      {pendente && (
        <div className="faixa alerta" role="status">
          A captura de NF-e emitidas ainda não foi ativada neste banco: rode a migração <code>20261206120000_monitor_nfe_emitidas.sql</code> no Supabase.
        </div>
      )}

      <div className="painel-numeros nfce-numeros">
        <div className="numero-cartao">
          <span className="numero-icone"><Icone nome="empresas" /></span>
          <span className="nome">Empresas com captura</span>
          <span className="valor">{numero(empresas.filter((e) => e.ativo).length)}</span>
          {semReferencia > 0 && <span className="suave texto-alerta">{numero(semReferencia)} sem nota de referência</span>}
        </div>
        <div className="numero-cartao">
          <span className="numero-icone"><Icone nome="saida" /></span>
          <span className="nome">NF-e emitidas em {competenciaBR(mes)}</span>
          <span className="valor">{numero(total.notas)}</span>
        </div>
        <div className="numero-cartao">
          <span className="numero-icone"><Icone nome="mei" /></span>
          <span className="nome">Faturado (autorizadas)</span>
          <span className="valor valor-moeda">{reais(total.valor)}</span>
        </div>
        <div className="numero-cartao">
          <span className="numero-icone"><Icone nome="alerta" /></span>
          <span className="nome">Sem XML</span>
          <span className="valor">{numero(total.semXml)}</span>
          <span className="suave">autorizadas que ainda esperam o XML</span>
        </div>
      </div>

      <section className={linhas.length ? "cartao cartao-solto" : "cartao"}>
        <TabelaEmpresasEmitidas linhas={linhas} admin={admin} vazio={
          <div className="vazio-nfce">
            <span className="vazio-icone"><Icone nome="saida" tamanho={28} /></span>
            <h2>Nenhuma empresa com captura de NF-e emitidas</h2>
            <p className="suave">
              {gerencia ? "Use “Ligar captura de empresa”: informe o CNPJ e a chave (ou o XML) de uma NF-e emitida de cada série."
                : "Peça ao gestor do escritório para ligar a captura das empresas."}{" "}
              A empresa precisa do certificado A1 dela (ou da matriz) em <Link href="/painel/certificados">Certificados</Link>.
              Hoje a captura funciona para {listaUfs(UF_NFE_EMITIDAS)}.
            </p>
          </div>
        } />
      </section>
    </>
  );
}
