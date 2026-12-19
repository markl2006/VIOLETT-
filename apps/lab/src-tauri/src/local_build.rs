//! Local private builds only. No package hooks, npm, shell, Git or remote toolchain selection.
use crate::release::{check_bundle, Result};
use std::{
    fs,
    os::unix::{
        fs::{symlink, PermissionsExt},
        process::CommandExt,
    },
    path::{Path, PathBuf},
    process::{Command, Stdio},
    thread,
    time::{Duration, Instant},
};
use tempfile::TempDir;

const TOOLCHAIN: &str =
    "Prepare the native stable Rust toolchain and locked Cargo cache on this Mac first.";
const BUILD: &str = "Offline Mac build failed. Check the reviewed toolchain, cached packages, Xcode tools and free space.";
const SIGN: &str = "The local Mac signature or application identity could not be verified.";
const LOCATION: &str = "Use the private build in your own Applications folder.";
pub const NAME: &str = "VIOLETT Lab.app";
const SYSTEM: &str = "/usr/bin:/bin:/usr/sbin:/sbin";

pub fn toolchain(home: &Path) -> Result<PathBuf> {
    let bin = home.join(format!(
        ".rustup/toolchains/stable-{}-apple-darwin/bin",
        std::env::consts::ARCH
    ));
    if !bin.join("cargo").is_file()
        || !bin.join("rustc").is_file()
        || !home.join(".cargo/registry").is_dir()
    {
        return Err(TOOLCHAIN);
    }
    Ok(bin)
}

fn quiet(executable: &Path) -> Command {
    let mut command = Command::new(executable);
    command
        .env_clear()
        .env("PATH", SYSTEM)
        .stdin(Stdio::null())
        .stdout(Stdio::null())
        .stderr(Stdio::null());
    command
}

pub fn verify(app: &Path, version: &str) -> Result<()> {
    check_bundle(app, version)?;
    let code = Path::new("/usr/bin/codesign");
    let valid = quiet(code)
        .args([
            "--verify",
            "--strict",
            "--all-architectures",
            "-R=identifier \"com.violett.lab\"",
        ])
        .arg(app)
        .status()
        .map_err(|_| SIGN)?;
    let details = quiet(code)
        .arg("-dvvv")
        .arg(app)
        .stderr(Stdio::piped())
        .output()
        .map_err(|_| SIGN)?;
    if !valid.success()
        || !details.status.success()
        || !String::from_utf8_lossy(&details.stderr)
            .lines()
            .any(|line| line == "Signature=adhoc")
    {
        return Err(SIGN);
    }
    Ok(())
}

pub fn check_current(app: &Path, home: &Path) -> Result<()> {
    if app != home.join("Applications").join(NAME)
        || app.canonicalize().map_err(|_| LOCATION)? != app
    {
        return Err(LOCATION);
    }
    verify(app, env!("CARGO_PKG_VERSION"))?;
    toolchain(home)?;
    Ok(())
}

fn compile(root: &Path, home: &Path, work: &Path) -> Result<PathBuf> {
    let bin = toolchain(home)?;
    // Cargo looks up configuration through the ancestor directories. Never
    // inherit an ambient runner, compiler wrapper, source replacement or credentials.
    if root.ancestors().any(|a| {
        ["config", "config.toml"]
            .iter()
            .any(|f| a.join(".cargo").join(f).exists())
    }) {
        return Err(TOOLCHAIN);
    }
    let cache = work.join("cargo-home");
    let target = work.join("target");
    fs::create_dir(&cache).map_err(|_| BUILD)?;
    symlink(home.join(".cargo/registry"), cache.join("registry")).map_err(|_| TOOLCHAIN)?;
    let mut child = quiet(&bin.join("cargo"))
        .current_dir(root)
        .args([
            "build",
            "--frozen",
            "--release",
            "--bin",
            "violett-lab",
            "--features",
            "private-updates,custom-protocol",
        ])
        .env("PATH", format!("{}:{SYSTEM}", bin.display()))
        .env("HOME", work)
        .env("TMPDIR", work)
        .env("RUSTC", bin.join("rustc"))
        .env("CARGO_HOME", &cache)
        .env("CARGO_TARGET_DIR", &target)
        .env("CARGO_NET_OFFLINE", "true")
        .process_group(0)
        .spawn()
        .map_err(|_| BUILD)?;
    let start = Instant::now();
    loop {
        match child.try_wait() {
            Ok(Some(status)) if status.success() => break,
            Ok(Some(_)) => return Err(BUILD),
            Ok(None) if start.elapsed() < Duration::from_secs(1800) => {
                thread::sleep(Duration::from_millis(250))
            }
            _ => {
                // SAFETY: this live child is the leader of a fresh process group.
                unsafe {
                    libc::kill(-(child.id() as i32), libc::SIGKILL);
                }
                let _ = child.wait();
                return Err(BUILD);
            }
        }
    }
    Ok(target.join("release/violett-lab"))
}

pub fn build(source: &Path, version: &str, home: &Path, output: &Path) -> Result<PathBuf> {
    crate::private::policy(source, version)?;
    let work = TempDir::new().map_err(|_| BUILD)?;
    let binary = compile(source, home, work.path())?;
    let app = output.join(NAME);
    fs::create_dir(&app).map_err(|_| BUILD)?;
    let contents = app.join("Contents");
    fs::create_dir_all(contents.join("MacOS")).map_err(|_| BUILD)?;
    fs::create_dir(contents.join("Resources")).map_err(|_| BUILD)?;
    let exe = contents.join("MacOS/violett-lab");
    fs::copy(binary, &exe).map_err(|_| BUILD)?;
    fs::set_permissions(&exe, fs::Permissions::from_mode(0o755)).map_err(|_| BUILD)?;
    fs::copy(
        source.join("icons/icon.icns"),
        contents.join("Resources/icon.icns"),
    )
    .map_err(|_| BUILD)?;
    let mut info = plist::Dictionary::new();
    for (key, value) in [
        ("CFBundleIdentifier", "com.violett.lab"),
        ("CFBundleName", "VIOLETT Lab"),
        ("CFBundleDisplayName", "VIOLETT Lab"),
        ("CFBundleExecutable", "violett-lab"),
        ("CFBundleInfoDictionaryVersion", "6.0"),
        ("CFBundlePackageType", "APPL"),
        ("CFBundleShortVersionString", version),
        ("CFBundleVersion", version),
        ("CFBundleIconFile", "icon.icns"),
        (
            "LSApplicationCategoryType",
            "public.app-category.developer-tools",
        ),
        ("LSMinimumSystemVersion", "11.0"),
    ] {
        info.insert(key.into(), value.into());
    }
    info.insert("NSHighResolutionCapable".into(), true.into());
    plist::Value::Dictionary(info)
        .to_file_xml(contents.join("Info.plist"))
        .map_err(|_| BUILD)?;
    // Only sign an app assembled above from this process's fresh compiler output.
    // No existing bundle or downloaded executable is ever submitted for re-signing.
    let result = quiet(Path::new("/usr/bin/codesign"))
        .args(["--force", "--sign", "-", "--options", "runtime"])
        .arg(&app)
        .status()
        .map_err(|_| SIGN)?;
    if !result.success() {
        return Err(SIGN);
    }
    verify(&app, version)?;
    Ok(app)
}
