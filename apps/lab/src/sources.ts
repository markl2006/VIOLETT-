import { useEffect, useState } from 'react'
import { example, library, type Entry, type Selection } from './library'
import type { Report } from './report'

// Reserved UI choices cannot collide with a SHA-256 archive ID.
export const fixtures = [
  { id: example.id, name: 'All turns succeeded' },
  { id: 'mixed', name: 'Mixed outcomes' },
]
export const qualification = (entry: Entry) =>
  entry.suite == null || entry.suite === 'baseline' || entry.suite === 'heldout'

type Loaded = { id: string; source?: Selection; error?: string }
async function read(id: string): Promise<Selection> {
  if (id === example.id) return example
  if (id === 'mixed') {
    const { default: report } = await import('../fixtures/mixed-v11.json')
    return { id, report: report as Report }
  }
  return library.load(id)
}

export function useSource(id: string) {
  const [loaded, setLoaded] = useState<Loaded>()
  useEffect(() => {
    if (!id) return
    let active = true
    read(id)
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
  }, [id])
  // Never display a previous report under a fresh selection, even for one render.
  const result: Loaded = loaded?.id === id ? loaded : { id }
  return result
}
