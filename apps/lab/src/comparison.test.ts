import { describe, expect, it } from 'vitest'
import baseline from '../fixtures/baseline-v11.json'
import historical from '../fixtures/qualification.json'
import { compare, unnecessaryCalls, type Comparison } from './comparison'
import type { Observation } from './agent'
import type { Arm, Report, Task } from './report'

// Isolate the comparison layer after native projection. Changes to individual
// observations deliberately leave summaries stale to detect accidental reuse.
const copy = () => structuredClone(baseline as Report)
const legacy = historical as Report
const row = (report: Report, arm: Arm, task: Task) =>
  report.rows.find((r) => r.arm === arm && r.task === task)!
const measure = (result: Comparison, id: string) => result.metrics.find((m) => m.id === id)!
const turn = (result: Comparison, key: string) => result.tasks.find((r) => r.key === key)!

describe('matched evidence', () => {
  it('counts actual unnecessary invocations only with full and consistent dispatch evidence', () => {
    const a = copy()
    const result = compare(a, a, 'full')
    function trace(extra: boolean) {
      const events: Observation[] = []
      for (const r of a.rows.filter((row) => row.arm === 'full')) {
        const data = { arm: r.arm, repeat: r.repeat, task: r.task, scored: true }
        const unnecessary = extra && r.task === 'instruction' ? 1 : 0
        const count = r.verified_calls.length + unnecessary
        for (let i = 0; i < count; i++)
          events.push({ kind: 'tool_executed', data, seq: events.length + 1, utc: r.utc })
        events.push({
          kind: 'task_completed',
          seq: events.length + 1,
          utc: r.utc,
          data: {
            ...data,
            status: r.status,
            elapsed_ns: r.elapsed_ns,
            tool_calls: count,
            unnecessary_calls: unnecessary,
          },
        })
      }
      return events
    }
    const before = trace(false)
    const after = trace(true)
    expect(unnecessaryCalls(result, before, after)).toMatchObject({
      baseline: { hits: 0, n: 3 },
      candidate: { hits: 1, n: 4 },
      paired: 7,
      delta: 25,
    })
    expect(unnecessaryCalls(result, undefined, after).delta).toBeNull()
    expect(unnecessaryCalls(result, before, after.slice(1)).candidate.value).toBeNull()
    expect(
      unnecessaryCalls(
        result,
        before,
        after.filter((e) => e.kind !== 'tool_executed'),
      ).delta,
    ).toBeNull()
  })

  it('keeps eligible denominators, human review and unchanged checks distinct', () => {
    const a = copy()
    const b = copy()
    const result = compare(a, b)
    expect(result.comparable).toBe(true)
    expect(result.notes.join(' ')).toMatch(/fingerprint unavailable/)
    expect(result.tasks.filter((r) => r.verdict === 'unchanged')).toHaveLength(35)
    expect(result.tasks.filter((r) => r.verdict === 'inconclusive')).toHaveLength(14)
    expect(measure(result, 'runtime').baseline).toEqual({ value: 100, hits: 49, n: 49 })
    expect(measure(result, 'answer_correct').baseline).toEqual({ value: 100, hits: 13, n: 13 })
    expect(measure(result, 'recall').paired).toBe(2)
    expect(measure(result, 'review').candidate.value).toBe(14)
    expect(measure(result, 'review_text').candidate.value).toBe(14)
    expect(measure(result, 'misses').candidate.value).toBe(0)
    expect(a).toEqual(baseline)
    expect(b).toEqual(baseline)
  })

  it('separates a finished run with runtime failures from successful turns with failed checks', () => {
    const a = copy()
    const b = copy()
    row(b, 'full', 'multistep').status = 'failed'
    row(b, 'full', 'product').answer_correct = false
    Object.assign(row(b, 'prime', 'abstention'), { abstention: false, unsupported_answer: true })
    const result = compare(a, b)
    expect(result.comparable).toBe(true)
    expect(measure(result, 'runtime').candidate).toMatchObject({ hits: 48, n: 49 })
    expect(measure(result, 'answer_correct')).toMatchObject({ paired: 12, candidate: { hits: 11, n: 12 } })
    expect(measure(result, 'answer_correct').delta).toBeCloseTo(-100 / 12)
    expect(measure(result, 'misses').delta).toBe(2)
    expect(measure(result, 'p50').paired).toBe(48)
    expect(turn(result, 'full/multistep/1').reason).toMatch(/Runtime failed/)
    expect(turn(result, 'full/product/1').verdict).toBe('regressed')
    expect(turn(result, 'prime/abstention/1').verdict).toBe('regressed')
    const reverse = compare(b, a)
    expect(reverse.tasks.filter((t) => t.verdict === 'improved')).toHaveLength(3)
    expect(measure(reverse, 'misses').delta).toBe(-2)
    expect(turn(compare(b, b), 'full/multistep/1').verdict).toBe('inconclusive')
  })

  it('leaves conflicting, missing and withheld evidence inconclusive', () => {
    const a = copy()
    const b = copy()
    row(a, 'full', 'product').answer_correct = false
    row(b, 'full', 'product').tool_selection = false
    delete row(b, 'bare', 'product').answer_correct
    delete row(b, 'bare', 'conversation').review_text
    for (const report of [a, b]) {
      delete row(report, 'prime', 'instruction').instruction_following
      row(report, 'prime', 'instruction').tool_selection = false
    }
    const result = compare(a, b)
    expect(result.notes.join(' ')).toContain('different recorded checks')
    for (const key of ['full/product/1', 'bare/product/1', 'bare/conversation/1', 'prime/instruction/1']) {
      expect(turn(result, key).verdict).toBe('inconclusive')
    }
    expect(measure(result, 'answer_correct').paired).toBe(12)
    expect(measure(result, 'review_text').delta).toBe(-1)
    expect(measure(result, 'review').delta).toBe(0)
    expect(measure(compare(a, b, 'bare'), 'answer_correct').delta).toBeNull()
  })

  it('shows unnecessary proposals without rewarding extra calls or inventing legacy diagnostics', () => {
    const b = copy()
    const instruction = row(b, 'prime', 'instruction')
    instruction.tool_selection = false
    instruction.diagnostics!.proposals.push({ name: 'calculate', model_round: 1, parser_validation: true })
    const result = compare(copy(), b)
    expect(measure(result, 'precision')).toMatchObject({
      baseline: { n: 12, hits: 12 },
      candidate: { n: 13, hits: 12 },
      paired: 12,
      delta: 0,
    })
    expect(measure(result, 'restraint').delta).toBeCloseTo(-100 / 30)
    const original = compare(legacy, legacy)
    expect(original.comparable).toBe(true)
    expect(measure(original, 'precision').baseline.value).toBeNull()
    expect(measure(original, 'source_grounded').delta).toBeNull()
  })

  it('calculates independent token, context and resource deltas over exactly matched samples', () => {
    const a = copy()
    const b = copy()
    row(b, 'full', 'multistep').rounds[0].input_tokens = null
    row(b, 'full', 'product').rounds[0].input_tokens = 0
    for (const r of b.rows) {
      r.after.gpu.utilization_pct = null
      r.max_context_fraction = null
      r.before.gpu.free_mib -= 120
      r.after.system.available_bytes -= 2 ** 20
    }
    const result = compare(a, b)
    expect(measure(result, 'input')).toMatchObject({ baseline: { n: 49 }, candidate: { n: 48 }, paired: 48 })
    expect(measure(result, 'input').delta).toBeCloseTo(-100 / 48)
    expect(measure(result, 'output')).toMatchObject({ paired: 49, delta: 0 })
    expect(measure(result, 'gpu')).toMatchObject({ candidate: { n: 0, value: null }, paired: 0, delta: null })
    expect(measure(result, 'context').delta).toBeNull()
    expect(measure(result, 'vram').delta).toBe(120)
    expect(measure(result, 'ram').delta).toBe(-1)
  })

  it('uses median and nearest rank on successful turns with enough observations for the tail', () => {
    const a = copy()
    const b = copy()
    a.rows.forEach((r, i) => {
      r.elapsed_ns = (i + 1) * 1e6
    })
    b.rows.forEach((r, i) => {
      r.elapsed_ns = (i + 1) * 2e6
    })
    const result = compare(a, b)
    expect(measure(result, 'p50')).toMatchObject({ matchedBaseline: 25, matchedCandidate: 50, delta: 25 })
    expect(measure(result, 'p95').delta).toBe(47)
    expect(measure(compare(a, b, 'full'), 'p95')).toMatchObject({ paired: 7, delta: null })
  })

  it('keeps repeated observations distinct across arms and trials', () => {
    const a = copy()
    a.rows.push(...a.rows.map((r) => ({ ...r, repeat: 2 })))
    a.repeats = 2
    a.scheduled = 98
    a.interruption.push({ ...a.interruption[0], repeat: 2 })
    const b = structuredClone(a)
    b.rows.find((r) => r.arm === 'full' && r.task === 'product' && r.repeat === 2)!.answer_correct = false
    const result = compare(a, b)
    expect(result.tasks).toHaveLength(98)
    expect(turn(result, 'full/product/1').verdict).toBe('unchanged')
    expect(turn(result, 'full/product/2').verdict).toBe('regressed')
    expect(measure(result, 'answer_correct').paired).toBe(26)
  })
})

describe('comparability gates', () => {
  const changes: [string, (report: Report) => void][] = [
    [
      'interruption',
      (r) => {
        r.interruption[0].after.provider.context_length *= 2
      },
    ],
    [
      'interruption',
      (r) => {
        r.interruption[0].cancelled = false
      },
    ],
    [
      'Warmup',
      (r) => {
        r.checks.warmup!.rounds = []
      },
    ],
    [
      'Incomplete',
      (r) => {
        r.complete = false
      },
    ],
    [
      'Suite',
      (r) => {
        r.suite = 'heldout'
      },
    ],
    [
      'Prompt hash',
      (r) => {
        r.prompts_sha256 = 'a'.repeat(64)
      },
    ],
    [
      'Trial scope',
      (r) => {
        r.scope = 'live'
      },
    ],
    [
      'Seed',
      (r) => {
        r.seed++
      },
    ],
    [
      'Repeat count',
      (r) => {
        r.repeats++
      },
    ],
    [
      'Platform',
      (r) => {
        r.platform = 'win32'
      },
    ],
    [
      'Driver',
      (r) => {
        r.checks.gpu_before!.driver = 'changed'
      },
    ],
    [
      'Server version',
      (r) => {
        delete r.checks.version
      },
    ],
    [
      'Configured context',
      (r) => {
        r.checks.model!.context *= 2
      },
    ],
    [
      'Model digest',
      (r) => {
        r.checks.model!.digest = 'b'.repeat(64)
      },
    ],
    [
      'Template fingerprint',
      (r) => {
        r.checks.model!.template_sha256 = 'b'.repeat(64)
      },
    ],
    [
      'Task budget',
      (r) => {
        r.rows[0].budget.max_steps++
      },
    ],
    [
      'placement',
      (r) => {
        r.rows[0].after.provider.placement = 'mixed'
      },
    ],
    [
      'final runtime',
      (r) => {
        r.rows[0].status = 'running'
      },
    ],
  ]
  it.each(changes)('withholds verdicts and deltas for a %s mismatch across the whole run', (label, edit) => {
    const b = copy()
    edit(b)
    const result = compare(copy(), b, 'full')
    expect(result.comparable).toBe(false)
    expect(result.warnings.join(' ')).toContain(label)
    expect(result.tasks.every((t) => t.verdict === 'inconclusive')).toBe(true)
    expect(result.metrics.every((m) => m.delta === null)).toBe(true)
    expect(measure(result, 'runtime').baseline.n).toBe(7)
  })

  it('recognizes unsupported scoring generations, identical unknown prompts and external blockers', () => {
    const current = copy()
    expect(compare(legacy, current).warnings.join(' ')).toContain('Scoring contract')
    const blocked = compare(current, current, undefined, ['Run did not complete.'])
    expect(measure(blocked, 'p50').delta).toBeNull()
    current.prompts_sha256 = 'd'.repeat(64)
    expect(compare(current, current).warnings.join(' ')).toContain('Unrecognized prompt set')
  })

  it('aligns by coordinate despite order or membership changes and keeps both sides visible', () => {
    const a = copy()
    const b = copy()
    b.rows.reverse()
    const shuffled = compare(a, b)
    expect(shuffled.warnings.join(' ')).toContain('order')
    expect(shuffled.tasks.every((t) => t.baseline?.task === t.candidate?.task)).toBe(true)
    b.rows.pop()
    a.rows.pop()
    const partial = compare(a, b)
    expect(partial.warnings.join(' ')).toContain('Task IDs')
    expect(partial.tasks).toHaveLength(49)
    expect(partial.tasks.filter((t) => !t.candidate)).toHaveLength(1)
    expect(partial.tasks.filter((t) => !t.baseline)).toHaveLength(1)
  })
})
