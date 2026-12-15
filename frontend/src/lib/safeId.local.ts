// shortcut: temporary stub for W6's safeId.ts; delete this file and import './safeId' once W6 merges
// plan §5 rule: every character outside [A-Za-z0-9._-] percent-encoded with uppercase hex (UTF-8 bytes).
export const safeId = (id: string): string =>
  Array.from(new TextEncoder().encode(id), (b) => (/[A-Za-z0-9._-]/.test(String.fromCharCode(b)) ? String.fromCharCode(b) : '%' + b.toString(16).toUpperCase().padStart(2, '0'))).join('')
