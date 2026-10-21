export function ArchitectureDiagram() {
  return (
    <svg role="img" aria-labelledby="arch-title arch-desc" viewBox="0 0 760 280" className="w-full border border-line bg-bg-sunken text-ink">
      <title id="arch-title">How OverHaust fits together</title>
      <desc id="arch-desc">
        Your AI tool talks to a local service on your computer. That service reads a memory file and, if you ask,
        a project folder you choose. This website does not receive that data.
      </desc>
      <g fill="none" stroke="currentColor" strokeWidth="1">
        <rect x="24" y="90" width="160" height="80" />
        <rect x="250" y="70" width="200" height="120" />
        <rect x="530" y="36" width="200" height="72" />
        <rect x="530" y="156" width="200" height="72" />
        <path d="M184 130 H250 M450 110 H530 M450 170 H530" />
      </g>
      <text x="104" y="135" textAnchor="middle" fill="currentColor" fontSize="16">Your AI tool</text>
      <text x="350" y="125" textAnchor="middle" fill="currentColor" fontSize="16">Local service</text>
      <text x="350" y="148" textAnchor="middle" fill="currentColor" fontSize="13">on your computer</text>
      <text x="630" y="78" textAnchor="middle" fill="currentColor" fontSize="16">Memory file</text>
      <text x="630" y="198" textAnchor="middle" fill="currentColor" fontSize="16">Project folder</text>
    </svg>
  );
}
