import { useEffect, useState } from 'react'
import mixed from '../fixtures/mixed-v11.json'
import { example, library, type Entry, type Selection } from './library'
import type { Report } from './report'

// Reserved UI choices cannot collide with a SHA-256 archive ID.
export const fixtures = [
  { ...example, name: 'All turns succeeded' },
  { id: 'mixed', report: mixed as Report, name: 'Mixed outcomes' },
]
export const qualification = (entry: Entry) =>
  entry.suite == null || entry.suite === 'baseline' || entry.suite === 'heldout'

type Loaded = { id: string; source?: Selection; error?: string }
export function useSource(id: string) {
  const fixture = fixtures.find((item) => item.id === id)
  const [loaded, setLoaded] = useState<Loaded>()
  useEffect(() => {
    if (!id || fixture) return
    let active = true
    library
      .load(id)
      .then((source) => {
        if (source.id !== id) throw new Error()
        if (active) setLoaded({ id, source })
      })
      .catch(() => {
        if (active) setLoaded({ id, error: 'Unable to reopen this archive. Check the original in History.' })
      })
    return () => {
      active = false
    }
  }, [id, fixture])
  // Never display a previous report under a fresh selection, even for one render.
  const result: Loaded = fixture ? { id, source: fixture } : loaded?.id === id ? loaded : { id }
  return result
}
