"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { useEffect, useId, useState, type CSSProperties } from "react";
import Icone from "./Icones";

type Filho = { href: string; nome: string; detalhe?: string };
type Item = { href: string; nome: string; icone: string; filhos?: Filho[] };
type Grupo = { titulo: string; itens: Item[] };

export default function MenuLateral({ grupos }: { grupos: Grupo[] }) {
  const caminho = usePathname();
  const id = useId();
  const ativo = (href: string) => caminho === href || (href !== "/painel" && caminho.startsWith(`${href}/`));
  // Menu recolhido (só no computador): fica só com os ícones e abre ao passar o mouse ou ao navegar pelo teclado.
  // Sem escolha da pessoa, ele vem recolhido em telas de notebook (até 1279 px) para dar espaço às tabelas.
  // A escolha ("recolhido" ou "aberto") fica no navegador de cada pessoa e é aplicada antes da primeira pintura
  // (app/layout.tsx), que também calcula a classe menu-recolhido.
  const [recolhido, setRecolhido] = useState(false);
  useEffect(() => {
    const estreita = matchMedia("(max-width: 1279px)");
    const aplicar = () => {
      const escolha = document.documentElement.dataset.menu;
      const valor = escolha === "recolhido" || (escolha !== "aberto" && estreita.matches);
      document.documentElement.classList.toggle("menu-recolhido", valor);
      setRecolhido(valor);
    };
    aplicar();
    estreita.addEventListener("change", aplicar);
    return () => estreita.removeEventListener("change", aplicar);
  }, []);
  const alternar = () => {
    const novo = !recolhido;
    document.documentElement.dataset.menu = novo ? "recolhido" : "aberto";
    document.documentElement.classList.toggle("menu-recolhido", novo);
    setRecolhido(novo);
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
            {itens.map((item) => item.filhos?.length ? <Modulos key={item.href} item={item} caminho={caminho} /> : (
              <Link key={item.href} href={item.href} aria-current={ativo(item.href) ? "page" : undefined}>
                <Icone nome={item.icone} />
                <span>{item.nome}</span>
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

/** O filho mais específico que casa com o caminho ("/painel/monitor/nfce/x" é da NFC-e, não da NF-e). */
function filhoAtivo(filhos: Filho[], caminho: string) {
  return filhos.filter((f) => caminho === f.href || caminho.startsWith(`${f.href}/`))
    .sort((a, b) => b.href.length - a.href.length)[0]?.href;
}

/** Item com módulos (Monitor Fiscal: NF-e e NFC-e): abre a lista; fica aberto quando a página é de um dos módulos. */
function Modulos({ item, caminho }: { item: Item; caminho: string }) {
  const dentro = caminho === item.href || caminho.startsWith(`${item.href}/`);
  const [aberto, setAberto] = useState(dentro);
  useEffect(() => { if (dentro) setAberto(true); }, [dentro]);
  const atual = filhoAtivo(item.filhos!, caminho);
  const id = `grupo-${item.href.replace(/\W+/g, "-")}`;
  return (
    <div className={`lateral-modulos${dentro ? " dentro" : ""}`}>
      <button type="button" className="lateral-pai" aria-expanded={aberto} aria-controls={id} onClick={() => setAberto((a) => !a)}>
        <Icone nome={item.icone} />
        <span>{item.nome}</span>
        <span className="lateral-seta"><Icone nome="abaixo" tamanho={16} /></span>
      </button>
      <ul id={id} className="lateral-filhos" hidden={!aberto}>
        {item.filhos!.map((f) => (
          <li key={f.href}>
            <Link href={f.href} aria-current={atual === f.href ? "page" : undefined}>
              <span className="lateral-ponto" aria-hidden="true" />
              <span className="lateral-filho-texto"><span>{f.nome}</span>{f.detalhe && <small>{f.detalhe}</small>}</span>
            </Link>
          </li>
        ))}
      </ul>
    </div>
  );
}
