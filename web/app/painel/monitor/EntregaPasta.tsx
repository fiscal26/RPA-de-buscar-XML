import Link from "next/link";
import AutoRefresh from "@/components/AutoRefresh";
import { competenciaBR, dataHoraBR, formatarIe } from "@/lib/documentos";
import { RECUSAS_ENTREGA, resultadoPedido, semResposta, type EntregaMonitor, type OrigemMonitor } from "@/lib/entrega-monitor";
import { mesDe } from "@/lib/nfce";
import EntregarMes from "./EntregarMes";

const AJUDA: Record<OrigemMonitor, string[]> = {
  nfe_recebidas: ["Entram o XML das notas em que a empresa é a destinatária e as cartas de correção. O DANFE fica em Consulta Monitor Fiscal, na pasta de mesmo nome."],
  nfe_emitidas: ["Entra o XML das notas emitidas. O DANFE fica em Consulta Monitor Fiscal, na pasta de mesmo nome.",
    "Nas primeiras 48 horas da nota, o robô confere se ela foi cancelada. Confere mais uma vez no mês seguinte, a partir do dia 3. Se o monitor da empresa ficar parado do dia 3 até o fim do mês, essa última conferência não acontece.",
    "O robô não busca carta de correção de nota emitida."],
  nfce_monitor: ["Entra o XML das NFC-e. O PDF fica só aqui no portal.",
    "Nas primeiras 48 horas da nota, o robô confere se ela foi cancelada. Confere mais uma vez no mês seguinte, a partir do dia 3. Se o monitor da empresa ficar parado do dia 3 até o fim do mês, essa última conferência não acontece.",
    "A primeira entrega de uma empresa com muitas notas demora: 10.000 NFC-e levam cerca de três dias e meio."],
};
const PARA_TODOS = ["Nota cancelada sai da pasta e fica em Canceladas, dentro de Consulta Monitor Fiscal. O arquivo Aviso do Sistema, na pasta do mês, diz qual foi.",
  "O que o escritório apaga da pasta não volta sozinho. Para receber de novo, use Entregar este mês."];

/** Nas telas dos três monitores: onde as notas entram, "Entregar este mês" e o que houve com os últimos pedidos. */
export default function EntregaPasta({ entrega, orgId, origem, cnpj, mes }: { entrega: EntregaMonitor | "falha"; orgId: string; origem: OrigemMonitor; cnpj: string; mes: string }) {
  if (entrega === "falha") return <p className="faixa erro" role="alert">Não foi possível consultar a entrega na pasta agora. Atualize a página.</p>;
  const agora = Date.now(), abertos = entrega.pedidos.filter((p) => !p.desfecho), aberto = abertos.length > 0;
  const parado = abertos.some((p) => semResposta(p, agora));
  const recente = entrega.pedidos.some((p) => p.encerrado_em && agora - Date.parse(p.encerrado_em) < 86_400_000); // o quadro não se fecha quando o resultado chega
  return <details className="empresas-painel entrega-pasta" open={aberto || recente || entrega.situacao !== "" || entrega.sem_pasta.length > 0}>
    <summary>Entrega na pasta da Domínio <span className="suave">{parado ? "Pedido sem resposta" : aberto ? "Pedido em andamento" : entrega.pastas.join(", ") || "Sem pasta confirmada"}</span></summary>
    <AutoRefresh ativo={abertos.some((p) => !semResposta(p, agora))} segundos={20} />
    <div className="empresas-painel-corpo">
      {entrega.pastas.length > 0 && <p>As notas entram em {entrega.pastas.map((p, i) => <span key={p}>{i > 0 && " ou em "}<code>Empresas/{p}/MMAAAA</code></span>)}
        {entrega.pastas.length > 1 && ", conforme a inscrição estadual"}. O escritório importa essa pasta na Domínio.</p>}
      {entrega.situacao !== "" && <p className="faixa alerta">{RECUSAS_ENTREGA[entrega.situacao] ?? RECUSAS_ENTREGA.pausada}</p>}
      {(entrega.situacao === "sem_pasta" || entrega.sem_pasta.length > 0) && <p>{entrega.situacao !== "sem_pasta" && <>Falta confirmar a pasta da inscrição {entrega.sem_pasta.map(formatarIe).join(" e da ")}. As notas dela esperam. </>}
        <Link href="/painel/empresas/pastas">Abrir Pastas no Drive</Link></p>}
      {entrega.situacao === "" && <EntregarMes orgId={orgId} origem={origem} cnpj={cnpj} mes={mes} ate={mesDe()} />}
      {entrega.pedidos.length > 0 && <><h3 className="titulo-cartao" id="titulo-pedidos-entrega">Últimos pedidos</h3>
        <ul className="entrega-pedidos" aria-labelledby="titulo-pedidos-entrega">{entrega.pedidos.map((p) => <li key={p.id}>
          <strong>{competenciaBR(p.competencia)}</strong> <span className="suave">pedido{p.pedido_nome && ` por ${p.pedido_nome}`} em {dataHoraBR(p.criado_em)}</span>
          <p>{resultadoPedido(p, agora).join(" ")}</p>
        </li>)}</ul></>}
      <details className="entrega-ajuda"><summary>Como funciona a entrega</summary>
        <ul>{[...AJUDA[origem], ...PARA_TODOS].map((t) => <li key={t}>{t}</li>)}</ul></details>
    </div>
  </details>;
}
