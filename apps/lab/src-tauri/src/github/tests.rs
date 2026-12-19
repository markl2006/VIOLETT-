use super::*;
use serde_json::{json, Value};

const HEAD: &str = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa";
const BASE: &str = "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb";

struct Fixture<F>(F);

impl<F: Fn(&str) -> Value> Source for Fixture<F> {
    fn get<T: DeserializeOwned>(&self, path: &str) -> Result<T> {
        decode(200, (self.0)(path).to_string().as_bytes())
    }
}

fn pull() -> Value {
    json!({
        "number": 7, "state": "open", "draft": true, "title": "<img onerror=alert(1)>",
        "head": {"ref": "review", "label": "fork:review", "sha": HEAD},
        "base": {"ref": "main", "sha": BASE},
        "body": "private", "url": "https://private.example", "token": "private"
    })
}

fn selection() -> Option<Selection> {
    Some(Selection {
        number: 7,
        base_sha: BASE.into(),
    })
}

fn catalog() -> Repository {
    list(&Fixture(|path: &str| match path {
        "pulls?state=open&sort=updated&direction=desc&per_page=26" => json!([pull()]),
        "branches?per_page=51" => json!([{
            "name": "main", "commit": {"sha": BASE, "url": "private"}
        }]),
        _ => panic!("Unexpected endpoint"),
    }))
    .unwrap()
}

#[test]
fn public_client_builds_only_credential_free_get_requests() {
    let request = request(&client().unwrap(), "branches?per_page=51").unwrap();
    assert_eq!(request.method(), reqwest::Method::GET);
    assert_eq!(
        request.url().as_str(),
        "https://api.github.com/repos/markl2006/VIOLETT-/branches?per_page=51"
    );
    assert!(request.body().is_none());
    for name in ["authorization", "proxy-authorization", "cookie"] {
        assert!(!request.headers().contains_key(name));
    }
    for status in [301, 302, 307, 401, 403, 404, 429, 500] {
        let error = decode::<Value>(status, b"private".as_slice()).unwrap_err();
        assert!(!error.contains("private"));
    }
    let oversized = std::io::repeat(b' ').take(MAX_BYTES + 1);
    assert_eq!(decode::<Value>(200, oversized).unwrap_err(), INVALID);
}

#[test]
fn list_projects_only_display_fields_and_bounds_pages() {
    let data = serde_json::to_value(catalog()).unwrap();
    assert_eq!(
        data["pulls"][0],
        json!({
            "number": 7, "draft": true, "title": "<img onerror=alert(1)>",
            "branch": "fork:review", "base": "main", "sha": HEAD, "baseSha": BASE
        })
    );
    assert_eq!(data["branches"][0], json!({"name":"main","sha":BASE}));
    assert!(!data.to_string().contains("private"));
    let paged = list(&Fixture(|path: &str| {
        if path.starts_with("pulls?") {
            json!(vec![pull(); 26])
        } else {
            json!(vec![json!({"name": "x", "commit": {"sha": BASE}}); 51])
        }
    }))
    .unwrap();
    assert!(paged.pulls_limited && paged.branches_limited);
    assert_eq!(paged.pulls.len(), 25);
    assert_eq!(paged.branches.len(), 50);
    for bad in ["short", "../remote", "https://example.org", &"A".repeat(40)] {
        let mut pr = pull();
        pr["head"]["sha"] = json!(bad);
        assert!(list(&Fixture(|path: &str| {
            if path.starts_with("pulls?") {
                json!([pr])
            } else {
                json!([])
            }
        }))
        .is_err());
    }
}

#[test]
fn unknown_selections_and_moved_pulls_never_fetch_changes() {
    let repo = catalog();
    let no_io = Fixture(|_: &str| -> Value { panic!("Unexpected request") });
    for (sha, selected) in [
        ("../anything", None),
        (HEAD, None),
        (BASE, selection()),
        (
            HEAD,
            Some(Selection {
                number: 0,
                base_sha: BASE.into(),
            }),
        ),
        (
            HEAD,
            Some(Selection {
                number: 7,
                base_sha: HEAD.into(),
            }),
        ),
    ] {
        assert_eq!(
            repo.inspect(&no_io, sha.into(), selected).err(),
            Some(STALE)
        );
    }
    assert!(serde_json::from_value::<Selection>(
        json!({"number":7,"baseSha":BASE,"url":"https://example.org"})
    )
    .is_err());
    for key in ["head", "base"] {
        let mut updated = pull();
        updated[key]["sha"] = json!("c".repeat(40));
        let moved = Fixture(|path: &str| {
            assert_eq!(path, "pulls/7");
            updated.clone()
        });
        assert_eq!(
            repo.inspect(&moved, HEAD.into(), selection()).err(),
            Some(STALE)
        );
    }
}

#[test]
fn fixed_diff_and_ci_never_expose_patches_bodies_or_urls() {
    let source = Fixture(|path: &str| {
        if path == "pulls/7" {
            pull()
        } else if path == format!("compare/{BASE}...{HEAD}?per_page=1") {
            json!({"base_commit":{"sha":BASE}, "files":[{
                "filename":"src/File.rs","status":"modified","additions":3,"deletions":1,
                "patch":"private","raw_url":"private"
            }]})
        } else if path == format!("commits/{HEAD}/check-runs?filter=latest&per_page=51") {
            json!({"total_count":2, "check_runs":[
                {"head_sha":HEAD,"name":"CI","status":"completed","conclusion":"failure","output":"private"},
                {"head_sha":HEAD,"name":"build","status":"in_progress","conclusion":null}
            ]})
        } else {
            assert_eq!(path, format!("commits/{HEAD}/status?per_page=51"));
            json!({"sha":HEAD,"total_count":1, "statuses":[
                {"context":"review","state":"pending","target_url":"private"}
            ]})
        }
    });
    let data = serde_json::to_value(
        catalog()
            .inspect(&source, HEAD.into(), selection())
            .unwrap(),
    )
    .unwrap();
    assert_eq!(data["sha"], HEAD);
    assert_eq!(
        data["files"][0],
        json!({"name":"src/File.rs","status":"modified","additions":3,"deletions":1})
    );
    assert_eq!(data["checks"][0]["conclusion"], "failure");
    assert_eq!(data["checks"][1]["status"], "in_progress");
    assert_eq!(
        data["statuses"][0],
        json!({"name":"review","state":"pending"})
    );
    assert!(!data.to_string().contains("private"));
}

#[test]
fn branch_distinguishes_missing_empty_and_mismatched_ci() {
    for bad in [true, false] {
        let source = Fixture(|path: &str| {
            if path == format!("commits/{BASE}?per_page=51") {
                json!({"sha":BASE,"files":vec![json!({
                    "filename":"x","status":"added","additions":1,"deletions":0
                }); 51]})
            } else if path.contains("check-runs") {
                if bad {
                    json!({"total_count":1, "check_runs":[
                        {"head_sha":HEAD,"name":"CI","status":"completed","conclusion":"success"}
                    ]})
                } else {
                    json!({"total_count":0, "check_runs":[]})
                }
            } else if bad {
                json!({"message":"private"})
            } else {
                json!({"sha":BASE,"total_count":0,"statuses":[]})
            }
        });
        let detail = catalog().inspect(&source, BASE.into(), None).unwrap();
        assert!(detail.files_limited);
        assert_eq!(detail.files.len(), 50);
        assert_eq!(detail.checks.map(|rows| rows.len()), (!bad).then_some(0));
        assert_eq!(detail.statuses.map(|rows| rows.len()), (!bad).then_some(0));
    }
}

// Keep offline contract runs offline even when run with --include-ignored.
#[test]
#[ignore = "requires VIOLETT_LAB_PUBLIC_SMOKE=1 and public GitHub access"]
fn public_repository_smoke() {
    if std::env::var("VIOLETT_LAB_PUBLIC_SMOKE").as_deref() != Ok("1") {
        eprintln!("Public GitHub smoke skipped. Set VIOLETT_LAB_PUBLIC_SMOKE=1 to opt in.");
        return;
    }
    let repo = repository().unwrap();
    let head = repo.branches.iter().find(|b| b.name.0 == "main").unwrap();
    let detail = revision(head.sha.clone(), None).unwrap();
    assert_eq!(detail.sha, head.sha);
    eprintln!(
        "Public snapshot. {} open pulls, {} branches, {} main commit files, {:?} checks, {:?} statuses.",
        repo.pulls.len(),
        repo.branches.len(),
        detail.files.len(),
        detail.checks.as_ref().map(Vec::len),
        detail.statuses.as_ref().map(Vec::len),
    );
    if let Some(pr) = repo.pulls.first() {
        let selection = Selection {
            number: pr.number,
            base_sha: pr.base_sha.clone(),
        };
        let detail = revision(pr.sha.clone(), Some(selection)).unwrap();
        assert_eq!(detail.sha, pr.sha);
        eprintln!(
            "First open PR. {} files, {:?} checks, {:?} statuses.",
            detail.files.len(),
            detail.checks.as_ref().map(Vec::len),
            detail.statuses.as_ref().map(Vec::len),
        );
    }
}

#[test]
fn development_target_is_only_the_full_main_sha() {
    for (name, sha, accepted) in [
        ("main", HEAD, true),
        ("feature", HEAD, false),
        ("main", "abc", false),
    ] {
        let head = main_head(&Fixture(|path: &str| {
            assert_eq!(path, "branches/main");
            json!({"name":name, "commit":{"sha":sha}})
        }));
        assert_eq!(head.is_ok(), accepted);
    }
}
