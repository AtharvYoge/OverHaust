import { ImageResponse } from "next/og";

export const size = { width: 32, height: 32 };
export const contentType = "image/png";

export default function Icon() {
  return new ImageResponse(
    (
      <div style={{ width: 32, height: 32, background: "#101014", color: "#f2f1ee", display: "flex", alignItems: "center", justifyContent: "center", fontSize: 18 }}>
        O
      </div>
    ),
    size,
  );
}
