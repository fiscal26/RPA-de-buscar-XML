import { mensagemParaTela } from "@/lib/mensagens";

/** Mensagem do robô em português simples; o erro técnico original fica recolhido, para o suporte. */
export default function MensagemRobo({ texto, className }: { texto: string | null | undefined; className?: string }) {
  const m = mensagemParaTela(texto);
  if (!m.texto) return null;
  return (
    <span className={`mensagem-robo${m.tecnico ? " mensagem-erro" : ""} ${className ?? ""}`}>
      <span>{m.texto}</span>
      {m.tecnico && (
        <details className="detalhe-tecnico">
          <summary>Detalhes técnicos (para o suporte)</summary>
          <code>{m.tecnico}</code>
        </details>
      )}
    </span>
  );
}
