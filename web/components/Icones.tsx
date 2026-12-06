/** Ícones de traço do painel (24x24, herdam a cor do texto). */
const caminhos: Record<string, React.ReactNode> = {
  monitor: <><circle cx="12" cy="12" r="9" /><circle cx="12" cy="12" r="4.5" /><path d="M12 12 17.5 6.5" /><circle cx="12" cy="12" r="0.8" fill="currentColor" /></>,
  atualizar: <><path d="M20 12a8 8 0 1 1-2.35-5.65" /><path d="M20 4.5V9h-4.5" /></>,
  busca: <><circle cx="11" cy="11" r="6.5" /><path d="m16 16 4.5 4.5" /></>,
  fechar: <path d="M6 6l12 12M18 6 6 18" />,
  menu: <path d="M4 7h16M4 12h16M4 17h16" />,
  arquivo: <><path d="M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8z" /><path d="M14 3v5h5" /><path d="M12 17v-5.5M9.5 13.5 12 11l2.5 2.5" /></>,
  alerta: <><path d="M12 4 2.8 19.5h18.4z" /><path d="M12 10v4.5" /><circle cx="12" cy="17" r="0.6" fill="currentColor" /></>,
  sino: <><path d="M6 8.5a6 6 0 0 1 12 0c0 6.5 2.5 8.5 2.5 8.5h-17S6 15 6 8.5" /><path d="M10.2 20.5a2 2 0 0 0 3.6 0" /></>,
  inicio: <path d="M3 10.5 12 3l9 7.5V20a1 1 0 0 1-1 1h-5v-6h-6v6H4a1 1 0 0 1-1-1z" />,
  agendar: <><rect x="3" y="4.5" width="18" height="16" rx="2" /><path d="M3 9.5h18M8 2.5v4M16 2.5v4M12 12.5v5M9.5 15h5" /></>,
  agendamentos: <><path d="M8 6h13M8 12h13M8 18h13" /><circle cx="4" cy="6" r="1" /><circle cx="4" cy="12" r="1" /><circle cx="4" cy="18" r="1" /></>,
  empresas: <><path d="M4 21V5a1 1 0 0 1 1-1h9a1 1 0 0 1 1 1v16M15 9h4a1 1 0 0 1 1 1v11M2 21h20" /><path d="M8 8h3M8 12h3M8 16h3" /></>,
  equipe: <><circle cx="9" cy="8" r="3.5" /><path d="M2.5 20a6.5 6.5 0 0 1 13 0" /><path d="M16 4.5a3.5 3.5 0 0 1 0 7M18.5 20a6.5 6.5 0 0 0-2.8-5.3" /></>,
  tarefas: <><rect x="4" y="3.5" width="16" height="18" rx="2" /><path d="M9 3.5h6v3H9zM8.5 12.5l2.2 2.2 4.8-4.8M8.5 18h7" /></>,
  visto: <><circle cx="12" cy="12" r="9" /><path d="m8 12.3 2.7 2.7L16 9.7" /></>,
  certificado: <><rect x="3" y="4" width="18" height="12" rx="2" /><path d="M7 8.5h10M7 12h5" /><circle cx="16.5" cy="16.5" r="2.5" /><path d="m15 18.5-1 3.5 2.5-1.2L19 22l-1-3.5" /></>,
  mei: <><path d="M3 20h18" /><path d="M5 16l4.5-5 3.5 3 6-7" /><path d="M15 7h4v4" /></>,
  lixeira: <><path d="M4 7h16M10 11v6M14 11v6" /><path d="M6 7l1 12a2 2 0 0 0 2 2h6a2 2 0 0 0 2-2l1-12" /><path d="M9 7V4.5A1.5 1.5 0 0 1 10.5 3h3A1.5 1.5 0 0 1 15 4.5V7" /></>,
  seta: <path d="m9 6 6 6-6 6" />,
  saida: <><path d="M12 19V5" /><path d="m6 11 6-6 6 6" /></>,
  entrada: <><path d="M12 5v14" /><path d="m6 13 6 6 6-6" /></>,
  recolher: <><rect x="3" y="4" width="18" height="16" rx="2" /><path d="M9 4v16" /><path d="m15.5 9.5-2.5 2.5 2.5 2.5" /></>,
  abaixo: <path d="m6 9 6 6 6-6" />,
  acima: <path d="m6 15 6-6 6 6" />,
  pessoa: <><circle cx="12" cy="8" r="4" /><path d="M4 21a8 8 0 0 1 16 0" /></>,
  lua: <path d="M20 14.5A8.5 8.5 0 0 1 9.5 4a8.5 8.5 0 1 0 10.5 10.5z" />,
  olho: <><path d="M2 12s3.5-7 10-7 10 7 10 7-3.5 7-10 7S2 12 2 12z" /><circle cx="12" cy="12" r="3" /></>,
  olhoFechado: <><path d="M3 3l18 18M10.6 5.1A10.6 10.6 0 0 1 12 5c6.5 0 10 7 10 7a17 17 0 0 1-3.2 4.1M6.6 6.6C3.8 8.4 2 12 2 12s3.5 7 10 7c1.7 0 3.2-.4 4.5-1.1" /><path d="M9.9 9.9a3 3 0 0 0 4.2 4.2" /></>,
  sair: <><path d="M15 4h4a1 1 0 0 1 1 1v14a1 1 0 0 1-1 1h-4" /><path d="M10 17l5-5-5-5M15 12H3" /></>,
  baixar: <><path d="M12 4v11M7.5 10.5 12 15l4.5-4.5" /><path d="M4.5 19.5h15" /></>,
  copiar: <><rect x="8.5" y="8.5" width="11.5" height="11.5" rx="2" /><path d="M15.5 8.5V6a2 2 0 0 0-2-2H6a2 2 0 0 0-2 2v7.5a2 2 0 0 0 2 2h2.5" /></>,
  mais: <><circle cx="12" cy="5.5" r="1.2" fill="currentColor" /><circle cx="12" cy="12" r="1.2" fill="currentColor" /><circle cx="12" cy="18.5" r="1.2" fill="currentColor" /></>,
  cupom: <><path d="M6 3h12v18l-2-1.5-2 1.5-2-1.5-2 1.5-2-1.5L6 21z" /><path d="M9 8h6M9 11.5h6M9 15h3.5" /></>,
  pacote: <><path d="M3.5 7.5 12 3l8.5 4.5v9L12 21l-8.5-4.5z" /><path d="M3.5 7.5 12 12l8.5-4.5M12 12v9" /></>,
  externo: <><path d="M14 4h6v6M20 4l-9 9" /><path d="M18 14v4.5a1.5 1.5 0 0 1-1.5 1.5h-11A1.5 1.5 0 0 1 4 18.5v-11A1.5 1.5 0 0 1 5.5 6H10" /></>,
};


/** Menu lateral no estilo do símbolo LV (escolha de 06/12/2026): formas cheias e retas, com o petróleo do "L" (.pe),
 *  o ocre do "V" e da seta (.oc) e recortes na cor do fundo (.vz). As cores vêm do globals.css (.icone-marca). */
const marca: Record<string, React.ReactNode> = {
  inicio: <><path className="pe" d="M5 12v9h5.2v-5.6h3.6V21H19v-9l-7-5.8z" /><path className="oc" d="M12 2.8 1.9 11.2l1.5 1.8L12 5.9l8.6 7.1 1.5-1.8z" /></>,
  agendar: <><path className="oc" d="M3 7a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2v2.6H3z" /><path className="pe" d="M3 11h18v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2zM6.8 2.5h2.4v5H6.8zM14.8 2.5h2.4v5h-2.4z" /><path className="vz" d="M11 13h2v2.5h2.5v2H13V20h-2v-2.5H8.5v-2H11z" /></>,
  agendamentos: <><path className="pe" d="M9 4.8h12v2.6H9zM9 10.7h12v2.6H9zM9 16.6h12v2.6H9z" /><path className="oc" d="M3 4.3h3.6v3.6H3zM3 10.2h3.6v3.6H3zM3 16.1h3.6v3.6H3z" /></>,
  monitor: <><path className="pe" d="M12 2a10 10 0 1 0 10 10h-2.6A7.4 7.4 0 1 1 12 4.6zM12 8a4 4 0 1 0 4 4h-2.6A1.4 1.4 0 1 1 12 10.6z" /><path className="oc" d="M11.1 14.8 9.2 12.9l7.4-7.4-2.3-1.6L22 2l-1.9 7.7-1.6-2.3z" /></>,
  mei: <><path className="pe" d="M2.5 14.5h3.8V21H2.5zM8.5 11.5h3.8V21H8.5zM14.5 13.5h3.8V21h-3.8z" /><path className="oc" d="M2.6 10.2 9.3 5l4 3.2 4.9-4.5-2.3-1.6L22.5 1l-1.6 6.6-2-1.8-5.5 5-4-3.2-5.4 4.2z" /></>,
  empresas: <><path className="pe" d="M3.5 3h11v18h-11zM15.5 8h5v13h-5z" /><path className="vz" d="M6 6h2.4v2.4H6zM9.6 6H12v2.4H9.6zM6 10.5h2.4v2.4H6zM9.6 10.5H12v2.4H9.6zM17 10.5h2v2.2h-2zM17 14.5h2v2.2h-2z" /><path className="oc" d="M7.6 16h3.8v5H7.6z" /></>,
  certificado: <><path className="pe" d="M3 6a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2v7.2a5.2 5.2 0 0 0-8.4 4.8H5a2 2 0 0 1-2-2z" /><path className="vz" d="M6 7.5h12v2H6zM6 11h6v2H6z" /><circle className="oc" cx="17.3" cy="16.4" r="3.3" /><path className="oc" d="m15 19.4-1 3.1 3.3-1.4 3.2 1.4-1-3.1z" /></>,
  equipe: <><circle className="pe" cx="9" cy="7.5" r="3.8" /><path className="pe" d="M1.8 21a7.2 7.2 0 0 1 14.4 0z" /><circle className="oc" cx="17.2" cy="8.3" r="2.9" /><path className="oc" d="M17.5 13.2a5.5 5.5 0 0 1 4.9 7.8h-4.6a8.6 8.6 0 0 0-2.6-7.5 5.7 5.7 0 0 1 2.3-.3z" /></>,
  recolher: <><path className="pe" d="M3 6a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2v12a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2zm7.5.4v11.2h8.1V6.4z" /><path className="oc" d="m17.3 8.3 1.6 1.6-2.1 2.1 2.1 2.1-1.6 1.6-3.7-3.7z" /></>,
};

export default function Icone({ nome, tamanho = 20, variante }: { nome: keyof typeof caminhos | string; tamanho?: number;
  variante?: "marca" }) {
  if (variante === "marca" && marca[nome]) {
    return (
      <svg width={tamanho} height={tamanho} viewBox="0 0 24 24" aria-hidden="true" className="icone icone-marca">{marca[nome]}</svg>
    );
  }
  return (
    <svg width={tamanho} height={tamanho} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8"
      strokeLinecap="round" strokeLinejoin="round" aria-hidden="true" className="icone">
      {caminhos[nome]}
    </svg>
  );
}
