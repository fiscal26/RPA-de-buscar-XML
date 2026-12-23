import { dataHoraBR } from "@/lib/documentos";

/** Data e hora numa célula de tabela: a data em cima e a hora embaixo, em vez de uma quebra acidental na vírgula. */
export default function DataHora({ iso }: { iso: string }) {
  const [data, hora] = dataHoraBR(iso).split(", ");
  return (
    <time dateTime={iso} className="data-hora">
      <span>{data}</span>
      {hora && <span className="data-hora-hora">{hora}</span>}
    </time>
  );
}
