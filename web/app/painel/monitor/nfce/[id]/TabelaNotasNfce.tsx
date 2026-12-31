"use client";

import { useState } from "react";
import Tabela from "@/components/ui/Tabela";
import Paginacao from "@/components/ui/Paginacao";
import Icone from "@/components/Icones";
import { dataHoraBR } from "@/lib/documentos";
import { SITUACAO_NFCE, chaveEmGrupos, consumidor, pastaNfce, reais, type NotaNfce } from "@/lib/nfce";
import { relerNfce } from "../actions";

const TAMANHO = 50;

function CopiarChave({ chave }: { chave: string }) {
  const [copiada, setCopiada] = useState(false);
  return (
    <button type="button" className="item-menu" onClick={() => {
      navigator.clipboard?.writeText(chave).then(() => { setCopiada(true); setTimeout(() => setCopiada(false), 2000); }, () => {});
    }}>
      <Icone nome="copiar" tamanho={18} /> {copiada ? "Chave copiada" : "Copiar chave"}
    </button>
  );
}

/** As NFC-e do filtro, com a situação, os arquivos de cada uma e o menu de ações. */
export default function TabelaNotasNfce({ notas, empresaId }: { notas: NotaNfce[]; empresaId: string }) {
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
              const pasta = pastaNfce(n.emissao);
              return (
                <tr key={n.chave} className={n.situacao === "cancelada" ? "nota-cancelada" : ""}>
                  <td className="numero-nota cel-titulo">
                    {n.numero}
                    {n.reaproveitada && <span className="marca-fora" title="Número emitido fora da sequência da série">fora da sequência</span>}
                  </td>
                  <td>{Number(n.serie)}</td>
                  <td>{!n.emissao ? "—" : n.emissao_estimada ? <>{dataHoraBR(n.emissao).slice(0, 10)}<br /><small className="suave">data estimada</small></> : dataHoraBR(n.emissao)}</td>
                  <td>{doc ? <span className="doc">{doc}{n.consumidor_nome && <small className="suave"> {n.consumidor_nome}</small>}</span>
                    : <span className="suave">Consumidor não identificado</span>}</td>
                  <td className="num"><strong>{n.valor === null ? "—" : reais(Number(n.valor))}</strong></td>
                  <td>
                    <span className={`status ${s.classe}`}>{s.nome}</span>
                    {n.situacao === "autorizada" && n.conferencia && (
                      <details className="detalhe-vago">
                        <summary className="status st-alerta">{n.reler ? "Leitura pedida" : "A conferir"}</summary>
                        <div className="menu-suspenso texto-vago">
                          <p>{n.conferencia}</p>
                          <p className="suave">O XML de importação desta nota ficou fora do pacote. Ler o PDF da SEFAZ de novo resolve quando o
                            problema foi de leitura.</p>
                          <form action={relerNfce}>
                            <input type="hidden" name="id" value={empresaId} /><input type="hidden" name="chave" value={n.chave} />
                            <button type="submit" className="secundario pequeno" disabled={n.reler}>
                              <Icone nome="atualizar" tamanho={16} /> {n.reler ? "Na fila do robô" : "Ler o PDF de novo"}</button>
                          </form>
                        </div>
                      </details>
                    )}
                  </td>
                  <td>
                    <span className="arquivos-nota">
                      <span className={n.pdf_sefaz ? "arquivo-ok" : "arquivo-falta"} title={n.pdf_sefaz ? "PDF da SEFAZ salvo" : "PDF da SEFAZ ainda não baixado"}>PDF</span>
                      <span className={n.danfce ? "arquivo-ok" : "arquivo-falta"} title={n.danfce ? "DANFC-e de bobina salvo" : "DANFC-e ainda não montado"}>DANFC-e</span>
                      <span className={n.xml_pronto ? "arquivo-ok" : "arquivo-falta"} title={n.xml_pronto ? "XML de importação pronto" : "XML de importação pendente"}>XML</span>
                    </span>
                  </td>
                  <td className="cel-acoes">
                    <details className="menu-acoes">
                      <summary className="botao secundario pequeno" aria-label={`Ações da NFC-e ${n.numero}`}><Icone nome="mais" tamanho={16} /> Ações</summary>
                      <ul className="menu-suspenso alinhar-direita">
                        <li>{n.xml_pronto
                          ? <a className="item-menu" href={`/painel/monitor/nfce/${empresaId}/xml?chave=${n.chave}`} download><Icone nome="baixar" tamanho={18} /> XML de importação</a>
                          : <button type="button" className="item-menu" disabled><Icone nome="baixar" tamanho={18} /> XML de importação</button>}</li>
                        <li><CopiarChave chave={n.chave} /></li>
                        {(n.pdf_sefaz || n.danfce) && (
                          <li className="info-menu"><Icone nome="arquivo" tamanho={18} />
                            <span>PDF da SEFAZ e DANFC-e na pasta da empresa, em <code>{pasta}</code></span></li>
                        )}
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
