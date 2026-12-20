mod experiments;
mod references;
use crate::{
    protocol::{Remote, Suite},
    report, Result,
};
pub use experiments::Metadata;
pub use references::Revision;
use rusqlite::{params, Connection, OpenFlags, OptionalExtension};
use serde::Serialize;
use serde_json::Value;
use sha2::{Digest, Sha256};
use std::{
    fs::{self, DirBuilder, OpenOptions, Permissions},
    io::{self, Read},
    os::unix::fs::{DirBuilderExt, MetadataExt, OpenOptionsExt, PermissionsExt},
    path::Path,
};

const MAX_BYTES: u64 = 8 * 1024 * 1024;
const VERSION: i64 = 1;
const READ_ERROR: &str = "Could not read the report. Choose a regular, readable JSON file.";
const SIZE_ERROR: &str = "This report exceeds the 8 MiB import limit.";
const MISSING: &str = "This report is no longer in local history.";
pub const STORAGE_ERROR: &str =
    "Could not access Lab history. Check available space and permissions.";
const DAMAGED: &str = "The archived report is damaged. Import the original JSON again.";

#[derive(Serialize, Debug)]
pub struct Imported {
    pub id: String,
    report: Value,
    #[serde(skip_serializing_if = "Option::is_none")]
    remote: Option<Remote>,
}

#[derive(Serialize, Debug)]
#[serde(rename_all = "camelCase")]
pub struct Entry {
    id: String,
    utc: String,
    model: Option<String>,
    scope: String,
    suite: Option<String>,
    complete: bool,
    attempts: i64,
    imported_at: i64,
    metadata: Metadata,
    remote_id: Option<String>,
    commit: Option<String>,
    digest: Option<String>,
    status: String,
    repeats: Option<i64>,
    batch: Option<String>,
}

fn read_report(path: &Path) -> Result<Value> {
    let file = OpenOptions::new()
        .read(true)
        .custom_flags(libc::O_NOFOLLOW | libc::O_NONBLOCK)
        .open(path)
        .map_err(|_| READ_ERROR)?;
    let metadata = file.metadata().map_err(|_| READ_ERROR)?;
    if !metadata.is_file() {
        return Err(READ_ERROR);
    }
    if metadata.len() > MAX_BYTES {
        return Err(SIZE_ERROR);
    }
    // Enforce the limit again on the opened handle in case the file grew.
    let mut bytes = Vec::new();
    file.take(MAX_BYTES + 1)
        .read_to_end(&mut bytes)
        .map_err(|_| READ_ERROR)?;
    if bytes.len() as u64 > MAX_BYTES {
        return Err(SIZE_ERROR);
    }
    report::normalize(bytes.strip_prefix(b"\xef\xbb\xbf").unwrap_or(&bytes))
}

fn private_storage(root: &Path) -> io::Result<()> {
    DirBuilder::new().recursive(true).mode(0o700).create(root)?;
    let directory = OpenOptions::new()
        .read(true)
        .custom_flags(libc::O_NOFOLLOW | libc::O_DIRECTORY)
        .open(root)?;
    directory.set_permissions(Permissions::from_mode(0o700))?;

    // SQLite creates sidecars in this directory. Refuse pre-existing links,
    // including hard links to another database owned by the same account.
    for suffix in ["", "-journal", "-wal", "-shm"] {
        match fs::symlink_metadata(root.join(format!("history.sqlite3{suffix}"))) {
            Ok(m) if m.is_file() && m.nlink() == 1 => (),
            Err(e) if e.kind() == io::ErrorKind::NotFound => (),
            _ => return Err(io::ErrorKind::InvalidData.into()),
        }
    }
    Ok(())
}

pub struct Archive(Connection);

impl Archive {
    pub fn open(root: &Path) -> Result<Self> {
        private_storage(root).map_err(|_| STORAGE_ERROR)?;
        let path = root.join("history.sqlite3");
        let db = Connection::open_with_flags(
            &path,
            OpenFlags::default() | OpenFlags::SQLITE_OPEN_NOFOLLOW,
        )
        .map_err(|_| STORAGE_ERROR)?;
        fs::set_permissions(&path, Permissions::from_mode(0o600)).map_err(|_| STORAGE_ERROR)?;
        db.execute_batch(
            "PRAGMA trusted_schema = OFF;
             PRAGMA secure_delete = ON;
             CREATE TABLE IF NOT EXISTS reports (
                id TEXT PRIMARY KEY,
                imported_at INTEGER NOT NULL,
                utc TEXT NOT NULL,
                model TEXT,
                scope TEXT NOT NULL,
                suite TEXT,
                complete INTEGER NOT NULL,
                attempts INTEGER NOT NULL,
                version INTEGER NOT NULL,
                artifact TEXT NOT NULL
             );
             CREATE TABLE IF NOT EXISTS reference_revisions (
                seq INTEGER PRIMARY KEY,
                utc TEXT NOT NULL,
                item TEXT NOT NULL
             )",
        )
        .map_err(|_| STORAGE_ERROR)?;
        // Archives created by the original baseline reader predate named suites.
        if !db
            .column_exists(None, "reports", "suite")
            .map_err(|_| STORAGE_ERROR)?
        {
            db.execute("ALTER TABLE reports ADD COLUMN suite TEXT", [])
                .map_err(|_| STORAGE_ERROR)?;
        }
        experiments::initialize(&db)?;
        Ok(Self(db))
    }

    pub fn import(&self, path: &Path) -> Result<Imported> {
        let report = read_report(path)?;
        let json = serde_json::to_string(&report).map_err(|_| READ_ERROR)?;
        let id = hex::encode(Sha256::digest(json.as_bytes()));
        // One atomic write stores the index and normalized artifact together.
        // A repeat import moves the same content to the top of history.
        self.0
            .execute(
                "INSERT OR REPLACE INTO reports
                 (id, imported_at, utc, model, scope, complete, attempts, version, artifact, suite)
                 VALUES (?1, unixepoch(), ?2, ?3, ?4, ?5, ?6, ?7, ?8, ?9)",
                params![
                    id,
                    report["utc"].as_str(),
                    report["checks"]["model"]["tag"].as_str(),
                    report["scope"].as_str(),
                    report["complete"].as_bool(),
                    report["rows"].as_array().map(|rows| rows.len() as i64),
                    VERSION,
                    json,
                    report["suite"].as_str(),
                ],
            )
            .map_err(|_| STORAGE_ERROR)?;
        Ok(Imported {
            id,
            report,
            remote: None,
        })
    }

    pub fn list(&self) -> Result<Vec<Entry>> {
        let mut entries: Vec<Entry> = self
            .0
            .prepare(
                "SELECT r.id, utc, model, scope, complete, attempts, imported_at, suite,
                        a.fields, x.remote_id, x.revision, x.status,
                        CASE WHEN r.version=1 THEN json_extract(artifact, '$.checks.model.digest')
                             ELSE x.digest END,
                        CASE WHEN r.version=1 THEN json_extract(artifact, '$.repeats')
                             ELSE x.repeats END, b.batch
                 FROM reports r LEFT JOIN annotations a ON a.id=r.id
                      LEFT JOIN remote_index x ON x.local_id=r.id
                      LEFT JOIN report_batches b ON b.id=r.id
                 ORDER BY imported_at DESC, r.rowid DESC",
            )
            .and_then(|mut statement| {
                statement
                    .query_map([], |row| {
                        Ok(Entry {
                            id: row.get(0)?,
                            utc: row.get(1)?,
                            model: row.get(2)?,
                            scope: row.get(3)?,
                            complete: row.get(4)?,
                            attempts: row.get(5)?,
                            imported_at: row.get(6)?,
                            suite: row.get(7)?,
                            metadata: match row.get::<_, Option<String>>(8)? {
                                None => Metadata::default(),
                                Some(json) => serde_json::from_str(&json)
                                    .map_err(|_| rusqlite::Error::InvalidQuery)?,
                            },
                            remote_id: row.get(9)?,
                            commit: row.get(10)?,
                            status: row.get::<_, Option<String>>(11)?.unwrap_or(
                                if row.get(4)? {
                                    "complete"
                                } else {
                                    "incomplete"
                                }
                                .into(),
                            ),
                            digest: row.get(12)?,
                            repeats: row.get(13)?,
                            batch: row.get(14)?,
                        })
                    })?
                    .collect()
            })
            .map_err(|_| STORAGE_ERROR)?;
        for entry in &mut entries {
            if entry.remote_id.is_none()
                || !entry.complete
                || !matches!(
                    entry.suite.as_deref(),
                    Some(
                        "baseline"
                            | "heldout"
                            | "ifeval"
                            | "mmlu_pro"
                            | "assistant_pilot"
                            | "assistant_matched"
                            | "phase_f"
                    )
                )
            {
                continue;
            }
            // Revalidate only legacy candidates, including the stored hash. A damaged
            // report must neither gain a completed badge nor hide unrelated history.
            if entry.status == "succeeded"
                || (entry.status == "failed"
                    && matches!(entry.suite.as_deref(), Some("baseline" | "heldout"))
                    && self
                        .load(&entry.id)
                        .ok()
                        .and_then(|item| item.remote)
                        .is_some_and(|r| r.legacy_completion()))
            {
                entry.status = "completed".into();
            }
        }
        Ok(entries)
    }

    pub fn load(&self, id: &str) -> Result<Imported> {
        let (version, json): (i64, String) = self
            .0
            .query_row(
                "SELECT version, artifact FROM reports WHERE id = ?1",
                [id],
                |row| Ok((row.get(0)?, row.get(1)?)),
            )
            .optional()
            .map_err(|_| STORAGE_ERROR)?
            .ok_or(MISSING)?;
        if version != VERSION && version != experiments::REMOTE_VERSION {
            return Err("This report requires a different version of VIOLETT Lab.");
        }
        if hex::encode(Sha256::digest(json.as_bytes())) != id {
            return Err(DAMAGED);
        }
        if version == experiments::REMOTE_VERSION {
            let remote: Remote = serde_json::from_str(&json).map_err(|_| DAMAGED)?;
            remote.validate().map_err(|_| DAMAGED)?;
            return Ok(Imported {
                id: id.to_owned(),
                report: if remote.run.settings.suite == Suite::Qualification {
                    remote.report.clone()
                } else {
                    Value::Null
                },
                remote: Some(remote),
            });
        }
        Ok(Imported {
            id: id.to_owned(),
            report: report::normalize(json.as_bytes()).map_err(|_| DAMAGED)?,
            remote: None,
        })
    }

    pub fn remove(&self, id: &str) -> Result<()> {
        let tx = self.0.unchecked_transaction().map_err(|_| STORAGE_ERROR)?;
        if tx
            .execute("DELETE FROM reports WHERE id = ?1", [id])
            .map_err(|_| STORAGE_ERROR)?
            != 1
        {
            return Err(MISSING);
        }
        tx.execute("DELETE FROM annotations WHERE id=?1", [id])
            .map_err(|_| STORAGE_ERROR)?;
        tx.execute("DELETE FROM report_batches WHERE id=?1", [id])
            .map_err(|_| STORAGE_ERROR)?;
        // Retain just the remote identifier so reconnect never resurrects deleted data.
        tx.execute(
            "UPDATE remote_index SET local_id=NULL, revision=NULL, digest=NULL,
            status=NULL, repeats=NULL WHERE local_id=?1",
            [id],
        )
        .map_err(|_| STORAGE_ERROR)?;
        tx.commit().map_err(|_| STORAGE_ERROR)
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::os::unix::fs::symlink;
    // macOS aliases /var to /private/var. SQLite rejects symlinked paths.
    fn tempdir() -> io::Result<tempfile::TempDir> {
        tempfile::tempdir_in(std::env::temp_dir().canonicalize()?)
    }

    const EXAMPLE: &[u8] = include_bytes!("../../fixtures/qualification.json");

    #[test]
    fn comparison_fixtures_reopen_independently_with_original_evidence() {
        let dir = tempdir().unwrap();
        let root = dir.path().join("Lab");
        let db = Archive::open(&root).unwrap();
        let pair = [
            (
                "baseline",
                include_bytes!("../../fixtures/baseline-v11.json").as_slice(),
            ),
            (
                "mixed",
                include_bytes!("../../fixtures/mixed-v11.json").as_slice(),
            ),
        ];
        let ids = pair.map(|(name, bytes)| {
            let path = dir.path().join(name);
            fs::write(&path, bytes).unwrap();
            db.import(&path).unwrap().id
        });
        assert_ne!(ids[0], ids[1]);
        drop(db);
        let reopened = Archive::open(&root).unwrap();
        for (id, (name, bytes)) in ids.iter().zip(pair) {
            let original: Value = serde_json::from_slice(bytes).unwrap();
            assert_eq!(original["scope"], "injected");
            assert_eq!(reopened.load(id).unwrap().report, original);
            assert_eq!(fs::read(dir.path().join(name)).unwrap(), bytes);
        }
    }

    #[test]
    fn retains_legacy_ids_and_indexes_new_suite_metadata() {
        let dir = tempdir().unwrap();
        let root = dir.path().join("Lab");
        let path = dir.path().join("report.json");
        fs::write(&path, EXAMPLE).unwrap();
        let archive = Archive::open(&root).unwrap();
        let original = archive.import(&path).unwrap();
        archive
            .0
            .execute("ALTER TABLE reports DROP COLUMN suite", [])
            .unwrap();
        drop(archive);

        let archive = Archive::open(&root).unwrap();
        assert_eq!(archive.load(&original.id).unwrap().report, original.report);
        fs::write(&path, include_bytes!("../../fixtures/baseline-v11.json")).unwrap();
        let current = archive.import(&path).unwrap();
        let entries = archive.list().unwrap();
        assert_eq!(entries.len(), 2);
        assert_eq!(entries[0].suite.as_deref(), Some("baseline"));
        assert!(entries[1].suite.is_none());
        assert_eq!(archive.load(&current.id).unwrap().report, current.report);
    }

    #[test]
    fn imports_utf8_bom_deduplicates_and_reopens_after_restart() {
        let dir = tempdir().unwrap();
        let root = dir.path().join("Lab");
        let path = dir.path().join("report.json");
        fs::write(&path, [b"\xef\xbb\xbf".as_slice(), EXAMPLE].concat()).unwrap();
        let archive = Archive::open(&root).unwrap();
        let imported = archive.import(&path).unwrap();

        let mut second: Value = serde_json::from_slice(EXAMPLE).unwrap();
        second["seed"] = Value::from(314);
        fs::write(&path, second.to_string()).unwrap();
        let other = archive.import(&path).unwrap();
        assert_ne!(other.id, imported.id);
        assert_eq!(archive.list().unwrap()[0].id, other.id);

        fs::write(&path, EXAMPLE).unwrap();
        assert_eq!(archive.import(&path).unwrap().id, imported.id);
        drop(archive);

        let archive = Archive::open(&root).unwrap();
        let rows = archive.list().unwrap();
        assert_eq!(rows.len(), 2);
        let first = &rows[0];
        assert_eq!(first.id, imported.id);
        assert_eq!(first.id.len(), 64);
        assert_eq!(first.scope, "injected");
        assert_eq!(first.model.as_deref(), Some("qwen3.5:9b-q4_K_M"));
        assert_eq!(first.attempts, 49);
        assert!(first.complete && first.imported_at > 0);
        assert_eq!(archive.load(&first.id).unwrap().report, imported.report);

        assert_eq!(archive.remove("' OR 1=1 --").unwrap_err(), MISSING);
        archive.remove(&first.id).unwrap();
        assert_eq!(archive.load(&first.id).unwrap_err(), MISSING);
        assert_eq!(archive.list().unwrap().len(), 1);
        assert_eq!(fs::read(path).unwrap(), EXAMPLE);
        assert_eq!(fs::metadata(&root).unwrap().mode() & 0o777, 0o700);
        assert_eq!(
            fs::metadata(root.join("history.sqlite3")).unwrap().mode() & 0o777,
            0o600
        );
    }

    #[test]
    fn rejects_unsupported_files_without_archiving_or_leaking_contents() {
        let dir = tempdir().unwrap();
        let path = dir.path().join("private.json");
        let archive = Archive::open(&dir.path().join("Lab")).unwrap();
        assert_eq!(archive.import(dir.path()).unwrap_err(), READ_ERROR);
        for bytes in [b"{\"private\":true}".as_slice(), b"\xffsecret", b"{"] {
            fs::write(&path, bytes).unwrap();
            let message = archive.import(&path).unwrap_err();
            assert!(!message.contains("private") && !message.contains("secret"));
        }
        fs::File::create(&path)
            .unwrap()
            .set_len(MAX_BYTES + 1)
            .unwrap();
        assert_eq!(archive.import(&path).unwrap_err(), SIZE_ERROR);
        let link = dir.path().join("link.json");
        symlink(path, &link).unwrap();
        assert_eq!(archive.import(&link).unwrap_err(), READ_ERROR);
        assert!(archive.list().unwrap().is_empty());
    }

    #[test]
    fn refuses_redirected_archive_and_corrupt_artifacts() {
        let dir = tempdir().unwrap();
        let root = dir.path().join("Lab");
        let path = dir.path().join("data.json");
        fs::write(&path, EXAMPLE).unwrap();
        fs::create_dir(&root).unwrap();
        let db = root.join("history.sqlite3");
        symlink(&path, &db).unwrap();
        assert!(Archive::open(&root).is_err());
        fs::remove_file(&db).unwrap();
        fs::hard_link(&path, &db).unwrap();
        assert!(Archive::open(&root).is_err());
        fs::remove_file(&db).unwrap();

        let archive = Archive::open(&root).unwrap();
        let imported = archive.import(&path).unwrap();
        archive
            .0
            .execute("UPDATE reports SET artifact = '{}'", [])
            .unwrap();
        assert_eq!(archive.load(&imported.id).unwrap_err(), DAMAGED);
        assert_eq!(fs::read(path).unwrap(), EXAMPLE);
    }
}
