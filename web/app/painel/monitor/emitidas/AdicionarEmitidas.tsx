"use client";

import { useActionState, useEffect, useRef, useState } from "react";
import Icone from "@/components/Icones";
import { salvarEmitidas } from "./actions";

type Org = { id: string; nome: string };

/**
 * Liga a captura de NF-e emitidas de uma empresa: CNPJ e uma nota de referência por série (chave digitada ou o XML
 * da nota). Sem nota de referência a empresa entra e fica esperando a primeira série.
 */
export default function AdicionarEmitidas({ organizacoes }: { organizacoes?: Org[] }) {
  const dialogo = useRef<HTMLDialogElement>(null);
  const [estado, acao, enviando] = useActionState(salvarEmitidas, undefined);
  const [chaves, setChaves] = useState([0]);
  const [aviso, setAviso] = useState("");
  useEffect(() => {
    if (estado?.ok) { dialogo.current?.close(); setChaves([0]); setAviso(estado.ok); }
  }, [estado]);
  const erroDe = (campo: string) => estado?.campo === campo ? estado.erro : undefined;

  return (
    <div className="adicionar-nfce">
      {aviso && <div className="faixa ok" role="status">{aviso}</div>}
      <button type="button" onClick={() => { setAviso(""); dialogo.current?.showModal(); }}>
        <Icone nome="saida" tamanho={18} /> Ligar captura de empresa
      </button>
      <dialog ref={dialogo} className="dialogo-nfce" aria-labelledby="titulo-adicionar-emitidas">
        <form action={acao} className="formulario-nfce">
          <div className="dialogo-topo">
            <h2 id="titulo-adicionar-emitidas">Capturar NF-e emitidas</h2>
            <button type="button" className="fantasma botao-icone" aria-label="Fechar" onClick={() => dialogo.current?.close()}>
              <Icone nome="fechar" tamanho={18} />
            </button>
          </div>
          {estado?.erro && !estado.campo && <div className="faixa erro" role="alert">{estado.erro}</div>}
          {organizacoes && (
            <label>
              Organização
              <select name="org_id" defaultValue="" required>
                <option value="" disabled>Escolha a organização…</option>
                {organizacoes.map((o) => <option key={o.id} value={o.id}>{o.nome}</option>)}
              </select>
              {erroDe("org_id") && <span className="erro-campo" role="alert">{erroDe("org_id")}</span>}
            </label>
          )}
          <label>
            Empresa emitente (CNPJ completo)
            <input name="cnpj" type="text" placeholder="00.000.000/0000-00" inputMode="numeric" autoComplete="off" required
              aria-invalid={!!erroDe("cnpj")} />
            <small className="suave">Cada CNPJ (matriz ou filial) é acompanhado sozinho, com o certificado A1 dele ou o da matriz.</small>
            {erroDe("cnpj") && <span className="erro-campo" role="alert">{erroDe("cnpj")}</span>}
          </label>
          <fieldset>
            <legend>Nota de referência por série</legend>
            <p className="suave">Uma NF-e emitida de cada série, do mês atual ou dos 2 anteriores. O robô percorre a numeração a partir dela.
              Pode deixar para depois: a empresa fica esperando a nota de referência.</p>
            {chaves.map((k, i) => (
              <div className="linha-serie" key={k}>
                <input name="chave" type="text" placeholder="Chave de acesso de uma NF-e emitida (44 dígitos)" inputMode="numeric"
                  autoComplete="off" aria-label={`Chave de acesso da série ${i + 1}`} aria-invalid={!!erroDe("chave")} />
                {i > 0 && <button type="button" className="fantasma pequeno" aria-label="Tirar esta série"
                  onClick={() => setChaves((c) => c.filter((x) => x !== k))}>✕</button>}
              </div>
            ))}
            <button type="button" className="secundario pequeno" onClick={() => setChaves((c) => [...c, Math.max(...c) + 1])}>+ Outra série</button>
            {erroDe("chave") && <span className="erro-campo" role="alert">{erroDe("chave")}</span>}
            <label className="campo-xml-referencia">
              Ou envie o XML das notas
              <input type="file" name="xml" multiple accept=".xml,application/xml,text/xml" aria-invalid={!!erroDe("xml")} />
              <small className="suave">XML autorizado (com o protocolo). A série e a chave saem do arquivo, e a nota já entra na listagem.</small>
              {erroDe("xml") && <span className="erro-campo" role="alert">{erroDe("xml")}</span>}
            </label>
          </fieldset>
          <label className="marcar">
            <input type="checkbox" name="baixar_xml" defaultChecked />
            Baixar o XML autorizado e gerar o DANFE de cada nota
          </label>
          <div className="acoes-dialogo">
            <button type="button" className="secundario" onClick={() => dialogo.current?.close()}>Cancelar</button>
            <button type="submit" disabled={enviando}>{enviando ? "Salvando…" : "Ligar captura"}</button>
          </div>
        </form>
      </dialog>
    </div>
  );
}
