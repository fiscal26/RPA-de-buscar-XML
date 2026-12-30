import Link from "next/link";
import { notFound } from "next/navigation";
import AutoRefresh from "@/components/AutoRefresh";
import Icone from "@/components/Icones";
import { carregarEntrega } from "@/lib/pastas-dados";
import MensagemRobo from "@/components/ui/MensagemRobo";
import EntregaPasta from "../../EntregaPasta";
import BuscaNota from "../../BuscaNota";
import { carregarBusca } from "@/lib/busca-dados";
import { lerNumero } from "@/lib/busca-nota";
import BotaoRemover from "../../../empresas/BotaoRemover";
import { contexto } from "@/lib/sessao";
import { dataBR, dataHoraBR, formatarDocumento } from "@/lib/documentos";
import { competenciaBR, limitesMes, mesAnterior, mesDe, reais } from "@/lib/nfce";
import { SITUACAO_EMPRESA_EMITIDAS, resumirEmitidas } from "@/lib/nfe-emitidas";
import { carregarEmpresaEmitidas, carregarEmpresasEmitidas, carregarNotasEmitidas, carregarSeriesEmitidas } from "@/lib/nfe-emitidas-dados";
import { consultarAgoraEmitidas, reconsultarEmitidas, removerEmitidas } from "../actions";
import { avisosDaNumeracao, carregarSaltos, semAvulsas } from "@/lib/nfce-dados";
import { hojeBR } from "@/lib/vagos";
import SeriesEmitidas from "./SeriesEmitidas";
import TabelaNotasEmitidas from "./TabelaNotasEmitidas";

const dia = /^\d{4}-\d{2}-\d{2}$/;
const numero = (n: number) => n.toLocaleString("pt-BR");

export default async function NotasEmitidas({ params, searchParams }: {
  params: Promise<{ id: string }>;
  searchParams: Promise<{ de?: string; ate?: string; status?: string; serie?: string; q?: string }>;
}) {
  const { id } = await params;
  const filtros = await searchParams;
  const { supabase, perfil, admin } = await contexto();
  const gerencia = admin || perfil.papel === "gestor";
  const empresa = await carregarEmpresaEmitidas(supabase, id);
  if (!empresa) notFound();

  const mesAtual = mesDe();
  const [padraoDe, padraoAte] = limitesMes(mesAtual);
  const de = filtros.de && dia.test(filtros.de) ? filtros.de : padraoDe;
  const ate = filtros.ate && dia.test(filtros.ate) && filtros.ate >= de ? filtros.ate : padraoAte;
  const status = ["autorizada", "cancelada", "sem_xml"].includes(filtros.status ?? "") ? filtros.status! : "";
  const serie = (filtros.serie ?? "").replace(/\D/g, "").slice(0, 3);
  const termo = (filtros.q ?? "").trim().slice(0, 60);

  const [{ dados: empresas }, todas, series, saltos, entrega] = await Promise.all([
    carregarEmpresasEmitidas(supabase), carregarNotasEmitidas(supabase, de, ate, empresa), carregarSeriesEmitidas(supabase, empresa.id),
    carregarSaltos(supabase, empresa.id), carregarEntrega(supabase, empresa.org_id, "nfe_emitidas", empresa.cnpj),
  ]);
  const alvo = lerNumero(termo, serie, series.map((x) => x.serie), empresa.cnpj, "55");
  const acervo = await carregarBusca(supabase, empresa, "nfe_emitidas", alvo);
  const avulsas = acervo && acervo !== "falha" ? acervo.avulsas : [];
  const mesmoMes = de.slice(0, 7) === ate.slice(0, 7);
  const avisos = mesmoMes ? await avisosDaNumeracao(supabase, "xml_nfe_emit_notas", empresa, de, series, todas, avulsas) : {};
  todas.sort((a, b) => (b.emissao ?? "").localeCompare(a.emissao ?? "") || b.numero - a.numero);
  const digitos = termo.replace(/\D/g, "");
  const minusculo = termo.toLowerCase();
  const notas = todas.filter((n) => (!status || (status === "sem_xml" ? n.situacao === "autorizada" && !n.xml_pronto : n.situacao === status))
    && (!serie || Number(n.serie) === Number(serie))
    && (!termo || (digitos && (n.chave.includes(digitos) || String(n.numero) === digitos || n.destinatario_doc.includes(digitos)))
      || n.destinatario_nome.toLowerCase().includes(minusculo) || n.natureza.toLowerCase().includes(minusculo)));
  const r = resumirEmitidas(notas);
  const s = SITUACAO_EMPRESA_EMITIDAS[empresa.status] ?? SITUACAO_EMPRESA_EMITIDAS.fila;
  const mesDoFiltro = de.slice(0, 7);
  const comXml = todas.filter((n) => n.situacao === "autorizada" && n.xml_pronto).length;
  const filtrado = !!(filtros.de || filtros.ate || status || serie || termo);
  const anterior = mesAnterior(mesAtual);
  const ocupado = empresa.status === "processando";
  const base = `/painel/monitor/emitidas/${empresa.id}`;
  const pacote = `${base}/pacote?mes=${mesDoFiltro}`;

  return (
    <>
      <AutoRefresh ativo={ocupado} segundos={10} />
      <div className="cabeca-pagina cabeca-emitidas">
        <div>
          <p className="sobretitulo"><Link href="/painel/monitor/emitidas" className="link-discreto">Monitor Fiscal · NF-e emitidas</Link></p>
          <h1>{empresa.nome}</h1>
          <p className="suave doc">{formatarDocumento(empresa.cnpj)}{empresa.uf && ` · ${empresa.uf}`}{empresa.codigo && ` · ID ${empresa.codigo}`}</p>
        </div>
      </div>

      <div className="nfce-topo">
        <details className="seletor-empresa">
          <summary>
            <span className="numero-icone"><Icone nome="empresas" tamanho={18} /></span>
            <span className="seletor-texto"><strong>Trocar de empresa</strong>
              <small className="suave">{empresas.length} com captura de NF-e emitidas</small></span>
            <Icone nome="abaixo" tamanho={16} />
          </summary>
          <ul className="menu-suspenso" aria-label="Trocar de empresa">
            {empresas.map((e) => (
              <li key={e.id}><Link href={`/painel/monitor/emitidas/${e.id}`} aria-current={e.id === empresa.id ? "page" : undefined}>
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
              <li><form action={consultarAgoraEmitidas}><input type="hidden" name="id" value={empresa.id} />
                <button type="submit" className="item-menu" disabled={ocupado || !series.some((x) => x.ativa)}>
                  <Icone nome="atualizar" tamanho={18} /> Consultar agora</button></form></li>
              <li><form action={reconsultarEmitidas}><input type="hidden" name="id" value={empresa.id} />
                <button type="submit" className="item-menu" disabled={ocupado || empresa.reconsultar}>
                  <Icone nome="visto" tamanho={18} /> Reconsultar a situação das notas</button></form></li>
              <li>{mesmoMes && comXml ? <a className="item-menu" href={pacote} download><Icone nome="pacote" tamanho={18} /> Baixar XML da competência</a>
                : <button type="button" className="item-menu" disabled><Icone nome="pacote" tamanho={18} /> Baixar XML da competência</button>}</li>
              {!entrega && <li className="info-menu"><Icone nome="arquivo" tamanho={18} />
                  <span>XML e DANFE também na pasta da empresa no Google Drive, em <code>MMAAAA/NF-e Emitidas</code></span></li>}
              {gerencia && (
                <li className="item-perigo"><form action={removerEmitidas}><input type="hidden" name="id" value={empresa.id} />
                  <BotaoRemover apelido={empresa.nome} pergunta={`Desligar a captura de NF-e emitidas de ${empresa.nome}? As notas já encontradas continuam no histórico.`} />
                  <span className="suave">Desligar a captura</span></form></li>
              )}
            </ul>
          </details>
        </div>
      </div>
      {empresa.mensagem && !["ok", "referencia"].includes(empresa.status) && (
        <div className="faixa alerta"><MensagemRobo texto={empresa.mensagem} /></div>
      )}

      <SeriesEmitidas empresaId={empresa.id} series={series} gerencia={gerencia} ie={empresa.ie} hoje={hojeBR()}
        numerosPorSerie={mesmoMes ? Object.fromEntries(series.map((x) => [x.serie, semAvulsas(todas, avulsas).filter((n) => Number(n.serie) === Number(x.serie)).map((n) => n.numero)])) : {}}
        avisos={avisos} saltos={saltos} />

      {entrega && <EntregaPasta entrega={entrega} orgId={empresa.org_id} origem="nfe_emitidas" cnpj={empresa.cnpj} mes={mesDoFiltro} />}

      <div className="painel-numeros nfce-numeros">
        <div className="numero-cartao">
          <span className="numero-icone"><Icone nome="saida" /></span>
          <span className="nome">NF-e emitidas</span>
          <span className="valor">{numero(r.notas)}</span>
          {r.semXml > 0 && <span className="suave">{numero(r.semXml)} sem XML</span>}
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
          <option value="sem_xml">Autorizadas sem XML</option>
        </select>
        <label className="sr" htmlFor="serie">Série</label>
        <input id="serie" name="serie" type="text" placeholder="Série" inputMode="numeric" defaultValue={serie} className="campo-serie" />
        <label className="sr" htmlFor="q">Buscar</label>
        <input id="q" name="q" type="search" placeholder="Buscar por número, destinatário, CPF/CNPJ ou natureza" defaultValue={termo} className="campo-busca" />
        <button type="submit"><Icone nome="busca" tamanho={18} /> Filtrar</button>
        {filtrado && <Link href={base} className="botao secundario"><Icone nome="fechar" tamanho={18} /> Limpar</Link>}
        <span className="atalhos-mes">
          <Link href={`${base}?de=${limitesMes(mesAtual)[0]}&ate=${limitesMes(mesAtual)[1]}`}>Mês atual</Link>
          <Link href={`${base}?de=${limitesMes(anterior)[0]}&ate=${limitesMes(anterior)[1]}`}>{competenciaBR(anterior)}</Link>
        </span>
      </form>

      <BuscaNota acervo={acervo} alvo={alvo} naTela={notas.map((n) => n.chave)} empresa={empresa} origem="nfe_emitidas" entrega={entrega} />

      <section className={notas.length ? "cartao cartao-notas cartao-solto" : "cartao cartao-notas"}>
        <TabelaNotasEmitidas notas={notas} empresaId={empresa.id} />
      </section>

      {mesmoMes && (
        <section className="cartao pacote-competencia">
          <span className="numero-icone"><Icone nome="pacote" /></span>
          <div>
            <h2 className="titulo-cartao">XML da competência {competenciaBR(mesDoFiltro)}</h2>
            <p className="suave">
              {numero(comXml)} XML {comXml === 1 ? "autorizado" : "autorizados"} para importar no sistema contábil
              {r.semXml > 0 && <> · <strong className="texto-alerta">{numero(r.semXml)} ainda sem XML</strong></>}. São os XML assinados pela SEFAZ,
              os mesmos que o emissor gera.
            </p>
          </div>
          {comXml ? <a className="botao secundario" href={pacote} download><Icone nome="baixar" tamanho={18} /> NF-e emitidas {mesDoFiltro}.zip</a>
            : <button type="button" className="secundario" disabled><Icone nome="baixar" tamanho={18} /> NF-e emitidas {mesDoFiltro}.zip</button>}
        </section>
      )}
    </>
  );
}
