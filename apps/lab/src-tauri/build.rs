use std::process::Command;

fn git(args: &[&str]) -> Option<String> {
    let output = Command::new("git").args(args).output().ok()?;
    output
        .status
        .success()
        .then(|| String::from_utf8_lossy(&output.stdout).trim().to_owned())
}

fn main() {
    // Watch both a detached worktree's HEAD and a developer's symbolic branch.
    for name in [
        "HEAD".into(),
        git(&["symbolic-ref", "-q", "HEAD"]).unwrap_or_default(),
    ] {
        if !name.is_empty() {
            if let Some(path) = git(&["rev-parse", "--git-path", &name]) {
                println!("cargo:rerun-if-changed={path}");
            }
        }
    }
    let sha = git(&["rev-parse", "--verify", "HEAD"]).unwrap_or_default();
    println!("cargo:rustc-env=LAB_COMMIT={sha}");
    tauri_build::build()
}
