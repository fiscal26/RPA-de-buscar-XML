"use client";

import { useFormStatus } from "react-dom";

/** Botão de envio que se desativa e mostra o andamento enquanto o formulário é processado. */
export default function BotaoEnviar({ children, andamento, className, rotulo }: {
  children: React.ReactNode; andamento: string; className?: string; rotulo?: string;
}) {
  const { pending } = useFormStatus();
  return (
    <button type="submit" className={className} disabled={pending} aria-label={pending ? undefined : rotulo}>
      {pending ? andamento : children}
    </button>
  );
}
