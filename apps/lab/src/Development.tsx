import { invoke } from '@tauri-apps/api/core'
import { useState } from 'react'
import { GitBranch, GitPullRequest, RefreshCw, ShieldCheck } from 'lucide-react'
import { CandidatePlan } from './CandidatePlan'
import type { Entry } from './library'
import './development.css'

type Branch = { name: string; sha: string }
type Pull = {
  number: number
  title: string
  branch: string
  base: string
  sha: string
  baseSha: string
  draft: boolean
}
type Repository = {
  pulls: Pull[]
  branches: Branch[]
  pullsLimited: boolean
  branchesLimited: boolean
}
type Revision = {
  sha: string
  files: { name: string; status: string; additions: number; deletions: number }[]
  filesLimited: boolean
  checks: { name: string; status: string; conclusion: string | null }[] | null
  checksLimited: boolean
  statuses: { name: string; state: string }[] | null
  statusesLimited: boolean
}

function Results({
  title,
  items,
  limited,
}: {
  title: string
  items?: { name: string; state: string }[]
  limited: boolean
}) {
  return (
    <section>
      <h3>{title}</h3>
      {!items ? (
        <p>Unavailable</p>
      ) : !items.length ? (
        <p>None reported</p>
      ) : (
        items.map(({ name, state }, i) => (
          <div className="bar" key={i}>
            <bdi>{name}</bdi>
            <span
              className={
                state === 'success'
                  ? 'good'
                  : ['failure', 'error', 'timed_out'].includes(state)
                    ? 'bad'
                    : 'muted'
              }
            >
              {state}
            </span>
          </div>
        ))
      )}
      {limited && <small>Partial list</small>}
    </section>
  )
}

function Details({ data, isPull }: { data: Revision; isPull: boolean }) {
  return (
    <>
      <div className="ci-results">
        <Results
          title="Check runs"
          items={data.checks?.map((c) => ({
            name: c.name,
            state: c.conclusion ?? c.status,
          }))}
          limited={data.checksLimited}
        />
        <Results title="Commit statuses" items={data.statuses ?? undefined} limited={data.statusesLimited} />
      </div>
      <h3>
        {isPull ? 'Pull request changes' : 'Changes in this commit'} · {data.files.length} files
        {data.filesLimited && <span className="warn"> · Partial list</span>}
      </h3>
      {data.files.map((file, i) => (
        <div className="bar" key={i}>
          <code>
            <bdi>{file.name}</bdi>
          </code>
          <small className="file-counts">
            {file.status}
            <span className="good">+{file.additions}</span>
            <span className="bad">−{file.deletions}</span>
          </small>
        </div>
      ))}
    </>
  )
}

export function Development({ entries = [] }: { entries?: Entry[] }) {
  const [repo, setRepo] = useState<Repository>()
  const [pulls, setPulls] = useState(true)
  const [selected, setSelected] = useState<Branch | Pull>()
  const [revision, setRevision] = useState<Revision>()
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')

  // Serialize requests. A failed refresh must never leave a previous head selected.
  async function request(item?: Branch | Pull) {
    setBusy(true)
    setError('')
    setRevision(undefined)
    setSelected(item)
    try {
      if (item) {
        const { sha } = item
        const pull = 'number' in item ? { number: item.number, baseSha: item.baseSha } : null
        const details = await invoke<Revision>('github_revision', { sha, pull })
        if (details.sha !== sha) throw 'Revision changed. Refresh GitHub and select it again.'
        setRevision(details)
      } else {
        setRepo(undefined)
        const fresh = await invoke<Repository>('github_repository')
        setRepo(fresh)
        setPulls(fresh.pulls.length > 0)
      }
    } catch (e) {
      setError(typeof e === 'string' ? e : 'GitHub is unavailable. Try refreshing later.')
    } finally {
      setBusy(false)
    }
  }

  const items = repo && (pulls ? repo.pulls : repo.branches)
  return (
    <div className="page development">
      <div className="bar">
        <h1>markl2006 / VIOLETT-</h1>
        <button className={repo ? 'secondary' : 'primary'} disabled={busy} onClick={() => request()}>
          <RefreshCw size={14} /> {repo ? 'Refresh GitHub' : 'Load from GitHub'}
        </button>
      </div>
      <p>Read-only · Public GitHub metadata · No authentication or local revision verification</p>
      {error && (
        <div className="notice" role="alert">
          {error}
        </div>
      )}
      {!repo ? (
        <div className="panel empty">
          <GitBranch size={24} />
          <h2>{busy ? 'Reading GitHub…' : 'GitHub disconnected'}</h2>
          <p>Load open pull requests and branches to inspect a commit. Your reports stay on this Mac.</p>
        </div>
      ) : (
        <div className="panel repository">
          <div>
            <div className="tabs">
              {[true, false].map((tab) => (
                <button
                  key={String(tab)}
                  aria-pressed={tab === pulls}
                  disabled={busy}
                  onClick={() => {
                    setPulls(tab)
                    setSelected(undefined)
                    setError('')
                    setRevision(undefined)
                  }}
                >
                  {tab ? 'Open PRs' : 'Branches'} {tab ? repo.pulls.length : repo.branches.length}
                  {(tab ? repo.pullsLimited : repo.branchesLimited) && '+'}
                </button>
              ))}
            </div>
            <div className="refs">
              {!items?.length && <p>No {pulls ? 'open pull requests' : 'branches'} found.</p>}
              {items?.map((item, i) => (
                <button
                  key={i}
                  disabled={busy}
                  aria-pressed={selected === item}
                  onClick={() => request(item)}
                >
                  {'number' in item ? <GitPullRequest size={16} /> : <GitBranch size={16} />}
                  <span>
                    {'number' in item ? (
                      <>
                        #{item.number} {item.draft && '· Draft '}
                        <bdi>{item.title}</bdi>
                      </>
                    ) : (
                      <bdi>{item.name}</bdi>
                    )}
                    <small>
                      <code>{item.sha.slice(0, 12)}</code>
                    </small>
                  </span>
                </button>
              ))}
              {(pulls ? repo.pullsLimited : repo.branchesLimited) && <p>Showing the first page only.</p>}
            </div>
          </div>
          {selected ? (
            <div className="revision">
              <h2>
                {'number' in selected ? (
                  <>
                    <bdi>{selected.branch}</bdi> → <bdi>{selected.base}</bdi>
                  </>
                ) : (
                  <bdi>{selected.name}</bdi>
                )}
              </h2>
              <p>
                Head · <code>{selected.sha}</code>
              </p>
              {'number' in selected && (
                <p>
                  Base · <code>{selected.baseSha}</code>
                </p>
              )}
              {busy && <p role="status">Reading files and checks…</p>}
              {revision && (
                <>
                  <CandidatePlan key={revision.sha} sha={revision.sha} entries={entries} />
                  <Details data={revision} isPull={'number' in selected} />
                </>
              )}
            </div>
          ) : (
            <div className="empty">
              <ShieldCheck size={22} />
              <h2>Inspect a revision</h2>
              <p>Choose a head to see changed files and CI results. No code will run.</p>
            </div>
          )}
        </div>
      )}
    </div>
  )
}
