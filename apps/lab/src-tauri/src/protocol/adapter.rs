//! Validate the nested Phase 1 report without flattening the exported artifact.
use super::{candidate_tag, hex_id, public, valid_candidate, FamilyApproval, Remote, Suite, Value};

// Journal order is the worker's fixture order, never JSON object iteration order.
const SETS: [(&str, usize); 9] = [
    ("heldout_ext", 30),
    ("heldout", 10),
    ("baseline", 10),
    ("train", 10),
    ("train_v2", 30),
    ("train_v3", 40),
    ("train_v4", 40),
    ("train_v5", 60),
    ("train_v6", 50),
];
const FAMILIES: [&str; 5] = ["memory", "planning", "reasoning", "robustness", "tools"];
const MOL: [&str; 2] = ["phase_1_adapter_mol_oracle", "phase_1_adapter_mol_router"];

fn valid_family_pin(baseline: &str, model: &FamilyApproval) -> bool {
    // Windows validates the local name before appending :latest to a bare name.
    // Keep comparisons and digest binding on the exact canonical tag.
    let tag = model.tag.as_str();
    let name = if tag.len() > 128 {
        tag.strip_suffix(":latest").filter(|s| !s.contains(':'))
    } else {
        tag.contains(':').then_some(tag)
    };
    name.is_some_and(|name| valid_candidate(baseline, Some(name), Some(&model.digest)))
}

pub(super) fn valid_approvals(
    baseline: &str,
    candidate: Option<&str>,
    digest: Option<&str>,
    models: &[FamilyApproval],
) -> bool {
    let candidate = candidate.map(candidate_tag);
    models.len() == FAMILIES.len()
        && models.iter().enumerate().all(|(i, model)| {
            model.family == FAMILIES[i]
                && valid_family_pin(baseline, model)
                && (candidate.as_ref() != Some(&model.tag) || digest == Some(&model.digest))
                && models[..i].iter().all(|other| model.tag != other.tag)
        })
}

pub(super) fn allowed(configuration: &str) -> bool {
    SETS.iter().any(|s| s.0 == configuration)
}

fn fields(value: &Value, keys: &[&str]) -> bool {
    value
        .as_object()
        .is_some_and(|map| map.len() == keys.len() && keys.iter().all(|key| map.contains_key(*key)))
}

// The original eight-set archive ends at train_v5. adapter_evidence also
// requires every task and its total to match the selected rows in both arms.
fn full_sets(suites: &Value) -> Option<&'static [(&'static str, usize)]> {
    let map = suites.as_object()?;
    let sets = match map.len() {
        8 => &SETS[..8],
        9 => &SETS[..],
        11 if MOL.iter().all(|&name| map.contains_key(name)) => &SETS[..],
        _ => return None,
    };
    sets.iter()
        .all(|&(key, _)| map.contains_key(key))
        .then_some(sets)
}

// "reasoning" can also name a numeric family delta, never free-form text.
fn public_mixture(child: &Value) -> bool {
    let deltas = &child["result"]["family_deltas"];
    if !fields(deltas, &FAMILIES) || !FAMILIES.iter().all(|&name| deltas[name].is_number()) {
        return false;
    }
    let mut rest = child.clone();
    rest["result"]
        .as_object_mut()
        .unwrap()
        .remove("family_deltas");
    public(&rest, true, 2, true)
}

pub(super) fn public_full(report: &Value) -> bool {
    report.as_object().is_some_and(|root| {
        root.iter().all(|(key, v)| match key.as_str() {
            "suites" => full_sets(v).is_some_and(|sets| {
                sets.iter()
                    .all(|&(name, _)| public(&v[name], true, 2, true))
                    && MOL
                        .iter()
                        .all(|&name| v.get(name).is_none_or(public_mixture))
            }),
            "family_summary" => {
                fields(v, &FAMILIES)
                    && FAMILIES
                        .iter()
                        .all(|&family| public(&v[family], true, 2, false))
            }
            "suite" | "complete" | "utc" | "scope" | "platform" | "baseline_model"
            | "candidate_model" | "checks" | "primary" | "passed" => public(v, true, 1, false),
            _ => false,
        })
    })
}

type Row<'a> = (&'a Value, &'a Value);

fn paired<'a>(report: &'a Value, name: &str) -> Option<Vec<Row<'a>>> {
    let path = if MOL.contains(&name) {
        serde_json::json!([
            "benchmarks/phase_1_adapter/fixtures_heldout_ext",
            "benchmarks/phase_1_adapter/fixtures_heldout"
        ])
    } else if name == "baseline" {
        Value::from("benchmarks/phase_1_adapter/fixtures")
    } else {
        Value::from(format!("benchmarks/phase_1_adapter/fixtures_{name}"))
    };
    let result = &report["result"];
    let traces = report["traces"].as_array()?;
    let pairs = result["per_fixture"].as_array()?;
    if traces.is_empty()
        || traces.len() != pairs.len()
        || result["n_fixtures"] != traces.len()
        || report["config"]["baseline_model"] != report["baseline_model"]
        || report["config"]["candidate_model"] != report["candidate_model"]
        || report["config"]["fixtures_dir"] != path
        || !result["passed"].is_boolean()
        || !result["delta"].is_number()
        || !result["p_value"].is_number()
    {
        return None;
    }
    Some(traces.iter().zip(pairs).collect())
}

fn child_schema(child: &Value, name: &str) -> bool {
    let mut result = vec![
        "passed",
        "score_baseline",
        "score_candidate",
        "delta",
        "p_value",
        "n_fixtures",
        "per_fixture",
    ];
    if MOL.contains(&name) {
        result.push("family_deltas");
        if name == MOL[1] {
            result.push("routing_accuracy");
        }
    }
    fields(
        child,
        &[
            "suite",
            "complete",
            "utc",
            "scope",
            "platform",
            "baseline_model",
            "candidate_model",
            "checks",
            "config",
            "execution_order",
            "result",
            "traces",
        ],
    ) && child["execution_order"] == "batched"
        && fields(
            &child["config"],
            &["baseline_model", "candidate_model", "fixtures_dir"],
        )
        && fields(&child["result"], &result)
}

fn rows(remote: &Remote) -> Option<Vec<Row<'_>>> {
    let report = &remote.report;
    let settings = &remote.run.settings;
    if settings.suite == Suite::Phase1Adapter {
        return paired(report, &settings.configuration);
    }
    let checks = &report["checks"];
    let template = &checks["model"]["template_sha256"];
    let primary = &report["primary"];
    let gate = &report["suites"]["heldout_ext"]["result"];
    if !fields(checks, &["version", "before", "model", "candidate_model"])
        || (settings.thinking() && report["suites"].get("train_v6").is_none())
        || settings.family_approvals.is_some() != report["suites"].get(MOL[0]).is_some()
        || !checks["version"].is_string()
        || !fields(&checks["before"], &["residency"])
        || checks["before"]["residency"] != "cold"
        || !template.as_str().is_some_and(|hash| hex_id(hash, 64))
        || checks["candidate_model"]["template_sha256"] != *template
        || !fields(primary, &["suite", "n", "delta", "p_value", "passed"])
        || primary["suite"] != "heldout_ext"
        || primary["n"] != gate["n_fixtures"]
        || primary["passed"] != report["passed"]
        || ["delta", "p_value", "passed"]
            .iter()
            .any(|&key| primary[key] != gate[key])
    {
        return None;
    }
    let mut rows = Vec::new();
    for &(name, size) in full_sets(&report["suites"])? {
        let child = &report["suites"][name];
        if !child_schema(child, name)
            || child["suite"] != "phase_1_adapter"
            || child["result"]["n_fixtures"] != size
            || [
                "complete",
                "checks",
                "utc",
                "scope",
                "platform",
                "baseline_model",
                "candidate_model",
            ]
            .iter()
            .any(|&key| child[key] != report[key])
        {
            return None;
        }
        rows.extend(paired(child, name)?);
    }
    valid_summary(&report["family_summary"], &rows).then_some(rows)
}

fn valid_summary(summary: &Value, rows: &[Row<'_>]) -> bool {
    FAMILIES.iter().all(|&family| {
        let counts = &summary[family];
        let (mut wins, mut losses, mut tied_correct, mut n) = (0, 0, 0, 0);
        for (_, pair) in rows.iter().filter(|(_, p)| p["family"] == family) {
            n += 1;
            match (pair["baseline"] == 1.0, pair["candidate"] == 1.0) {
                (false, true) => wins += 1,
                (true, false) => losses += 1,
                (true, true) => tied_correct += 1,
                _ => {}
            }
        }
        fields(
            counts,
            &["wins", "losses", "ties", "baseline_rate", "candidate_rate"],
        ) && n == rows.len() / FAMILIES.len()
            && counts["wins"] == wins
            && counts["losses"] == losses
            && counts["ties"] == n - wins - losses
            && counts["baseline_rate"] == (losses + tied_correct) as f64 / n as f64
            && counts["candidate_rate"] == (wins + tied_correct) as f64 / n as f64
    })
}

// A journal call points back to the report's paired row. A preflight is
// required exactly once per model load, including a router fallback to base.
pub(super) struct Call<'a> {
    pub row: Row<'a>,
    pub candidate: bool,
    pub preflight: Option<&'a Value>,
    pub mol_suite: Option<&'static str>,
}

pub(super) fn calls(remote: &Remote, batched: bool) -> Option<Vec<Call<'_>>> {
    let rows = rows(remote)?;
    let n = rows.len();
    let settings = &remote.run.settings;
    let checks = &remote.report["checks"];
    let switching = settings.candidate_model.is_some();
    let mut calls = Vec::with_capacity(2 * n);
    for i in 0..2 * n {
        let (index, candidate) = if batched {
            (i % n, i >= n)
        } else {
            (i / 2, i % 2 != 0)
        };
        let preflight = if batched { index == 0 } else { switching };
        let model = if candidate && switching {
            "candidate_model"
        } else {
            "model"
        };
        calls.push(Call {
            row: rows[index],
            candidate,
            preflight: preflight.then_some(&checks[model]),
            mol_suite: None,
        });
    }
    if let Some(approvals) = &settings.family_approvals {
        // The first two ordinary sets (extended, original) supply the baseline.
        let heldout = rows.get(..SETS[0].1 + SETS[1].1)?;
        mixture_calls(&mut calls, &remote.report, approvals, heldout)?;
    }
    Some(calls)
}

fn mixture_calls<'a>(
    calls: &mut Vec<Call<'a>>,
    report: &'a Value,
    approvals: &[FamilyApproval],
    heldout: &[Row<'a>],
) -> Option<()> {
    let suites = &report["suites"];
    let checks = &suites[MOL[0]]["checks"];
    let models = checks["family_models"].as_array()?;
    let base = &checks["model"];
    if !fields(checks, &["model", "before", "version", "family_models"])
        || ["model", "before", "version"]
            .iter()
            .any(|&k| checks[k] != report["checks"][k])
        || models.len() != approvals.len()
        || models.iter().zip(approvals).any(|(model, pin)| {
            model["family"] != pin.family
                || model["tag"] != pin.tag
                || model["digest"] != pin.digest
                || [
                    "template_sha256",
                    "context",
                    "advertised_context",
                    "quantization",
                    "thinking",
                ]
                .iter()
                .any(|&k| model[k] != base[k])
        })
    {
        return None;
    }
    let mut groups: [_; FAMILIES.len() + 1] = std::array::from_fn(|_| Vec::new());
    for name in MOL {
        let child = &suites[name];
        let rows = paired(child, name)?;
        if !child_schema(child, name)
            || child["suite"] != name
            || child["checks"] != *checks
            || child["candidate_model"] != "mixture"
            || ["utc", "complete", "scope", "platform", "baseline_model"]
                .iter()
                .any(|&k| child[k] != report[k])
            || rows.len() != heldout.len()
        {
            return None;
        }
        let mut correct = 0;
        let mut changes = [(0.0, 0); FAMILIES.len()];
        for (&(trace, pair), &(original, _)) in rows.iter().zip(heldout) {
            let family = FAMILIES.iter().position(|&f| trace["family"] == f)?;
            let predicted = trace["routing_predicted"].as_str()?;
            let index = FAMILIES
                .iter()
                .chain([&"base"])
                .position(|&f| predicted == f)?;
            let matched = index == family;
            if (name == MOL[0] && !matched)
                || trace["routing_correct"] != matched
                || trace["candidate_model"] != models.get(index).unwrap_or(base)["tag"]
                || ["id", "family", "baseline_score", "baseline_latency_ms"]
                    .iter()
                    .any(|&k| trace[k] != original[k])
                || trace.get("baseline_error") != original.get("baseline_error")
                || pair["baseline"] != original["baseline_score"]
            {
                return None;
            }
            correct += usize::from(matched);
            changes[family].0 += pair["candidate"].as_f64()? - pair["baseline"].as_f64()?;
            changes[family].1 += 1;
            let group = &mut groups[index];
            group.push(Call {
                row: (trace, pair),
                candidate: true,
                preflight: group
                    .is_empty()
                    .then_some(models.get(index).unwrap_or(base)),
                mol_suite: Some(name),
            });
        }
        let result = &child["result"];
        if (name == MOL[1] && result["routing_accuracy"] != correct as f64 / rows.len() as f64)
            || FAMILIES.iter().zip(changes).any(|(&family, (diff, n))| {
                n != rows.len() / FAMILIES.len()
                    || result["family_deltas"][family] != diff / n as f64
            })
        {
            return None;
        }
    }
    calls.extend(groups.into_iter().flatten());
    Some(())
}
