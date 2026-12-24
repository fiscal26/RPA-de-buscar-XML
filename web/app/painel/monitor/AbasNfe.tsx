import Link from "next/link";
import Icone from "@/components/Icones";

/** Recebidas (entrada) e Emitidas (saída) da NF-e (55): as duas listas ficam na mesma área do Monitor Fiscal. */
export default function AbasNfe({ atual }: { atual: "recebidas" | "emitidas" }) {
  const abas = [
    { id: "recebidas", href: "/painel/monitor", icone: "entrada", titulo: "NF-e Recebidas", texto: "Entrada · a empresa é a destinatária" },
    { id: "emitidas", href: "/painel/monitor/emitidas", icone: "saida", titulo: "NF-e Emitidas", texto: "Saída · notas que a empresa emite" },
  ] as const;
  return (
    <nav className="abas-nfe" aria-label="NF-e recebidas ou emitidas">
      {abas.map((a) => (
        <Link key={a.id} href={a.href} className="aba-nfe" aria-current={a.id === atual ? "page" : undefined}>
          <span className="aba-nfe-icone"><Icone nome={a.icone} tamanho={18} /></span>
          <span className="aba-nfe-texto"><strong>{a.titulo}{a.id === "emitidas" && <span className="selo-beta" title="Em teste: confira os totais">Beta</span>}</strong><small>{a.texto}</small></span>
          <span className="aba-nfe-marca" aria-hidden="true" />
        </Link>
      ))}
    </nav>
  );
}
