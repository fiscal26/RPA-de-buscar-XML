"use client";

import Link from "next/link";
import { useActionState, useId, useRef, useState } from "react";
import BotaoConfirmar from "@/components/ui/BotaoConfirmar";
import Paginacao from "@/components/ui/Paginacao";
import { competenciaBR, dataHoraBR, formatarDocumento, formatarIe } from "@/lib/documentos";
import { eRetirada, exemploPendencia, motivoPendencia, NOME_ORIGEM, porEmpresa, quantasNotas, TELA_ORIGEM, vezDe, type EmpresaPendente, type PendenciaMonitor } from "@/lib/entrega-monitor";
import { indicarPasta, type EstadoPasta } from "./actions";

const TAMANHO = 10;

function Indicar({ g, aoSalvar }: { g: EmpresaPendente; aoSalvar: (texto: string) => void }) {
  const [estado, acao] = useActionState(async (anterior: EstadoPasta, form: FormData) => {
    const r = await indicarPasta(anterior, form);
    if (r?.ok) aoSalvar(r.ok);
    return r;
  }, undefined);
  const comPasta = g.inscricoes.filter((i) => i.pasta);
  const [ie, setIe] = useState(comPasta.find((i) => i.indicada)?.ie ?? "");
  const id = useId();
  if (!comPasta.length) return <p>Nenhuma inscrição desta empresa tem pasta confirmada. Confirme uma na lista acima antes de indicar.</p>;
  const escolhida = comPasta.find((i) => i.ie === ie);
  return <form action={acao} className="pasta-form">
    <input type="hidden" name="org" value={g.org_id} /><input type="hidden" name="cnpj" value={g.cnpj} />
    <div className="campo-apelido"><label htmlFor={id}>Pasta das notas sem inscrição certa</label>
      <select id={id} name="ie" value={ie} onChange={(e) => setIe(e.target.value)}>
        <option value="">Escolha a inscrição</option>
        {comPasta.map((i) => <option key={i.ie} value={i.ie}>{`IE ${formatarIe(i.ie)}, pasta ${i.pasta}${i.indicada ? " (indicada)" : ""}`}</option>)}
      </select></div>
    <BotaoConfirmar className="secundario" rotulo={`Indicar a pasta de ${g.empresa}`} desativado={!ie || escolhida?.indicada} andamento="Salvando…" confirmar="Indicar esta pasta"
      titulo={`Usar a pasta ${escolhida?.pasta ?? ""}?`}
      texto={`Todas as notas do Monitor Fiscal do CNPJ ${formatarDocumento(g.cnpj)} que não dizem a inscrição certa passam a entrar nesta pasta. O que já foi entregue não muda de lugar.`}>
      Indicar pasta</BotaoConfirmar>
    {estado?.erro && <p className="faixa erro" role="alert">{estado.erro}</p>}
  </form>;
}

function Linha({ p, admin, children }: { p: PendenciaMonitor; admin: boolean; children?: React.ReactNode }) {
  const m = motivoPendencia(p), vez = vezDe(p, admin), exemplos = p.exemplos.map(exemploPendencia).filter((e) => e.chave);
  return <li>
    <div className="pasta-topo"><strong>{eRetirada(p) ? competenciaBR(p.competencia) : `${NOME_ORIGEM[p.origem] ?? "Monitor"} de ${competenciaBR(p.competencia)}`}: {quantasNotas(p)}</strong>
      <span className={`status ${vez.classe}`}>{vez.nome}</span></div>
    <p>{admin && m.tecnico ? m.tecnico : `${m.oQueHouve} ${m.oQueFazer}`}{m.quem === "escritorio" && p.motivo !== "sem_pasta" && p.motivo !== "zip_perdido"
      && <> <Link href={TELA_ORIGEM[p.origem]}>Abrir {NOME_ORIGEM[p.origem]}</Link></>}</p>
    {eRetirada(p) ? p.exemplos.length > 0 && <p>Pastas: {p.exemplos.join(", ")}.</p>
      : exemplos.length > 0 && <details className="pasta-corrigir"><summary>{exemplos.length < p.quantidade ? `Ver ${exemplos.length} das ${p.quantidade.toLocaleString("pt-BR")} chaves` : exemplos.length === 1 ? "Ver a chave" : "Ver as chaves"}
        <span className="sr"> de {NOME_ORIGEM[p.origem]} de {competenciaBR(p.competencia)}</span></summary>
        <ul className="pendencia-chaves">{exemplos.map((e) => <li key={e.chave}>{e.chave}{e.ie && <small className="suave"> na nota, IE {formatarIe(e.ie)}</small>}</li>)}</ul></details>}
    <p className="suave">Desde {dataHoraBR(p.desde)}.</p>
    {children}
  </li>;
}

/** O que o Monitor Fiscal não conseguiu pôr na pasta, por empresa, com o motivo e quem resolve. */
export default function Pendencias({ pendencias, admin }: { pendencias: PendenciaMonitor[]; admin: boolean }) {
  const [pagina, setPagina] = useState(1);
  const [aviso, setAviso] = useState("");
  const avisoRef = useRef<HTMLParagraphElement>(null);
  const prefixo = useId();
  if (!pendencias.length && !aviso) return null;
  const grupos = porEmpresa(pendencias), atual = Math.min(pagina, Math.max(1, Math.ceil(grupos.length / TAMANHO)));
  function salvou(texto: string) { setAviso(texto); avisoRef.current?.focus(); }
  return <section aria-labelledby="titulo-pendencias" className="secao-versoes">
    <h2 id="titulo-pendencias" className="titulo-secao">Notas do Monitor Fiscal que não entraram na pasta</h2>
    <p className="suave">Resolvido o motivo, o robô entrega sozinho em cerca de uma hora.</p>
    <p ref={avisoRef} tabIndex={-1} role="status" className={aviso ? "faixa ok" : "sr"}>{aviso}</p>
    {grupos.length > 0 && <ul className="pastas-lista">{grupos.slice((atual - 1) * TAMANHO, atual * TAMANHO).map((g, i) => <li key={g.chave} className="pasta" aria-labelledby={`${prefixo}-${i}`}>
      <div className="empresa-identidade"><strong id={`${prefixo}-${i}`}>{g.empresa || "Empresa sem nome"}</strong>
        <small>{[admin && g.escritorio, g.cnpj && `CNPJ\u00a0${formatarDocumento(g.cnpj)}`].filter(Boolean).join(" · ")}</small></div>
      <ul className="pendencia-linhas">{g.linhas.map((p) => <Linha key={`${p.origem}|${p.competencia}|${p.motivo}`} p={p} admin={admin}>
        {admin && p === g.linhas.findLast((l) => l.motivo === "monitor_inscricao") && <Indicar g={g} aoSalvar={salvou} />}</Linha>)}</ul>
    </li>)}</ul>}
    <Paginacao total={grupos.length} pagina={atual} tamanho={TAMANHO} aoMudar={setPagina} rotulo="Páginas das notas que não entraram" />
  </section>;
}
