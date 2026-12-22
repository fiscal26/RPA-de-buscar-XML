"use client";

import Formulario from "@/components/ui/Formulario";
import { useActionState } from "react";
import { alterarPausa } from "./pausar";

export default function Pausa({ id, pausado }: { id: string; pausado: boolean }) {
  const [estado, acao, pendente] = useActionState(alterarPausa, undefined);
  return <Formulario action={acao}>
    <input type="hidden" name="agendamento" value={id} />
    <input type="hidden" name="pausar" value={pausado ? "0" : "1"} />
    <button type="submit" className={pausado ? undefined : "secundario"} disabled={pendente}>
      {pausado ? (pendente ? "Retomando…" : "Retomar agendamento") : (pendente ? "Pausando…" : "Pausar agendamento")}
    </button>
    {estado?.erro && <p className="faixa erro" role="alert">{estado.erro}</p>}
  </Formulario>;
}
