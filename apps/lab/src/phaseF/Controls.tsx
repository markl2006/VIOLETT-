import { Select } from '../shared'
import {
  ablations, budgets, capabilities, depths, levels, modes, panels, presets, repetitions, type Profile,
} from './profile'

export function PhaseFControls({ profile, change }: { profile: Profile; change: (next: Profile) => void }) {
  function control(key: keyof Profile, label: string, options: Record<string, string>) {
    return (
      <div className="field">
        {label}
        <Select
          label={label}
          value={profile[key]}
          onChange={(value) => {
            if (Object.hasOwn(options, value))
              change({ ...profile, [key]: typeof profile[key] === 'number' ? Number(value) : value })
          }}
        >
          {Object.entries(options).map(([value, name]) => (
            <option key={value} value={value}>{name}</option>
          ))}
        </Select>
      </div>
    )
  }
  return (
    <>
      {control('preset', 'Development preset', presets)}
      {profile.preset === 'capability' && control('family', 'Capability', capabilities)}
      {control('level', 'Difficulty', levels)}
      {profile.preset === 'ablation'
        ? control('ablation', 'Compare Full without', ablations)
        : control('comparison', 'Configurations', panels)}
      {control('mode', 'Experimental mode', modes)}
      {control('budget', 'Inference budget', budgets)}
      {control('repeats', 'Repetitions', repetitions)}
      {control('detail', 'Diagnostic depth', depths)}
    </>
  )
}

export function PhaseFDescription({ profile, ready }: { profile: Profile; ready: boolean }) {
  return (
    <>
      Phase F · Development only · Seed 313.{' '}
      {profile.preset === 'quick' && 'First eligible task per capability. '}
      {profile.preset === 'regression' && 'Retests tools, planning, continuity, metacognition, robustness and memory. '}
      {profile.preset === 'ablation'
        ? 'Compare PRIME Full with the same configuration minus one module. '
        : profile.comparison === 'all'
          ? 'Includes the Bare Qwen repeat control where eligible. '
          : 'This panel excludes the A/A control. '}
      Per trial · {profile.budget === 'compact' ? '4 calls, 1,024' : '6 calls, 2,048'} output tokens,
      120 seconds{profile.mode === 'equal_budget' ? ', 8,192 input + output tokens' : ''} maximum.{' '}
      Each call also has a conservative UTF-8 byte ceiling equal to its generation cap.{' '}
      {profile.preset !== 'quick' && 'Large workloads may occupy the GPU for hours. '}
      {profile.preset === 'full' && profile.level === 0 && profile.comparison === 'all' &&
        profile.repeats === 2 && 'Hard limit of 1,600 trials. '}
      {profile.detail === 'summary' && 'Individual operation traces will be omitted. '}
      {!ready && 'Pass a diagnostic for this revision and approved model first.'}
    </>
  )
}
