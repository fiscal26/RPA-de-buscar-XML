import Link from "next/link";
import { dataHoraBR } from "@/lib/documentos";
import type { entregaParadaDoPedido } from "@/lib/entrega-parada";
import TentarAgora from "./TentarAgora";

export default function EntregaParada({ id, parada }: { id: string; parada: NonNullable<ReturnType<typeof entregaParadaDoPedido>> }) {
  const { empresas, desde, motivos, tentar, faltaArquivo } = parada;
  const varios = motivos.length > 1;
  const linhas = motivos.map((m) => (
    <span key={m.codigo}>
      {varios && `${m.empresas === 1 ? "1 empresa" : `${m.empresas} empresas`}: `}{m.texto}{m.caminho && <> <Link href={m.caminho.href}>{m.caminho.rotulo}</Link></>}
    </span>
  ));
  return (
    <div className="faixa alerta entrega-parada">
      <div role="status">
        <b>{`A entrega de ${empresas === 1 ? "1 empresa" : `${empresas} empresas`} ao Drive está parada`}{desde && ` desde ${dataHoraBR(desde)}`}.</b>{" "}
        {varios ? <ul>{linhas.map((l) => <li key={l.key}>{l}</li>)}</ul> : linhas}{" "}
        {!faltaArquivo && "Os arquivos já coletados estão guardados."}
        {tentar === "pedido" && <p>Pedido recebido. O robô tenta de novo na próxima passada.</p>}
      </div>
      {tentar === "sim" && <TentarAgora id={id} />}
    </div>
  );
}
