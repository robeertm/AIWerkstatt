import type { ReactNode } from 'react'
import { t } from '../i18n'
import { parseMarkdown, dropTitleHeading, linkTarget, wikiTarget, type Block, type Inline, type DocLink } from '../knowledge'

/**
 * Markdown drawn as React elements, never as an HTML string: raw HTML in a document shows as the characters it is made of, an
 * image shows its alt text, and a link goes only where `linkTarget` allows (http, https, mailto, a document of the store);
 * `javascript:` and friends become plain text. `base` is the path of the document, relative links resolve against it.
 */
export function Markdown({ text, base, links = [], skipTitle }: { text: string; base: string; links?: DocLink[]; skipTitle?: string }) {
  const inline = (nodes: Inline[]): ReactNode[] => nodes.map((n, i) => {
    switch (n.t) {
      case 'text': return n.text
      case 'br': return <br key={i} />
      case 'code': return <code key={i} className="kn-code">{n.text}</code>
      case 'strong': return <strong key={i}>{inline(n.children)}</strong>
      case 'em': return <em key={i}>{inline(n.children)}</em>
      case 'wiki': {
        const to = wikiTarget(n.target, links)
        return to.kind === 'doc'
          ? <a key={i} className="kn-link" href={to.hash} data-link="wiki">{n.label}</a>
          : <span key={i} className="kn-missing" title={t('knowledge.linkMissing')} data-link="missing">{n.label}</span>
      }
      case 'link': {
        const to = linkTarget(n.href, base)
        if (to.kind === 'external') return <a key={i} className="kn-link" href={to.url} target="_blank" rel="noopener noreferrer nofollow" data-link="external">{inline(n.children)}</a>
        if (to.kind === 'doc' || to.kind === 'index') return <a key={i} className="kn-link" href={to.hash} data-link={to.kind}>{inline(n.children)}</a>
        return <span key={i} data-link="neutral">{inline(n.children)}</span>
      }
    }
  })
  const block = (b: Block, i: number): ReactNode => {
    switch (b.t) {
      case 'heading': {
        const level = Math.min(6, b.level + 2)
        const H = `h${level}` as 'h3' | 'h4' | 'h5' | 'h6'
        return <H key={i} className={`kn-h kn-h${b.level}`}>{inline(b.children)}</H>
      }
      case 'para': return <p key={i}>{inline(b.children)}</p>
      case 'list': {
        const L = b.ordered ? 'ol' : 'ul'
        return <L key={i}>{b.items.map((it, j) => <li key={j}>{inline(it)}</li>)}</L>
      }
      case 'quote': return <blockquote key={i}>{b.lines.map((l, j) => <p key={j}>{inline(l)}</p>)}</blockquote>
      case 'code': return <pre key={i} className="kn-pre" data-lang={b.lang || undefined}><code>{b.text}</code></pre>
      case 'hr': return <hr key={i} />
      case 'table': return (
        <div key={i} className="kn-tablewrap" tabIndex={0} role="region" aria-label={t('knowledge.table')}>
          <table>
            <thead><tr>{b.head.map((c, j) => <th key={j}>{inline(c)}</th>)}</tr></thead>
            <tbody>{b.rows.map((r, j) => <tr key={j}>{r.map((c, k) => <td key={k}>{inline(c)}</td>)}</tr>)}</tbody>
          </table>
        </div>
      )
    }
  }
  return <div className="kn-md" data-testid="knowledge-md">{(skipTitle ? dropTitleHeading(parseMarkdown(text), skipTitle) : parseMarkdown(text)).map(block)}</div>
}
