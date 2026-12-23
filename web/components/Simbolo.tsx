/** Símbolo da Lotivisse: o "L" em petróleo e o "V" em ocre, com o braço direito subindo como uma seta.
 *  As cores vêm das classes (globals.css), para o L clarear sobre fundo escuro. */
export default function Simbolo({ tamanho = 30 }: { tamanho?: number }) {
  return (
    <svg className="simbolo" width={Math.round(tamanho * 1.3)} height={tamanho} viewBox="0 0 52 40" aria-hidden="true">
      <path className="simbolo-l" d="M3 5h9v23h13v8H3z" />
      <path className="simbolo-v" d="M15.5 5h8.6l6.4 19.3-4.3 11.7h-3.4z" />
      <path className="simbolo-seta" d="M20.5 36h9L41 16.5l3.6 2.4L47 2.5 31.6 9.6l3.5 2.4z" />
    </svg>
  );
}
