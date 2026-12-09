import AutoRefresh from "@/components/AutoRefresh";
import { chaveEmpresa } from "@/lib/empresas";
import Tabela from "@/components/ui/Tabela";
import Link from "next/link";
import Icone from "@/components/Icones";
import { contexto } from "@/lib/sessao";
import { competenciaBR, dataHoraBR, formatarDocumento, formatarIe } from "@/lib/documentos";
import { atividadeRecente, lerPendenciasDoPainel, lerTarefasDoPainel, LIMITE_AGENDAMENTOS_PAINEL, LIMITE_TAREFAS_PAINEL, maioresFaturamentosMei,
  meisEmAlerta, resumoCertificados, resumoPainel, type AgendamentoPainel, type CertificadoPainel,
  type MeiPainel, type MonitorPainel, type NotaPainel, type TarefaHistorica, type TarefaPainel } from "@/lib/painel";
import { carregarMeis } from "@/lib/mei-dados";
import { NIVEIS } from "@/lib/mei";
import { nomeTipo, ROBO_ONLINE_SEGUNDOS } from "@/lib/xml";
import css from "./visao-geral.module.css";
import SaldosApi, { carregarSaldos, textoAlerta } from "./SaldosApi";

const numero = (n: number) => n.toLocaleString("pt-BR");
const reais = new Intl.NumberFormat("pt-BR", { style: "currency", currency: "BRL" });

const ATALHOS = [
  { href: "/painel/empresas/nova", nome: "Cadastrar empresa", icone: "empresas" },
  { href: "/painel/certificados", nome: "Enviar certificado", icone: "certificado" },
  { href: "/painel/agendamentos", nome: "Agendamentos", icone: "agendamentos" },
  { href: "/painel/monitor", nome: "Monitor Fiscal", icone: "monitor" },
  { href: "/painel/mei", nome: "Monitoramento MEI", icone: "mei" },
];

/** Início do dia de hoje em Brasília, em ISO. */
const inicioDeHoje = () => new Date(`${new Date().toLocaleDateString("sv-SE", { timeZone: "America/Sao_Paulo" })}T00:00:00-03:00`).toISOString();

async function meisDoAno(supabase: Awaited<ReturnType<typeof contexto>>["supabase"], ano: number): Promise<MeiPainel[] | null> {
  try {
    const { meis, erros } = await carregarMeis(supabase, ano);
    return erros.length ? null : meis;
  } catch {
    return null;
  }
}

function Pendencias({ acoes }: { acoes: ReturnType<typeof resumoPainel>["acoes"] }) {
  return (
    <ul className={css.pendencias}>
      {acoes.map((a, i) => (
        <li key={`${a.ie}-${i}`} className={css.pendencia}>
          <div className={css.pendenciaEmpresa}>
            <b>{a.execucao ? <Link href={a.execucao} aria-label={`Ver execução da pendência de ${a.nome || a.ie}${a.competencia ? ` · ${competenciaBR(a.competencia)}` : ""}`}>{a.nome || "Empresa"}</Link> : a.nome || "Empresa"}</b>
            <span>{a.ie.length === 14 ? `CNPJ\u00a0${formatarDocumento(a.ie)}` : `IE\u00a0${formatarIe(a.ie)}`}</span>
            {a.competencia && <span>{competenciaBR(a.competencia)} · {a.origem === "nfse" ? "NFS-e" : "SEFAZ"} · {a.servicos?.map(nomeTipo).join(", ")}</span>}
            {a.quando && !a.competencia && <time dateTime={a.quando}>{dataHoraBR(a.quando)}</time>}
          </div>
          <div className={css.pendenciaMotivo}><b>{a.motivo}</b><span>{a.oQueFazer}</span></div>
          <Link href={a.link} className={`botao secundario pequeno ${css.pendenciaBotao}`} aria-label={`${a.botao} para ${a.nome || a.ie}`}>{a.botao}</Link>
        </li>
      ))}
    </ul>
  );
}

export default async function Inicio() {
  const { supabase, perfil, admin } = await contexto();
  const gerencia = admin || perfil.papel === "gestor";
  const ano = Number(new Date().toLocaleDateString("sv-SE", { timeZone: "America/Sao_Paulo" }).slice(0, 4));
  const agendamentos = supabase.from("xml_agendamentos").select("id, competencia, criado_em, origem")
    .order("criado_em", { ascending: false }).order("id", { ascending: false }).limit(LIMITE_AGENDAMENTOS_PAINEL);
  const historico = lerPendenciasDoPainel(async (depois, limite) => {
    let q = supabase.from("xml_tarefas")
      .select("id, org_id, agendamento_id, ie, nome, status, mensagem, tipos, detalhes, concluido_em, xml_empresas(cnpj, xml_acessos(login)), xml_agendamentos!inner(id, competencia, criado_em, origem)")
      .order("id").limit(limite);
    if (depois) q = q.gt("id", depois);
    const { data, error } = await q;
    return { data: data as unknown as TarefaHistorica[] | null, error };
  }, (t, origem) => chaveEmpresa({ org_id: t.org_id, cnpj: origem === "nfse" ? t.ie : t.xml_empresas?.cnpj ?? "", origem, id: t.ie }));
  const [{ data: agsBanco, error: erroAgs }, sefaz, nfse, { data: robos, error: erroRobos }, { count: pessoas, error: erroPessoas },
    { data: certificados, error: erroCertificados }, { data: notas, error: erroNotas },
    { count: notasHoje, error: erroNotasHoje }, { data: monitores, error: erroMonitores }, meis, saldos, pendencias] = await Promise.all([
    agendamentos,
    supabase.from("xml_empresas").select("id").limit(1),
    supabase.from("xml_nfse_empresas").select("id").limit(1),
    // o robô e os saldos são da operação: só o administrador consulta
    admin ? supabase.from("xml_robos").select("id, ultimo_sinal").order("ultimo_sinal", { ascending: false }).limit(1)
          : Promise.resolve({ data: [] as { id: string; ultimo_sinal: string }[], error: null }),
    supabase.from("perfis").select("id", { count: "exact", head: true }),
    supabase.from("xml_nfse_certificados").select("id, nome, cnpj, validade"),
    supabase.from("xml_nfe_notas").select("org_id, cnpj, emitente_nome, valor, encontrada_em").order("encontrada_em", { ascending: false }).limit(8),
    supabase.from("xml_nfe_notas").select("chave", { count: "exact", head: true }).gte("encontrada_em", inicioDeHoje()),
    supabase.from("xml_nfe_monitor").select("id, org_id, cnpj, nome"),
    meisDoAno(supabase, ano),
    admin ? carregarSaldos(supabase) : null,
    historico,
  ]);
  const ags = (agsBanco ?? []) as AgendamentoPainel[];
  const ids = ags.map((a) => a.id);
  const leituraTarefas = erroAgs ? { estado: "indisponivel" as const } : await lerTarefasDoPainel(async (depois, limite) => {
    if (!ids.length) return { data: [], error: null };
    let consulta = supabase.from("xml_tarefas")
      .select("id, org_id, agendamento_id, ie, nome, status, mensagem, tipos, detalhes, concluido_em, xml_empresas(cnpj, xml_acessos(login))")
      .in("agendamento_id", ids).order("id").limit(limite);
    if (depois) consulta = consulta.gt("id", depois);
    const { data, error } = await consulta;
    return { data: data as unknown as (TarefaPainel & { org_id: string })[] | null, error };
  });
  const certs = resumoCertificados((certificados ?? []) as CertificadoPainel[]);
  const alertasMei = meis ? meisEmAlerta(meis) : null;
  const ranking = meis ? maioresFaturamentosMei(meis) : null;
  const origens = new Map(ags.map((a) => [a.id, a.origem ?? "sefaz"]));
  const r = resumoPainel(leituraTarefas.estado === "ok" ? leituraTarefas.tarefas.map((t) => {
    const origem = origens.get(t.agendamento_id) ?? "sefaz";
    return { ...t, origem, empresaChave: chaveEmpresa({
      org_id: t.org_id, cnpj: origem === "nfse" ? t.ie : t.xml_empresas?.cnpj ?? "", origem, id: t.ie,
    }) };
  }) : [], ags);
  const erroProcessamento = leituraTarefas.estado === "ok" ? null : leituraTarefas.estado === "limite"
    ? `O recorte excede ${numero(LIMITE_TAREFAS_PAINEL)} tarefas. Confira os resultados em Agendamentos.`
    : "Resultados de processamento temporariamente indisponíveis.";
  const erroPendencias = pendencias.estado === "ok" ? null : pendencias.estado === "limite"
    ? `A consulta de pendências excedeu ${numero(LIMITE_TAREFAS_PAINEL)} tarefas do histórico. Consulte os agendamentos anteriores para verificar intervenções.`
    : "Pendências temporariamente indisponíveis. Consulte os agendamentos para verificar intervenções.";
  const cadastradas = !!(sefaz.data?.length || nfse.data?.length);
  const robo = robos?.[0];
  const roboOnline = !!robo && Date.now() - Date.parse(robo.ultimo_sinal) < ROBO_ONLINE_SEGUNDOS * 1000;
  const estadoRobo = erroRobos ? "Estado indisponível" : !robo ? "Sem comunicação" : roboOnline ? "Online" : "Offline";

  const passos = [
    ...(!cadastradas && (sefaz.error || nfse.error) ? [] : [{ feito: cadastradas, titulo: "Cadastrar empresas",
      texto: "Cadastre uma empresa ou importe a planilha pelo agendamento.", href: "/painel/empresas" }]),
    // ligar o robô é com a LotiVisse: só o administrador vê esse passo
    ...(admin ? [{ feito: !!robo, titulo: "Ligar o robô",
      texto: "Ele roda junto com o Chrome e busca os agendamentos sozinho.", href: "/painel/agendamentos" }] : []),
    ...(erroAgs ? [] : [{ feito: ags.length > 0, titulo: "Agendar a primeira competência",
      texto: "Escolha as empresas, a competência e o horário de execução.", href: "/painel/agendar" }]),
    ...(gerencia && !erroPessoas ? [{ feito: (pessoas ?? 0) > 1, titulo: "Cadastrar a equipe",
      texto: "Cada pessoa do escritório com o próprio acesso.", href: "/painel/equipe" }] : []),
  ];
  const proximoPasso = passos.find((p) => !p.feito);
  const concluidos = passos.filter((p) => p.feito).length;
  const acoesOperacionais = pendencias.estado === "ok" ? pendencias.acoes : [];
  const acoes = acoesOperacionais.length;  // ações/pendências: uma empresa pode ter mais de uma (ex.: ATF e NFS-e)
  const empresasComAcao = pendencias.estado === "ok" ? pendencias.empresasComAcao : 0;
  const finalizadas = r.realizadas + r.erros;
  const execucoes = r.execucoes.slice(0, 10);
  const atividade = atividadeRecente(ags, (notas ?? []) as NotaPainel[], (monitores ?? []) as MonitorPainel[]);

  return (
    <>
      <AutoRefresh ativo={r.abertas > 0 || admin} segundos={r.abertas > 0 ? 10 : 60} />
      <header className={`cabeca-pagina ${css.cabeca}`}>
        <h1>Visão geral</h1>
        <Link href="/painel/agendar" className="botao"><Icone nome="agendar" tamanho={18} />Agendar competência</Link>
      </header>

      <nav className={css.atalhos} aria-label="Atalhos">
        {ATALHOS.map((a) => (
          <Link key={a.href} href={a.href} className={css.atalho}><Icone nome={a.icone} tamanho={18} /><span>{a.nome}</span></Link>
        ))}
      </nav>

      {admin && (
        <section className={css.robo} aria-labelledby="estado-robo">
          <div className={css.roboEstado}>
            <span className={roboOnline ? `${css.estado} ${css.online}` : css.estado} aria-hidden="true" />
            <h2 id="estado-robo">Robô de consultas <span className={roboOnline ? `${css.roboRotulo} ${css.online}` : css.roboRotulo}>{estadoRobo}</span></h2>
          </div>
          <div className={css.roboSinal}>
            {robo && <>Última comunicação <time dateTime={robo.ultimo_sinal}>{dataHoraBR(robo.ultimo_sinal)}</time></>}
            {!robo && !erroRobos && "Nenhuma comunicação registrada"}
            {erroRobos && "Consulta do estado temporariamente indisponível"}
          </div>
          {!roboOnline && <Link href="/painel/agendamentos" className={css.roboLink}>{erroRobos ? "Ver agendamentos" : "Ver fila de agendamentos"}</Link>}
          {saldos && saldos.alertas.length > 0 && (
            <a href="#saldos" className={css.roboSaldo}><Icone nome="alerta" tamanho={16} />{textoAlerta(saldos.alertas.length)}</a>
          )}
        </section>
      )}

      <section className={css.secao} id="acoes" aria-labelledby="titulo-pendencias">
        <div className={css.secaoTopo}>
          <h2 id="titulo-pendencias">Pendências</h2>
          <Link href="/painel/agendamentos" aria-label="Consultar agendamentos e páginas anteriores">Histórico completo</Link>
          {acoes > 0 && <span className={css.contagem}><Icone nome="alerta" tamanho={16} />{numero(empresasComAcao)} {empresasComAcao === 1 ? "empresa exige" : "empresas exigem"} intervenção{acoes !== empresasComAcao && <> · {numero(acoes)} pendências</>}</span>}
        </div>
        {erroPendencias ? <p className={css.vazio} role="status">{erroPendencias}</p> : acoes ? (
          <>
            <Pendencias acoes={acoesOperacionais.slice(0, 2)} />
            {acoes > 2 && <details className={css.mais}>
              <summary>Mais {numero(acoes - 2)} {acoes === 3 ? "pendência" : "pendências"}</summary>
              <Pendencias acoes={acoesOperacionais.slice(2)} />
            </details>}
          </>
        ) : <p className={css.vazio}>{!(pendencias.estado === "ok" && pendencias.desconhecidas > 0) && <Icone nome="visto" tamanho={17} />}{pendencias.estado === "ok" && pendencias.desconhecidas > 0 ? "Há resultados desconhecidos; consulte as execuções para confirmar as intervenções." : "Nenhuma intervenção identificada no histórico consultado."}</p>}
        {pendencias.estado === "ok" && acoes > 0 && pendencias.desconhecidas > 0 && <p role="status">Há resultados desconhecidos; não foi possível confirmar todas as intervenções.</p>}
      </section>

      <section className={css.secao} aria-labelledby="titulo-indicadores">
        <div className={css.secaoTopo}><h2 id="titulo-indicadores">Indicadores de processamento</h2></div>
        <p className="suave">Até {LIMITE_AGENDAMENTOS_PAINEL} agendamentos mais recentes, pela data de criação.
          {ags.length > 0 && <> De {dataHoraBR(ags.at(-1)!.criado_em)} a {dataHoraBR(ags[0].criado_em)}.</>}
          Serviços contados por execução. Taxa: sem erro ÷ finalizados; abertos, cancelados e desconhecidos ficam fora.
        </p>
        {erroProcessamento ? <p className={css.vazio} role="status">{erroProcessamento}</p> : <dl className={css.indicadores}>
          <div className={css.indicador}>
            <dt>Empresas com resultado</dt>
            <dd><strong>{numero(r.empresasProcessadas)}</strong><span className={css.indicadorNota}>Com algum serviço finalizado no recorte</span></dd>
          </div>
          <div className={css.indicador}>
            <dt>Agendamentos</dt>
            <dd><strong>{numero(r.agendamentos)}</strong><span className={css.indicadorNota}>{ags[0] ? `Última competência ${competenciaBR(ags[0].competencia)}` : "Nenhuma competência agendada"}</span></dd>
          </div>
          <div className={css.indicador}>
            <dt>Serviços realizados</dt>
            <dd><strong>{numero(r.realizadas)}</strong><span className={css.indicadorNota}><b>{numero(r.abertas)}</b> em andamento · <b>{numero(r.erros)}</b> com falha{r.desconhecidas > 0 && <> · <b>{numero(r.desconhecidas)}</b> desconhecidos</>}</span></dd>
          </div>
          <div className={css.indicador}>
            <dt>Empresas sem falhas</dt>
            <dd><strong>{numero(r.empresasOk)}</strong><span className={css.indicadorNota}>Todos os serviços finalizados sem erro no recorte</span></dd>
          </div>
          <div className={`${css.indicador} ${css.taxa}`}>
            <dt>Taxa de sucesso</dt>
            <dd>
              <strong>{r.taxa === null ? "—" : `${r.taxa}%`}</strong>
              {r.taxa !== null && <span className={css.taxaTrilho} aria-hidden="true"><span style={{ inlineSize: `${r.taxa}%` }} /></span>}
              <span className={css.indicadorNota}>{r.taxa === null ? "Aguardando serviços finalizados" : `${numero(r.realizadas)} de ${numero(finalizadas)} finalizadas sem erro`}</span>
            </dd>
          </div>
        </dl>}
      </section>

      <section className={css.secao} aria-labelledby="titulo-execucoes">
        <div className={css.secaoTopo}>
          <h2 id="titulo-execucoes">Execuções</h2>
          {ags.length > 0 && <Link href="/painel/agendamentos" className="link-discreto">Ver todos os agendamentos <Icone nome="seta" tamanho={15} /></Link>}
        </div>
        {erroProcessamento ? <p className={css.vazio} role="status">{erroProcessamento}</p> : execucoes.length === 0 ? (
          <p className={css.vazio}>Os resultados aparecerão após o primeiro agendamento.</p>
        ) : (
          <Tabela rotulo="Agendamentos recentes" className={css.execucoes}>
            <table>
              <caption className="sr">Agendamentos recentes</caption>
              <thead>
                <tr>
                  <th scope="col">Competência</th><th scope="col">Origem</th><th scope="col">Agendado em</th>
                  <th scope="col" className={css.num}>Empresas</th><th scope="col" className={css.num}>Tarefas realizadas</th>
                  <th scope="col" className={css.num}>Em andamento</th><th scope="col" className={css.num}>Empresas sem falhas</th>
                  <th scope="col" className={css.num}>Sucesso</th><th scope="col" className={css.num}>Intervenção</th>
                </tr>
              </thead>
              <tbody>
                {execucoes.map((e) => {
                  const mes = competenciaBR(e.competencia);
                  const origem = e.origem === "nfse" ? "NFS-e" : "SEFAZ";
                  const agendadoEm = dataHoraBR(e.criado_em);
                  return (
                    <tr key={e.id}>
                      <th scope="row">
                        <Link href={`/painel/agendamentos/${e.id}`} aria-label={`Ver execução de ${mes} · ${origem} · ${agendadoEm}`}>{mes} <Icone nome="seta" tamanho={14} /></Link>
                      </th>
                      <td className={css.colOrigem}>{origem}</td>
                      <td><time dateTime={e.criado_em}>{agendadoEm}</time></td>
                      <td className={css.num}>{numero(e.empresas)}</td>
                      <td className={css.num}>{numero(e.realizadas)}</td>
                      <td className={`${css.num} ${e.abertas ? css.emCurso : "suave"}`}>{numero(e.abertas)}</td>
                      <td className={css.num}>{numero(e.ok)} <span className="suave">de {numero(e.empresas)}</span></td>
                      <td className={css.num}><b>{e.taxa === null ? "—" : `${e.taxa}%`}</b></td>
                      <td className={css.num}>{e.acoes > 0 ? <span className={css.contagem}>{numero(e.acoes)} {e.acoes === 1 ? "empresa" : "empresas"}</span> : <span className="suave">Nenhuma</span>}</td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </Tabela>
        )}
      </section>

      <div className={css.dupla}>
        <section className={css.secao} aria-labelledby="titulo-certificados">
          <div className={css.secaoTopo}>
            <h2 id="titulo-certificados">Certificados digitais</h2>
            <Link href="/painel/certificados" className="link-discreto">Ver certificados <Icone nome="seta" tamanho={15} /></Link>
          </div>
          {erroCertificados ? <p className={css.vazio} role="status">Certificados temporariamente indisponíveis.</p> : certs.total === 0 ? (
            <p className={css.vazio}>Nenhum certificado enviado. <Link href="/painel/certificados">Enviar o primeiro</Link></p>
          ) : (
            <div className={css.painelBloco}>
              <div className={css.trilhoCert} aria-hidden="true">
                {certs.vencidos > 0 && <span className={css.segVencido} style={{ flexGrow: certs.vencidos }} />}
                {certs.vencendo > 0 && <span className={css.segVencendo} style={{ flexGrow: certs.vencendo }} />}
                {certs.validos > 0 && <span className={css.segValido} style={{ flexGrow: certs.validos }} />}
                {certs.semLeitura > 0 && <span className={css.segSem} style={{ flexGrow: certs.semLeitura }} />}
              </div>
              <dl className={css.legendaCert}>
                <div><dt><i className={css.segVencido} />Vencidos</dt><dd>{numero(certs.vencidos)}</dd></div>
                <div><dt><i className={css.segVencendo} />Vencem em 30 dias</dt><dd>{numero(certs.vencendo)}</dd></div>
                <div><dt><i className={css.segValido} />Válidos</dt><dd>{numero(certs.validos)}</dd></div>
                {certs.semLeitura > 0 && <div><dt><i className={css.segSem} />Validade não lida</dt><dd>{numero(certs.semLeitura)}</dd></div>}
              </dl>
              {certs.atencao.length > 0 && (
                <ul className={css.listaCompacta} aria-label="Certificados que vencem primeiro">
                  {certs.atencao.map((c) => (
                    <li key={c.id}>
                      <span className={css.itemNome}><b>{c.nome || "Certificado"}</b><span>{c.cnpj ? `CNPJ\u00a0${formatarDocumento(c.cnpj)}` : ""}</span></span>
                      <span className={`status ${(c.dias ?? 0) < 0 ? "st-erro" : "st-alerta"}`}>
                        {(c.dias ?? 0) < 0 ? "Vencido" : c.dias === 0 ? "Vence hoje" : `Vence em ${c.dias} dia${c.dias === 1 ? "" : "s"}`}
                      </span>
                    </li>
                  ))}
                  {certs.maisAtencao > 0 && (
                    <li className={css.itemMais}><Link href="/painel/certificados">Ver {certs.maisAtencao === 1 ? "o outro" : `os outros ${numero(certs.maisAtencao)}`} em Certificados</Link></li>
                  )}
                </ul>
              )}
              {/* rodapé no fim do quadro: com a coluna do MEI mais alta, o quadro estica e o rodapé desce junto */}
              <p className={css.blocoRodape}>
                {certs.atencao.length === 0 && <span>Nenhum certificado vence nos próximos 30 dias.</span>}
                <Link href="/painel/certificados">Enviar ou renovar um certificado</Link>
              </p>
            </div>
          )}
        </section>

        {alertasMei ? (
          <section className={css.secao} aria-labelledby="titulo-mei">
            <div className={css.secaoTopo}>
              <h2 id="titulo-mei">MEI perto do limite</h2>
              <Link href="/painel/mei" className="link-discreto">Ver monitoramento <Icone nome="seta" tamanho={15} /></Link>
            </div>
            {meis?.some((m) => m.ano.conferirFontes || m.ano.faturamento.nivel === "sem_dados") && <p role="status">Há MEIs com apuração parcial ou sem leitura. Confira as fontes no detalhe antes de concluir que não há faturamento ou alerta.</p>}
            {alertasMei.total === 0 ? (
              <p className={css.vazio}><Icone nome="visto" tamanho={17} />{meis?.length ? `Nenhum MEI perto do limite em ${ano}.` : "Nenhum MEI acompanhado ainda."}</p>
            ) : (
              <ul className={`${css.listaCompacta} ${css.painelBloco}`}>
                {alertasMei.itens.map((m) => (
                  <li key={`${m.org}-${m.ie}`} className={css.mei}>
                    <span className={css.itemNome}>
                      <Link href={`/painel/mei/${m.ie}?ano=${ano}${admin ? `&org=${m.org}` : ""}`}>{m.nome || "MEI"}</Link>
                      <span>{m.medida === "compras" ? "Compras" : "Faturamento"}: {Math.round(m.pct * 100)}% do limite</span>
                    </span>
                    <span className={`status ${NIVEIS[m.ano.nivel].classe}`}>{NIVEIS[m.ano.nivel].nome}</span>
                    {/* medidor do limite: escala até 120% (onde a consequência muda); o traço marca os 100% */}
                    <span className={css.medidor} aria-hidden="true">
                      <span className={m.pct >= 1 ? css.medidorAcima : css.medidorPerto} style={{ inlineSize: `${(Math.min(m.pct, 1.2) / 1.2) * 100}%` }} />
                    </span>
                  </li>
                ))}
                {alertasMei.total > alertasMei.itens.length && (
                  <li className={css.itemMais}>
                    <Link href="/painel/mei">Ver {alertasMei.total - alertasMei.itens.length === 1 ? "o outro" : `os outros ${numero(alertasMei.total - alertasMei.itens.length)}`} no monitoramento</Link>
                  </li>
                )}
              </ul>
            )}
          </section>
        ) : (
          <section className={css.secao} aria-labelledby="titulo-mei">
            <div className={css.secaoTopo}><h2 id="titulo-mei">MEI perto do limite</h2></div>
            <p className={css.vazio} role="status">Monitoramento MEI temporariamente indisponível.</p>
          </section>
        )}
      </div>

      <section className={css.secao} aria-labelledby="titulo-ranking-mei">
        <div className={css.secaoTopo}>
          <h2 id="titulo-ranking-mei">Maiores faturamentos MEI em {ano}</h2>
          <Link href="/painel/mei" className="link-discreto">Ver monitoramento <Icone nome="seta" tamanho={15} /></Link>
        </div>
        <p className="suave">Valores apurados até as consultas disponíveis; meses sem leitura não significam faturamento zero.</p>
        {ranking === null ? <p className={css.vazio} role="status">Faturamento anual temporariamente indisponível.</p> :
          ranking.length === 0 ? <p className={css.vazio}>Nenhum faturamento apurado em {ano}.</p> : (
            <ol className={css.listaCompacta}>
              {ranking.map((m) => (
                <li key={`${m.org}-${m.ie}`}>
                  <span className={css.itemNome}>
                    <Link href={`/painel/mei/${m.ie}?ano=${ano}${admin ? `&org=${m.org}` : ""}`}>{m.nome || "MEI"}</Link>
                  </span>
                  <span><b>{reais.format(m.ano.faturamento.total)}</b>{m.ano.conferirFontes && <small> Apuração parcial: confira as fontes no detalhe</small>}</span>
                </li>
              ))}
            </ol>
          )}
      </section>

      <section className={css.secao} aria-labelledby="titulo-atividade">
        <div className={css.secaoTopo}>
          <h2 id="titulo-atividade">Atividade recente</h2>
          <span className="suave">{erroNotasHoje || notasHoje === null
            ? "Contagem de NF-e recebidas hoje indisponível"
            : `${numero(notasHoje)} ${notasHoje === 1 ? "NF-e recebida encontrada" : "NF-e recebidas encontradas"} hoje`}</span>
        </div>
        {erroMonitores && <p role="status">Identificação das empresas monitoradas temporariamente indisponível.</p>}
        {(erroAgs || erroNotas) && <p className={css.vazio} role="status">
          {erroAgs && erroNotas ? "Atividade recente temporariamente indisponível." :
            erroAgs ? "Agendamentos temporariamente indisponíveis." : "NF-e recebidas temporariamente indisponíveis."}
        </p>}
        {atividade.length === 0 ? (
          !erroAgs && !erroNotas && <p className={css.vazio}>As notas encontradas e as competências agendadas aparecerão aqui.</p>
        ) : (
          <ol className={css.atividade}>
            {atividade.map((a) => (
              <li key={a.id}>
                <span className={`${css.atividadeTipo} ${a.tipo === "nota" ? css.tipoNota : css.tipoExecucao}`}>{a.tipo === "nota" ? "NF-e" : "Execução"}</span>
                <Link href={a.link} className={css.atividadeTitulo}>{a.titulo}</Link>
                <span className={css.atividadeDetalhe}>{a.detalhe}</span>
                <time dateTime={a.quando}>{dataHoraBR(a.quando)}</time>
              </li>
            ))}
          </ol>
        )}
      </section>

      {proximoPasso && (
        <details className={css.configuracao}>
          <summary>
            <span><b>Primeiros passos</b> <span className="suave">{concluidos} de {passos.length} concluídos</span></span>
            <span className={css.proximo}>Próximo passo <b>{proximoPasso.titulo}</b></span>
            <Icone nome="abaixo" tamanho={17} />
          </summary>
          <ol>
            {[...passos.filter((p) => !p.feito), ...passos.filter((p) => p.feito)].map((p) => (
              <li key={p.titulo} className={p.feito ? `${css.passo} ${css.feito}` : css.passo}>
                <span className={css.passoSituacao}>{p.feito ? "Concluído" : "Pendente"}</span>
                <div><Link href={p.href}>{p.titulo}</Link><p>{p.texto}</p></div>
              </li>
            ))}
          </ol>
        </details>
      )}

      {saldos && <SaldosApi saldos={saldos} />}
    </>
  );
}
