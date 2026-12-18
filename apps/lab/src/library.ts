import { invoke } from '@tauri-apps/api/core'
import exampleReport from '../fixtures/baseline-v11.json'
import type { Report } from './report'

export type Selection = { id: string; report: Report }
export type Entry = Pick<Report, 'scope' | 'utc' | 'complete'> & {
  id: string
  model: string | null
  suite?: Report['suite'] | null
  attempts: number
  importedAt: number
}

export const example = { id: 'example', report: exampleReport as Report }
export const library = {
  list: () => invoke<Entry[]>('list_reports'),
  pick: () => invoke<Selection | null>('import_report'),
  load: (id: string) => invoke<Selection>('load_report', { id }),
  remove: (id: string) => invoke<void>('remove_report', { id }),
}
