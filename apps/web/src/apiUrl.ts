/** API base. Unset or empty: the dev server talks to a local API, a built app to its own
 *  origin's `/api` (nginx proxies it), so a deploy that leaves VITE_API_URL blank (PR
 *  previews) still reaches its own API instead of the visitor's localhost. */
export const API_URL =
  (import.meta.env.VITE_API_URL as string | undefined) || (import.meta.env.DEV ? 'http://localhost:8080' : '/api')
