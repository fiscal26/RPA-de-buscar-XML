"use client";

import { useActionState } from "react";
import BotaoEnviar from "@/components/ui/BotaoEnviar";
import Formulario from "@/components/ui/Formulario";
import { tentarEntregaAgora } from "./tentar-agora";

export default function TentarAgora({ id }: { id: string }) {
  const [estado, acao] = useActionState(tentarEntregaAgora, undefined);
  return <Formulario action={acao}>
    <input type="hidden" name="agendamento" value={id} />
    <BotaoEnviar className="secundario" andamento="Avisando o robô…">Tentar agora</BotaoEnviar>
    {estado?.erro && <p role="alert">{estado.erro}</p>}
  </Formulario>;
}
