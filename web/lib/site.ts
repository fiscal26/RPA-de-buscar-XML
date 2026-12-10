// Endereço público do portal (links dos e-mails, sitemap, compartilhamento). Na Vercel: NEXT_PUBLIC_SITE_URL.
export const SITE_URL_PADRAO = "https://xml.lotivisse.com.br";
export const SITE_URL = (process.env.NEXT_PUBLIC_SITE_URL || SITE_URL_PADRAO).replace(/\/$/, "");

export function origemHttps(valor: string | undefined): string | null {
  if (!valor?.trim()) return null;
  try {
    const url = new URL(valor);
    return url.protocol === "https:" && url.pathname === "/" && !url.search && !url.hash && !url.username && !url.password
      ? url.origin : null;
  } catch {
    return null;
  }
}
export const TITULO = "LotiVisse — robô para baixar notas fiscais e capturar XML";
export const DESCRICAO =
  "Robô para escritórios contábeis que baixa as notas fiscais e captura os XMLs de NF-e, NFC-e, CT-e e NFS-e, guias, certidões, retenções e o faturamento dos MEIs, organizados por empresa e competência. NFS-e em todo o Brasil pelo Portal Nacional; SEFAZ disponível na Paraíba.";
