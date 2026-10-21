import { ImageResponse } from "next/og";

export const size = { width: 1200, height: 630 };
export const contentType = "image/png";
export const alt = "OverHaust. Your AI finally remembers your project.";

export default function OpenGraphImage() {
  return new ImageResponse(
    (
      <div style={{ width: "100%", height: "100%", background: "#f2f1ee", color: "#101014", display: "flex", flexDirection: "column", justifyContent: "center", padding: "80px" }}>
        <div style={{ fontSize: 28, letterSpacing: 6 }}>OVERHAUST</div>
        <div style={{ fontSize: 72, marginTop: 24, lineHeight: 1.05 }}>Your AI finally remembers your project.</div>
      </div>
    ),
    size,
  );
}
