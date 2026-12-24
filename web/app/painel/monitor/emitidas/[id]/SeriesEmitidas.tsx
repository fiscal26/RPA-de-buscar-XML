"use client";

import { useActionState, useRef } from "react";
import Icone from "@/components/Icones";
import { dataBR } from "@/lib/documentos";
import type { SerieEmitidas } from "@/lib/nfe-emitidas";
import { classificarVagos, parcialAteNumero, rotuloVagos, vagosQueExistem, vagosSemResposta } from "@/lib/vagos";
import type { AvisoSerie, SaltoNumeracao } from "@/lib/nfce-dados";
import IntervalosSerie from "../../IntervalosSerie";
import SaltosSerie from "../../SaltosSerie";
import { alternarSerie, salvarEmitidas } from "../actions";

/**
 * Captura por série: a nota de referência de cada série, até onde a numeração foi conferida, ligar ou desligar a
 * série e acrescentar outra (ou trocar a referência) pela chave ou pelo XML de uma NF-e emitida.
 */
export default function SeriesEmitidas({ empresaId, series, gerencia, ie, hoje, numerosPorSerie, avisos, saltos }: {
  empresaId: string; series: SerieEmitidas[]; gerencia: boolean; ie?: string; hoje: string; numerosPorSerie: Record<string, number[]>; avisos: Record<string, AvisoSerie>;
  saltos: SaltoNumeracao[];
}) {
  const [estado, acao, enviando] = useActionState(salvarEmitidas, undefined);
  const form = useRef<HTMLFormElement>(null);
  const ligadas = series.filter((s) => s.ativa).length;
  return (
    <section className="cartao series-captura" aria-labelledby="titulo-series">
      <div className="series-topo">
        <span className="selo-modelo">NF-e</span>
        <div>
          <h2 id="titulo-series" className="titulo-cartao">Captura por série</h2>
          <p className="suave">Notas de saída emitidas pela empresa · SEFAZ-RN (SVRS), pela numeração de cada série{ie ? ` · IE ${ie}` : ""}</p>
        </div>
        <span className={`status ${ligadas ? "st-ok" : "st-alerta"}`}>
          {ligadas ? `${ligadas} ${ligadas === 1 ? "série ativa" : "séries ativas"}` : "Falta nota de referência"}
        </span>
      </div>

      {series.length > 0 && (
        <ul className="lista-series">
          {series.map((s) => {
            const ref = Number(s.chave_referencia.slice(25, 34));
            const mes = `${s.chave_referencia.slice(4, 6)}/20${s.chave_referencia.slice(2, 4)}`;
            return (
              <li key={s.serie} className={s.ativa ? "" : "serie-desligada"}>
                <span className="selo-serie">Série {Number(s.serie)}</span>
                <span className="serie-texto">
                  <strong>Referência nº {ref.toLocaleString("pt-BR")} · {mes}</strong>
                  <small className="suave">
                    {s.maior_numero ? `conferida até o nº ${s.maior_numero.toLocaleString("pt-BR")}` : "aguardando a primeira consulta"}
                    {s.atualizado_em && ` · desde ${dataBR(s.atualizado_em.slice(0, 10))}`}
                  </small>
                </span>
                <IntervalosSerie aviso={avisos[s.serie]} direita />
                <SaltosSerie saltos={saltos} serie={s.serie} direita />
                {(() => {
                  const ate = parcialAteNumero(s.menor_consultado, numerosPorSerie[s.serie] ?? []);
                  return ate ? <span className="status st-alerta" title="A leitura da numeração ainda não chegou ao começo da competência. Só avisa: o robô continua de onde parou.">
                    competência parcial até o nº {ate}</span> : null;
                })()}
                {(() => {
                  const sem = vagosSemResposta(s.vagos, s.vagos_estado, hoje), existem = vagosQueExistem(s.vagos, s.vagos_estado);
                  const { pendentes, encerrados } = classificarVagos(s.vagos.filter((n) => !sem.includes(n) && !existem.includes(n)), s.vagos_estado, hoje);
                  if (!sem.length && !existem.length && !pendentes.length && !encerrados.length) return null;
                  return (
                    <details className="detalhe-vago">
                      <summary className="status st-alerta">{rotuloVagos(pendentes, encerrados, sem, existem)}</summary>
                      <div className="menu-suspenso alinhar-direita texto-vago">
                        {pendentes.length > 0 && <p><strong>Série {Number(s.serie)}, pendentes de reconsulta:</strong> {pendentes.slice(0, 30).join(", ")}{pendentes.length > 30 ? "…" : ""}</p>}
                        {encerrados.length > 0 && <p><strong>Série {Number(s.serie)}, encerrados:</strong> {encerrados.slice(0, 30).join(", ")}{encerrados.length > 30 ? "…" : ""}</p>}
                        {existem.length > 0 && <p><strong>Série {Number(s.serie)}, com nota sem chave:</strong> {existem.slice(0, 30).join(", ")}{existem.length > 30 ? "…" : ""}. A SEFAZ informou que a nota existe, mas não a chave dela. Informe a chave como nota de referência.</p>}
                        {sem.length > 0 && <p><strong>Série {Number(s.serie)}, sem resposta da SEFAZ:</strong> {sem.slice(0, 30).join(", ")}{sem.length > 30 ? "…" : ""}. A nota pode existir: confira no emissor ou na EFD.</p>}
                        {pendentes.length + encerrados.length > 0 && <p className="suave">A SEFAZ respondeu que os números pendentes e encerrados não existem. Costuma ser nota rejeitada ou número pulado: o emitente
                          deve inutilizar o número (confira no emissor ou na EFD, C100 com COD_SIT 05). O robô confere uma vez por dia até o fim da
                          competência (visto nos dias 29 a 31, até o dia 2 do mês seguinte); depois o número fica encerrado.</p>}
                      </div>
                    </details>
                  );
                })()}
                <span className={`status ${s.ativa ? "st-ok" : "st-neutro"}`}>{s.ativa ? "Capturando" : "Pausada"}</span>
                {gerencia && (
                  <form action={alternarSerie}>
                    <input type="hidden" name="id" value={empresaId} /><input type="hidden" name="serie" value={s.serie} />
                    <input type="hidden" name="ativa" value={s.ativa ? "0" : "1"} />
                    <button type="submit" className="interruptor" role="switch" aria-checked={s.ativa}
                      aria-label={`Captura da série ${Number(s.serie)}`}><span aria-hidden="true" /></button>
                  </form>
                )}
              </li>
            );
          })}
        </ul>
      )}

      {gerencia && (
        <form ref={form} action={acao} className="nova-referencia">
          <input type="hidden" name="id" value={empresaId} />
          {!series.length && (
            <p className="faixa alerta">Falta a <strong>nota de referência</strong>: a busca começa quando houver uma NF-e emitida de cada série.</p>
          )}
          <div className="linha-referencia">
            <label className="sr" htmlFor="chave-referencia">Chave de uma NF-e emitida</label>
            <input id="chave-referencia" name="chave" type="text" inputMode="numeric" autoComplete="off"
              placeholder="Adicionar série ou trocar a referência: chave de uma NF-e emitida" aria-invalid={estado?.campo === "chave"}
              aria-describedby="dica-referencia" />
            <button type="submit" className="secundario" disabled={enviando}>{enviando ? "Salvando…" : "Salvar"}</button>
            <label className="botao secundario enviar-xml">
              <Icone nome="arquivo" tamanho={18} /> Enviar XML
              <input type="file" name="xml" accept=".xml,application/xml,text/xml" multiple className="sr"
                onChange={(e) => { if (e.currentTarget.files?.length) form.current?.requestSubmit(); }} />
            </label>
          </div>
          <small id="dica-referencia" className="suave">1 NF-e por série · emitida nos últimos 30 dias</small>
          {estado?.erro && <span className="erro-campo" role="alert">{estado.erro}</span>}
          {estado?.ok && <span className="ok-campo" role="status">{estado.ok}</span>}
        </form>
      )}
    </section>
  );
}
