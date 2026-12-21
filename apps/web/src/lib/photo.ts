/** A photo picked in chat, made small enough to send (app/coach/photo_log.py): at most
 *  1540 px on its longest side (the most the reading model looks at), as a JPEG data URL.
 *  The original never leaves the phone. */
export const PHOTO_MAX_SIDE = 1540

export async function shrinkPhoto(file: Blob): Promise<string> {
  const bitmap = await createImageBitmap(file)
  const scale = Math.min(1, PHOTO_MAX_SIDE / Math.max(bitmap.width, bitmap.height))
  const canvas = document.createElement('canvas')
  canvas.width = Math.round(bitmap.width * scale)
  canvas.height = Math.round(bitmap.height * scale)
  canvas.getContext('2d')?.drawImage(bitmap, 0, 0, canvas.width, canvas.height)
  bitmap.close()
  return canvas.toDataURL('image/jpeg', 0.85)
}
