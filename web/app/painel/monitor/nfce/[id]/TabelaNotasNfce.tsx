"use client";

import { useState } from "react";
import Tabela from "@/components/ui/Tabela";
import Paginacao from "@/components/ui/Paginacao";
import Icone from "@/components/Icones";
import { dataHoraBR } from "@/lib/documentos";
import { SITUACAO_NFCE, chaveEmGrupos, consumidor, reais, type NotaNfce } from "@/lib/nfce";

const TAMANHO = 50;

/** As NFC-e do filtro, com a situação, os arquivos de cada uma e o menu de ações. */
export default function TabelaNotasNfce({ notas }: { notas: NotaNfce[] }) {
  const [pagina, setPagina] = useState(1);
  const atual = Math.min(pagina, Math.max(1, Math.ceil(notas.length / TAMANHO)));
  if (!notas.length) {
    return <p className="listagem-vazia" role="status">Nenhuma NFC-e neste filtro. Mude o período ou limpe a busca.</p>;
  }
  return (
    <>
      <Tabela rotulo="NFC-e da empresa">
        <table className="tabela-nfce">
          <caption className="sr">NFC-e da empresa</caption>
          <thead>
            <tr>
              <th scope="col">Número</th><th scope="col">Série</th><th scope="col">Emissão</th><th scope="col">Consumidor</th>
              <th scope="col" className="num">Valor</th><th scope="col">Situação</th><th scope="col">Arquivos</th>
              <th scope="col"><span className="sr">Ações</span></th>
            </tr>
          </thead>
          <tbody>
            {notas.slice((atual - 1) * TAMANHO, atual * TAMANHO).map((n) => {
              const s = SITUACAO_NFCE[n.situacao] ?? SITUACAO_NFCE.autorizada;
              const doc = consumidor(n.consumidor_doc);
              return (
                <tr key={n.chave} className={n.situacao === "cancelada" ? "nota-cancelada" : ""}>
                  <td className="numero-nota">
                    {n.numero}
                    {n.reaproveitada && <span className="marca-fora" title="Número emitido fora da sequência da série">fora da sequência</span>}
                  </td>
                  <td>{Number(n.serie)}</td>
                  <td>{n.emissao ? dataHoraBR(n.emissao) : "—"}</td>
                  <td>{doc ? <span className="doc">{doc}{n.consumidor_nome && <small className="suave"> {n.consumidor_nome}</small>}</span>
                    : <span className="suave">Consumidor não identificado</span>}</td>
                  <td className="num"><strong>{n.valor === null ? "—" : reais(Number(n.valor))}</strong></td>
                  <td>
                    <span className={`status ${s.classe}`}>{s.nome}</span>
                    {n.conferencia && <span className="status st-alerta" title={n.conferencia}>A conferir</span>}
                  </td>
                  <td>
                    <span className="arquivos-nota">
                      <span className={n.pdf_sefaz ? "arquivo-ok" : "arquivo-falta"} title={n.pdf_sefaz ? "PDF da SEFAZ baixado" : "PDF da SEFAZ ainda não baixado"}>PDF</span>
                      <span className={n.danfce ? "arquivo-ok" : "arquivo-falta"} title={n.danfce ? "DANFC-e de bobina pronto" : "DANFC-e ainda não montado"}>DANFC-e</span>
                      <span className={n.xml_importacao && !n.conferencia ? "arquivo-ok" : "arquivo-falta"}
                        title={n.xml_importacao && !n.conferencia ? "XML de importação pronto" : "XML de importação pendente"}>XML</span>
                    </span>
                  </td>
                  <td>
                    <details className="menu-acoes">
                      <summary className="botao secundario pequeno" aria-label={`Ações da NFC-e ${n.numero}`}><Icone nome="mais" tamanho={16} /> Ações</summary>
                      <ul className="menu-suspenso alinhar-direita">
                        <li><button type="button" className="item-menu" disabled={!n.xml_importacao}><Icone nome="baixar" tamanho={18} /> XML de importação</button></li>
                        <li><button type="button" className="item-menu" disabled={!n.danfce}><Icone nome="cupom" tamanho={18} /> DANFC-e (bobina)</button></li>
                        <li><button type="button" className="item-menu" disabled={!n.pdf_sefaz}><Icone nome="arquivo" tamanho={18} /> PDF da SEFAZ</button></li>
                        <li><button type="button" className="item-menu" onClick={() => navigator.clipboard?.writeText(n.chave)}>
                          <Icone nome="copiar" tamanho={18} /> Copiar chave</button></li>
                        <li className="chave-menu doc">{chaveEmGrupos(n.chave)}</li>
                      </ul>
                    </details>
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </Tabela>
      <Paginacao total={notas.length} pagina={atual} tamanho={TAMANHO} aoMudar={setPagina} rotulo="Paginação das NFC-e" />
    </>
  );
}
