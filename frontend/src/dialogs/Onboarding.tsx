import { t } from '../i18n'
import { Overlay } from '../overlay/Overlay'

// ---------- Onboarding ----------
// `**bold**` inside a catalog sentence becomes <b>…</b>, so the whole sentence stays one translatable string.
const bold = (text: string) => text.split(/\*\*(.+?)\*\*/g).map((p, i) => i % 2 ? <b key={i}>{p}</b> : p)

export function Onboarding({ onClose }: { onClose: () => void }) {
  return (
    <Overlay onClose={onClose}>
      <div className="card modal pad stack fadein" onClick={(e) => e.stopPropagation()} style={{ maxWidth: 470 }}>
        <div className="between"><b>👋 {t('onboarding.title')}</b><button className="chip" onClick={onClose}>✕</button></div>
        <ol className="stack" style={{ paddingLeft: '1.1rem', gap: '.5rem', margin: 0 }}>
          <li><b>{t('onboarding.step1Head')}</b> {bold(t('onboarding.step1Body'))}</li>
          <li><b>{t('onboarding.step2Head')}</b> {t('onboarding.step2Body')}</li>
          <li><b>{t('onboarding.step3Head')}</b> {t('onboarding.step3Body')}</li>
          <li><b>{t('onboarding.step4Head')}</b> {t('onboarding.step4Body')}</li>
        </ol>
        <button className="btn primary" onClick={onClose}>{t('onboarding.go')} 🚀</button>
      </div>
    </Overlay>
  )
}
