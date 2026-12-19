/** A crash in the app's own code is sent to the server (crashReport.ts → POST /app-errors),
 *  once, without what was on screen; errors from other scripts in the page are not. */
import { expect, onboard, test } from './fixtures'

test('a crash in our code is reported once, a foreign script error is not', async ({ page }) => {
  await onboard(page)
  const posts: string[] = []
  page.on('request', (r) => { if (r.url().endsWith('/app-errors')) posts.push(r.postData() ?? '') })
  const sent = page.waitForResponse((r) => r.url().endsWith('/app-errors'))

  await page.evaluate(() => {
    const crash = (name: string, file: string) => {
      const e = new TypeError(name)
      e.stack = `TypeError: ${name}\n    at Today (${file}?v=1:1:2)`
      window.dispatchEvent(new ErrorEvent('error', { error: e }))
    }
    crash('ours is undefined', `${location.origin}/assets/index.js`)
    crash('ours is undefined', `${location.origin}/assets/index.js`)
    crash('from an extension', 'chrome-extension://abc/content.js')
  })

  expect((await sent).status()).toBe(204)
  await page.waitForTimeout(500)
  expect(posts).toHaveLength(1)
  const body = JSON.parse(posts[0])
  expect(body).toMatchObject({ message: 'TypeError: ours is undefined', where: '/', platform: 'web' })
  expect(body.stack).toBe('    at Today (/assets/index.js:1:2)')
})
