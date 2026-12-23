import { ImageResponse } from "next/og";

// Imagem que aparece quando o link é compartilhado (WhatsApp, LinkedIn, Google).
export const alt = "LotiVisse: robô para baixar notas fiscais e capturar XML";
export const size = { width: 1200, height: 630 };
export const contentType = "image/png";

export default function Imagem() {
  return new ImageResponse(
    (
      <div style={{ width: "100%", height: "100%", display: "flex", flexDirection: "column", justifyContent: "space-between",
        background: "#0e2f45", color: "#ffffff", padding: "72px 80px", fontFamily: "sans-serif" }}>
        <div style={{ display: "flex", alignItems: "center", gap: 22 }}>
          <svg width="94" height="72" viewBox="0 0 52 40">
            <path d="M3 5h9v23h13v8H3z" fill="#4f9fb8" />
            <path d="M15.5 5h8.6l6.4 19.3-4.3 11.7h-3.4z" fill="#b9802c" />
            <path d="M20.5 36h9L41 16.5l3.6 2.4L47 2.5 31.6 9.6l3.5 2.4z" fill="#d4973a" />
          </svg>
          <div style={{ display: "flex", fontSize: 60, fontWeight: 800, letterSpacing: -1 }}>Lotivisse</div>
        </div>
        <div style={{ display: "flex", flexDirection: "column", gap: 20 }}>
          <div style={{ fontSize: 60, fontWeight: 800, lineHeight: 1.1 }}>O robô que baixa as notas fiscais e captura os XMLs, empresa por empresa.</div>
          <div style={{ fontSize: 30, color: "#c9d6ea" }}>NF-e, NFC-e, CT-e e NFS-e, guias, certidões, retenções e faturamento dos MEIs</div>
        </div>
        <div style={{ display: "flex", fontSize: 26, color: "#d4973a" }}>xml.lotivisse.com.br</div>
      </div>
    ),
    size,
  );
}
