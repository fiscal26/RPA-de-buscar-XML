"use client";

import { useEffect, useRef } from "react";
import { competenciaBR, dataHoraBR } from "@/lib/documentos";
import type { EscolhaAtual, PedidoAtual } from "@/lib/pedido";

const OPCOES: { id: EscolhaAtual; titulo: string; texto: string }[] = [
  { id: "aguardar", titulo: "Esperar terminar", texto: "O pedido novo começa depois do atual." },
  { id: "pausar", titulo: "Pausar o atual", texto: "A empresa que já começou termina. As outras esperam até você retomar." },
  { id: "cancelar", titulo: "Cancelar o atual", texto: "O que falta coletar ou enviar ao Drive é cancelado. Os arquivos já salvos não são apagados." },
];

/** Pergunta da PO (M02): com outro pedido em andamento, esperar, pausar ou cancelar. Um escritório roda um pedido por vez. */
export function EscolhaPedidoAtual({ atuais, valor, aoMudar }: {
  atuais: PedidoAtual[]; valor: EscolhaAtual; aoMudar: (v: EscolhaAtual) => void;
}) {
  const lista = atuais.slice(0, 5).map((a) =>
    `${competenciaBR(a.competencia)}${a.origem === "nfse" ? " da NFS-e" : ""} (${a.faltam === 1 ? "falta 1 empresa" : `faltam ${a.faltam} empresas`})`);
  return (
    <fieldset className="escolha-pedido">
      <legend>{atuais.length === 1 ? "Já existe um pedido em andamento" : `Já existem ${atuais.length} pedidos em andamento`}</legend>
      <p className="suave">{lista.join(", ")}{atuais.length > 5 && ` e mais ${atuais.length - 5}`}. O que fazer com {atuais.length === 1 ? "ele" : "eles"}?</p>
      {OPCOES.map((o) => (
        <label key={o.id}>
          <input type="radio" name="pedido-atual" value={o.id} checked={valor === o.id} onChange={() => aoMudar(o.id)} aria-describedby={`pedido-${o.id}`} />
          <span><b>{atuais.length === 1 ? o.titulo : o.titulo.replace("o atual", "os atuais")}</b>
            <span id={`pedido-${o.id}`} className="suave">{atuais.length === 1 ? o.texto : o.texto.replace("do atual", "dos atuais")}</span></span>
        </label>
      ))}
    </fieldset>
  );
}

/** PO-78-29: o mesmo pedido terminou há pouco. Consultar de novo só com a confirmação da pessoa. */
export function ConfirmarNovaConsulta({ concluidoEm, enviando, aoConfirmar }: { concluidoEm: string; enviando: boolean; aoConfirmar: () => void }) {
  // toma o lugar do botão de confirmar: o foco vem junto e o leitor de tela lê o aviso
  const aviso = useRef<HTMLDivElement>(null);
  useEffect(() => aviso.current?.focus(), []);
  return (
    <div ref={aviso} tabIndex={-1} role="group" aria-labelledby="nova-consulta" className="faixa alerta" style={{ marginTop: "1rem" }}>
      <p id="nova-consulta" style={{ margin: 0 }}><b>Este pedido já foi concluído{concluidoEm ? ` em ${dataHoraBR(concluidoEm)}` : " há pouco"}.</b>{" "}
        Consultar de novo pode demorar e gerar custo.</p>
      <p style={{ margin: "0.6rem 0 0" }}><button type="button" className="secundario" disabled={enviando} onClick={aoConfirmar}>
        {enviando ? "Agendando…" : "Consultar de novo"}</button></p>
    </div>
  );
}
