// The two shipped catalogs. Adding a language = one more JSON file + one line here + one entry in LANGS (core.ts).
import en from './en.json'
import de from './de.json'
import { registerCatalog, setLang, detectLang, type Catalog } from './core'

registerCatalog('en', en as Catalog)
registerCatalog('de', de as Catalog)
setLang(detectLang())

export { t, getLang, setLang, LANGS, fmtNum, fmtPercent, fmtClock, fmtDateTime, fmtAgo, has } from './core'
export type { Lang } from './core'
