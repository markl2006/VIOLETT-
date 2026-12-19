import { invoke } from '@tauri-apps/api/core'
import exampleReport from '../fixtures/baseline-v11.json'
import type { Report } from './report'
import type { Remote } from './agent'

export type Selection = { id: string; report: Report | null; remote?: Remote }
export const emptyMetadata = {
  name: '',
  engine: '',
  label: '',
  category: '',
  hypothesis: '',
  notes: '',
  summary: '',
}
export type Metadata = typeof emptyMetadata
export type Entry = Pick<Report, 'utc' | 'complete'> & {
  id: string
  model: string | null
  suite?: string | null
  attempts: number
  importedAt: number
  scope: Report['scope'] | 'offline'
  metadata?: Metadata
  digest?: string | null
  repeats?: number | null
  commit?: string | null
  status?: string
  remoteId?: string | null
  batch?: string | null
}

export const example = { id: 'example', report: exampleReport as Report }
export const library = {
  list: () => invoke<Entry[]>('list_reports'),
  pick: () => invoke<Selection | null>('import_report'),
  load: (id: string) => invoke<Selection>('load_report', { id }),
  remove: (id: string) => invoke<void>('remove_report', { id }),
  save: (id: string, metadata: Metadata) => invoke<void>('save_metadata', { id, metadata }),
  export: (id: string) => invoke<boolean>('export_report', { id }),
}
