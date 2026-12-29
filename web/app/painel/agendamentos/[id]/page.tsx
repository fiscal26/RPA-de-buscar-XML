import ReprocessarErros from "./ReprocessarErros";
import GradeTarefas, { type SelecaoXml } from "./GradeTarefas";
import ProgressoTarefas from "@/components/ui/ProgressoTarefas";
import Link from "next/link";
import { notFound } from "next/navigation";
import AutoRefresh from "@/components/AutoRefresh";
import { contexto } from "@/lib/sessao";
import { competenciaBR, dataHoraBR } from "@/lib/documentos";
import { ORDEM_TAREFAS, SITUACAO, SITUACOES_ABERTAS, expandirTipos, situacaoTarefa } from "@/lib/xml";
import { entregaParadaDoPedido } from "@/lib/entrega-parada";
import { CANCELADA_PELA_SUSPENSAO } from "@/lib/suspensao";
import Cancelar from "./Cancelar";
import EntregaParada from "./EntregaParada";
import Pausa from "./Pausa";

type Tarefa = {
  id: string; empresa_id: string | null; ie: string; nome: string; codigo: string; tipos: string[]; status: string; mensagem: string;
  detalhes: Record<string, { situacao?: string; mensagem?: string; importacao_xml?: SelecaoXml }>; concluido_em: string | null;
  parada_ate: string | null; tentar_novamente_em: string | null;
  entrega_falha: string | null; entrega_falha_desde: string | null; entrega_tentar_em: string | null;
};

// ordem dos contadores no topo
const RESUMO = ["concluido", "sem_movimento", "erro", "superado", "aguardando_drive", "aguardando", "andamento", "espera_entrega", "fila", "cancelando", "cancelado"];

export default async function DetalheAgendamento({ params, searchParams }: {
  params: Promise<{ id: string }>; searchParams: Promise<{ filtro?: string }>;
}) {
  const { id } = await params;
  const pedido = (await searchParams).filtro;
  const filtro = pedido && SITUACAO[pedido] ? pedido : null;
  const { supabase, admin } = await contexto();
  const { data: ag } = await supabase
    .from("xml_agendamentos").select("id, org_id, nome_arquivo, competencia, executar_em, criado_em, origem, pausado_em, organizacoes(ativo)").eq("id", id).maybeSingle();
  if (!ag) notFound();
  const { data } = await supabase
    .from("xml_tarefas").select("id, empresa_id, ie, nome, codigo, tipos, status, mensagem, detalhes, concluido_em, parada_ate, tentar_novamente_em, "
      + "entrega_falha, entrega_falha_desde, entrega_tentar_em, entrega_vista_em")
    .eq("agendamento_id", id).order("nome");
  const empresas = (data ?? []) as unknown as Tarefa[];
  const suspenso = (ag.organizacoes as unknown as { ativo: boolean } | null)?.ativo === false; // a entrega espera a liberação
  const entregaParada = suspenso ? null : entregaParadaDoPedido(empresas, admin, Date.now());
  const { data: repeticao, error: erroRepeticao } = ag.origem === "sefaz" ? await supabase.from("xml_agendamentos")
    .select("id, executar_em, reprocessamento_automatico, xml_tarefas(status, empresa_id, tipos)").eq("reprocessamento_de", id).maybeSingle()
    : { data: null, error: null };
  const naRepeticao = (repeticao?.xml_tarefas ?? []) as { status: string; empresa_id: string | null; tipos: string[] }[];
  const statusRepeticao = naRepeticao.map((t) => t.status);
  const repeticaoCancelada = statusRepeticao.length > 0 && statusRepeticao.every((s) => s === "cancelado");
  // a automática que ainda não começou pode ser trocada por "agora"
  const antecipavel = !!repeticao?.reprocessamento_automatico && statusRepeticao.every((s) => s === "pendente" || s === "cancelado")
    && (repeticaoCancelada || Date.parse(repeticao.executar_em) > Date.now());
  // arquivos de um pedido anterior, na mesma pasta, ainda a caminho do Drive: a coleta nova espera por eles
  const { data: entregas } = empresas.some((t) => t.status === "pendente") ? await supabase.from("xml_entregas")
    .select("ie, servico").eq("org_id", ag.org_id).eq("competencia", ag.competencia).eq("estado", "pendente") : { data: null };
  const aCaminho = new Set((Array.isArray(entregas) ? entregas : []).map((x) => `${x.ie} ${x.servico}`));
  const terminou = empresas.length > 0 && empresas.every((t) => !["pendente", "processando"].includes(t.status));
  const errosDe = (t: Tarefa) => expandirTipos(t.tipos).filter((tipo) => situacaoTarefa(t, tipo).chave === "erro");
  const empresasComErro = empresas.filter((t) => t.empresa_id && t.status !== "cancelado" && errosDe(t).length > 0);
  const comErro = empresasComErro.length;
  // a repetição que já começou (ou que a pessoa pediu) não muda mais: o que ficou fora precisa de um agendamento novo
  const repeticaoFechada = !!repeticao && !antecipavel
    && (!repeticao.reprocessamento_automatico || statusRepeticao.some((s) => s !== "pendente" && s !== "cancelado"));
  const repetidos = new Set(naRepeticao.filter((t) => t.status !== "cancelado").flatMap((t) => expandirTipos(t.tipos).map((tipo) => `${t.empresa_id} ${tipo}`)));
  const foraDaRepeticao = repeticaoFechada ? empresasComErro.filter((t) => errosDe(t).some((tipo) => !repetidos.has(`${t.empresa_id} ${tipo}`))).length : 0;

  // cada empresa x serviço é uma tarefa
  const colunas = ORDEM_TAREFAS.filter((tipo) => empresas.some((e) => expandirTipos(e.tipos).includes(tipo)));
  const linhas = empresas.map((e) => {
    const tipos = expandirTipos(e.tipos);
    const espera = e.status === "pendente" && tipos.some((tipo) => aCaminho.has(`${e.ie} ${tipo}`));
    const celulas = colunas.map((tipo) => {
      if (!tipos.includes(tipo)) return null;
      const situacao = situacaoTarefa(e, tipo);
      if (espera && situacao.chave === "fila") return { chave: "espera_entrega", mensagem: "Os arquivos do pedido anterior ainda vão para o Drive." };
      const selecao = e.detalhes?.[tipo]?.importacao_xml;
      if (situacao.chave === "concluido" && selecao?.selecionados && Object.keys(selecao.selecionados).length) {
        return { ...situacao, importacaoXml: selecao };
      }
      return situacao;
    });
    return { e, celulas };
  });
  // filtro pelos contadores: as empresas com essa situação sobem (as com mais tarefas nela primeiro)
  const naSituacao = (l: (typeof linhas)[number]) => l.celulas.filter((c) => c?.chave === filtro).length;
  if (filtro) linhas.sort((a, b) => naSituacao(b) - naSituacao(a));
  const todas = linhas.flatMap((l) => l.celulas.filter((c): c is { chave: string; mensagem: string } => c !== null));
  const conta = (chave: string) => todas.filter((c) => c.chave === chave).length;
  const abertas = todas.filter((c) => SITUACOES_ABERTAS.includes(c.chave)).length;
  const feitas = todas.length - abertas;
  const pendentes = empresas.filter((t) => t.status === "pendente").length;
  const entregando = empresas.filter((t) => t.status === "entregando").length;
  const coletando = empresas.filter((t) => t.status === "processando").length;
  const suspensas = empresas.filter((t) => t.mensagem === CANCELADA_PELA_SUSPENSAO).length;
  const empresasTexto = (n: number, um: string, varios: string) => (n === 1 ? `1 empresa ${um}` : `${n} empresas ${varios}`);
  const efeitos = [
    pendentes > 0 && empresasTexto(pendentes, "não será coletada", "não serão coletadas"),
    coletando > 0 && empresasTexto(coletando, "em coleta será interrompida", "em coleta serão interrompidas"),
    entregando > 0 && empresasTexto(entregando, "deixa de esperar o Drive", "deixam de esperar o Drive"),
  ].filter(Boolean) as string[];
  const textoCancelar = `${efeitos.length > 1 ? `${efeitos.slice(0, -1).join(", ")} e ${efeitos.at(-1)}` : efeitos[0]}. `
    + "O que já foi salvo não é apagado e ainda pode ir para o Drive pela cópia automática.";

  return (
    <>
      <p className="voltar"><Link href="/painel/agendamentos">Agendamentos</Link></p>
      <div className="cabeca-pagina">
        <div>
          <h1>Competência {competenciaBR(ag.competencia)}{ag.origem === "nfse" && " · NFS-e"}</h1>
          <p className="suave">
            Agendado em {dataHoraBR(ag.criado_em)}, início {dataHoraBR(ag.executar_em)}{ag.nome_arquivo && `, ${ag.nome_arquivo}`}
          </p>
        </div>
        <div className="acoes">
        {repeticao ? <p className="aviso-reprocessamento" role="status">
          {repeticao.reprocessamento_automatico ? "Reprocessamento automático" : "Reprocessamento"}
          {repeticaoCancelada ? " cancelado. " : ` programado para ${dataHoraBR(repeticao.executar_em)} (Brasília). `}
          <Link href={`/painel/agendamentos/${repeticao.id}`}>Acompanhar</Link>
        </p> : null}
        {!erroRepeticao && (!repeticao || antecipavel) && ag.origem === "sefaz" && terminou && comErro > 0
          ? <ReprocessarErros id={id} empresas={comErro} agora={!!repeticao} /> : null}
        <a className="botao secundario" href={`/painel/agendamentos/${id}/planilha`} download
          title="As mesmas empresas e serviços, com a senha em branco (o portal já tem a senha guardada)">
          Baixar a planilha
        </a>
        {pendentes + coletando > 0 && (ag.pausado_em || pendentes > 0) && (
          <Pausa id={id} pausado={!!ag.pausado_em} />
        )}
        {efeitos.length > 0 && <Cancelar id={id} texto={textoCancelar} />}
        </div>
      </div>
      <AutoRefresh ativo={abertas > 0} segundos={5} />
      {ag.pausado_em && pendentes + coletando > 0 && (
        <p className="faixa alerta" role="status">
          {coletando > 0
            ? `Pausando: ${empresasTexto(coletando, "que já começou está terminando", "que já começaram estão terminando")}. `
            : `Pausado em ${dataHoraBR(ag.pausado_em)}. `}
          {pendentes > 0 && `${empresasTexto(pendentes, "espera", "esperam")} você retomar. `}
          As entregas no Drive continuam.
        </p>
      )}

      {entregaParada && <EntregaParada id={id} parada={entregaParada} />}

      {suspensas > 0 && (
        <p className="faixa alerta" role="status">
          {`A coleta de ${empresasTexto(suspensas, "foi cancelada", "foi cancelada")} porque o escritório foi suspenso. `}
          O que já tinha sido coletado vai para o Drive depois da liberação. Para buscar o restante, <Link href="/painel/agendar">faça um novo pedido</Link>.
        </p>
      )}

      {foraDaRepeticao > 0 && (
        <p className="faixa alerta" role="status">
          {`${empresasTexto(foraDaRepeticao, "tem erro que ficou", "têm erros que ficaram")} fora do reprocessamento. `}
          Isso acontece quando a senha ou o cadastro precisa de correção, quando já havia outro pedido ou quando alguém cancelou.
          Se ainda faltar, corrija e <Link href="/painel/agendar">agende de novo</Link>.
        </p>
      )}

      <ProgressoTarefas feitas={feitas} total={todas.length} abertas={abertas} erros={conta("erro")}>
        <ul className="contadores">
          {RESUMO.filter((k) => conta(k)).map((k) => (
            <li key={k}>
              {/* clicar filtra; clicar de novo limpa o filtro */}
              <Link href={filtro === k ? `/painel/agendamentos/${id}` : `/painel/agendamentos/${id}?filtro=${k}`} scroll={false}
                className={`status ${SITUACAO[k].classe} contador ${filtro === k ? "ativo" : ""}`} aria-current={filtro === k ? "true" : undefined}
                title={filtro === k ? "Limpar o filtro" : `Mostrar primeiro as empresas com ${SITUACAO[k].nome.toLowerCase()}`}>
                {SITUACAO[k].nome}: {conta(k)}{filtro === k && <span aria-hidden="true"> ✕</span>}
              </Link>
            </li>
          ))}
        </ul>
      </ProgressoTarefas>

      <section className="cartao cartao-solto">
        <div className="cartao-topo">
          <h2 className="titulo-cartao">{empresas.length} empresa{empresas.length === 1 ? "" : "s"}</h2>
          {filtro && (
            <span className="suave">
              {(() => { const n = linhas.filter((l) => naSituacao(l) > 0).length; return `${n} ${n === 1 ? "empresa" : "empresas"} com ${SITUACAO[filtro].nome.toLowerCase()} no topo · `; })()}
              <Link href={`/painel/agendamentos/${id}`} scroll={false}>limpar filtro</Link>
            </span>
          )}
        </div>
        <GradeTarefas colunas={colunas} filtro={filtro} linhas={linhas.map(({ e, celulas }) => ({
          id: e.id, nome: e.nome, codigo: e.codigo, ie: e.ie,
          aviso: ["senha_invalida", "fora_do_ar", "certificado"].includes(e.status) ? e.mensagem : "",
          celulas,
        }))} />
      </section>
    </>
  );
}
