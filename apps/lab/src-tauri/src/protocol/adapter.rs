//! Validate the nested Phase 1 report without flattening the exported artifact.
use super::{hex_id, public, Remote, Suite, Value};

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
        _ => return None,
    };
    sets.iter()
        .all(|&(key, _)| map.contains_key(key))
        .then_some(sets)
}

// The restricted keys "result" and "reasoning" are allowed only as the
// standalone gate object and a family of numeric counts, respectively.
pub(super) fn public_full(report: &Value) -> bool {
    report.as_object().is_some_and(|root| {
        root.iter().all(|(key, v)| match key.as_str() {
            "suites" => full_sets(v).is_some_and(|sets| {
                sets.iter()
                    .all(|&(name, _)| public(&v[name], true, 2, true))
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
    let path = if name == "baseline" {
        "benchmarks/phase_1_adapter/fixtures".to_owned()
    } else {
        format!("benchmarks/phase_1_adapter/fixtures_{name}")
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

pub(super) fn rows(remote: &Remote) -> Option<Vec<Row<'_>>> {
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
        if !fields(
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
        ) || child["suite"] != "phase_1_adapter"
            || child["execution_order"] != "batched"
            || !fields(
                &child["config"],
                &["baseline_model", "candidate_model", "fixtures_dir"],
            )
            || !fields(
                &child["result"],
                &[
                    "passed",
                    "score_baseline",
                    "score_candidate",
                    "delta",
                    "p_value",
                    "n_fixtures",
                    "per_fixture",
                ],
            )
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
