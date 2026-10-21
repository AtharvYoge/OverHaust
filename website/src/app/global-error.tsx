"use client";

export default function GlobalError({ reset }: { error: Error; reset: () => void }) {
  return (
    <html lang="en">
      <body style={{ fontFamily: "sans-serif", background: "#f2f1ee", color: "#101014", padding: "4rem 1.5rem" }}>
        <h1>This page hit a problem.</h1>
        <p>Please try again.</p>
        <button type="button" onClick={() => reset()}>Try again</button>
      </body>
    </html>
  );
}
