/** Links built from API data (citation and "Why?" sources). Only plain web addresses
 *  become a clickable link: a `javascript:` or `data:` href would run in the app's page when
 *  tapped (React doesn't block them). The API drops such links too (services/api/app/web_links.py). */
export function webHref(url: string | null | undefined, doi?: string | null): string | null {
  if (url) {
    try {
      const u = new URL(url)
      if ((u.protocol === 'https:' || u.protocol === 'http:') && u.hostname) return u.href
    } catch { /* not an absolute address */ }
  }
  return doi ? `https://doi.org/${encodeURIComponent(doi).replace(/%2F/gi, '/')}` : null
}
