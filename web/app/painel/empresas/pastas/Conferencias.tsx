import Tabela from "@/components/ui/Tabela";
import { competenciaBR, dataHoraBR } from "@/lib/documentos";
import { camposDiferentes, documentoDoItem, LIMITE_CAMPOS, rotuloCampo, situacaoVersao, valorCampo, type Conferencia, type VersaoNota } from "@/lib/pastas";
import Escolher from "./Escolher";

function andamento(c: Conferencia) {
  if (c.aplicada) return { nome: "Resolvida", classe: "st-ok" };
  return c.vale ? { nome: "Escolha em andamento", classe: "st-fila" } : { nome: c.pode_escolher ? "Falta escolher" : "Com a LotiVisse", classe: "st-alerta" };
}

function explicacao(c: Conferencia) {
  if (c.vale) {
    const quem = `Escolha feita${c.escolhida_nome ? ` por ${c.escolhida_nome}` : ""}${c.escolhida_em ? ` em ${dataHoraBR(c.escolhida_em)}` : ""}.`;
    return c.aplicada ? quem : `${quem} O robô atualiza a pasta na próxima passada.`;
  }
  const naPasta = c.versoes.findIndex((v) => v.versao === c.na_pasta);
  const agora = naPasta >= 0 ? `Até a escolha, a versão ${naPasta + 1} continua na pasta.` : "Até a escolha, a nota fica fora da pasta.";
  return c.pode_escolher ? `Compare as versões e escolha a que vale. ${agora}` : `A LotiVisse confere qual versão vale. ${agora}`;
}

function Cartao({ c, admin }: { c: Conferencia; admin: boolean }) {
  const { titulo, chave } = documentoDoItem(c.item);
  const a = andamento(c), campos = camposDiferentes(c.versoes), id = `nota-${c.pasta_id}-${c.competencia}-${c.item}`;
  const linha = (rotulo: string, valor: (v: VersaoNota) => React.ReactNode) => <tr key={rotulo}>
    <th scope="row">{rotulo}</th>{c.versoes.map((v) => <td key={v.versao}>{valor(v)}</td>)}
  </tr>;
  return <article className="cartao nota-versoes" aria-labelledby={id}>
    <div className="cartao-topo"><h3 id={id} className="titulo-cartao">{titulo}</h3><span className={`status ${a.classe}`}>{a.nome}</span></div>
    <p className="suave">{[admin && c.escritorio, c.empresa, competenciaBR(c.competencia)].filter(Boolean).join(" · ")}</p>
    {chave && <p className="nota-chave">{chave}</p>}
    <p role="status">{explicacao(c)}</p>
    <Tabela rotulo={`Versões da ${titulo}`} className="tabela-versoes">
      <table>
        <caption className="sr">Versões da {titulo}</caption>
        <thead><tr><th scope="col">Campo</th>{c.versoes.map((v, i) => <th key={v.versao} scope="col">Versão {i + 1}</th>)}</tr></thead>
        <tbody>
          {linha("Situação na SEFAZ", situacaoVersao)}
          {linha("Data do protocolo", (v) => (v.recebido_em ? dataHoraBR(v.recebido_em) : "Não informada"))}
          {campos.map((k) => <tr key={k}><th scope="row">{rotuloCampo(k)}</th>
            {c.versoes.map((v) => <td key={v.versao} className="versao-valor">{v.campos && k in v.campos ? valorCampo(k, v.campos[k]) : "Não foi possível ler"}</td>)}</tr>)}
          {linha("Arquivo de origem", (v) => v.arquivo)}
          {linha("Na pasta do Drive", (v) => (v.versao === c.na_pasta ? "Sim" : "Não"))}
          {c.pode_escolher && <tr><th scope="row">Escolha</th>{c.versoes.map((v, i) => <td key={v.versao}>
            {v.indisponivel && v.versao !== c.vale ? "Faltam arquivos no servidor para usar esta versão. Peça a competência de novo."
              : <Escolher c={c} versao={v.versao} nome={`Versão ${i + 1}`} nota={titulo} />}</td>)}</tr>}
        </tbody>
      </table>
    </Tabela>
    {!campos.length && <p className="suave">Nenhum campo diferente para mostrar. Compare a situação e a data do protocolo.</p>}
    {campos.length >= LIMITE_CAMPOS && <p className="suave">A tela mostra os {LIMITE_CAMPOS} primeiros campos diferentes. Pode haver outros.</p>}
  </article>;
}

export default function Conferencias({ abertas, resolvidas, mais, admin }: { abertas: Conferencia[]; resolvidas: Conferencia[]; mais: boolean; admin: boolean }) {
  if (!abertas.length && !resolvidas.length) return null;
  return <section aria-labelledby="titulo-versoes" className="secao-versoes">
    <h2 id="titulo-versoes" className="titulo-secao">Notas em mais de uma versão</h2>
    <p className="suave">A mesma nota chegou da SEFAZ com conteúdo diferente. O pedido que terminou com erro por causa disso precisa ser feito de novo depois da escolha.</p>
    {mais && <p className="faixa alerta">A tela mostra as {abertas.length} mais recentes. As outras aparecem conforme estas forem resolvidas.</p>}
    {!abertas.length && <p className="listagem-vazia">Nenhuma nota esperando escolha.</p>}
    {abertas.map((c) => <Cartao key={`${c.pasta_id}|${c.competencia}|${c.item}`} c={c} admin={admin} />)}
    {resolvidas.length > 0 && <details className="empresas-painel"><summary>Últimas resolvidas <span className="suave">{resolvidas.length === 1 ? "1 nota" : `${resolvidas.length} notas`}</span></summary>
      <div className="empresas-painel-corpo">{resolvidas.map((c) => <Cartao key={`${c.pasta_id}|${c.competencia}|${c.item}`} c={c} admin={admin} />)}</div>
    </details>}
  </section>;
}
