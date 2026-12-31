"use client";

import { useActionState, useId } from "react";
import BotaoEnviar from "@/components/ui/BotaoEnviar";
import type { OrigemMonitor } from "@/lib/entrega-monitor";
import { buscarNota } from "./acoes-busca";

/** "Procurar a nota 123, que não consta neste acervo?" A série vem preenchida quando se sabe qual é, e pode ser trocada. */
export default function OfertaBusca({ orgId, origem, cnpj, serie, numero, chave, oferta, children }: {
  orgId: string; origem: OrigemMonitor; cnpj: string; serie?: string | null; numero?: number | null; chave?: string | null; oferta: boolean; children: React.ReactNode;
}) {
  const [estado, acao] = useActionState(buscarNota, undefined);
  const id = useId();
  return <>
    {oferta && <form action={acao} className="faixa neutra busca-oferta">
      <input type="hidden" name="org" value={orgId} /><input type="hidden" name="origem" value={origem} /><input type="hidden" name="cnpj" value={cnpj} />
      {chave ? <input type="hidden" name="chave" value={chave} /> : <input type="hidden" name="numero" value={numero ?? ""} />}
      <div>{children}</div>
      {!chave && <div className="busca-serie"><label htmlFor={id}>Série</label>
        <input id={id} name="serie" type="text" inputMode="numeric" pattern="\d{1,3}" title="Até 3 números" maxLength={3} required defaultValue={serie ? Number(serie) : ""} /></div>}
      <BotaoEnviar className="secundario" andamento="Pedindo…">Procurar na SEFAZ</BotaoEnviar>
    </form>}
    <p role="status" className={estado?.ok ? "faixa ok" : "sr"}>{estado?.ok}</p>
    {estado?.erro && <p className="faixa erro" role="alert">{estado.erro}</p>}
  </>;
}
