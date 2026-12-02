import { t } from '../i18n'
import { FLOW_TABS, flowHash, type FlowTab } from '../flow'

/** Sub navigation of the two flow pages plus the way back to the org chart (links, so the hash route stays the one truth). */
export function FlowTabs({ active }: { active: FlowTab }) {
  return (
    <nav className="bk-actions flowtabs" aria-label={t('reqflow.tabs')}>
      <a className="btn linkbtn" href="#/company" data-link="company">🏢 {t('nav.company')}</a>
      {FLOW_TABS.map((x) => (
        <a key={x} className={`btn linkbtn${active === x ? ' primary' : ''}`} href={flowHash(x)} aria-current={active === x ? 'page' : undefined} data-link={x}>
          {t(`reqflow.tab.${x}`)}
        </a>
      ))}
    </nav>
  )
}
