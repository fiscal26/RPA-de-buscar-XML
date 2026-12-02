import Link from "next/link";
import Icone from "@/components/Icones";
import { contexto } from "@/lib/sessao";
import { carregarEmpresasNfce, carregarNotasNfce } from "@/lib/nfce-dados";
import { competenciaBR, limitesMes, mesDe, reais, resumir } from "@/lib/nfce";
import TabelaEmpresasNfce, { type LinhaEmpresaNfce } from "./TabelaEmpresasNfce";
import AdicionarNfce from "./AdicionarNfce";

const numero = (n: number) => n.toLocaleString("pt-BR");

export default async function MonitorNfce() {
  const { supabase, perfil, admin } = await contexto();
  const gerencia = admin || perfil.papel === "gestor";
  const mes = mesDe();
  const [de, ate] = limitesMes(mes);
  const [{ dados: empresas, pendente }, notas] = await Promise.all([carregarEmpresasNfce(supabase), carregarNotasNfce(supabase, de, ate)]);

  const porEmpresa = new Map<string, typeof notas>();
  for (const n of notas) {
    const k = `${n.org_id}:${n.cnpj}`;
    porEmpresa.set(k, [...(porEmpresa.get(k) ?? []), n]);
  }
  const linhas: LinhaEmpresaNfce[] = empresas.map((e) => {
    const doMes = porEmpresa.get(`${e.org_id}:${e.cnpj}`) ?? [];
    return { ...e, organizacao: e.organizacoes?.nome ?? "", series: [...new Set(doMes.map((n) => n.serie))].sort(), ...resumir(doMes) };
  });
  const total = resumir(notas.filter((n) => empresas.some((e) => e.org_id === n.org_id && e.cnpj === n.cnpj)));

  return (
    <>
      <div className="cabeca-pagina">
        <div>
          <p className="sobretitulo">Monitor Fiscal</p>
          <h1>NFC-e (65) <span className="titulo-detalhe">· Cupons de venda</span></h1>
          <p className="suave">
            O robô acompanha a numeração de cada série com o certificado A1 da empresa, confere a situação de cada cupom
            na SEFAZ e entrega o PDF, o DANFC-e e o XML de importação da competência.
          </p>
        </div>
        {gerencia && <AdicionarNfce />}
      </div>

      {pendente && (
        <div className="faixa alerta" role="status">
          O Monitor NFC-e ainda não foi ativado neste banco. As telas já funcionam; as empresas aparecem aqui depois da ativação.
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
          <span className="suave">notas sem XML de importação</span>
        </div>
      </div>

      <section className="cartao">
        <TabelaEmpresasNfce linhas={linhas} admin={admin} vazio={
          <div className="vazio-nfce">
            <span className="vazio-icone"><Icone nome="cupom" tamanho={28} /></span>
            <h2>Nenhuma empresa no Monitor NFC-e</h2>
            <p className="suave">
              {gerencia ? "Use “Adicionar empresa”: escolha o CNPJ, informe uma NFC-e de cada série e envie um XML autorizado da empresa."
                : "Peça ao gestor do escritório para incluir as empresas."}{" "}
              A empresa precisa do certificado A1 dela em <Link href="/painel/certificados">Certificados</Link>.
            </p>
          </div>
        } />
      </section>
    </>
  );
}
