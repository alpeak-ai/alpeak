import { useEffect, useState } from 'react'
import { myFeatures } from '../api'

/** Is a feature switch (services/api/app/features.py) on for this person? Read when the
 *  screen opens, so a switch flipped in Admin shows on the next one. Unknown or
 *  unreachable: off. */
export function useFeature(id: string): boolean {
  const [on, setOn] = useState(false)
  useEffect(() => {
    let live = true
    myFeatures().then((f) => { if (live) setOn(!!f[id]) }).catch(() => {})
    return () => { live = false }
  }, [id])
  return on
}
