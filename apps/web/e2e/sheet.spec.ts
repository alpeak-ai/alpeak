/** Sheets move like the phone's own: pulled down by their top, they go past a short pull and
 *  spring back from a small one; Close, the backdrop and Escape slide them away. */
import { expect, onboard, test } from './fixtures'

test('a sheet pulled down by its top goes, a small pull springs back', async ({ page }) => {
  await onboard(page)
  await page.getByRole('button', { name: /details$/ }).first().click()
  const sheet = page.getByRole('dialog')
  await expect(sheet).toBeVisible()
  const head = sheet.locator('.sheet-head')
  const pull = async (px: number) => {
    const box = (await head.boundingBox())!
    const x = box.x + box.width / 2
    const y = box.y + box.height / 2
    await page.mouse.move(x, y)
    await page.mouse.down()
    await page.mouse.move(x, y + px, { steps: 8 })
    await page.mouse.up()
  }
  await pull(30)
  await page.waitForTimeout(400)
  await expect(sheet).toBeVisible()
  await expect(sheet).not.toHaveAttribute('style', /translateY/)
  await pull(160)
  await expect(sheet).toHaveCount(0)

  // Escape and Close slide it away too.
  await page.getByRole('button', { name: /details$/ }).first().click()
  await expect(sheet).toBeVisible()
  await page.keyboard.press('Escape')
  await expect(sheet).toHaveCount(0)
  await page.getByRole('button', { name: /details$/ }).first().click()
  await sheet.getByRole('button', { name: 'Close' }).click()
  await expect(sheet).toHaveCount(0)
})
