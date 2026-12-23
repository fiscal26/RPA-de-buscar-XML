"use client";

import Link from "next/link";
import { useDeferredValue, useState, type ReactNode } from "react";
import Tabela from "@/components/ui/Tabela";
import Paginacao from "@/components/ui/Paginacao";
import Icone from "@/components/Icones";
import { dataHoraBR, formatarDocumento, iniciais } from "@/lib/documentos";
import { reais } from "@/lib/nfce";
import { SITUACAO_EMPRESA_EMITIDAS, type EmpresaEmitidas, type ResumoEmitidas } from "@/lib/nfe-emitidas";

export type LinhaEmpresaEmitidas = EmpresaEmitidas & ResumoEmitidas & { organizacao: string; series: string[] };

const TAMANHO = 25;

/** Empresas com captura de NF-e emitidas e os números do mês; a linha leva às notas da empresa. */
export default function TabelaEmpresasEmitidas({ linhas, admin, vazio }: { linhas: LinhaEmpresaEmitidas[]; admin: boolean; vazio: ReactNode }) {
  const [filtro, setFiltro] = useState("");
  const [pagina, setPagina] = useState(1);
  const termo = useDeferredValue(filtro).trim().toLowerCase();
  const digitos = termo.replace(/\D/g, "");
  const visiveis = linhas.filter((x) => !termo || x.nome.toLowerCase().includes(termo) || (digitos && x.cnpj.includes(digitos))
    || x.codigo.toLowerCase() === termo);
  const atual = Math.min(pagina, Math.max(1, Math.ceil(visiveis.length / TAMANHO)));
  if (!linhas.length) return <>{vazio}</>;
  return (
    <>
      <div className="cartao-topo">
        <h2 className="titulo-cartao">Selecionar empresa</h2>
        <div className="busca-com-icone">
          <Icone nome="busca" tamanho={18} />
          <input type="search" placeholder="Buscar empresa (nome ou CNPJ)" value={filtro} aria-label="Buscar empresa nas NF-e emitidas"
            onChange={(e) => { setFiltro(e.target.value); setPagina(1); }} />
        </div>
      </div>
      <Tabela rotulo="Empresas com captura de NF-e emitidas">
        <table className="tabela-nfce-empresas">
          <caption className="sr">Empresas com captura de NF-e emitidas</caption>
          <thead>
            <tr>
              {admin && <th scope="col">Organização</th>}
              <th scope="col">Empresa</th><th scope="col">UF</th><th scope="col">Séries</th>
              <th scope="col" className="num">NF-e no mês</th><th scope="col" className="num">Faturado no mês</th>
              <th scope="col">Última nota</th><th scope="col">Situação</th><th scope="col"><span className="sr">Abrir</span></th>
            </tr>
          </thead>
          <tbody>
            {visiveis.slice((atual - 1) * TAMANHO, atual * TAMANHO).map((x) => {
              const s = SITUACAO_EMPRESA_EMITIDAS[x.status] ?? SITUACAO_EMPRESA_EMITIDAS.fila;
              return (
                <tr key={x.id} className={x.ativo ? "" : "inativo"}>
                  {admin && <td className="organizacao">{x.organizacao}</td>}
                  <td className="nome-empresa cel-titulo">
                    <span className="com-avatar"><span className="avatar-q" aria-hidden="true">{iniciais(x.nome)}</span>
                      <span><Link href={`/painel/monitor/emitidas/${x.id}`} className="link-linha">{x.nome}</Link>
                        <small className="suave doc">{formatarDocumento(x.cnpj)}{x.codigo && ` · ID ${x.codigo}`}</small></span></span>
                  </td>
                  <td className="uf">{x.uf || <span className="suave">—</span>}</td>
                  <td>{x.series.length ? x.series.map(Number).join(", ") : <span className="suave">—</span>}</td>
                  <td className="num">{x.notas.toLocaleString("pt-BR")}
                    {x.canceladas > 0 && <small className="suave"> {x.canceladas} canc.</small>}</td>
                  <td className="num sem-quebra"><span className="valor-destaque">{reais(x.valor)}</span></td>
                  <td className="sem-quebra">{x.ultima_nota_em ? dataHoraBR(x.ultima_nota_em) : <span className="suave">—</span>}</td>
                  <td className="situacao">
                    <span className={`status ${s.classe}`}>{s.nome}</span>
                    {x.semXml > 0 && <span className="status st-alerta">{x.semXml} sem XML</span>}
                  </td>
                  <td className="cel-acoes">
                    <Link href={`/painel/monitor/emitidas/${x.id}`} className="botao secundario botao-icone" aria-label={`Notas emitidas de ${x.nome}`}
                      data-dica="Ver notas"><Icone nome="seta" tamanho={18} /></Link>
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </Tabela>
      {!visiveis.length && <p className="listagem-vazia" role="status">Nenhuma empresa encontrada. Tente outro nome ou CNPJ.</p>}
      <Paginacao total={visiveis.length} pagina={atual} tamanho={TAMANHO} aoMudar={setPagina} rotulo="Paginação das empresas" />
    </>
  );
}
