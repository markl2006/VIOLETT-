use super::*;
use crate::protocol::{Event, Run, INVALID, TRACE_BYTES};
use serde::Deserialize;
use std::io::Write;

pub(super) const REMOTE_VERSION: i64 = 2;

#[derive(Default, Serialize, Deserialize, Debug)]
#[serde(deny_unknown_fields)]
pub struct Metadata {
    name: String,
    engine: String,
    label: String,
    category: String,
    hypothesis: String,
    notes: String,
    summary: String,
}

pub(super) fn initialize(db: &Connection) -> Result<()> {
    db.execute_batch(
        "CREATE TABLE IF NOT EXISTS annotations (id TEXT PRIMARY KEY, fields TEXT NOT NULL);
         CREATE TABLE IF NOT EXISTS report_batches (id TEXT PRIMARY KEY, batch TEXT NOT NULL);
         CREATE INDEX IF NOT EXISTS report_members ON report_batches(batch);
         CREATE TABLE IF NOT EXISTS remote_index (
            remote_id TEXT PRIMARY KEY, local_id TEXT UNIQUE, revision TEXT, digest TEXT,
            status TEXT, repeats INTEGER
         );
         CREATE TABLE IF NOT EXISTS incoming (
            remote_id TEXT NOT NULL, seq INTEGER NOT NULL, event TEXT NOT NULL,
            PRIMARY KEY(remote_id,seq)
         );",
    )
    .map_err(|_| STORAGE_ERROR)
}

impl Archive {
    // Group existing evidence without rewriting artifacts, annotations or their hashes.
    // The first (compatibility) row supplies the batch ID. Its model may be absent.
    pub fn group_run(&self, id: &str, batch: &str) -> Result<()> {
        let rows = self
            .0
            .execute(
                "INSERT INTO report_batches(id,batch)
             SELECT x.local_id, ?2 FROM remote_index x
             JOIN remote_index first ON first.local_id=?2 AND first.revision=x.revision
             JOIN reports r ON r.id=x.local_id
             JOIN reports initial ON initial.id=first.local_id
             WHERE x.local_id=?1 AND initial.suite='compatibility'
               AND x.repeats=1 AND r.suite<>'phase_f'
               AND json_extract(r.artifact,'$.run.settings.seed')=313
               AND json_extract(r.artifact,'$.run.settings.model')=json_extract(initial.artifact,'$.run.settings.model')
               AND (?1=?2 OR EXISTS (SELECT 1 FROM report_batches WHERE id=?2 AND batch=?2))
               AND (r.suite IN ('compatibility','diagnostic') OR EXISTS (
                 SELECT 1 FROM report_batches b
                 JOIN reports d ON d.id=b.id AND d.suite='diagnostic'
                 JOIN remote_index proof ON proof.local_id=b.id
                 WHERE b.batch=?2 AND proof.status='succeeded'
                   AND proof.digest=x.digest AND proof.revision=x.revision))
               AND NOT EXISTS (
                 SELECT 1 FROM report_batches b
                 JOIN remote_index prev ON prev.local_id=b.id
                 JOIN reports p ON p.id=b.id
                 WHERE b.batch=?2 AND (prev.digest<>x.digest OR p.model<>r.model
                       OR (r.suite=p.suite AND r.id<>p.id)))
             ON CONFLICT(id) DO UPDATE SET batch=excluded.batch WHERE batch=excluded.batch",
                params![id, batch],
            )
            .map_err(|_| STORAGE_ERROR)?;
        if rows != 1 {
            return Err("Check the report's saved diagnostic, revision, model and schedule.");
        }
        Ok(())
    }

    pub fn save_metadata(&self, id: &str, m: Metadata) -> Result<()> {
        if [&m.name, &m.engine, &m.category, &m.label]
            .iter()
            .any(|s| s.chars().count() > 160)
            || [&m.hypothesis, &m.notes, &m.summary]
                .iter()
                .any(|s| s.chars().count() > 4000)
        {
            return Err("Experiment text exceeds its field limit.");
        }
        let json = serde_json::to_string(&m).map_err(|_| STORAGE_ERROR)?;
        match self.0.execute(
            "INSERT OR REPLACE INTO annotations SELECT id, ?2 FROM reports WHERE id=?1",
            params![id, json],
        ) {
            Ok(1) => Ok(()),
            Ok(_) => Err(MISSING),
            Err(_) => Err(STORAGE_ERROR),
        }
    }

    pub fn export(&self, id: &str) -> Result<bool> {
        let entry = self.load(id)?;
        let Some(path) = rfd::FileDialog::new()
            .set_title("Export private benchmark report")
            .set_file_name(format!("violett-{}.json", &id[..12]))
            .add_filter("JSON", &["json"])
            .save_file()
        else {
            return Ok(false);
        };
        let mut file = OpenOptions::new()
            .create_new(true)
            .write(true)
            .mode(0o600)
            .open(path)
            .map_err(|_| "Choose a new file name in a writable folder.")?;
        let value = match entry.remote {
            Some(r) if r.report.is_null() => serde_json::to_value(r).map_err(|_| STORAGE_ERROR)?,
            Some(r) => r.report,
            None => entry.report,
        };
        serde_json::to_writer_pretty(&mut file, &value).map_err(|_| STORAGE_ERROR)?;
        file.write_all(b"\n")
            .and_then(|_| file.sync_all())
            .map_err(|_| STORAGE_ERROR)?;
        Ok(true)
    }

    // No row = pending, NULL local id = intentionally removed.
    pub fn receipt(&self, id: &str) -> Result<Option<Option<String>>> {
        self.0
            .query_row(
                "SELECT local_id FROM remote_index WHERE remote_id=?1",
                [id],
                |r| r.get(0),
            )
            .optional()
            .map_err(|_| STORAGE_ERROR)
    }

    pub fn record_page(&self, run: &Run, after: u32, events: &[Event]) -> Result<()> {
        if !run.valid()
            || after > run.last_seq
            || events.len() > 128
            || (after < run.last_seq && events.is_empty())
            || !events
                .iter()
                .enumerate()
                .all(|(i, e)| e.valid(run, after + 1 + i as u32))
        {
            return Err(INVALID);
        }
        if events.is_empty() {
            return Ok(());
        }
        let tx = self.0.unchecked_transaction().map_err(|_| STORAGE_ERROR)?;
        if self.receipt(&run.id)?.is_some() {
            return Ok(());
        }
        let (count,mut size):(u32,i64) = tx.query_row(
            "SELECT COUNT(*),COALESCE(SUM(length(CAST(event AS BLOB))),0) FROM incoming WHERE remote_id=?1",
            [&run.id],|r| Ok((r.get(0)?,r.get(1)?))).map_err(|_|STORAGE_ERROR)?;
        if after > count {
            return Err(INVALID);
        }
        for event in events {
            let payload = serde_json::to_string(event).map_err(|_| INVALID)?;
            if event.seq <= count {
                // A page replayed after restart must match the original byte for byte.
                let same: bool = tx
                    .query_row(
                        "SELECT event=?3 FROM incoming WHERE remote_id=?1 AND seq=?2",
                        params![run.id, event.seq, payload],
                        |r| r.get(0),
                    )
                    .map_err(|_| INVALID)?;
                if !same {
                    return Err(INVALID);
                }
            } else {
                size += payload.len() as i64;
                if size > TRACE_BYTES as i64 {
                    return Err(INVALID);
                }
                tx.execute(
                    "INSERT INTO incoming VALUES(?1,?2,?3)",
                    params![run.id, event.seq, payload],
                )
                .map_err(|_| STORAGE_ERROR)?;
            }
        }
        tx.commit().map_err(|_| STORAGE_ERROR)
    }

    pub fn finish(&mut self, run: Run, report: Value) -> Result<Option<String>> {
        let tx = self
            .0
            .transaction_with_behavior(rusqlite::TransactionBehavior::Immediate)
            .map_err(|_| STORAGE_ERROR)?;
        if let Some(saved) = tx
            .query_row(
                "SELECT local_id FROM remote_index WHERE remote_id=?1",
                [&run.id],
                |r| r.get(0),
            )
            .optional()
            .map_err(|_| STORAGE_ERROR)?
        {
            return Ok(saved);
        }
        let events = tx
            .prepare("SELECT event FROM incoming WHERE remote_id=?1 ORDER BY seq")
            .map_err(|_| STORAGE_ERROR)?
            .query_map([&run.id], |r| r.get::<_, String>(0))
            .map_err(|_| STORAGE_ERROR)?
            .map(|s| serde_json::from_str(&s.map_err(|_| STORAGE_ERROR)?).map_err(|_| INVALID))
            .collect::<Result<Vec<_>>>()?;
        let remote = Remote {
            v: 1,
            run,
            events,
            report,
        };
        remote.validate()?;
        let run = &remote.run;
        let settings = &run.settings;
        let report = &remote.report;
        let digest = remote.events[0].data["digest"].as_str();
        let (scope, model) = if settings.suite == Suite::Compatibility {
            ("offline", digest.map(|_| settings.model.as_str()))
        } else {
            ("live", Some(settings.model.as_str()))
        };
        let attempts = match settings.suite {
            Suite::Compatibility => report["tests"].as_u64().unwrap_or(0),
            Suite::Qualification
            | Suite::Ifeval
            | Suite::MmluPro
            | Suite::AssistantPilot
            | Suite::PhaseF
            | Suite::AssistantMatched
                if !report.is_null() =>
            {
                report["rows"].as_array().ok_or(INVALID)?.len() as u64
            }
            _ => remote
                .events
                .iter()
                .filter(|e| {
                    e.kind == "task_completed"
                        && (!(settings.suite.landscape() || settings.suite.research())
                            || e.data["scored"] == true)
                })
                .count() as u64,
        };
        let json = serde_json::to_string(&remote).map_err(|_| INVALID)?;
        let id = hex::encode(Sha256::digest(json.as_bytes()));
        tx.execute(
            "INSERT INTO reports
            (id, imported_at, utc, model, scope, complete, attempts, version, artifact, suite)
            VALUES (?1, unixepoch(), ?2, ?3, ?4, ?5, ?6, ?7, ?8, ?9)",
            params![
                id,
                run.utc,
                model,
                scope,
                report["complete"]
                    .as_bool()
                    .unwrap_or(run.status == "succeeded"),
                attempts as i64,
                REMOTE_VERSION,
                json,
                settings.label()
            ],
        )
        .map_err(|_| STORAGE_ERROR)?;
        tx.execute(
            "INSERT INTO remote_index VALUES (?1,?2,?3,?4,?5,?6)",
            params![run.id, id, run.commit, digest, run.status, settings.repeats],
        )
        .map_err(|_| STORAGE_ERROR)?;
        tx.execute("DELETE FROM incoming WHERE remote_id=?1", [&run.id])
            .map_err(|_| STORAGE_ERROR)?;
        tx.commit().map_err(|_| STORAGE_ERROR)?;
        Ok(Some(id))
    }
}
