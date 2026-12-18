//! Append-only citations. No interaction with report identities or network clients.
use super::{Archive, Result, STORAGE_ERROR};
use rusqlite::{params, Connection, TransactionBehavior};
use serde::Serialize;
use serde_json::Value;
use std::collections::HashMap;
use time::{format_description::well_known::Rfc3339, OffsetDateTime};

const MAX_REVISIONS: usize = 250;
const MAX_ITEM: usize = 12 * 1024;
const MAX_JOURNAL: usize = 1024 * 1024;
const STALE: &str = "References changed. Reopen Landscape before editing.";
const INVALID: &str = "Invalid reference. Check its fields, identifier and HTTPS source.";
const LIMIT: &str = "Reference storage limit reached. History has been preserved.";

#[derive(Debug, Serialize, PartialEq)]
pub struct Revision {
    utc: String,
    item: Value,
}

fn label(value: &Value) -> bool {
    value.as_str().is_some_and(|s| {
        !s.is_empty()
            && s.trim() == s
            && s.encode_utf16().count() <= 512
            && !s.chars().any(|c| {
                matches!(c, '\0'..='\u{1f}' | '\u{7f}' | '\u{202a}'..='\u{202e}' | '\u{2066}'..='\u{2069}')
            })
    })
}

// Treat a citation strictly as text. Only parse to exclude credentials, queries
// and ambiguous hostnames. The editor separately validates metric and price rules.
fn source_valid(source: &str) -> bool {
    source.starts_with("https://")
        && !source.contains('\\')
        && reqwest::Url::parse(source).is_ok_and(|url| {
            url.username().is_empty()
                && url.password().is_none()
                && url.query().is_none()
                && url.host_str().is_some_and(|host| host.contains('.'))
        })
}

fn validate(item: &Value) -> Result<(&str, &str)> {
    let fields = item.as_object().ok_or(INVALID)?;
    let id = item["id"].as_str().ok_or(INVALID)?;
    let kind = item["kind"].as_str().ok_or(INVALID)?;
    let common = [
        "id",
        "provider",
        "family",
        "model",
        "date",
        "source",
        "citation",
        "conditions",
    ];
    let (labels, values): (&[&str], &[&str]) = match kind {
        "price" => (
            &["tier", "currency"],
            &["input", "output", "cached", "reasoning"],
        ),
        "result" => (
            &[
                "evidence",
                "version",
                "split",
                "reasoning",
                "compatibility",
                "suite",
                "metric",
            ],
            &["value", "denominator", "tools", "context"],
        ),
        _ => return Err(INVALID),
    };
    if id.len() > 64
        || !id
            .bytes()
            .all(|c| c.is_ascii_lowercase() || c.is_ascii_digit() || b"_.-".contains(&c))
        || fields.len() != 1 + common.len() + labels.len() + values.len()
        || !common.iter().chain(labels).all(|k| label(&item[*k]))
        || !values.iter().all(|k| {
            fields.get(*k).is_some_and(|v| {
                if *k == "tools" {
                    v.is_null() || v.is_boolean()
                } else {
                    v.is_number()
                        || (v.is_null() && matches!(*k, "cached" | "reasoning" | "context"))
                }
            })
        })
        || !source_valid(item["source"].as_str().ok_or(INVALID)?)
    {
        return Err(INVALID);
    }
    Ok((id, kind))
}

fn journal(db: &Connection) -> Result<Vec<Revision>> {
    let mut query = db
        .prepare("SELECT seq, utc, item FROM reference_revisions ORDER BY seq")
        .map_err(|_| STORAGE_ERROR)?;
    let mut rows = query.query([]).map_err(|_| STORAGE_ERROR)?;
    let mut revisions = Vec::new();
    let mut kinds = HashMap::new();
    while let Some(row) = rows.next().map_err(|_| STORAGE_ERROR)? {
        if revisions.len() >= MAX_REVISIONS {
            return Err(LIMIT);
        }
        let seq: u32 = row.get(0).map_err(|_| INVALID)?;
        let utc: String = row.get(1).map_err(|_| INVALID)?;
        let raw: String = row.get(2).map_err(|_| INVALID)?;
        if seq as usize != revisions.len() + 1
            || utc.len() != 24
            || !utc.ends_with('Z')
            || OffsetDateTime::parse(&utc, &Rfc3339).is_err()
            || raw.len() > MAX_ITEM
        {
            return Err(INVALID);
        }
        let item: Value = serde_json::from_str(&raw).map_err(|_| INVALID)?;
        let (id, kind) = validate(&item)?;
        if kinds
            .insert(id.to_owned(), kind.to_owned())
            .is_some_and(|k| k != kind)
        {
            return Err(INVALID);
        }
        revisions.push(Revision { utc, item });
    }
    if serde_json::to_vec(&revisions).map_err(|_| INVALID)?.len() > MAX_JOURNAL {
        return Err(LIMIT);
    }
    Ok(revisions)
}

impl Archive {
    pub fn read_references(&self) -> Result<Vec<Revision>> {
        journal(&self.0)
    }

    pub fn append_reference(&mut self, expected: usize, item: Value) -> Result<Vec<Revision>> {
        let raw = serde_json::to_string(&item).map_err(|_| INVALID)?;
        if raw.len() > MAX_ITEM {
            return Err(LIMIT);
        }
        validate(&item)?;
        // Serialize competing windows before checking their observed revision count.
        let tx = self
            .0
            .transaction_with_behavior(TransactionBehavior::Immediate)
            .map_err(|_| STORAGE_ERROR)?;
        let count: u32 = tx
            .query_row("SELECT COUNT(*) FROM reference_revisions", [], |row| {
                row.get(0)
            })
            .map_err(|_| STORAGE_ERROR)?;
        if count as usize != expected {
            return Err(STALE);
        }
        if count as usize >= MAX_REVISIONS {
            return Err(LIMIT);
        }
        tx.execute(
            "INSERT INTO reference_revisions (seq, utc, item)
             VALUES (?1, strftime('%Y-%m-%dT%H:%M:%fZ','now'), ?2)",
            params![count + 1, raw],
        )
        .map_err(|_| STORAGE_ERROR)?;
        // Reject the entire write on a kind change, damaged history or byte overrun.
        let revisions = journal(&tx)?;
        tx.commit().map_err(|_| STORAGE_ERROR)?;
        Ok(revisions)
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    fn tempdir() -> tempfile::TempDir {
        tempfile::tempdir_in(std::env::temp_dir().canonicalize().unwrap()).unwrap()
    }

    fn price() -> Value {
        json!({
            "kind": "price", "id": "example-v1", "provider": "Example", "model": "Example 1",
            "family": "Example", "date": "2025-05-01", "source": "https://example.com/rates#usd",
            "citation": "Example rates", "conditions": "Per million tokens", "tier": "Standard",
            "currency": "USD", "input": 1.5, "output": 5, "cached": 0, "reasoning": null
        })
    }

    #[test]
    fn references_reopen_in_order_and_reject_stale_writers() {
        let dir = tempdir();
        let mut db = Archive::open(dir.path()).unwrap();
        let mut other = Archive::open(dir.path()).unwrap();
        assert!(other.read_references().unwrap().is_empty());
        let first = db.append_reference(0, price()).unwrap();
        assert_eq!(first[0].item, price());
        assert_eq!(first[0].utc.len(), 24);
        assert_eq!(first[0].utc.as_bytes()[19], b'.');
        assert!(first[0].utc.ends_with('Z'));
        let mut revision = price();
        revision["output"] = json!(6);
        assert_eq!(
            other.append_reference(0, revision.clone()).unwrap_err(),
            STALE
        );
        let history = other.append_reference(1, revision.clone()).unwrap();
        assert_eq!(history[0], first[0]);
        assert_eq!(history[1].item, revision);
        drop(other);
        drop(db);
        let reopened = Archive::open(dir.path()).unwrap();
        assert_eq!(reopened.read_references().unwrap(), history);
        assert!(reopened.list().unwrap().is_empty());
    }

    #[test]
    fn references_reject_unreviewable_sources_and_changed_kinds() {
        let dir = tempdir();
        let mut db = Archive::open(dir.path()).unwrap();
        for source in [
            "http://example.com",
            "file:///tmp/data",
            "https://user:pass@example.com",
            "https://example.com/?token=abc",
            "https://host",
            "https://example.com\\foo",
        ] {
            let mut item = price();
            item["source"] = json!(source);
            assert_eq!(db.append_reference(0, item).unwrap_err(), INVALID);
        }
        let mut item = price();
        item["report"] = json!({});
        assert_eq!(db.append_reference(0, item).unwrap_err(), INVALID);
        let original = db.append_reference(0, price()).unwrap();
        let mut result = json!({
            "kind": "result", "id": "example-v1", "provider": "Example", "model": "Example 1",
            "family": "Example", "date": "2025-05-01", "source": "https://example.com/results",
            "citation": "Example results", "conditions": "Sample", "version": "v1",
            "suite": "ifeval", "split": "train", "metric": "strict", "value": 0.5,
            "denominator": 4, "evidence": "fixture", "tools": false, "context": null,
            "reasoning": "Unknown", "compatibility": "incomparable"
        });
        assert_eq!(db.append_reference(1, result.clone()).unwrap_err(), INVALID);
        assert_eq!(db.read_references().unwrap(), original);
        result["id"] = json!("example-result-v1");
        assert_eq!(db.append_reference(1, result).unwrap().len(), 2);
    }

    #[test]
    fn references_enforce_count_and_utf8_byte_limits_atomically() {
        for bulk in [false, true] {
            let dir = tempdir();
            let mut db = Archive::open(dir.path()).unwrap();
            let mut item = price();
            item["conditions"] = json!("文".repeat(MAX_ITEM / 3));
            assert_eq!(db.append_reference(0, item).unwrap_err(), LIMIT);
            let mut item = price();
            if bulk {
                for key in ["citation", "conditions", "provider", "family"] {
                    item[key] = json!("文".repeat(500));
                }
            }
            // Fill to just below the limiting threshold in one transaction.
            let first = db.append_reference(0, item.clone()).unwrap();
            let per_entry = serde_json::to_vec(&first[0]).unwrap().len() + 1;
            let count = ((MAX_JOURNAL - 1) / per_entry).min(MAX_REVISIONS);
            assert_eq!(count == MAX_REVISIONS, !bulk);
            db.0.execute(
                "WITH RECURSIVE n(i) AS (SELECT 2 UNION ALL SELECT i+1 FROM n WHERE i < ?1)
                 INSERT INTO reference_revisions SELECT i, utc, item FROM n, reference_revisions WHERE seq=1",
                [count as u32],
            ).unwrap();
            assert_eq!(db.append_reference(count, item).unwrap_err(), LIMIT);
            assert_eq!(db.read_references().unwrap().len(), count);
        }
    }
}
