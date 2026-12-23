//! macOS transport. Only this module talks to the tailnet. No renderer-supplied
//! hostname, address, TLS override, redirect, proxy or command line.
use crate::archive::Archive;
use crate::protocol::{hex_id, Event, Health, Run, Settings, INVALID, MAX_EVENTS};
use crate::Result;
use reqwest::{blocking::Client, redirect::Policy};
use security_framework::passwords::{
    delete_generic_password, get_generic_password, set_generic_password,
};
use serde::{de::DeserializeOwned, Deserialize, Serialize};
use serde_json::{json, Value};
use std::{
    io::Read,
    net::{Ipv4Addr, SocketAddr},
    path::Path,
    process::{Command, Stdio},
    sync::Mutex,
    time::Duration,
};

const SERVICE: &str = "com.violett.lab.agent.v1";
const ACCOUNT: &str = "Windows workstation";
const KEYCHAIN: &str = "Could not access the Lab pairing in macOS Keychain.";
const TAILSCALE: &str = "Open Tailscale on this Mac and check your private network.";
const OFFLINE: &str =
    "Cannot reach the paired PC. Check Tailscale, HTTPS Serve and the Windows agent.";
const UNPAIRED: &str = "Pair the Windows workstation in Tests.";
const LIMIT: u64 = 64 * 1024;
static PAIRING: Mutex<()> = Mutex::new(());

#[derive(Serialize, Debug)]
pub struct Device {
    id: String,
    name: String,
    online: bool,
    #[serde(skip)]
    addr: Ipv4Addr,
}

fn devices(status: &Value) -> Result<Vec<Device>> {
    if status["BackendState"] != "Running" {
        return Err(TAILSCALE);
    }
    let peers = status["Peer"].as_object().ok_or(TAILSCALE)?;
    let mut found: Vec<_> = peers
        .values()
        .filter_map(|peer| {
            if peer["OS"] != "windows" {
                return None;
            }
            let name = peer["DNSName"]
                .as_str()?
                .trim_end_matches('.')
                .to_ascii_lowercase();
            let id = peer["ID"].as_str()?;
            let labels: Vec<_> = name.split('.').collect();
            if !name.ends_with(".ts.net")
                || labels.len() != 4
                || labels.iter().any(|s| {
                    s.is_empty()
                        || s.len() > 63
                        || s.starts_with('-')
                        || s.ends_with('-')
                        || !s.bytes().all(|b| b.is_ascii_alphanumeric() || b == b'-')
                })
                || !crate::report::code(id)
            {
                return None;
            }
            let addr = peer["TailscaleIPs"].as_array()?.iter().find_map(|ip| {
                let ip: Ipv4Addr = ip.as_str()?.parse().ok()?;
                let [a, b, ..] = ip.octets();
                (a == 100 && (64..=127).contains(&b)).then_some(ip)
            })?;
            Some(Device {
                id: id.into(),
                name,
                addr,
                online: peer["Online"] == true,
            })
        })
        .collect();
    found.sort_by(|a, b| a.name.cmp(&b.name));
    Ok(found)
}

pub fn discover() -> Result<Vec<Device>> {
    let cli = [
        "/Applications/Tailscale.app/Contents/MacOS/Tailscale",
        "/opt/homebrew/bin/tailscale",
        "/usr/local/bin/tailscale",
    ]
    .into_iter()
    .find(|path| Path::new(path).is_file())
    .ok_or(TAILSCALE)?;
    let mut child = Command::new(cli)
        .args(["status", "--json"])
        .env_clear()
        .env("TAILSCALE_BE_CLI", "1")
        .stdin(Stdio::null())
        .stdout(Stdio::piped())
        .stderr(Stdio::null())
        .spawn()
        .map_err(|_| TAILSCALE)?;
    let result = read_devices(&mut child);
    if result.is_err() {
        let _ = child.kill();
        let _ = child.wait();
    }
    result
}

fn read_devices(child: &mut std::process::Child) -> Result<Vec<Device>> {
    // Bound both output and process lifetime when resolving the paired Tailscale peer.
    const MAX: usize = 8 * 1024 * 1024;
    const TIMEOUT: Duration = Duration::from_secs(5);
    let start = std::time::Instant::now();
    let stdout = child.stdout.take().ok_or(TAILSCALE)?;
    let (send, receive) = std::sync::mpsc::channel();
    std::thread::Builder::new()
        .spawn(move || {
            let mut bytes = Vec::new();
            if stdout.take(MAX as u64 + 1).read_to_end(&mut bytes).is_ok() && bytes.len() <= MAX {
                let _ = send.send(bytes);
            }
        })
        .map_err(|_| TAILSCALE)?;
    let bytes = receive.recv_timeout(TIMEOUT).map_err(|_| TAILSCALE)?;
    while start.elapsed() < TIMEOUT {
        if let Some(exit) = child.try_wait().map_err(|_| TAILSCALE)? {
            if exit.success() {
                return devices(&serde_json::from_slice(&bytes).map_err(|_| TAILSCALE)?);
            }
            break;
        }
        std::thread::sleep(Duration::from_millis(10));
    }
    Err(TAILSCALE)
}

#[derive(Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
struct Credential {
    id: String,
    name: String,
    token: String,
}

fn credential() -> Result<Option<Credential>> {
    match get_generic_password(SERVICE, ACCOUNT) {
        Ok(bytes) => {
            let c: Credential = serde_json::from_slice(&bytes).map_err(|_| KEYCHAIN)?;
            if !hex_id(&c.token, 64) {
                return Err(KEYCHAIN);
            }
            Ok(Some(c))
        }
        Err(e) if e.code() == -25300 => Ok(None), // errSecItemNotFound
        Err(_) => Err(KEYCHAIN),
    }
}

pub fn forget() -> Result<()> {
    let _guard = PAIRING.lock().map_err(|_| KEYCHAIN)?;
    if let Err(e) = delete_generic_password(SERVICE, ACCOUNT) {
        if e.code() != -25300 {
            return Err(KEYCHAIN);
        }
    }
    Ok(())
}

pub fn pair(id: String, code: String) -> Result<()> {
    let _guard = PAIRING.lock().map_err(|_| KEYCHAIN)?;
    if credential()?.is_some() {
        return Err("Forget the previous pairing first.");
    }
    let code = code.trim().to_ascii_lowercase();
    if !hex_id(&code, 12) {
        return Err("Enter the 12-character code displayed by the Windows agent.");
    }
    let device = discover()?
        .into_iter()
        .find(|d| d.id == id && d.online)
        .ok_or(OFFLINE)?;
    let link = Link::connect(&device, None)?;
    let token = link.exchange(&code)?;
    let item = Credential {
        id,
        name: device.name,
        token,
    };
    set_generic_password(
        SERVICE,
        ACCOUNT,
        &serde_json::to_vec(&item).map_err(|_| KEYCHAIN)?,
    )
    .map_err(|_| "Keychain save failed. Revoke the pairing on Windows before pairing again.")
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Paired {
    v: u8,
    token: String,
}
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Accepted {
    v: u8,
    run: Run,
}
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Page {
    v: u8,
    run: Run,
    events: Vec<Event>,
}
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Artifact {
    v: u8,
    run: Run,
    report: Value,
}

#[derive(Serialize)]
pub struct Status {
    #[serde(flatten)]
    health: Health,
    device: String,
    synced: bool,
}

#[derive(Serialize)]
pub struct Progress {
    run: Run,
    events: Vec<Event>,
    archived: Option<String>,
    removed: bool,
}

#[derive(Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
pub struct Expected {
    pub commit: String,
    pub digest: String,
}

pub struct Link {
    client: Client,
    origin: String,
    token: Option<String>,
}

impl Link {
    fn connect(device: &Device, token: Option<String>) -> Result<Self> {
        let client = Client::builder()
            .https_only(true)
            .no_proxy()
            .redirect(Policy::none())
            .retry(reqwest::retry::never())
            .connect_timeout(Duration::from_secs(5))
            .timeout(Duration::from_secs(15))
            .resolve(&device.name, SocketAddr::from((device.addr, 8844)))
            .build()
            .map_err(|_| OFFLINE)?;
        Ok(Self {
            client,
            origin: format!("https://{}:8844/v1", device.name),
            token,
        })
    }

    fn from_keychain(c: Credential) -> Result<Self> {
        let device = discover()?
            .into_iter()
            .find(|d| d.id == c.id && d.name == c.name && d.online)
            .ok_or(OFFLINE)?;
        Self::connect(&device, Some(c.token))
    }

    pub fn paired() -> Result<Self> {
        Self::from_keychain(credential()?.ok_or(UNPAIRED)?)
    }

    fn request<T: DeserializeOwned>(
        &self,
        path: &str,
        body: Option<Value>,
        limit: u64,
    ) -> Result<T> {
        let url = format!("{}{path}", self.origin);
        let mut request = match body {
            // Existing v1 agents ignore the opt-in headers and keep the original
            // three-suite health response. Only v1 Landscape advertises presets.
            None if path == "/health" => self
                .client
                .get(url)
                .header("X-Violett-Landscape", "1")
                .header("X-Violett-Research", "1")
                .header("X-Violett-Phase-F", "1")
                .header("X-Violett-Phase-1-Adapter", "1")
                .header("X-Violett-Adapter-Candidate", "1")
                .header("X-Violett-Adapter-Full", "2")
                .header("X-Violett-Adapter-Thinking", "1")
                .header("X-Violett-Report", "1"),
            None => self.client.get(url),
            Some(v) => self.client.post(url).json(&v),
        };
        if let Some(token) = &self.token {
            request = request.bearer_auth(token);
        }
        let response = request.send().map_err(|_| OFFLINE)?;
        match response.status().as_u16() {
            200..=202 => (),
            401 if path == "/pair" => {
                return Err("Pairing denied. Check the code or restart pairing on Windows.")
            }
            401 => {
                return Err(
                    "Pairing rejected. Check the agent and pair again if access was revoked.",
                )
            }
            403 => return Err("Use private Tailscale Serve from a user-owned Mac."),
            404 if path.starts_with("/development") => {
                return Err("Start the Windows development manager under the paired account first.")
            }
            409 => {
                if let Ok(detail) = serde_json::from_reader::<_, Value>(response.take(1024)) {
                    if detail["error"] == "revision_mismatch" {
                        return Err("The Windows revision or model changed. Start a new report.");
                    }
                    if detail["error"] == "diagnostic_required" {
                        return Err(
                            "Run a successful diagnostic for this revision and model first.",
                        );
                    }
                }
                return Err(
                    "Windows declined this action. Check for an active run or existing pairing.",
                );
            }
            400 | 413 | 422 => {
                return Err("Windows rejected these settings. Check the approved test options.")
            }
            _ => return Err(OFFLINE),
        }
        if response.content_length().is_some_and(|n| n > limit) {
            return Err(INVALID);
        }
        let mut bytes = Vec::new();
        response
            .take(limit + 1)
            .read_to_end(&mut bytes)
            .map_err(|_| OFFLINE)?;
        if bytes.len() as u64 > limit {
            return Err(INVALID);
        }
        serde_json::from_slice(&bytes).map_err(|_| INVALID)
    }

    fn exchange(&self, code: &str) -> Result<String> {
        let data: Paired = self.request("/pair", Some(json!({"code":code})), LIMIT)?;
        if data.v != 1 || !hex_id(&data.token, 64) {
            return Err(INVALID);
        }
        Ok(data.token)
    }

    pub fn health(&self) -> Result<Health> {
        let h: Health = self.request("/health", None, LIMIT)?;
        if !h.valid() {
            return Err(INVALID);
        }
        Ok(h)
    }

    fn submit(&self, id: &str, settings: &Settings, expected: Option<&Expected>) -> Result<Run> {
        if !hex_id(id, 32) || !settings.valid() {
            return Err("Select approved benchmark settings.");
        }
        let mut body = json!({"id":id,"settings":settings});
        if let Some(pin) = expected {
            body["expected"] = json!(pin);
        }
        let response: Accepted = self.request("/runs", Some(body), LIMIT)?;
        if response.v != 1
            || response.run.id != id
            || &response.run.settings != settings
            || !response.run.valid()
        {
            return Err(INVALID);
        }
        Ok(response.run)
    }

    pub fn start(
        &self,
        mut settings: Settings,
        archive: &Archive,
        expected: Option<&Expected>,
    ) -> Result<Run> {
        // Also catches a lost start response. Never launch the next experiment
        // until the previous one is safely indexed or explicitly removed.
        let health = self.health()?;
        if expected.is_some_and(|e| e.commit != health.commit || e.digest != health.digest) {
            return Err("The Windows revision or model changed. Start a new report.");
        }
        // Normalize an explicit baseline selection to the original six A/A fields.
        if settings.suite == crate::protocol::Suite::Phase1Adapter
            && settings.candidate_model.as_ref() == Some(&settings.model)
        {
            if settings
                .candidate_digest
                .as_ref()
                .is_some_and(|d| d != &health.digest)
            {
                return Err("The selected model digest differs from the Windows approval.");
            }
            settings.candidate_model = None;
            settings.candidate_digest = None;
        }
        if settings.candidate_model.is_some() && expected.is_none() {
            return Err("Comparing models requires a pinned Windows revision and baseline digest.");
        }
        if settings.suite.research() && (expected.is_none() || health.report_v != Some(1)) {
            return Err("The pilot requires a pinned Windows revision and approved model.");
        }
        if settings.suite == crate::protocol::Suite::Phase1AdapterFull
            && health.adapter_identity.as_deref() != Some("verified")
        {
            return Err(
                "Windows could not verify both approved models. Refresh the identity check.",
            );
        }
        if !health.allows(&settings) {
            return Err("Check approved settings, agent support and the matching diagnostic.");
        }
        if let Some(previous) = health.latest {
            if archive.receipt(&previous.id)?.is_none() {
                return Err("Wait for the previous run to finish syncing.");
            }
        }
        let mut bytes = [0u8; 16];
        getrandom::fill(&mut bytes).map_err(|_| "Could not create a run ID.")?;
        // The versioned Agent also enforces this pin under its scheduler lock.
        // A legacy manual Agent accepts only id and settings.
        let run = self.submit(
            &hex::encode(bytes),
            &settings,
            expected.filter(|_| health.report_v == Some(1)),
        )?;
        if run.commit != health.commit {
            return Err("The Windows revision changed while starting. Check the live run.");
        }
        Ok(run)
    }

    pub fn cancel(&self, id: &str) -> Result<Run> {
        if !hex_id(id, 32) {
            return Err(INVALID);
        }
        let response: Accepted =
            self.request(&format!("/runs/{id}/cancel"), Some(json!({})), LIMIT)?;
        if response.v != 1 || response.run.id != id || !response.run.valid() {
            return Err(INVALID);
        }
        Ok(response.run)
    }

    pub fn sync(&self, archive: &mut Archive, id: &str, after: u32) -> Result<Progress> {
        if !hex_id(id, 32) || after > MAX_EVENTS {
            return Err(INVALID);
        }
        let page: Page = self.request(
            &format!("/runs/{id}/events?after={after}"),
            None,
            1024 * 1024,
        )?;
        if page.v != 1 || page.run.id != id {
            return Err(INVALID);
        }
        let run = page.run;
        archive.record_page(&run, after, &page.events)?;
        let mut archived = None;
        let mut removed = false;
        if run.terminal() && run.last_seq == after + page.events.len() as u32 {
            let artifact: Artifact =
                self.request(&format!("/runs/{id}/result"), None, 8 * 1024 * 1024 + LIMIT)?;
            if artifact.v != 1 || artifact.run != run {
                return Err(INVALID);
            }
            archived = archive.finish(artifact.run, artifact.report)?;
            removed = archived.is_none();
        }
        Ok(Progress {
            run,
            events: page.events,
            archived,
            removed,
        })
    }
}

pub fn status(archive: &Archive) -> Result<Option<Status>> {
    let Some(c) = credential()? else {
        return Ok(None);
    };
    let device = c.name.clone();
    let health = Link::from_keychain(c)?.health()?;
    let synced = match &health.latest {
        Some(run) => archive.receipt(&run.id)?.is_some(),
        None => false,
    };
    Ok(Some(Status {
        health,
        device,
        synced,
    }))
}

mod development;

#[cfg(test)]
mod tests;
