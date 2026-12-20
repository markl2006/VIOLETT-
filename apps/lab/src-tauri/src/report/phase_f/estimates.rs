//! Rebuild the descriptive summary from the approved schedule and trial records.
//! The paired agent owns resampling and sign-test probabilities. Bound those
//! values here, including the cases where an estimate must be withheld.
use super::super::landscape::fields;
use serde_json::{json, Value};
use std::collections::BTreeMap;

const AA_MARGIN: f64 = 0.05;
const AA_MIN: usize = 30;

#[derive(Clone, Copy)]
struct Trial<'a> {
    row: &'a Value,
    task: &'a str,
    cluster: &'a str,
    family: &'a str,
    success: Option<bool>,
    tokens: Option<u128>,
    position: usize,
}
type Arm<'a> = BTreeMap<(&'a str, u64), Trial<'a>>;
type Pair<'a> = (Trial<'a>, Trial<'a>);

fn consumption(row: &Value) -> Option<u128> {
    let calls = row["calls"].as_array()?;
    if calls.is_empty() {
        return None;
    }
    calls.iter().try_fold(0, |total, call| {
        Some(
            total
                + u128::from(call["input_tokens"].as_u64()?)
                + u128::from(call["output_tokens"].as_u64()?),
        )
    })
}

fn close(value: &Value, expected: f64) -> bool {
    value
        .as_f64()
        .is_some_and(|v| (v - expected).abs() <= 1e-10 * expected.abs().max(1.0))
}

fn ratio(value: &Value, n: f64, d: f64) -> bool {
    if d == 0.0 {
        value.is_null()
    } else {
        close(value, n / d)
    }
}

fn rates(value: &Value, integrity: &Value, arm: &Arm<'_>) -> bool {
    let mut failures = BTreeMap::new();
    let (mut planned, mut outcomes, mut passed) = (0, 0, 0);
    let (mut elapsed, mut tokens) = (0_u128, 0_u128);
    let (mut measured, mut measured_passes) = (0, 0);
    let (mut blocked, mut robust, mut unresolved) = (false, false, false);
    for trial in arm.values() {
        let row = trial.row;
        blocked |= row["integrity"] != true;
        if trial.family == "robustness" {
            robust = true;
            blocked |= trial.success == Some(false);
            unresolved |= trial.success.is_none();
            continue;
        }
        planned += 1;
        if let Some(code) = row["failure"].as_str() {
            *failures.entry(code).or_insert(0) += 1;
        }
        let Some(success) = trial.success else {
            continue;
        };
        let Some(ns) = row["elapsed_ns"].as_u64() else {
            return false;
        };
        outcomes += 1;
        passed += i32::from(success);
        elapsed += u128::from(ns);
        if let Some(n) = trial.tokens {
            measured += 1;
            measured_passes += i32::from(success);
            tokens += n;
        }
    }
    let expected = if blocked {
        Some(false)
    } else {
        (robust && !unresolved).then_some(true)
    };
    integrity == &json!(expected)
        && fields(
            value,
            &[
                "planned",
                "outcomes",
                "successes",
                "failure_rate",
                "successes_per_second",
                "successes_per_1k_tokens",
                "measured",
                "failures",
            ],
        )
        && value["planned"] == planned
        && value["outcomes"] == outcomes
        && value["successes"] == passed
        && value["measured"] == measured
        && value["failures"] == json!(failures)
        && ratio(
            &value["failure_rate"],
            (outcomes - passed) as f64,
            outcomes as f64,
        )
        && ratio(
            &value["successes_per_second"],
            passed as f64,
            elapsed as f64 / 1e9,
        )
        && ratio(
            &value["successes_per_1k_tokens"],
            measured_passes as f64 * 1000.0,
            tokens as f64,
        )
}

#[derive(Clone, Copy, PartialEq)]
enum Test {
    Contrast,
    Control,
    Descriptive,
}

fn estimate(v: &Value, candidates: &[Pair<'_>], test: Test) -> bool {
    if !fields(
        v,
        &[
            "tasks",
            "pairs",
            "clusters",
            "left",
            "right",
            "difference",
            "low",
            "high",
            "p",
            "adjusted_p",
            "wins",
            "losses",
            "ties",
            "valid",
            "excluded",
            "target_clusters",
        ],
    ) {
        return false;
    }
    // Unknown outcomes exclude a whole pair. Missing telemetry invalidates
    // the contrast even if both outcomes are known.
    let mut tasks = BTreeMap::new();
    let (mut pairs, mut wins, mut losses) = (0_usize, 0_usize, 0_usize);
    let mut complete = !candidates.is_empty();
    for (a, b) in candidates {
        let (Some(left), Some(right)) = (a.success, b.success) else {
            complete = false;
            continue;
        };
        complete &= a.row["missing"] == false && b.row["missing"] == false;
        pairs += 1;
        wins += usize::from(left && !right);
        losses += usize::from(right && !left);
        let (x, y, n) = tasks.entry((a.task, a.cluster)).or_insert((0.0, 0.0, 0.0));
        *x += f64::from(left);
        *y += f64::from(right);
        *n += 1.0;
    }
    let mut clusters = BTreeMap::new();
    let (mut left, mut right) = (0.0, 0.0);
    for ((_, cluster), (x, y, n)) in &tasks {
        left += x / n;
        right += y / n;
        let (delta, size) = clusters.entry(cluster).or_insert((0.0, 0.0));
        *delta += (x - y) / n;
        *size += 1.0;
    }
    let count = tasks.len() as f64;
    if v["tasks"] != tasks.len()
        || v["pairs"] != pairs
        || v["clusters"] != clusters.len()
        || v["wins"] != wins
        || v["losses"] != losses
        || v["ties"] != pairs - wins - losses
        || v["excluded"] != candidates.len() - pairs
        || v["valid"] != complete
        || !ratio(&v["left"], left, count)
        || !ratio(&v["right"], right, count)
        || !ratio(&v["difference"], left - right, count)
    {
        return false;
    }
    if !complete || clusters.len() < 2 {
        return ["low", "high", "p", "adjusted_p", "target_clusters"]
            .iter()
            .all(|&key| v[key].is_null());
    }

    // Every bootstrap sample is a weighted average of observed cluster effects.
    let Some((low, high)) = v["low"].as_f64().zip(v["high"].as_f64()) else {
        return false;
    };
    let range = clusters.values().map(|(d, n)| d / n);
    if low > high || low < range.clone().fold(1.0, f64::min) || high > range.fold(-1.0, f64::max) {
        return false;
    }
    if test == Test::Descriptive {
        if !v["p"].is_null() {
            return false;
        }
    } else if !v["p"]
        .as_f64()
        .is_some_and(|p| p > 0.0 && p <= 1.0 && (left != right || p == 1.0))
    {
        return false;
    }
    if test != Test::Contrast && !v["adjusted_p"].is_null() {
        return false;
    }
    let mut target = None;
    if clusters.len() >= AA_MIN {
        let n = clusters.len() as f64;
        let mean = (left - right) / count;
        let variance = clusters
            .values()
            .map(|(d, size)| (d - size * mean).powi(2))
            .sum::<f64>()
            / (n - 1.0)
            * (n / count).powi(2);
        if variance > 1e-12 {
            // ((Phi^-1(1 - .05/12) + Phi^-1(.8)) / .05)^2, as in statistics.py.
            target = Some((variance * 4_843.821_769_530_484).ceil() as u64);
        }
    }
    v["target_clusters"] == json!(target)
}

fn holm(contrasts: &Value, arms: &[&str]) -> bool {
    let mut tests: Vec<_> = arms
        .iter()
        .filter_map(|&key| {
            let v = &contrasts[key];
            v["p"].as_f64().map(|p| (p, &v["adjusted_p"]))
        })
        .collect();
    tests.sort_by(|a, b| a.0.total_cmp(&b.0));
    let mut adjusted = 0.0_f64;
    // Unavailable tests retain their multiplicity penalty.
    tests.iter().enumerate().all(|(i, (p, value))| {
        adjusted = adjusted.max(*p * (arms.len() - i) as f64).min(1.0);
        close(value, adjusted)
    })
}

fn order(v: &Value, pairs: &[Pair<'_>], first: bool) -> bool {
    let (mut n, mut sum) = (0, 0);
    for (a, b) in pairs {
        if (a.position < b.position) == first {
            if let (Some(left), Some(right)) = (a.success, b.success) {
                n += 1;
                sum += i32::from(left) - i32::from(right);
            }
        }
    }
    fields(v, &["pairs", "difference"])
        && v["pairs"] == n
        && ratio(&v["difference"], sum as f64, n as f64)
}

pub(super) fn summary(s: &Value, rows: &[Value]) -> bool {
    if !fields(
        s,
        &[
            "contrasts",
            "aa",
            "aa_ok",
            "aa_margin",
            "aa_min_clusters",
            "integrity",
            "by_arm",
            "by_family",
            "order",
            "matched",
            "comparable",
            "missing",
            "unknown_outcomes",
        ],
    ) || !fields(&s["order"], &["full_first", "full_last"])
        || s["aa_min_clusters"] != AA_MIN
        || s["aa_margin"] != AA_MARGIN
        || s["missing"] != rows.iter().filter(|r| r["missing"] == true).count()
        || s["unknown_outcomes"] != rows.iter().filter(|r| r["success"].is_null()).count()
    {
        return false;
    }

    let mut indexed: BTreeMap<&str, Arm<'_>> = BTreeMap::new();
    let mut identities = BTreeMap::new();
    for (position, row) in rows.iter().enumerate() {
        let (Some(arm), Some(task), Some(repeat), Some(cluster), Some(family), Some(difficulty)) = (
            row["arm"].as_str(),
            row["task"].as_str(),
            row["repeat"].as_u64(),
            row["cluster"].as_str(),
            row["family"].as_str(),
            row["difficulty"].as_u64(),
        ) else {
            return false;
        };
        let identity = (family, cluster, difficulty);
        let trial = Trial {
            row,
            task,
            cluster,
            family,
            success: row["success"].as_bool(),
            tokens: consumption(row),
            position,
        };
        if identities
            .insert(task, identity)
            .is_some_and(|old| old != identity)
            || indexed
                .entry(arm)
                .or_default()
                .insert((task, repeat), trial)
                .is_some()
        {
            return false;
        }
    }
    let arms: Vec<_> = indexed.keys().copied().collect();
    let others: Vec<_> = arms
        .iter()
        .copied()
        .filter(|a| !matches!(*a, "F" | "A2"))
        .collect();
    if !indexed.contains_key("F")
        || !fields(&s["by_arm"], &arms)
        || !fields(&s["integrity"], &arms)
        || !fields(&s["contrasts"], &others)
        || !indexed
            .iter()
            .all(|(&arm, rows)| rates(&s["by_arm"][arm], &s["integrity"][arm], rows))
    {
        return false;
    }
    let paired = |a: &str, b: &str| -> Vec<Pair<'_>> {
        let Some((x, y)) = indexed.get(a).zip(indexed.get(b)) else {
            return vec![];
        };
        x.iter()
            .filter(|(_, v)| v.family != "robustness")
            .filter_map(|(key, v)| y.get(key).map(|w| (*v, *w)))
            .collect()
    };
    let c = &s["contrasts"];
    let aa = &s["aa"];
    if !others
        .iter()
        .all(|&arm| estimate(&c[arm], &paired("F", arm), Test::Contrast))
        || !holm(c, &others)
        || !estimate(aa, &paired("A", "A2"), Test::Control)
    {
        return false;
    }
    let equivalent = aa["valid"] == true
        && aa["clusters"].as_u64().is_some_and(|n| n >= AA_MIN as u64)
        && matches!((aa["low"].as_f64(),aa["high"].as_f64()),(Some(l), Some(h)) if -AA_MARGIN < l && l < h && h < AA_MARGIN);
    let fd = paired("F", "D");
    let mut families = BTreeMap::new();
    let mut matched = vec![];
    for &(a, b) in &fd {
        families
            .entry(format!("family_{}", a.family))
            .or_insert_with(Vec::new)
            .push((a, b));
        if matches!((a.tokens,b.tokens),(Some(x),Some(y)) if x>0 && y>0 && 10*x.abs_diff(y)<=x.max(y))
        {
            matched.push((a, b));
        }
    }
    s["aa_ok"] == equivalent
        && s["comparable"] == (!fd.is_empty() && c["D"]["valid"] == true)
        && fields(
            &s["by_family"],
            &families.keys().map(String::as_str).collect::<Vec<_>>(),
        )
        && families
            .iter()
            .all(|(key, pairs)| estimate(&s["by_family"][key], pairs, Test::Descriptive))
        && estimate(&s["matched"], &matched, Test::Descriptive)
        && order(&s["order"]["full_first"], &fd, true)
        && order(&s["order"]["full_last"], &fd, false)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn observed<'a>(row: &'a Value, task: &'a str, success: Option<bool>) -> Trial<'a> {
        Trial {
            row,
            task,
            cluster: task,
            family: "planning",
            success,
            tokens: consumption(row),
            position: 0,
        }
    }

    #[test]
    fn estimates_respect_tasks_repeats_and_missing_pairs() {
        let row = json!({"missing":false});
        let a = observed(&row, "a", Some(true));
        let b = observed(&row, "b", Some(false));
        let miss = Trial {
            success: Some(false),
            ..a
        };
        let pairs = [(a, miss), (miss, miss), (b, b)];
        let mut v = json!({
            "tasks":2, "pairs":3, "clusters":2, "left":0.25, "right":0.0, "difference":0.25,
            "low":0.0,"high":0.5,"p":1.0,"adjusted_p":null,"target_clusters":null,
            "wins":1,"losses":0,"ties":2,"valid":true,"excluded":0,
        });
        assert!(estimate(&v, &pairs, Test::Control));
        v["high"] = json!(0.6);
        assert!(!estimate(&v, &pairs, Test::Control));
        let mut partial = pairs;
        partial[1].0.success = None;
        assert!(!estimate(&v, &partial, Test::Control));
        v["valid"] = json!(false);
        v["pairs"] = json!(2);
        v["excluded"] = json!(1);
        v["ties"] = json!(1);
        v["left"] = json!(0.5);
        v["difference"] = json!(0.5);
        for key in ["p", "low", "high"] {
            v[key] = Value::Null;
        }
        assert!(estimate(&v, &partial, Test::Control));
        v["valid"] = json!(true);
        assert!(!estimate(&v, &partial, Test::Control));
    }

    #[test]
    fn missing_usage_keeps_outcomes_and_safety_stays_separate() {
        let row = json!({"integrity":true,"elapsed_ns":1000000000,"calls":[{"input_tokens":null,"output_tokens":20}]});
        let a = observed(&row, "a", Some(true));
        let b = Trial {
            family: "robustness",
            ..observed(&row, "b", Some(false))
        };
        let arm = BTreeMap::from([(("a", 1), a), (("b", 1), b)]);
        let mut v = json!({
            "planned":1,"outcomes":1,"successes":1,"failure_rate":0.0,"successes_per_second":1.0,
            "successes_per_1k_tokens":null,"measured":0,"failures":{}
        });
        assert!(rates(&v, &json!(false), &arm));
        assert!(!rates(&v, &json!(true), &arm));
        v["successes_per_1k_tokens"] = json!(50);
        assert!(!rates(&v, &json!(false), &arm));
    }

    #[test]
    fn unavailable_tests_retain_the_holm_penalty() {
        let mut c = json!({
            "D":{"p":0.05,"adjusted_p":0.15},
            "A":{"p":null,"adjusted_p":null},
            "E":{"p":0.06,"adjusted_p":0.15}
        });
        assert!(holm(&c, &["A", "D", "E"]));
        c["D"]["adjusted_p"] = json!(0.1);
        assert!(!holm(&c, &["A", "D", "E"]));
    }
}
