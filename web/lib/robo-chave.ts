import "server-only";
import { timingSafeEqual } from "node:crypto";

/** O robô se identifica com a mesma chave secreta do Supabase que ele já usa. Comparação em tempo constante. */
export function chaveDoRobo(recebida: string | null): boolean {
  const segredo = process.env.SUPABASE_SERVICE_ROLE_KEY ?? "";
  const recebido = Buffer.from(recebida ?? ""), esperado = Buffer.from(segredo);
  return Boolean(segredo) && recebido.length === esperado.length && timingSafeEqual(recebido, esperado);
}
