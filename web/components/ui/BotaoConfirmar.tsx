"use client";

import { useId, useRef } from "react";
import { useFormStatus } from "react-dom";

/**
 * Botão que pede confirmação num diálogo da marca (no lugar do aviso do navegador) e só então envia o
 * formulário em que está. Use dentro de um <form>.
 */
export default function BotaoConfirmar({ children, className, rotulo, dica, titulo, texto, confirmar = "Excluir", desistir = "Voltar", andamento, desativado }: {
  children: React.ReactNode; className?: string; rotulo?: string; dica?: string; titulo: string; texto?: string;
  confirmar?: string; desistir?: string; andamento?: string; desativado?: boolean;
}) {
  const botao = useRef<HTMLButtonElement>(null);
  const dialogo = useRef<HTMLDialogElement>(null);
  const descricao = useId();
  const { pending } = useFormStatus();
  return (
    <>
      <button ref={botao} type="button" className={className} aria-label={pending && andamento ? undefined : rotulo} data-dica={dica} disabled={desativado || pending}
        onClick={() => dialogo.current?.showModal()}>
        {pending && andamento ? andamento : children}
      </button>
      <dialog ref={dialogo} className="dialogo" aria-label={titulo} aria-describedby={texto ? descricao : undefined} onClick={(e) => { if (e.target === dialogo.current) dialogo.current?.close(); }}>
        <div className="dialogo-corpo">
          <h2>{titulo}</h2>
          {texto && <p id={descricao} className="suave">{texto}</p>}
        </div>
        <div className="dialogo-rodape">
          <button type="button" className="secundario" onClick={() => dialogo.current?.close()}>{desistir}</button>
          <button type="button" className="perigo-cheio" onClick={() => { dialogo.current?.close(); botao.current?.form?.requestSubmit(); }}>
            {confirmar}
          </button>
        </div>
      </dialog>
    </>
  );
}
