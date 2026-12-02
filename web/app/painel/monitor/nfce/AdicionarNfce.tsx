"use client";

import { useRef } from "react";
import Icone from "@/components/Icones";

/**
 * Inclusão de empresa no Monitor NFC-e: CNPJ, uma NFC-e de cada série (a busca parte dela) e um XML autorizado
 * da empresa (os campos fixos do XML de importação vêm dele). A gravação entra junto com a ativação do robô.
 */
export default function AdicionarNfce() {
  const dialogo = useRef<HTMLDialogElement>(null);
  return (
    <>
      <button type="button" onClick={() => dialogo.current?.showModal()}>
        <Icone nome="empresas" tamanho={18} /> Adicionar empresa
      </button>
      <dialog ref={dialogo} className="dialogo-nfce" aria-labelledby="titulo-adicionar-nfce">
        <form method="dialog" className="formulario-nfce" onSubmit={(e) => e.preventDefault()}>
          <div className="dialogo-topo">
            <h2 id="titulo-adicionar-nfce">Adicionar empresa ao Monitor NFC-e</h2>
            <button type="button" className="fantasma botao-icone" aria-label="Fechar" onClick={() => dialogo.current?.close()}>
              <Icone nome="fechar" tamanho={18} />
            </button>
          </div>
          <label>
            Empresa (CNPJ completo)
            <input name="cnpj" type="text" placeholder="00.000.000/0000-00" inputMode="numeric" autoComplete="off" />
            <small className="suave">Matriz ou filial: cada CNPJ é monitorado sozinho, com o certificado A1 dele.</small>
          </label>
          <fieldset>
            <legend>Nota de referência por série</legend>
            <p className="suave">A chave de uma NFC-e de cada série. O robô percorre a numeração a partir dela.</p>
            <div className="linha-serie">
              <input name="chave" type="text" placeholder="Chave de acesso (44 dígitos)" inputMode="numeric" aria-label="Chave de acesso da série" />
              <button type="button" className="secundario pequeno">+ Outra série</button>
            </div>
          </fieldset>
          <label>
            XML autorizado da empresa
            <input type="file" name="xml" accept=".xml" />
            <small className="suave">Qualquer NFC-e recente dela. Serve de modelo para o XML de importação (emitente, natureza da operação).</small>
          </label>
          <label className="marcar">
            <input type="checkbox" name="danfce" defaultChecked />
            Baixar o DANFE da SEFAZ e montar o DANFC-e de cada nota
          </label>
          <div className="acoes-dialogo">
            <button type="button" className="secundario" onClick={() => dialogo.current?.close()}>Cancelar</button>
            <button type="submit">Incluir no monitoramento</button>
          </div>
        </form>
      </dialog>
    </>
  );
}
