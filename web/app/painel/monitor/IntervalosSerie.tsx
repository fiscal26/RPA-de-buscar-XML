import type { AvisoSerie } from "@/lib/nfce-dados";

/** Números que a busca não alcançou na competência: "sem notas" antes da primeira ou "não procurados" no meio. */
export default function IntervalosSerie({ aviso, direita = false }: { aviso?: AvisoSerie; direita?: boolean }) {
  const caixa = `menu-suspenso texto-vago${direita ? " alinhar-direita" : ""}`;
  return (
    <>
      {aviso?.semNotas && (
        <details className="detalhe-vago">
          <summary className="status st-alerta">sem notas do nº {aviso.semNotas[0]} ao nº {aviso.semNotas[1]}</summary>
          <div className={caixa}>
            <p>O robô procurou neste intervalo e não encontrou notas, então parou ali. Se a série tem notas com número menor
              neste mês, informe a chave da última delas como nota de referência: a busca continua a partir dela.</p>
          </div>
        </details>
      )}
      {aviso?.naoProcurado && (
        <details className="detalhe-vago">
          <summary className="status st-alerta">nº {aviso.naoProcurado[0]} a {aviso.naoProcurado[1]} não procurados</summary>
          <div className={caixa}>
            <p>A numeração da série deu um salto, e o robô não procurou todos os números do meio. Se a empresa emitiu notas
              neste intervalo, informe a chave da última delas como nota de referência.</p>
          </div>
        </details>
      )}
    </>
  );
}
