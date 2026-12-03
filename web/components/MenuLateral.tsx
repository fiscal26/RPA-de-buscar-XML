"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { useEffect, useState } from "react";
import Icone from "./Icones";

type Filho = { href: string; nome: string; detalhe?: string };
type Item = { href: string; nome: string; icone: string; filhos?: Filho[] };

/** O filho mais específico que casa com o caminho ("/painel/monitor/nfce/x" é da NFC-e, não da NF-e). */
function filhoAtivo(filhos: Filho[], caminho: string) {
  return filhos.filter((f) => caminho === f.href || caminho.startsWith(`${f.href}/`))
    .sort((a, b) => b.href.length - a.href.length)[0]?.href;
}

/** Menu do painel: o item da página aberta fica marcado; itens com filhos abrem a lista de módulos. */
export default function MenuLateral({ itens, extras }: { itens: Item[]; extras: Item[] }) {
  const caminho = usePathname();
  const ativo = (href: string) => (href === "/painel" ? caminho === "/painel" : caminho.startsWith(href));
  const link = (i: Item) => i.filhos?.length ? <Modulos key={i.href} item={i} caminho={caminho} /> : (
    <Link key={i.href} href={i.href} aria-current={ativo(i.href) ? "page" : undefined}>
      <Icone nome={i.icone} />
      <span>{i.nome}</span>
    </Link>
  );
  return (
    <nav className="lateral" aria-label="Painel">
      {itens.map(link)}
      {!!extras.length && <hr />}
      {extras.map(link)}
    </nav>
  );
}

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
