use super::*;
use std::os::unix::fs::symlink;

fn state(phase: &str, target: &str) -> State {
    State {
        phase: phase.into(),
        target: target.into(),
        error: None,
    }
}

fn health() -> crate::protocol::Health {
    serde_json::from_value(serde_json::json!({
        "v":1, "platform":"Windows", "python":"3.11", "commit":"b".repeat(40),
        "model":"qwen3.5:9b", "digest":"d".repeat(64), "contexts":[8192],
        "suites":["diagnostic","phase_1_adapter"], "report_v":1
    }))
    .unwrap()
}

fn begin(root: &Path) -> Attempt {
    Attempt::begin(root, &"a".repeat(40), &"c".repeat(40), &health()).unwrap()
}

#[test]
fn checkout_only_marks_a_newer_descendant_as_requiring_a_rebuild() {
    let dir = tempfile::tempdir().unwrap();
    let source = dir.path();
    assert!(checkout(source, &"a".repeat(40)).is_none());
    let git = |args: &[&str]| {
        let output = Command::new("/usr/bin/git")
            .current_dir(source)
            .env_clear()
            .env("GIT_CONFIG_NOSYSTEM", "1")
            .env("GIT_CONFIG_GLOBAL", "/dev/null")
            .args([
                "-c",
                "user.name=Lab",
                "-c",
                "user.email=lab@example.invalid",
            ])
            .args(args)
            .output()
            .unwrap();
        assert!(output.status.success());
        String::from_utf8(output.stdout).unwrap().trim().to_owned()
    };
    git(&["init"]);
    git(&["commit", "--allow-empty", "-m", "base"]);
    let base = git(&["rev-parse", "HEAD"]);
    git(&["update-ref", "refs/remotes/origin/main", &base]);
    git(&["commit", "--allow-empty", "-m", "newer"]);
    let head = git(&["rev-parse", "HEAD"]);
    let stale = checkout(source, &base).unwrap();
    assert_eq!(stale.head, head);
    assert!(stale.newer);
    let current = checkout(source, &head).unwrap();
    assert!(!current.newer);
    assert_eq!(current.main, Some(base.clone()));
    assert_eq!(current.behind_main, Some(false));
    git(&["checkout", "--detach", &base]);
    assert!(!checkout(source, &head).unwrap().newer);
}

#[test]
fn update_attests_both_approvals_across_restarts() {
    let dir = tempfile::tempdir().unwrap();
    let mut prior = health();
    let single = begin(dir.path());
    assert!(single.matches_models(&prior));
    prior.candidate_model = Some("violett-adapter-1".into());
    prior.candidate_digest = Some("e".repeat(64));
    assert!(!single.matches_models(&prior));
    Attempt::begin(dir.path(), &"a".repeat(40), &"c".repeat(40), &prior).unwrap();
    let pin = Attempt::latest(dir.path()).unwrap().unwrap();
    assert!(pin.matches_models(&prior));
    assert!(!pin.matches_models(&health()));
    prior.candidate_digest = Some("f".repeat(64));
    assert!(!pin.matches_models(&prior));
}

#[test]
fn initial_install_acknowledges_only_the_matching_process_and_revision() {
    let dir = tempfile::tempdir().unwrap();
    let root = dir.path();
    let sha = "a".repeat(40);
    let reboot = state("restarting", &sha);
    assert!(!acknowledge(root, &"b".repeat(40), &reboot).unwrap());
    assert!(!acknowledge(root, &sha, &state("staging", &sha)).unwrap());
    assert!(!root.join("healthy").exists());
    assert!(acknowledge(root, &sha, &reboot).unwrap());
    assert_eq!(
        fs::read_to_string(root.join("healthy")).unwrap(),
        format!("{sha} {}\n", process::id())
    );
}

#[test]
fn helper_receipt_and_all_versions_are_checked_before_execution() {
    let dir = tempfile::tempdir().unwrap();
    let root = dir.path();
    let script = include_str!("../../../../../scripts/lab_mac_helper.py");
    journal::write(root, HELPER, script).unwrap();
    assert!(check_helper(root).is_err());
    journal::write(
        root,
        "helper.sha256",
        &hex::encode(Sha256::digest(script.as_bytes())),
    )
    .unwrap();
    check_helper(root).unwrap();
    journal::write(root, HELPER, "open('executed','w')").unwrap();
    assert!(check_helper(root).is_err());
    assert!(!root.join("executed").exists());
    let manifest = include_str!("../../../../../lab-development.json");
    for key in ["protocol", "agent", "manager", "lab", "mac_helper"] {
        let mut m: serde_json::Value = serde_json::from_str(manifest).unwrap();
        m[key] = serde_json::json!(2);
        assert!(!compatible(m.to_string().as_bytes()));
    }
}

#[test]
fn interrupted_windows_activation_retains_both_revisions_without_replay() {
    let dir = tempfile::tempdir().unwrap();
    let root = dir.path();
    let mut record = begin(root);
    record.advance(root, Phase::Windows).unwrap();
    let old = record.previous_mac.clone();
    let target = record.target.clone();
    let recovered = Attempt::latest(root).unwrap().unwrap();
    assert_eq!(recovered.previous_windows, "b".repeat(40));
    assert_eq!(recovered.id, record.id);
    let outcome = reconcile(root, &old, &state("staged", &target), recovered, |_| {
        (Some(target.clone()), Ok(()))
    });
    assert_eq!(outcome.status, "partial");
    assert_eq!(outcome.windows, Some(target.clone()));
    assert_eq!(
        Attempt::latest(root).unwrap().unwrap().phase,
        Phase::Windows
    );
    let retry = begin(root);
    assert_ne!(retry.id, record.id);
    assert!(root
        .join(format!("deployment-{}.json", record.id))
        .is_file());
    assert_eq!(Attempt::latest(root).unwrap().unwrap().id, retry.id);
}

#[test]
fn both_hosts_must_attest_before_reporting_success() {
    let dir = tempfile::tempdir().unwrap();
    let root = dir.path();
    let mut record = begin(root);
    record.advance(root, Phase::Mac).unwrap();
    let target = record.target.clone();
    let ready = state("ready", &target);
    for (windows, error, status) in [
        (None, Some("unreachable"), "unverified"),
        (Some(record.previous_windows.clone()), None, "partial"),
        (Some(target.clone()), Some("model changed"), "failure"),
        (Some(target.clone()), Some("stale attempt"), "failure"),
        (Some(target.clone()), Some("pairing rejected"), "failure"),
    ] {
        let outcome = reconcile(root, &target, &ready, record.clone(), |_| {
            (windows, error.map_or(Ok(()), |msg| Err(msg.into())))
        });
        assert_eq!(outcome.status, status);
        assert_eq!(Attempt::latest(root).unwrap().unwrap().phase, Phase::Mac);
    }
    let outcome = reconcile(root, &target, &ready, record, |pin| {
        assert_eq!(pin.digest, "d".repeat(64));
        (Some(target.clone()), Ok(()))
    });
    assert_eq!(outcome.status, "success");
    assert_eq!(
        Attempt::latest(root).unwrap().unwrap().phase,
        Phase::Verified
    );
}

#[test]
fn rollback_cannot_report_success_or_replay_a_pending_update() {
    let dir = tempfile::tempdir().unwrap();
    let root = dir.path();
    let mut record = begin(root);
    record.advance(root, Phase::Mac).unwrap();
    let old = record.previous_mac.clone();
    let target = record.target.clone();
    let mut failed = state("failed", &target);
    failed.error = Some("Previous Mac build restored.".into());
    let outcome = reconcile(root, &old, &failed, record, |_| (Some(target), Ok(())));
    assert_eq!(outcome.status, "partial");
    assert!(outcome.message.contains("restored"));
    assert_eq!(Attempt::latest(root).unwrap().unwrap().phase, Phase::Mac);
}

#[test]
fn malformed_or_redirected_state_and_concurrent_writers_are_rejected() {
    let dir = tempfile::tempdir().unwrap();
    let root = dir.path();
    let lock = journal::lock(root).unwrap();
    assert!(journal::lock(root).is_err());
    drop(lock);
    journal::lock(root).unwrap();
    journal::write(root, "latest-attempt", "../foreign").unwrap();
    assert!(Attempt::latest(root).is_err());
    symlink(root.join("latest-attempt"), root.join("state.json")).unwrap();
    assert!(read_state(root).is_err());
    let attempt = begin(root);
    journal::write(root, &format!("deployment-{}.json", attempt.id), "{}").unwrap();
    assert!(Attempt::latest(root).is_err());
}
