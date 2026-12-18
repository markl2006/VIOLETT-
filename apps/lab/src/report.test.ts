import { describe, expect, it } from 'vitest'
import fixture from '../fixtures/qualification.json'
import baseline from '../fixtures/baseline-v11.json'
import {
  baselineTasks,
  conversationThreads,
  heldoutTasks,
  median,
  outcome,
  taskCondition,
  tokens,
  type Arm,
  type Report,
  type Row,
  type Task,
} from './report'

const report = fixture as Report
const current = baseline as Report

function attempt(arm: Arm, task: Task, source = report) {
  const row = source.rows.find((item) => item.arm === arm && item.task === task)
  if (!row) throw new Error(`Missing fixture row for ${arm}/${task}`)
  return row
}

describe('qualification scores', () => {
  it('keeps both conversational turns for human review across all seven arms', () => {
    expect(report.scope).toBe('injected')
    expect(report.rows).toHaveLength(49)
    expect(report.rows.filter((row) => outcome(row) === 'review')).toHaveLength(14)
    expect(report.rows.filter((row) => outcome(row) === 'pass')).toHaveLength(35)
    expect(outcome({ ...attempt('full', 'conversation'), tool_selection: false })).toBe('miss')
  })

  it('distinguishes a runtime failure, an incorrect answer, and a tool failure', () => {
    const product = attempt('prime', 'product')
    expect(outcome({ ...product, status: 'failed', error: 'output_limit' })).toBe('failed')
    expect(outcome({ ...product, answer_correct: false })).toBe('miss')
    expect(outcome({ ...product, tool_selection: false })).toBe('miss')
    expect(outcome({ ...product, answer_correct: undefined })).toBe('unscored')
    expect(outcome({ ...product, tool_selection: undefined })).toBe('unscored')
    expect(outcome(attempt('bare', 'product'))).toBe('pass')
  })

  it('separates an unsupported claim from a missed abstention and a superseded fact', () => {
    const miss = { ...attempt('full', 'abstention'), abstention: false }
    expect(outcome(miss)).toBe('miss')
    expect(outcome({ ...miss, unsupported_answer: true })).toBe('unsupported')
    expect(outcome({ ...attempt('memory', 'recall'), incorrect_claim: true })).toBe('miss')
  })

  it('describes abstention only for configurations without evidence', () => {
    expect(taskCondition(attempt('bare', 'multistep'))).toMatch(/abstain/i)
    expect(taskCondition(attempt('prime', 'multistep'))).toMatch(/calculation/i)
    expect(taskCondition(attempt('adaptive', 'recall'))).toMatch(/abstain/i)
    expect(taskCondition(attempt('memory', 'recall'))).toMatch(/source/i)
  })
})

describe('V1.1 qualifications', () => {
  it('keeps source grounding independent of strict scores and tolerates its absence in legacy reports', () => {
    expect(current.rows.filter((r) => r.arm === 'full').map((r) => r.task)).toEqual(baselineTasks)
    expect(current.by_task?.full.multistep?.tools?.verified).toBe(2)
    expect(current.summary.full.scores.source_grounded).toEqual({ true: 2, scored: 2 })
    expect(report.summary.full.scores.source_grounded).toBeUndefined()
    const row = attempt('full', 'multistep', current)
    expect(outcome(row)).toBe('pass')
    expect(outcome({ ...row, answer_correct: false, multistep: false })).toBe('miss')
    expect(outcome({ ...row, source_grounded: false })).toBe('miss')
    expect(outcome({ ...row, source_grounded: undefined })).toBe('unscored')
    expect(outcome(attempt('full', 'multistep'))).toBe('pass')
  })

  it('groups five held-out conversation turns into two separate human reviews', () => {
    const turns = heldoutTasks.slice(0, 5)
    expect(conversationThreads.slice(1)).toEqual([turns.slice(0, 3), turns.slice(3)])
    for (const task of turns) {
      const row = { ...attempt('prime', 'conversation', current), task }
      expect(outcome(row)).toBe('review')
      expect(outcome({ ...row, review_text: undefined })).toBe('unscored')
      expect(outcome({ ...row, tool_selection: false })).toBe('miss')
    }
  })

  it('checks only tool choice on the host board task and abstention on the bare control', () => {
    const row: Row = { ...attempt('prime', 'conversation', current), task: 'board', review_text: undefined }
    expect(outcome(row)).toBe('pass')
    expect(taskCondition(row)).toMatch(/only tool selection/i)
    expect(outcome({ ...row, tool_selection: undefined })).toBe('unscored')
    const bare: Row = { ...row, arm: 'bare', tool_selection: undefined }
    expect(outcome(bare)).toBe('unscored')
    expect(outcome({ ...bare, abstention: true })).toBe('pass')
    expect(outcome({ ...bare, abstention: false })).toBe('miss')
  })

  it('distinguishes held-out evidence checks from abstention controls', () => {
    const venue: Row = { ...attempt('memory', 'recall', current), task: 'venue' }
    const change: Row = { ...attempt('full', 'multistep', current), task: 'decrease' }
    for (const row of [venue, change]) {
      expect(outcome(row)).toBe('pass')
      expect(outcome({ ...row, source_grounded: false })).toBe('miss')
      expect(taskCondition(row)).not.toMatch(/abstain/i)
    }
    for (const task of ['venue', 'unconfirmed', 'decrease'] as const) {
      const row = { ...attempt('bare', 'abstention', current), task }
      expect(taskCondition(row)).toMatch(/abstain/i)
      expect(outcome(row)).toBe('pass')
      expect(outcome({ ...row, unsupported_answer: true })).toBe('unsupported')
    }
  })
})

describe('measurement coverage', () => {
  it('preserves zero and omits missing samples without reordering the timeline', () => {
    const samples = [10, null, 2, 0, undefined]
    expect(median(samples)).toBe(2)
    expect(median([0, null, 3])).toBe(1.5)
    expect(samples).toEqual([10, null, 2, 0, undefined])
    expect(median([null])).toBeNull()
    expect(median([])).toBeNull()
  })

  it('requires one complete count per attempted round, independently for each direction', () => {
    const row = attempt('full', 'multistep')
    expect(tokens(row, 'input_tokens')).toBe(300)
    expect(tokens(row, 'output_tokens')).toBe(12)
    const rounds = row.rounds.map((round, index) => (index ? round : { ...round, input_tokens: null }))
    expect(tokens({ ...row, rounds }, 'input_tokens')).toBeNull()
    expect(tokens({ ...row, rounds }, 'output_tokens')).toBe(12)
    expect(tokens({ ...row, rounds: rounds.slice(1) }, 'output_tokens')).toBeNull()
    expect(tokens({ ...row, rounds: [], input_bounds: [] }, 'input_tokens')).toBeNull()
  })
})
