import { t } from '../i18n'
import { NAV, type FirmArea } from '../router'

/** Stand-in for a firm area until its own entry is built; only reachable with AIWERKSTATT_FIRM=on. */
export function FirmPlaceholder({ area }: { area: FirmArea }) {
  const icon = NAV.find((n) => n.id === area)?.icon
  return (
    <div className="wrap fadein">
      <div className="card pad stack firmsoon" data-area={area}>
        <h2 className="firmtitle"><span aria-hidden>{icon}</span> {t(`nav.${area}`)}</h2>
        <p className="muted" style={{ margin: 0 }}>{t('firm.placeholder')}</p>
        {area === 'company' && <div><a className="btn linkbtn" href="#/company/quota">{t('quotaAcc.link')}</a></div>}
        <div><a className="btn linkbtn" href="#/gallery">{t('firm.backToProjects')}</a></div>
      </div>
    </div>
  )
}
