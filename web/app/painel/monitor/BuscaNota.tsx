import Link from "next/link";
import AutoRefresh from "@/components/AutoRefresh";
import { competenciaBR, dataHoraBR } from "@/lib/documentos";
import { SO_O_CANCELAMENTO, buscaParada, linkDaNota, nomeNota, resultadoBusca, type AcervoBusca, type BuscaNota as BuscaNotaPedida } from "@/lib/busca-nota";
import { TELA_ORIGEM, type EntregaMonitor, type OrigemMonitor } from "@/lib/entrega-monitor";
import { mesDe } from "@/lib/nfce";
import OfertaBusca from "./OfertaBusca";

const A_VISTA = 5;

/** Embaixo da busca da tela: a nota que está em outro mês, a oferta de procurar a que não consta e o resultado das últimas buscas (PO-78-47). */
export default function BuscaNota({ acervo, alvo, naTela, empresa, origem, entrega }: {
  acervo: AcervoBusca | "falha" | null; alvo: { serie?: string | null; numero?: number | null; chave?: string | null } | null; naTela: string[];
  empresa: { id: string; org_id: string; cnpj: string; status: string; proxima_consulta: string; ciencia?: boolean }; origem: OrigemMonitor; entrega: EntregaMonitor | "falha" | null;
}) {
  if (!acervo) return null;
  if (acervo === "falha") return <p className="faixa erro" role="alert">Não foi possível consultar as notas procuradas agora. Atualize a página.</p>;
  const agora = Date.now(), base = `${TELA_ORIGEM[origem]}/${empresa.id}`, recebida = origem === "nfe_recebidas";
  const visiveis = new Set(naTela), foraDaTela = alvo && !acervo.notas.some((n) => visiveis.has(n.chave)) ? acervo.notas : [];
  const consta = acervo.notas.length > 0;
  const pedida = !!alvo && acervo.buscas.some((b) => !b.resultado && (alvo.chave ? b.chave === alvo.chave : b.numero === alvo.numero && (!alvo.serie || b.serie === alvo.serie)));
  // 8 dígitos ou mais com notas à vista: é pedaço de CNPJ, de CPF ou de protocolo, e não número de nota
  const outroNumero = !!alvo?.numero && alvo.numero >= 10_000_000 && naTela.length > 0;
  const abertas = acervo.buscas.filter((b) => !b.resultado), avulsas = new Set(acervo.avulsas.map((a) => `${a.serie}:${a.numero}`));
  const recente = acervo.buscas.some((b) => b.encerrada_em && agora - Date.parse(b.encerrada_em) < 86_400_000) || acervo.buscas.some((b) => b.resultado === "achada" && agora - Date.parse(b.pedida_em) < 86_400_000);
  const lista = [...abertas, ...acervo.buscas.filter((b) => b.resultado)];
  const linha = (b: BuscaNotaPedida) => {
    const link = b.resultado === "achada" && b.na_lista ? linkDaNota(base, origem, b) : null;
    return <li key={b.id}>
      {b.chave ? <strong className="chave-nfe">Chave {b.chave}</strong> : <strong>Nº {b.numero}, série {Number(b.serie)}</strong>}{" "}
      <span className="suave">pedida por {b.pedida_nome} em {dataHoraBR(b.pedida_em)}</span>
      <p>{resultadoBusca(b, { agora, proxima: empresa.proxima_consulta, status: empresa.status, origem, avulsa: avulsas.has(`${b.serie}:${b.numero}`) })}{" "}
        {link && <Link href={link}>Ver a nota</Link>}</p>
    </li>;
  };
  return <div className="busca-nota">
    <AutoRefresh ativo={abertas.some((b) => !buscaParada(b, agora, empresa.status))} segundos={30} />
    {foraDaTela.map((n) => {
      if (recebida && !n.emissao) return <p key={n.chave} className="faixa neutra">{SO_O_CANCELAMENTO}</p>;
      const link = n.na_lista ? linkDaNota(base, origem, n) : null;
      return <p key={n.chave} className="faixa neutra">A {nomeNota(n.serie, n.numero)}, já consta{n.emissao && ` em ${competenciaBR(mesDe(n.emissao))}`}.{" "}
        {link ? <Link href={link}>Ver a nota</Link> : !n.na_lista && "Ela aparece na lista de outra empresa do escritório que também recebeu esta nota."}</p>;
    })}
    {alvo && <OfertaBusca key={alvo.chave ?? `${alvo.serie}:${alvo.numero}`} orgId={empresa.org_id} origem={origem} cnpj={empresa.cnpj} serie={alvo.serie} numero={alvo.numero} chave={alvo.chave} oferta={!consta && !pedida && !outroNumero}>
      <p><strong>{recebida ? "Procurar esta nota, que não consta neste acervo?" : `Procurar a nota ${alvo.numero}, que não consta neste acervo?`}</strong></p>
      <p className="suave">{acervo.outras.length > 0 && `${acervo.outras.join(" e ")} já tem esta nota; a busca traz também para esta empresa. `}
        O robô consulta a SEFAZ e, se achar, guarda a nota e os documentos dela.
        {entrega && " As notas do mesmo mês que o monitor já tem também entram na pasta da Domínio, se ainda não estiverem lá."}
        {recebida && ` A SEFAZ entrega a nota por até 90 dias. ${empresa.ciencia ? "Se achar, a empresa registra ciência desta nota." : "Com a ciência automática desligada, pode vir só o resumo, sem o XML."}`}</p>
    </OfertaBusca>}
    {acervo.buscas.length > 0 && <details className="empresas-painel busca-painel" open={abertas.length > 0 || recente}>
      <summary>Notas procuradas <span className="suave">{abertas.length ? `${abertas.length} em andamento` : `${acervo.buscas.length} ${acervo.buscas.length === 1 ? "busca" : "buscas"}`}</span></summary>
      <div className="empresas-painel-corpo">
        <ul className="entrega-pedidos">{lista.slice(0, A_VISTA).map(linha)}</ul>
        {lista.length > A_VISTA && <details className="entrega-ajuda"><summary>Ver as outras {lista.length - A_VISTA}</summary><ul className="entrega-pedidos">{lista.slice(A_VISTA).map(linha)}</ul></details>}
      </div>
    </details>}
  </div>;
}
