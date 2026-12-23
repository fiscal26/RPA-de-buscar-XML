import Simbolo from "./Simbolo";

/** Logotipo: o símbolo "LV" e o nome "Lotivisse" em Montserrat. */
export default function Logo({ grande = false, simbolo = true }: { grande?: boolean; simbolo?: boolean }) {
  return (
    <span className={`logo${grande ? " logo-grande" : ""}`} aria-label="Lotivisse">
      {simbolo && <Simbolo tamanho={grande ? 36 : 26} />}
      <span className="logo-nome">Lotivisse</span>
    </span>
  );
}
