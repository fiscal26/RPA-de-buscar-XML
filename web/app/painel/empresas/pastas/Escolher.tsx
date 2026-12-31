"use client";

import { useActionState, useEffect, useRef } from "react";
import BotaoConfirmar from "@/components/ui/BotaoConfirmar";
import type { Conferencia } from "@/lib/pastas";
import { escolherVersao } from "./actions";

export default function Escolher({ c, versao, nome, nota }: { c: Conferencia; versao: string; nome: string; nota: string }) {
  const [estado, acao] = useActionState(escolherVersao, undefined);
  const escolhida = c.vale === versao;
  const antes = useRef(escolhida);
  const selo = useRef<HTMLSpanElement>(null);
  useEffect(() => { // o botão deu lugar ao selo: sem isto, quem usa o teclado volta ao começo da página
    if (escolhida && !antes.current) selo.current?.focus();
    antes.current = escolhida;
  }, [escolhida]);
  if (escolhida) return <span ref={selo} tabIndex={-1} className="status st-ok">Vale esta</span>;
  return <form action={acao}>
    <input type="hidden" name="pasta" value={c.pasta_id} /><input type="hidden" name="competencia" value={c.competencia} />
    <input type="hidden" name="item" value={c.item} /><input type="hidden" name="versao" value={versao} /><input type="hidden" name="visto" value={c.vale ?? ""} />
    {c.versoes.map((v) => <input key={v.versao} type="hidden" name="vista" value={v.versao} />)}
    <BotaoConfirmar className="secundario" rotulo={`Vale esta versão: ${nome} da ${nota}`} titulo={`Vale a ${nome.toLowerCase()} da ${nota}?`}
      texto="O robô deixa esta versão na pasta do Drive e a usa nos próximos pedidos. As outras continuam guardadas, e você pode mudar a escolha depois."
      confirmar={`Usar a ${nome.toLowerCase()}`} andamento="Salvando…">Vale esta versão</BotaoConfirmar>
    {estado?.erro && <p className="faixa erro" role="alert">{estado.erro}</p>}
  </form>;
}
