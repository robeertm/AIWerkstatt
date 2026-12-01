import { useMemo } from 'react'
import qrcode from 'qrcode-generator'

/** QR code as inline SVG: dark modules on white with a quiet zone, in light and dark theme alike. */
export function QrCode({ text, label, size = 184 }: { text: string; label: string; size?: number }) {
  const g = useMemo(() => {
    try {
      const q = qrcode(0, 'M'); q.addData(text); q.make()
      const n = q.getModuleCount(); let d = ''
      for (let y = 0; y < n; y++) for (let x = 0; x < n; x++) if (q.isDark(y, x)) d += `M${x + 4} ${y + 4}h1v1h-1z`
      return { n, d }
    } catch { return null }
  }, [text])
  if (!g) return null
  const v = g.n + 8
  return (
    <svg role="img" aria-label={label} viewBox={`0 0 ${v} ${v}`} width={size} height={size} shapeRendering="crispEdges"
      style={{ display: 'block', maxWidth: '100%', height: 'auto', aspectRatio: '1', borderRadius: 8, background: '#fff' }}>
      <rect width={v} height={v} fill="#fff" />
      <path d={g.d} fill="#000" />
    </svg>
  )
}
