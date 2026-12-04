"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { useEffect, useId, useState, type CSSProperties } from "react";
import Icone from "./Icones";

type Item = { href: string; nome: string; icone: string };
type Grupo = { titulo: string; itens: Item[] };

export default function MenuLateral({ grupos }: { grupos: Grupo[] }) {
  const caminho = usePathname();
  const id = useId();
  const ativo = (href: string) => caminho === href || (href !== "/painel" && caminho.startsWith(`${href}/`));
  // Menu recolhido (só no computador): fica só com os ícones e abre ao passar o mouse ou ao navegar pelo teclado.
  // A escolha fica no navegador de cada pessoa e é aplicada antes da primeira pintura (app/layout.tsx).
  const [recolhido, setRecolhido] = useState(false);
  useEffect(() => { setRecolhido(document.documentElement.dataset.menu === "recolhido"); }, []);
  const alternar = () => {
    const novo = !recolhido;
    setRecolhido(novo);
    if (novo) document.documentElement.dataset.menu = "recolhido"; else delete document.documentElement.dataset.menu;
    try { localStorage.setItem("menu", novo ? "recolhido" : "aberto"); } catch {}
  };
  return (
    <nav className="lateral" aria-label="Painel">
      {grupos.filter(({ itens }) => itens.length > 0).map(({ titulo, itens }, indice) => (
        // --itens: no celular, as colunas e a largura do grupo seguem a quantidade de itens, não a posição do grupo
        <div key={titulo} className="lateral-grupo" role="group" aria-labelledby={`${id}-${indice}`}
          style={{ "--itens": itens.length } as CSSProperties}>
          <p className="lateral-titulo" id={`${id}-${indice}`}>{titulo}</p>
          <div className="lateral-itens">
            {itens.map(({ href, nome, icone }) => (
              <Link key={href} href={href} aria-current={ativo(href) ? "page" : undefined}>
                <Icone nome={icone} />
                <span>{nome}</span>
              </Link>
            ))}
          </div>
        </div>
      ))}
      <button type="button" className="lateral-recolher" onClick={alternar}>
        <Icone nome="recolher" />
        <span>{recolhido ? "Manter menu aberto" : "Recolher menu"}</span>
      </button>
    </nav>
  );
}
