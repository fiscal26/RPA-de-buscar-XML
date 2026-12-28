"use client";

import { useActionState, useDeferredValue, useId, useRef, useState } from "react";
import Icone from "@/components/Icones";
import BotaoConfirmar from "@/components/ui/BotaoConfirmar";
import BotaoEnviar from "@/components/ui/BotaoEnviar";
import Formulario from "@/components/ui/Formulario";
import Paginacao from "@/components/ui/Paginacao";
import { dataHoraBR, formatarIe } from "@/lib/documentos";
import { sugerirApelido, type PastaEmpresa } from "@/lib/pastas";
import { confirmarRenomeada, nomearPasta, type EstadoPasta } from "./actions";

const simples = (s: string) => s.normalize("NFD").replace(/[\u0300-\u036f]/g, "").toLowerCase();
const TAMANHO = 25;
type AoSalvar = (texto: string) => void;

/** Avisa a lista quando salva: a linha pode sair do filtro, e a confirmação precisa continuar na tela. */
function useAcao(acao: typeof nomearPasta, aoSalvar: AoSalvar) {
  return useActionState(async (anterior: EstadoPasta, form: FormData) => {
    const r = await acao(anterior, form);
    if (r?.ok) aoSalvar(r.ok);
    return r;
  }, undefined);
}

function FormNome({ p, aoSalvar }: { p: PastaEmpresa; aoSalvar: AoSalvar }) {
  const [estado, acao] = useAcao(nomearPasta, aoSalvar);
  const [codigo, setCodigo] = useState(p.codigo ?? p.codigo_cadastro);
  const [apelido, setApelido] = useState(p.apelido ?? sugerirApelido(p.empresa));
  const id = useId();
  const fixos = <><input type="hidden" name="org" value={p.org_id} /><input type="hidden" name="ie" value={p.ie} />
    <input type="hidden" name="visto" value={p.nome_pasta ?? ""} /></>;
  return <>
    <Formulario action={acao} className="pasta-form">
      {fixos}
      <div className="campo-codigo"><label htmlFor={`${id}-c`}>Código na Domínio</label>
        <input id={`${id}-c`} name="codigo" type="text" required maxLength={20} autoComplete="off" value={codigo} onChange={(e) => setCodigo(e.target.value)} /></div>
      <div className="campo-apelido"><label htmlFor={`${id}-a`}>Apelido na Domínio</label>
        <input id={`${id}-a`} name="apelido" type="text" required maxLength={60} autoComplete="off" value={apelido} onChange={(e) => setApelido(e.target.value)} /></div>
      <BotaoEnviar andamento="Salvando…" rotulo={`${p.codigo ? "Salvar nome" : "Confirmar pasta"} de ${p.empresa}`}>{p.codigo ? "Salvar nome" : "Confirmar pasta"}</BotaoEnviar>
    </Formulario>
    {estado?.erro && <p className="faixa erro" role="alert">{estado.erro}</p>}
    {estado?.assumir && <form action={acao}>
      {fixos}
      <input type="hidden" name="codigo" value={estado.assumir.codigo} /><input type="hidden" name="apelido" value={estado.assumir.apelido} />
      <input type="hidden" name="assumir" value="1" />
      <BotaoConfirmar className="secundario" titulo={`Passar a pasta para ${p.empresa}?`} confirmar="Passar a pasta" andamento="Passando…"
        texto={`A pasta ${estado.assumir.codigo}, com as notas já entregues, fica com a inscrição estadual ${formatarIe(p.ie)}. Faça isso só se for a mesma empresa.`}>
        Passar a pasta para esta inscrição
      </BotaoConfirmar>
    </form>}
  </>;
}

function Renomeada({ p, aoSalvar }: { p: PastaEmpresa; aoSalvar: AoSalvar }) {
  const [estado, acao] = useAcao(confirmarRenomeada, aoSalvar);
  return <form action={acao}>
    <input type="hidden" name="org" value={p.org_id} /><input type="hidden" name="ie" value={p.ie} /><input type="hidden" name="visto" value={p.renomear_de} />
    <BotaoEnviar className="secundario" andamento="Registrando…" rotulo={`Já renomeei no Drive a pasta de ${p.empresa}`}>Já renomeei no Drive</BotaoEnviar>
    {estado?.erro && <p className="faixa erro" role="alert">{estado.erro}</p>}
  </form>;
}

function situacao(p: PastaEmpresa) {
  if (p.codigo) return p.renomear_de ? { nome: "Renomear no Drive", classe: "st-alerta" } : { nome: "Confirmada", classe: "st-ok" };
  return p.codigo_de ? { nome: "Código repetido", classe: "st-erro" } : { nome: "Falta confirmar", classe: "st-alerta" };
}

function Pasta({ p, admin, aoSalvar }: { p: PastaEmpresa; admin: boolean; aoSalvar: AoSalvar }) {
  const s = situacao(p);
  const id = useId();
  return <li className="pasta" aria-labelledby={id}>
    <div className="pasta-topo">
      <div className="empresa-identidade"><strong id={id}>{p.empresa || "Empresa sem nome"}</strong>
        <small>{[admin && p.escritorio, `IE\u00a0${formatarIe(p.ie)}`, p.codigo_cadastro && `Cód. no cadastro\u00a0${p.codigo_cadastro}`,
          !p.no_cadastro && "Fora do cadastro"].filter(Boolean).join(" · ")}</small></div>
      <div className="pasta-selos">
        {p.esperando > 0 && <span className="status st-erro">{p.esperando === 1 ? "1 pedido parado" : `${p.esperando} pedidos parados`}</span>}
        <span className={`status ${s.classe}`}>{s.nome}</span>
      </div>
    </div>
    {!p.codigo ? <>
      {p.codigo_de && <p className="pasta-nota">O código {p.codigo_cadastro} já é da pasta de {p.codigo_de}
        {p.codigo_de_removida ? `, que saiu do cadastro. ${admin ? "Se é a mesma empresa com inscrição estadual nova, confirme com esse código." : "Se é a mesma empresa com inscrição estadual nova, fale com a LotiVisse."}`
          : ". Confira na Domínio o código de cada uma."}</p>}
      <FormNome p={p} aoSalvar={aoSalvar} />
    </> : <>
      <p className="pasta-nome">{p.nome_pasta}</p>
      {p.codigo_cadastro && p.codigo_cadastro !== p.codigo && <p className="pasta-nota">No cadastro, o código é {p.codigo_cadastro}. A pasta continua com o código {p.codigo}.</p>}
      {p.renomear_de && <div className="pasta-nota">
        <p>{admin ? <>No Drive, a pasta ainda se chama <b>{p.renomear_de}</b>. Renomeie para <b>{p.nome_pasta}</b> e confirme aqui. As entregas continuam na mesma pasta.</>
          : <>A LotiVisse vai renomear a pasta <b>{p.renomear_de}</b> no Drive. As entregas continuam nela.</>}</p>
        {admin && <Renomeada p={p} aoSalvar={aoSalvar} />}
      </div>}
      <p className="suave">Confirmada{p.confirmada_nome && ` por ${p.confirmada_nome}`}{p.confirmada_em && ` em ${dataHoraBR(p.confirmada_em)}`}.
        {!p.pode_mudar && " O robô já entregou notas nela. Para mudar o nome, fale com a LotiVisse."}</p>
      {p.pode_mudar && <details className="pasta-corrigir"><summary>Corrigir nome<span className="sr"> da pasta de {p.empresa}</span></summary>
        {p.entregue && <p className="suave">O robô não renomeia pastas. Depois de salvar aqui, troque o nome também no Drive.</p>}
        <FormNome key={p.nome_pasta} p={p} aoSalvar={aoSalvar} />
      </details>}
    </>}
  </li>;
}

export default function ListaPastas({ pastas, admin }: { pastas: PastaEmpresa[]; admin: boolean }) {
  const pendente = (p: PastaEmpresa) => !p.codigo || (admin && p.renomear_de !== "");
  const pendentes = pastas.filter(pendente);
  const [filtro, setFiltro] = useState<"pendentes" | "todas">(pendentes.length ? "pendentes" : "todas");
  const [busca, setBusca] = useState("");
  const [pagina, setPagina] = useState(1);
  const [aviso, setAviso] = useState("");
  const avisoRef = useRef<HTMLParagraphElement>(null);
  const termo = simples(useDeferredValue(busca).trim());
  const lista = (filtro === "pendentes" ? pendentes : pastas)
    .filter((p) => !termo || simples(`${p.empresa} ${p.ie} ${formatarIe(p.ie)} ${p.codigo_cadastro} ${p.nome_pasta ?? ""} ${p.escritorio}`).includes(termo))
    .sort((a, b) => b.esperando - a.esperando || a.empresa.localeCompare(b.empresa, "pt-BR"));
  const atual = Math.min(pagina, Math.max(1, Math.ceil(lista.length / TAMANHO)));
  function salvou(texto: string) {
    setAviso(texto);
    avisoRef.current?.focus(); // a linha confirmada pode sair da lista e levar o foco junto
  }
  function filtrar(f: typeof filtro) { setFiltro(f); setPagina(1); }
  return <section aria-labelledby="titulo-pastas">
    <h2 id="titulo-pastas" className="titulo-secao">Pasta de cada empresa</h2>
    <p className="suave">Confirme o código e o apelido como estão na Domínio. Os zeros do código contam: 0007 e 7 são códigos diferentes, e o Excel costuma apagar os zeros.</p>
    <p ref={avisoRef} tabIndex={-1} role="status" className={aviso ? "faixa ok" : "sr"}>{aviso}</p>
    <div className="empresas-filtros" role="group" aria-label="Filtrar pastas">
      {([["pendentes", "Pendentes", pendentes.length], ["todas", "Todas", pastas.length]] as const).map(([f, nome, n]) =>
        <button key={f} type="button" className="secundario empresa-filtro" aria-pressed={filtro === f} onClick={() => filtrar(f)}><strong>{n}</strong>{nome}</button>)}
    </div>
    <div className="empresas-ferramentas"><div className="empresas-busca"><Icone nome="busca" tamanho={18} />
      <input type="search" aria-label="Buscar pastas" placeholder="Buscar por nome, código ou IE" value={busca}
        onChange={(e) => { setBusca(e.target.value); setPagina(1); }} /></div></div>
    {lista.length ? <ul className="pastas-lista">{lista.slice((atual - 1) * TAMANHO, atual * TAMANHO).map((p) =>
      <Pasta key={`${p.org_id}|${p.ie}`} p={p} admin={admin} aoSalvar={salvou} />)}</ul>
      : <p className="listagem-vazia">{termo ? "Nenhuma empresa encontrada. Tente outro nome, código ou IE." : "Nenhuma pendência. Todas as empresas têm pasta confirmada."}</p>}
    <Paginacao total={lista.length} pagina={atual} tamanho={TAMANHO} aoMudar={setPagina} rotulo="Páginas das pastas" />
  </section>;
}
