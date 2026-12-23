"use client";

import { useActionState, useEffect, useRef, useState } from "react";
import Icone from "@/components/Icones";
import { adicionarEmpresaNfce } from "./actions";

type Org = { id: string; nome: string };

/**
 * Inclusão de empresa no Monitor NFC-e: CNPJ, uma NFC-e de cada série (a busca parte dela) e um XML autorizado
 * da empresa (os campos fixos do XML de importação vêm dele). Com `cnpj`, completa uma empresa que já está.
 */
export default function AdicionarNfce({ organizacoes, cnpj, rotulo = "Adicionar empresa", secundario = false }: {
  organizacoes?: Org[]; cnpj?: string; rotulo?: string; secundario?: boolean;
}) {
  const dialogo = useRef<HTMLDialogElement>(null);
  const [estado, acao, enviando] = useActionState(adicionarEmpresaNfce, undefined);
  const [chaves, setChaves] = useState([0]);
  const [aviso, setAviso] = useState("");
  useEffect(() => {
    if (estado?.ok) { dialogo.current?.close(); setChaves([0]); setAviso(estado.ok); }
  }, [estado]);
  const erroDe = (campo: string) => estado?.campo === campo ? estado.erro : undefined;

  return (
    <div className="adicionar-nfce">
      {aviso && <div className="faixa ok" role="status">{aviso}</div>}
      <button type="button" className={secundario ? "secundario pequeno" : ""} onClick={() => { setAviso(""); dialogo.current?.showModal(); }}>
        {!secundario && <Icone nome="empresas" tamanho={18} />} {rotulo}
      </button>
      <dialog ref={dialogo} className="dialogo-nfce" aria-labelledby="titulo-adicionar-nfce">
        <form action={acao} className="formulario-nfce">
          <div className="dialogo-topo">
            <h2 id="titulo-adicionar-nfce">{cnpj ? "Notas de referência da empresa" : "Adicionar empresa ao Monitor NFC-e"}</h2>
            <button type="button" className="fantasma botao-icone" aria-label="Fechar" onClick={() => dialogo.current?.close()}>
              <Icone nome="fechar" tamanho={18} />
            </button>
          </div>
          {estado?.erro && !estado.campo && <div className="faixa erro" role="alert">{estado.erro}</div>}
          {organizacoes && !cnpj && (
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
            Empresa (CNPJ completo)
            <input name="cnpj" type="text" placeholder="00.000.000/0000-00" inputMode="numeric" autoComplete="off" required
              defaultValue={cnpj} readOnly={!!cnpj} aria-invalid={!!erroDe("cnpj")} />
            <small className="suave">Matriz ou filial: cada CNPJ é monitorado sozinho, com o certificado A1 dele (ou o da matriz).</small>
            {erroDe("cnpj") && <span className="erro-campo" role="alert">{erroDe("cnpj")}</span>}
          </label>
          <fieldset>
            <legend>Nota de referência por série</legend>
            <p className="suave">A chave de uma NFC-e autorizada de cada série. O robô percorre a numeração a partir dela.</p>
            {chaves.map((k, i) => (
              <div className="linha-serie" key={k}>
                <input name="chave" type="text" placeholder="Chave de acesso (44 dígitos)" inputMode="numeric" autoComplete="off"
                  aria-label={`Chave de acesso da série ${i + 1}`} required={i === 0} aria-invalid={!!erroDe("chave")} />
                {i > 0 && <button type="button" className="fantasma pequeno" aria-label="Tirar esta série"
                  onClick={() => setChaves((c) => c.filter((x) => x !== k))}>✕</button>}
              </div>
            ))}
            <button type="button" className="secundario pequeno" onClick={() => setChaves((c) => [...c, Math.max(...c) + 1])}>+ Outra série</button>
            {erroDe("chave") && <span className="erro-campo" role="alert">{erroDe("chave")}</span>}
          </fieldset>
          <label>
            XML autorizado da empresa
            <input type="file" name="xml" accept=".xml,application/xml,text/xml" required={!cnpj} aria-invalid={!!erroDe("xml")} />
            <small className="suave">Qualquer NFC-e recente dela, com o protocolo. Serve de modelo para o XML de importação (emitente,
              natureza da operação, município).{cnpj ? " Deixe em branco para manter o que já foi enviado." : ""}</small>
            {erroDe("xml") && <span className="erro-campo" role="alert">{erroDe("xml")}</span>}
          </label>
          <label className="marcar">
            <input type="checkbox" name="danfe" defaultChecked />
            Baixar o DANFE da SEFAZ e montar o DANFC-e e o XML de importação de cada nota
          </label>
          <div className="acoes-dialogo">
            <button type="button" className="secundario" onClick={() => dialogo.current?.close()}>Cancelar</button>
            <button type="submit" disabled={enviando}>{enviando ? "Salvando…" : cnpj ? "Salvar" : "Incluir no monitoramento"}</button>
          </div>
        </form>
      </dialog>
    </div>
  );
}
