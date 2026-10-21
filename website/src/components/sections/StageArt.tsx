export function StageArt() {
  return (
    <div className="relative h-full min-h-64">
      <div data-state="0" className="absolute inset-0 flex items-center justify-center p-8">
        <svg viewBox="0 0 280 160" className="w-full max-w-sm" role="img" aria-label="A short setup line on a screen">
          <rect x="8" y="8" width="264" height="144" fill="none" stroke="currentColor" />
          <text x="24" y="78" fill="currentColor" fontSize="14" fontFamily="ui-monospace, monospace">
            paste one line
          </text>
        </svg>
      </div>
      <div data-state="1" className="absolute inset-0 flex items-center justify-center p-8">
        <svg viewBox="0 0 280 160" className="w-full max-w-sm" role="img" aria-label="A project folder">
          <path d="M20 36 h70 l16 16 h154 v88 H20 Z" fill="none" stroke="currentColor" />
          <path d="M36 78 h160 M36 100 h120" stroke="currentColor" />
        </svg>
      </div>
      <div data-state="2" className="absolute inset-0 flex items-center justify-center p-8">
        <svg viewBox="0 0 280 160" className="w-full max-w-sm" role="img" aria-label="A chat that already knows the project">
          <rect x="24" y="28" width="180" height="36" fill="none" stroke="currentColor" />
          <rect x="76" y="80" width="180" height="36" fill="none" stroke="currentColor" />
        </svg>
      </div>
    </div>
  );
}
