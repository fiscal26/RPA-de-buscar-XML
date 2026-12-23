"use client";

import { useState } from "react";
import Tabela from "@/components/ui/Tabela";
import Paginacao from "@/components/ui/Paginacao";
import Icone from "@/components/Icones";
import { dataBR } from "@/lib/documentos";
import { chaveEmGrupos, diaDe, reais } from "@/lib/nfce";
import { SITUACAO_NOTA_EMITIDA, documentoBR, pastaEmitidas, type NotaEmitida } from "@/lib/nfe-emitidas";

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

/** As NF-e emitidas do filtro: destinatário, natureza, valor, situação, arquivos e o menu de ações. */
export default function TabelaNotasEmitidas({ notas, empresaId }: { notas: NotaEmitida[]; empresaId: string }) {
  const [pagina, setPagina] = useState(1);
  const atual = Math.min(pagina, Math.max(1, Math.ceil(notas.length / TAMANHO)));
  if (!notas.length) {
    return <p className="listagem-vazia" role="status">Nenhuma NF-e emitida neste filtro. Mude o período ou limpe a busca.</p>;
  }
  return (
    <>
      <Tabela rotulo="NF-e emitidas pela empresa">
        <table className="tabela-nfce tabela-emitidas">
          <caption className="sr">NF-e emitidas pela empresa</caption>
          <thead>
            <tr>
              <th scope="col">Número</th><th scope="col">Emissão</th><th scope="col">Destinatário</th>
              <th scope="col">Natureza da operação</th><th scope="col" className="num">Total NF</th><th scope="col">Situação</th>
              <th scope="col">Arquivos</th><th scope="col"><span className="sr">Ações</span></th>
            </tr>
          </thead>
          <tbody>
            {notas.slice((atual - 1) * TAMANHO, atual * TAMANHO).map((n) => {
              const s = SITUACAO_NOTA_EMITIDA[n.situacao] ?? SITUACAO_NOTA_EMITIDA.autorizada;
              const doc = documentoBR(n.destinatario_doc);
              return (
                <tr key={n.chave} className={n.situacao === "cancelada" ? "nota-cancelada" : ""}>
                  <td className="numero-nota cel-titulo">
                    {n.numero}
                    <small className="suave serie-nota">série {Number(n.serie)}</small>
                    {n.reaproveitada && <span className="marca-fora" title="Número emitido fora da sequência da série">fora da sequência</span>}
                  </td>
                  <td>{n.emissao ? dataBR(diaDe(n.emissao)) : "—"}{n.emissao_estimada && <><br /><small className="suave">data estimada</small></>}</td>
                  <td className="cel-destinatario">{doc || n.destinatario_nome
                    ? <span><span className="doc">{doc}</span>{n.destinatario_nome && <small className="suave">{n.destinatario_nome}</small>}</span>
                    : <span className="suave">Chega com o XML</span>}</td>
                  <td className="cel-natureza">{n.natureza || <span className="suave">—</span>}</td>
                  <td className="num"><strong>{n.valor === null ? "—" : reais(Number(n.valor))}</strong></td>
                  <td>
                    <span className={`status ${s.classe}`}>{s.nome}</span>
                    {n.situacao === "autorizada" && !n.xml_pronto && n.problema_xml && (
                      <details className="detalhe-vago">
                        <summary className="status st-alerta">Sem XML</summary>
                        <div className="menu-suspenso texto-vago">
                          <p>{n.problema_xml}</p>
                          <p className="suave">O robô tenta de novo na próxima consulta.
                            Você também pode enviar o XML pela captura por série.</p>
                        </div>
                      </details>
                    )}
                  </td>
                  <td>
                    <span className="arquivos-nota">
                      <span className={n.xml_pronto ? "arquivo-ok" : "arquivo-falta"} title={n.xml_pronto ? "XML autorizado guardado" : "XML ainda não baixado"}>XML</span>
                      <span className={n.danfe ? "arquivo-ok" : "arquivo-falta"} title={n.danfe ? "DANFE salvo na pasta" : "DANFE ainda não gerado"}>DANFE</span>
                    </span>
                  </td>
                  <td className="cel-acoes">
                    <details className="menu-acoes">
                      <summary className="botao secundario pequeno" aria-label={`Ações da NF-e ${n.numero}`}><Icone nome="mais" tamanho={16} /> Ações</summary>
                      <ul className="menu-suspenso alinhar-direita">
                        <li>{n.xml_pronto
                          ? <a className="item-menu" href={`/painel/monitor/emitidas/${empresaId}/xml?chave=${n.chave}`} download><Icone nome="baixar" tamanho={18} /> Baixar XML</a>
                          : <button type="button" className="item-menu" disabled><Icone nome="baixar" tamanho={18} /> Baixar XML</button>}</li>
                        <li><CopiarChave chave={n.chave} /></li>
                        {n.arquivos && (
                          <li className="info-menu"><Icone nome="arquivo" tamanho={18} />
                            <span>XML e DANFE na pasta da empresa, em <code>{pastaEmitidas(n.emissao)}</code></span></li>
                        )}
                        {n.protocolo && <li className="info-menu"><Icone nome="visto" tamanho={18} /><span>Protocolo {n.protocolo}</span></li>}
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
      <Paginacao total={notas.length} pagina={atual} tamanho={TAMANHO} aoMudar={setPagina} rotulo="Paginação das NF-e emitidas" />
    </>
  );
}
