export const levels = {
  0: 'All levels',
  1: '1 · Fundamental',
  2: '2 · Intermediate',
  3: '3 · Advanced',
  4: '4 · Stress',
}
export const presets = {
  quick: 'Quick Check',
  capability: 'Capability Test',
  full: 'Full Development Pilot',
  ablation: 'Cognitive Ablation',
  regression: 'Regression Test',
}
export const capabilities = {
  reasoning: 'Reasoning',
  engineering: 'Engineering',
  memory: 'Memory',
  tools: 'Tools',
  planning: 'Planning',
  metacognition: 'Metacognition',
  longitudinal: 'Longitudinal',
  robustness: 'Robustness',
}
export const panels = {
  all: 'All applicable configurations',
  strong: 'Tools, Verification and Full',
  core: 'Core and Full',
}
export const ablations = {
  memory: 'Memory retrieval',
  metacognition: 'Metacognition',
  planning: 'Advanced planning',
  verification: 'Verification',
  adaptive: 'Adaptive effort',
  context: 'Context prioritization',
  recovery: 'Recovery',
  tools: 'Tool orchestration',
}
export const modes = { practical: 'Practical', equal_budget: 'Equal budget' }
export const budgets = { standard: 'Standard', compact: 'Compact' }
export const depths = { trace: 'Operation traces', summary: 'Summary' }
export const repetitions = { 1: 'Once', 2: 'Twice' }

export type Profile = {
  preset: keyof typeof presets
  family: keyof typeof capabilities
  level: keyof typeof levels
  comparison: keyof typeof panels
  ablation: keyof typeof ablations
  mode: keyof typeof modes
  budget: keyof typeof budgets
  detail: keyof typeof depths
  repeats: keyof typeof repetitions
}
export const defaultProfile: Profile = {
  preset: 'quick',
  family: 'planning',
  level: 0,
  comparison: 'all',
  ablation: 'planning',
  mode: 'practical',
  budget: 'standard',
  detail: 'trace',
  repeats: 1,
}
export type ProfileSlug = `${Profile['preset']}:${string}`
export function encodeProfile(p: Profile): ProfileSlug {
  const family = p.preset === 'capability' ? p.family : 'all'
  const panel = p.preset === 'ablation' ? p.ablation : p.comparison
  return `${p.preset}:${family}:${p.level}:${panel}:${p.mode}:${p.budget}:${p.detail}`
}

export function armName(arm: string) {
  const names: Record<string, string> = {
    A: 'Bare Qwen', A2: 'Bare repeat', B: 'Prompted Qwen', C: 'Qwen + tools',
    D: 'Qwen + verification', E: 'PRIME Core', F: 'PRIME Full',
  }
  if (Object.hasOwn(names, arm)) return names[arm]
  const part = arm.replace(/^without_/, '')
  return arm.startsWith('without_') && Object.hasOwn(ablations, part)
    ? 'Full without ' + ablations[part as Profile['ablation']].toLowerCase()
    : arm
}

export function familyName(key: string) {
  return Object.hasOwn(capabilities, key) ? capabilities[key as Profile['family']] : key
}
