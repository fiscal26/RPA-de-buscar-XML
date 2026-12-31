"use client";

import { useActionState } from "react";
import BotaoEnviar from "@/components/ui/BotaoEnviar";
import { dataHoraBR } from "@/lib/documentos";
import type { SaltoNumeracao } from "@/lib/nfce-dados";
import { confirmarSalto } from "./acoes-salto";

const numero = (n: number) => n.toLocaleString("pt-BR");

/** Saltos da numeração da série, com a confirmação de ciência do escritório (PO-78-37). */
export default function SaltosSerie({ saltos, serie, direita = false }: { saltos: SaltoNumeracao[]; serie: string; direita?: boolean }) {
  return saltos.filter((s) => s.serie === serie).map((s) => <Salto key={`${s.de}-${s.ate}`} salto={s} direita={direita} />);
}

function Salto({ salto: s, direita }: { salto: SaltoNumeracao; direita: boolean }) {
  const [estado, acao] = useActionState(confirmarSalto, undefined);
  const trecho = `do nº ${numero(s.de)} ao nº ${numero(s.ate)}`;
  return (
    <details className="detalhe-vago">
      <summary className={`status ${s.ciente_em ? "st-neutro" : "st-alerta"}`}>
        salto {trecho} · {s.ciente_em ? "ciência confirmada" : "aguardando ciência"}
      </summary>
      <div className={`menu-suspenso texto-vago${direita ? " alinhar-direita" : ""}`}>
        <p>A numeração da série {Number(s.serie)} pulou estes {numero(s.ate - s.de + 1)} números. O robô procurou cada um deles e não
          encontrou nota. Quando a SEFAZ responde que o número não existe, ele não é consultado de novo.</p>
        <p>Confira no emissor se os números foram inutilizados. Se a empresa emitiu notas neste intervalo, informe a chave da
          última delas como nota de referência: a busca recomeça a partir dela.</p>
        {s.ciente_em ? <p className="suave">Ciência confirmada por {s.ciente_nome} em {dataHoraBR(s.ciente_em)}.</p>
          : s.pode_confirmar ? (
            <form action={acao}>
              <input type="hidden" name="monitor" value={s.monitor_id} /><input type="hidden" name="serie" value={s.serie} />
              <input type="hidden" name="de" value={s.de} /><input type="hidden" name="ate" value={s.ate} />
              <BotaoEnviar andamento="Registrando…" rotulo={`Estou ciente do salto ${trecho}`}>Estou ciente deste salto</BotaoEnviar>
              {estado?.erro && <span className="erro-campo" role="alert">{estado.erro}</span>}
            </form>
          ) : <p className="suave">O escritório ainda não confirmou a ciência.</p>}
      </div>
    </details>
  );
}
