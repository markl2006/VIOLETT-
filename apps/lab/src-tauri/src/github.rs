//! Public discovery only. A separate HTTPS client never receives Git, agent or
//! Keychain credentials. Only projected, bounded metadata crosses IPC.
use crate::{protocol::hex_id, Result};
use reqwest::{
    blocking::{Client, Request},
    redirect::Policy,
};
use serde::{de::DeserializeOwned, Deserialize, Serialize};
use std::{io::Read, sync::Mutex, time::Duration};

const API: &str = "https://api.github.com/repos/markl2006/VIOLETT-";
const MAX_BYTES: u64 = 4 * 1024 * 1024;
const INVALID: &str = "GitHub returned invalid or oversized metadata.";
const STALE: &str = "This revision is no longer in the selection. Refresh GitHub and select again.";
const BUSY: &str = "A GitHub request is in progress.";
pub const OFFLINE: &str = "Could not reach the public GitHub API.";

// Keep one in-memory snapshot. Only identifiers from this snapshot can become
// URL components, even if the renderer supplies a different well-formed SHA.
static SNAPSHOT: Mutex<Option<Repository>> = Mutex::new(None);

fn client() -> Result<Client> {
    Client::builder()
        .https_only(true)
        .no_proxy()
        .redirect(Policy::none())
        .retry(reqwest::retry::never())
        .connect_timeout(Duration::from_secs(4))
        .timeout(Duration::from_secs(10))
        .build()
        .map_err(|_| OFFLINE)
}

fn request(client: &Client, path: &str) -> Result<Request> {
    client
        .get(format!("{API}/{path}"))
        .header("User-Agent", "VIOLETT-Lab")
        .header("Accept", "application/vnd.github+json")
        .header("X-GitHub-Api-Version", "2026-03-10")
        .build()
        .map_err(|_| OFFLINE)
}

fn decode<T: DeserializeOwned>(status: u16, body: impl Read) -> Result<T> {
    match status {
        200 => (),
        401 | 404 => return Err("This resource is unavailable to public GitHub requests."),
        403 | 429 => return Err("GitHub denied or rate-limited the request. Try again later."),
        _ => return Err(OFFLINE),
    }
    let mut bytes = Vec::new();
    body.take(MAX_BYTES + 1)
        .read_to_end(&mut bytes)
        .map_err(|_| OFFLINE)?;
    if bytes.len() as u64 > MAX_BYTES {
        return Err(INVALID);
    }
    serde_json::from_slice(&bytes).map_err(|_| INVALID)
}

// Tests exercise the full projection and revision checks with an in-memory reader.
trait Source {
    fn get<T: DeserializeOwned>(&self, path: &str) -> Result<T>;
}

impl Source for Client {
    fn get<T: DeserializeOwned>(&self, path: &str) -> Result<T> {
        let response = self.execute(request(self, path)?).map_err(|_| OFFLINE)?;
        decode(response.status().as_u16(), response)
    }
}

#[derive(Clone, Serialize, Deserialize)]
#[serde(try_from = "String")]
struct Text(String);

impl TryFrom<String> for Text {
    type Error = &'static str;

    fn try_from(value: String) -> Result<Self> {
        if value.trim().is_empty() || value.len() > 4096 {
            return Err(INVALID);
        }
        // Escape direction overrides and controls so a file name cannot reorder
        // the surrounding revision evidence.
        let mut display = String::new();
        for c in value.chars() {
            if c.is_control() || matches!(c, '\u{202a}'..='\u{202e}' | '\u{2066}'..='\u{2069}') {
                display.extend(c.escape_unicode());
            } else {
                display.push(c);
            }
        }
        Ok(Self(display))
    }
}

#[derive(Deserialize)]
struct Commit {
    sha: String,
}

#[derive(Deserialize)]
struct Ref {
    sha: String,
    r#ref: Text,
    label: Option<Text>,
}

#[derive(Deserialize)]
struct PullRecord {
    number: u32,
    state: String,
    title: Text,
    head: Ref,
    base: Ref,
    draft: bool,
}

#[derive(Deserialize)]
struct BranchRecord {
    name: Text,
    commit: Commit,
}

#[derive(Clone, Serialize)]
#[serde(rename_all = "camelCase")]
struct Pull {
    number: u32,
    title: Text,
    branch: Text,
    base: Text,
    sha: String,
    base_sha: String,
    draft: bool,
}

#[derive(Clone, Serialize)]
struct Branch {
    name: Text,
    sha: String,
}

#[derive(Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct Repository {
    pulls: Vec<Pull>,
    branches: Vec<Branch>,
    pulls_limited: bool,
    branches_limited: bool,
}

fn list(source: &impl Source) -> Result<Repository> {
    let mut prs: Vec<PullRecord> =
        source.get("pulls?state=open&sort=updated&direction=desc&per_page=26")?;
    let mut heads: Vec<BranchRecord> = source.get("branches?per_page=51")?;
    // Request one extra row to distinguish a full page from a truncated one.
    let pulls_limited = prs.len() > 25;
    let branches_limited = heads.len() > 50;
    prs.truncate(25);
    heads.truncate(50);
    let mut pulls = Vec::new();
    for p in prs {
        if p.number == 0
            || p.state != "open"
            || !hex_id(&p.head.sha, 40)
            || !hex_id(&p.base.sha, 40)
        {
            return Err(INVALID);
        }
        pulls.push(Pull {
            number: p.number,
            title: p.title,
            branch: p.head.label.unwrap_or(p.head.r#ref),
            base: p.base.r#ref,
            sha: p.head.sha,
            base_sha: p.base.sha,
            draft: p.draft,
        });
    }
    let mut branches = Vec::new();
    for b in heads {
        if !hex_id(&b.commit.sha, 40) {
            return Err(INVALID);
        }
        branches.push(Branch {
            name: b.name,
            sha: b.commit.sha,
        });
    }
    Ok(Repository {
        pulls,
        branches,
        pulls_limited,
        branches_limited,
    })
}

pub fn repository() -> Result<Repository> {
    let mut snapshot = SNAPSHOT.try_lock().map_err(|_| BUSY)?;
    *snapshot = None;
    let result = list(&client()?)?;
    *snapshot = Some(result.clone());
    Ok(result)
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields, rename_all = "camelCase")]
pub struct Selection {
    number: u32,
    base_sha: String,
}

#[derive(Deserialize, Serialize)]
struct File {
    #[serde(rename(deserialize = "filename"))]
    name: Text,
    status: Text,
    additions: u32,
    deletions: u32,
}

#[derive(Deserialize)]
struct CommitFiles {
    sha: String,
    files: Vec<File>,
}

#[derive(Deserialize)]
struct Comparison {
    base_commit: Commit,
    files: Vec<File>,
}

#[derive(Deserialize, Serialize)]
struct Check {
    #[serde(skip_serializing)]
    head_sha: String,
    name: Text,
    status: String,
    conclusion: Option<String>,
}

#[derive(Deserialize)]
struct Checks {
    total_count: usize,
    check_runs: Vec<Check>,
}

#[derive(Deserialize, Serialize)]
struct Status {
    #[serde(rename(deserialize = "context"))]
    name: Text,
    state: String,
}

#[derive(Deserialize)]
struct Statuses {
    sha: String,
    total_count: usize,
    statuses: Vec<Status>,
}

#[derive(Serialize)]
#[serde(rename_all = "camelCase")]
pub struct Revision {
    sha: String,
    files: Vec<File>,
    files_limited: bool,
    checks: Option<Vec<Check>>,
    checks_limited: bool,
    statuses: Option<Vec<Status>>,
    statuses_limited: bool,
}

fn checks(source: &impl Source, sha: &str) -> Result<(Vec<Check>, bool)> {
    let mut data: Checks = source.get(&format!(
        "commits/{sha}/check-runs?filter=latest&per_page=51"
    ))?;
    if data.total_count.min(51) != data.check_runs.len()
        || data.check_runs.iter().any(|c| {
            c.head_sha != sha
                || !matches!(
                    c.status.as_str(),
                    "queued" | "in_progress" | "completed" | "requested" | "waiting" | "pending"
                )
                || (c.status == "completed") != c.conclusion.is_some()
                || c.conclusion.as_ref().is_some_and(|s| {
                    s.is_empty()
                        || s.len() > 48
                        || !s.bytes().all(|b| b.is_ascii_lowercase() || b == b'_')
                })
        })
    {
        return Err(INVALID);
    }
    data.check_runs.truncate(50);
    Ok((data.check_runs, data.total_count > 50))
}

fn statuses(source: &impl Source, sha: &str) -> Result<(Vec<Status>, bool)> {
    let mut data: Statuses = source.get(&format!("commits/{sha}/status?per_page=51"))?;
    if data.sha != sha
        || data.total_count.min(51) != data.statuses.len()
        || data.statuses.iter().any(|s| {
            !matches!(
                s.state.as_str(),
                "success" | "failure" | "error" | "pending"
            )
        })
    {
        return Err(INVALID);
    }
    data.statuses.truncate(50);
    Ok((data.statuses, data.total_count > 50))
}

impl Repository {
    fn inspect(
        &self,
        source: &impl Source,
        sha: String,
        pull: Option<Selection>,
    ) -> Result<Revision> {
        let mut files = if let Some(p) = pull {
            if !self
                .pulls
                .iter()
                .any(|r| r.number == p.number && r.sha == sha && r.base_sha == p.base_sha)
            {
                return Err(STALE);
            }
            let current: PullRecord = source.get(&format!("pulls/{}", p.number))?;
            if current.number != p.number
                || current.state != "open"
                || current.head.sha != sha
                || current.base.sha != p.base_sha
            {
                return Err(STALE);
            }
            // Diff immutable objects, never a mutable PR files URL. A push while
            // fetching cannot associate another revision's changes with this SHA.
            let base = p.base_sha;
            let diff: Comparison = source.get(&format!("compare/{base}...{sha}?per_page=1"))?;
            if diff.base_commit.sha != base {
                return Err(INVALID);
            }
            diff.files
        } else {
            if !self.branches.iter().any(|b| b.sha == sha) {
                return Err(STALE);
            }
            let commit: CommitFiles = source.get(&format!("commits/{sha}?per_page=51"))?;
            if commit.sha != sha {
                return Err(INVALID);
            }
            commit.files
        };
        let files_limited = files.len() > 50;
        files.truncate(50);
        // An unavailable CI source stays null. Empty arrays are reserved for a
        // valid response with no entries. Never infer success from either.
        let (checks, checks_limited) = checks(source, &sha)
            .map(|(rows, limited)| (Some(rows), limited))
            .unwrap_or_default();
        let (statuses, statuses_limited) = statuses(source, &sha)
            .map(|(rows, limited)| (Some(rows), limited))
            .unwrap_or_default();
        Ok(Revision {
            sha,
            files,
            files_limited,
            checks,
            checks_limited,
            statuses,
            statuses_limited,
        })
    }
}

pub fn revision(sha: String, pull: Option<Selection>) -> Result<Revision> {
    let snapshot = SNAPSHOT.try_lock().map_err(|_| BUSY)?;
    snapshot
        .as_ref()
        .ok_or(STALE)?
        .inspect(&client()?, sha, pull)
}

fn main_head(source: &impl Source) -> Result<String> {
    let branch: BranchRecord = source.get("branches/main")?;
    if branch.name.0 != "main" || !hex_id(&branch.commit.sha, 40) {
        return Err(INVALID);
    }
    Ok(branch.commit.sha)
}

pub fn approved_head() -> Result<String> {
    main_head(&client()?)
}

#[cfg(test)]
mod tests;
