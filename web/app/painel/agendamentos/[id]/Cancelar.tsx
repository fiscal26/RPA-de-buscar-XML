"use client";

import BotaoConfirmar from "@/components/ui/BotaoConfirmar";
import { useActionState } from "react";
import { cancelarAgendamento } from "../../actions";

export default function Cancelar({ id, texto }: { id: string; texto: string }) {
  const [estado, acao] = useActionState(cancelarAgendamento, undefined);
  return <form action={acao}>
    <input type="hidden" name="agendamento" value={id} />
    <BotaoConfirmar className="perigo" titulo="Cancelar este agendamento?" confirmar="Cancelar agendamento" desistir="Manter"
      andamento="Cancelando..." texto={texto}>
      Cancelar agendamento
    </BotaoConfirmar>
    {estado?.erro && <p className="faixa erro" role="alert">{estado.erro}</p>}
  </form>;
}
