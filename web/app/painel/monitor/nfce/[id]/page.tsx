import Link from "next/link";
import { notFound } from "next/navigation";
import AutoRefresh from "@/components/AutoRefresh";
import Icone from "@/components/Icones";
import BotaoRemover from "../../../empresas/BotaoRemover";
import { contexto } from "@/lib/sessao";
import { dataBR, dataHoraBR, formatarDocumento } from "@/lib/documentos";
import { carregarEmpresaNfce, carregarEmpresasNfce, carregarNotasNfce, carregarSeriesNfce, avisosDaNumeracao, carregarSaltos, semAvulsas } from "@/lib/nfce-dados";
import { SITUACAO_EMPRESA_NFCE, competenciaBR, limitesMes, mesAnterior, mesDe, reais, resumir } from "@/lib/nfce";
import { classificarVagos, hojeBR, parcialAteNumero, rotuloVagos, vagosQueExistem, vagosSemResposta } from "@/lib/vagos";
import { consultarAgoraNfce, reconsultarNfce, removerNfce } from "../actions";
import AdicionarNfce from "../AdicionarNfce";
import IntervalosSerie from "../../IntervalosSerie";
import SaltosSerie from "../../SaltosSerie";
import TabelaNotasNfce from "./TabelaNotasNfce";
import { carregarEntrega } from "@/lib/pastas-dados";
import MensagemRobo from "@/components/ui/MensagemRobo";
import EntregaPasta from "../../EntregaPasta";
import BuscaNota from "../../BuscaNota";
import { carregarBusca } from "@/lib/busca-dados";
import { lerNumero } from "@/lib/busca-nota";

const dia = /^\d{4}-\d{2}-\d{2}$/;
const numero = (n: number) => n.toLocaleString("pt-BR");

export default async function NotasNfce({ params, searchParams }: {
  params: Promise<{ id: string }>;
  searchParams: Promise<{ de?: string; ate?: string; status?: string; serie?: string; q?: string }>;
}) {
  const { id } = await params;
  const filtros = await searchParams;
  const { supabase, perfil, admin } = await contexto();
  const gerencia = admin || perfil.papel === "gestor";
  const empresa = await carregarEmpresaNfce(supabase, id);
  if (!empresa) notFound();

  const mesAtual = mesDe();
  const [padraoDe, padraoAte] = limitesMes(mesAtual);
  const de = filtros.de && dia.test(filtros.de) ? filtros.de : padraoDe;
  const ate = filtros.ate && dia.test(filtros.ate) && filtros.ate >= de ? filtros.ate : padraoAte;
  const status = ["autorizada", "cancelada"].includes(filtros.status ?? "") ? filtros.status! : "";
  const serie = (filtros.serie ?? "").replace(/\D/g, "").slice(0, 3);
  const termo = (filtros.q ?? "").trim().slice(0, 60);

  const [{ dados: empresas }, todas, series, saltos, entrega] = await Promise.all([
    carregarEmpresasNfce(supabase), carregarNotasNfce(supabase, de, ate, empresa), carregarSeriesNfce(supabase, empresa.id),
    carregarSaltos(supabase, empresa.id), carregarEntrega(supabase, empresa.org_id, "nfce_monitor", empresa.cnpj),
  ]);
  const alvo = lerNumero(termo, serie, series.map((x) => x.serie), empresa.cnpj, "65");
  const acervo = await carregarBusca(supabase, empresa, "nfce_monitor", alvo);
  const avulsas = acervo && acervo !== "falha" ? acervo.avulsas : [];
  const mesmoMes = de.slice(0, 7) === ate.slice(0, 7);
  const avisos = mesmoMes ? await avisosDaNumeracao(supabase, "xml_nfce_notas", empresa, de, series, todas, avulsas) : {};
  todas.sort((a, b) => (b.emissao ?? "").localeCompare(a.emissao ?? "") || b.numero - a.numero);
  const digitos = termo.replace(/\D/g, "");
  const notas = todas.filter((n) => (!status || n.situacao === status) && (!serie || Number(n.serie) === Number(serie))
    && (!termo || (digitos && (n.chave.includes(digitos) || String(n.numero) === digitos || n.consumidor_doc.includes(digitos)))
      || n.consumidor_nome.toLowerCase().includes(termo.toLowerCase())));
  const r = resumir(notas);
  const s = SITUACAO_EMPRESA_NFCE[empresa.status] ?? SITUACAO_EMPRESA_NFCE.fila;
  const mesDoFiltro = de.slice(0, 7);
  const autorizadas = todas.filter((n) => n.situacao === "autorizada");
  const prontos = autorizadas.filter((n) => n.xml_pronto).length;
  const aConferir = autorizadas.length - prontos;
  const reaproveitadas = todas.filter((n) => n.reaproveitada);
  const filtrado = !!(filtros.de || filtros.ate || status || serie || termo);
  const anterior = mesAnterior(mesAtual);
  const ocupado = empresa.status === "processando";
  const pacote = `/painel/monitor/nfce/${empresa.id}/pacote?mes=${mesDoFiltro}`;

  return (
    <>
      <AutoRefresh ativo={ocupado} segundos={10} />
      <p><Link href="/painel/monitor/nfce" className="link-discreto">← NFC-e (65)</Link></p>

      <div className="nfce-topo">
        <details className="seletor-empresa">
          <summary>
            <span className="numero-icone"><Icone nome="empresas" tamanho={18} /></span>
            <span className="seletor-texto"><strong>{empresa.nome}</strong>
              <small className="suave doc">{formatarDocumento(empresa.cnpj)}{empresa.uf && ` · ${empresa.uf}`}</small></span>
            <Icone nome="abaixo" tamanho={16} />
          </summary>
          <ul className="menu-suspenso" aria-label="Trocar de empresa">
            {empresas.map((e) => (
              <li key={e.id}><Link href={`/painel/monitor/nfce/${e.id}`} aria-current={e.id === empresa.id ? "page" : undefined}>
                {e.nome}<small className="suave doc">{formatarDocumento(e.cnpj)}</small></Link></li>
            ))}
          </ul>
        </details>
        <div className="nfce-topo-direita">
          <span className="suave">
            <span className={`status ${s.classe}`}>{s.nome}</span>{" "}
            {ocupado ? "Consultando agora" : empresa.ultima_consulta ? <>Última consulta {dataHoraBR(empresa.ultima_consulta)}</> : "Ainda não consultada"}
            {empresa.reconsultar && !ocupado && <> · reconsulta pedida</>}
          </span>
          <details className="menu-acoes">
            <summary className="botao"><Icone nome="atualizar" tamanho={18} /> Ações</summary>
            <ul className="menu-suspenso alinhar-direita">
              <li><form action={consultarAgoraNfce}><input type="hidden" name="id" value={empresa.id} />
                <button type="submit" className="item-menu" disabled={ocupado}><Icone nome="atualizar" tamanho={18} /> Consultar agora</button></form></li>
              <li><form action={reconsultarNfce}><input type="hidden" name="id" value={empresa.id} />
                <button type="submit" className="item-menu" disabled={ocupado || empresa.reconsultar}>
                  <Icone nome="visto" tamanho={18} /> Reconsultar a situação das notas</button></form></li>
              <li>{mesmoMes && prontos ? <a className="item-menu" href={pacote} download><Icone nome="pacote" tamanho={18} /> Baixar pacote da competência</a>
                : <button type="button" className="item-menu" disabled><Icone nome="pacote" tamanho={18} /> Baixar pacote da competência</button>}</li>
              {!entrega && <li className="info-menu"><Icone nome="arquivo" tamanho={18} />
                  <span>PDFs da SEFAZ e DANFC-e: na pasta da empresa no Google Drive, em <code>MMAAAA/NFC-e Emitidas</code></span></li>}
              {gerencia && (
                <li className="item-perigo"><form action={removerNfce}><input type="hidden" name="id" value={empresa.id} />
                  <BotaoRemover apelido={empresa.nome} pergunta={`Tirar ${empresa.nome} do Monitor NFC-e? As notas já encontradas continuam no histórico.`} />
                  <span className="suave">Tirar do monitoramento</span></form></li>
              )}
            </ul>
          </details>
        </div>
      </div>
      {empresa.mensagem && empresa.status !== "ok" && (
        <div className="faixa alerta faixa-com-acao">
          <MensagemRobo texto={empresa.mensagem} />
          {gerencia && empresa.status === "referencia" && <AdicionarNfce cnpj={empresa.cnpj} rotulo="Informar notas de referência" secundario />}
        </div>
      )}

      {entrega && <EntregaPasta entrega={entrega} orgId={empresa.org_id} origem="nfce_monitor" cnpj={empresa.cnpj} mes={mesDoFiltro} />}

      <div className="painel-numeros nfce-numeros">
        <div className="numero-cartao">
          <span className="numero-icone"><Icone nome="cupom" /></span>
          <span className="nome">NFC-e emitidas</span>
          <span className="valor">{numero(r.notas)}</span>
        </div>
        <div className="numero-cartao">
          <span className="numero-icone"><Icone nome="mei" /></span>
          <span className="nome">Valores autorizados</span>
          <span className="valor valor-moeda">{reais(r.valor)}</span>
        </div>
        <div className="numero-cartao">
          <span className="numero-icone icone-erro"><Icone nome="fechar" /></span>
          <span className="nome">Canceladas</span>
          <span className="valor">{numero(r.canceladas)}</span>
        </div>
        <div className="numero-cartao">
          <span className="numero-icone"><Icone nome="agendar" /></span>
          <span className="nome">Período (emissão)</span>
          <span className="valor valor-periodo">{dataBR(de)} a {dataBR(ate)}</span>
        </div>
      </div>

      <section className="faixa-cobertura" aria-label="Numeração conferida">
        <span className="cobertura-titulo"><span className="ponto-vivo" aria-hidden="true" /> Numeração conferida</span>
        {series.length ? series.map((x) => (
          <span key={x.serie} className="cobertura-serie">
            Série <strong>{x.serie}</strong>
            {x.maior_numero ? <> até o nº <strong>{x.maior_numero}</strong></> : " aguardando a primeira consulta"}
            <IntervalosSerie aviso={avisos[x.serie]} />
            <SaltosSerie saltos={saltos} serie={x.serie} />
            {mesmoMes && (() => {
              const numeros = semAvulsas(todas, avulsas).filter((n) => Number(n.serie) === Number(x.serie)).map((n) => n.numero);
              const ate_ = parcialAteNumero(x.menor_consultado, numeros);
              return ate_ ? <span className="status st-alerta" title="A leitura da numeração ainda não chegou ao começo da competência. Só avisa: o robô continua de onde parou.">
                competência parcial até o nº {ate_}</span> : null;
            })()}
            {(() => {
              const sem = vagosSemResposta(x.vagos, x.vagos_estado, hojeBR()), existem = vagosQueExistem(x.vagos, x.vagos_estado);
              const { pendentes, encerrados } = classificarVagos(x.vagos.filter((n) => !sem.includes(n) && !existem.includes(n)), x.vagos_estado, hojeBR());
              if (!sem.length && !existem.length && !pendentes.length && !encerrados.length) return null;
              return (
                <details className="detalhe-vago">
                  <summary className="status st-alerta">{rotuloVagos(pendentes, encerrados, sem, existem)}</summary>
                  <div className="menu-suspenso texto-vago">
                    {pendentes.length > 0 && <p><strong>Série {x.serie}, pendentes de reconsulta:</strong> {pendentes.slice(0, 30).join(", ")}{pendentes.length > 30 ? "…" : ""}</p>}
                    {encerrados.length > 0 && <p><strong>Série {x.serie}, encerrados:</strong> {encerrados.slice(0, 30).join(", ")}{encerrados.length > 30 ? "…" : ""}</p>}
                    {existem.length > 0 && <p><strong>Série {x.serie}, com nota sem chave:</strong> {existem.slice(0, 30).join(", ")}{existem.length > 30 ? "…" : ""}. A SEFAZ informou que a nota existe, mas não a chave dela. Informe a chave como nota de referência.</p>}
                    {sem.length > 0 && <p><strong>Série {x.serie}, sem resposta da SEFAZ:</strong> {sem.slice(0, 30).join(", ")}{sem.length > 30 ? "…" : ""}. A nota pode existir: confira no emissor ou na EFD.</p>}
                    {pendentes.length + encerrados.length > 0 && <p className="suave">A SEFAZ respondeu que os números pendentes e encerrados não existem. Costuma ser nota rejeitada e número pulado: o emitente deve
                      inutilizar o número (confira no emissor ou na EFD, C100 com COD_SIT 05). O robô confere uma vez por dia até o fim da competência
                      (visto nos dias 29 a 31, até o dia 2 do mês seguinte); depois o número fica encerrado.</p>}
                  </div>
                </details>
              );
            })()}
          </span>
        )) : <span className="suave">As séries aparecem depois da primeira consulta.</span>}
        {reaproveitadas.length > 0 && (
          <span className="cobertura-serie suave">
            {reaproveitadas.length === 1 ? `nº ${reaproveitadas[0].numero} emitido fora da sequência` : `${reaproveitadas.length} números emitidos fora da sequência`}
          </span>
        )}
      </section>

      <form className="filtros-nfce" role="search" aria-label="Filtrar notas">
        <div className="periodo-nfce">
          <label className="sr" htmlFor="de">De</label>
          <input id="de" name="de" type="date" defaultValue={de} />
          <Icone nome="seta" tamanho={16} />
          <label className="sr" htmlFor="ate">Até</label>
          <input id="ate" name="ate" type="date" defaultValue={ate} />
        </div>
        <label className="sr" htmlFor="status">Situação</label>
        <select id="status" name="status" defaultValue={status}>
          <option value="">Todas as situações</option>
          <option value="autorizada">Autorizadas</option>
          <option value="cancelada">Canceladas</option>
        </select>
        <label className="sr" htmlFor="serie">Série</label>
        <input id="serie" name="serie" type="text" placeholder="Série" inputMode="numeric" defaultValue={serie} className="campo-serie" />
        <label className="sr" htmlFor="q">Buscar</label>
        <input id="q" name="q" type="search" placeholder="Buscar por chave, número, CPF/CNPJ ou nome" defaultValue={termo} className="campo-busca" />
        <button type="submit"><Icone nome="busca" tamanho={18} /> Filtrar</button>
        {filtrado && <Link href={`/painel/monitor/nfce/${empresa.id}`} className="botao secundario"><Icone nome="fechar" tamanho={18} /> Limpar</Link>}
        <span className="atalhos-mes">
          <Link href={`/painel/monitor/nfce/${empresa.id}?de=${limitesMes(mesAtual)[0]}&ate=${limitesMes(mesAtual)[1]}`}>Mês atual</Link>
          <Link href={`/painel/monitor/nfce/${empresa.id}?de=${limitesMes(anterior)[0]}&ate=${limitesMes(anterior)[1]}`}>{competenciaBR(anterior)}</Link>
        </span>
      </form>

      <BuscaNota acervo={acervo} alvo={alvo} naTela={notas.map((n) => n.chave)} empresa={empresa} origem="nfce_monitor" entrega={entrega} />

      <section className={notas.length ? "cartao cartao-notas cartao-solto" : "cartao cartao-notas"}>
        <TabelaNotasNfce notas={notas} empresaId={empresa.id} />
      </section>

      {mesmoMes && (
        <section className="cartao pacote-competencia">
          <span className="numero-icone"><Icone nome="pacote" /></span>
          <div>
            <h2 className="titulo-cartao">Pacote da competência {competenciaBR(mesDoFiltro)}</h2>
            <p className="suave">
              {numero(prontos)} XML de importação {prontos === 1 ? "pronto" : "prontos"} para o sistema contábil
              {aConferir > 0 && <> · <strong className="texto-alerta">{numero(aConferir)} a conferir</strong> (ficam fora do pacote até fechar as contas)</>}.
              Os XML de importação levam os dados da consulta à SEFAZ e não substituem o XML autorizado.
            </p>
          </div>
          {prontos ? <a className="botao secundario" href={pacote} download><Icone nome="baixar" tamanho={18} /> NFC-e {mesDoFiltro} importacao.zip</a>
            : <button type="button" className="secundario" disabled><Icone nome="baixar" tamanho={18} /> NFC-e {mesDoFiltro} importacao.zip</button>}
        </section>
      )}
    </>
  );
}
