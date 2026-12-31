"use client";

import { useActionState, useId, useState } from "react";
import BotaoConfirmar from "@/components/ui/BotaoConfirmar";
import { competenciaBR } from "@/lib/documentos";
import type { OrigemMonitor } from "@/lib/entrega-monitor";
import { entregarMes } from "./acoes-entrega";

export default function EntregarMes({ orgId, origem, cnpj, mes: inicial, ate }: { orgId: string; origem: OrigemMonitor; cnpj: string; mes: string; ate: string }) {
  const [estado, acao] = useActionState(entregarMes, undefined);
  const [mes, setMes] = useState(inicial);
  const id = useId();
  return <>
    <form action={acao} className="entrega-form">
      <input type="hidden" name="org" value={orgId} /><input type="hidden" name="origem" value={origem} /><input type="hidden" name="cnpj" value={cnpj} />
      <div><label htmlFor={id}>Mês da emissão</label>
        <input id={id} name="mes" type="month" required max={ate} value={mes} onChange={(e) => setMes(e.target.value)} /></div>
      <BotaoConfirmar className="secundario" desativado={!mes} andamento="Pedindo…" confirmar="Entregar este mês" titulo={`Entregar ${competenciaBR(mes) || "este mês"} na pasta?`}
        texto="Volta tudo o que o escritório apagou da pasta neste mês e que veio deste monitor, inclusive o que já foi importado na Domínio. O que ainda falta também entra.">
        Entregar este mês</BotaoConfirmar>
    </form>
    <p role="status" className={estado?.ok ? "faixa ok" : "sr"}>{estado?.ok}</p>
    {estado?.erro && <p className="faixa erro" role="alert">{estado.erro}</p>}
  </>;
}
