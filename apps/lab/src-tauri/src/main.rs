mod agent;
mod archive;
mod github;
mod local_build;
mod private;
mod protocol;
mod release;
mod report;
mod updates;

use archive::{Archive, Entry, Imported, STORAGE_ERROR};
use tauri::{AppHandle, Manager};

type Result<T> = std::result::Result<T, &'static str>;

// File selection, validation and SQLite can all block. Only the selected
// report crosses IPC, never a path or a handle to the filesystem.
async fn with_archive<T: Send + 'static>(
    app: AppHandle,
    operation: impl FnOnce(Archive) -> Result<T> + Send + 'static,
) -> Result<T> {
    let root = app.path().app_data_dir().map_err(|_| STORAGE_ERROR)?;
    tauri::async_runtime::spawn_blocking(move || {
        updates::foreground(|| operation(Archive::open(&root)?))
    })
    .await
    .map_err(|_| STORAGE_ERROR)?
}

#[tauri::command]
async fn import_report(app: AppHandle) -> Result<Option<Imported>> {
    with_archive(app, |archive| {
        rfd::FileDialog::new()
            .set_title("Import qualification report")
            .add_filter("Qualification JSON", &["json"])
            .set_can_create_directories(false)
            .pick_file()
            .map(|path| archive.import(&path))
            .transpose()
    })
    .await
}

#[tauri::command]
async fn list_reports(app: AppHandle) -> Result<Vec<Entry>> {
    let root = app.path().app_data_dir().map_err(|_| STORAGE_ERROR)?;
    with_archive(app, move |archive| {
        let entries = archive.list()?;
        updates::launched(&root);
        Ok(entries)
    })
    .await
}

#[tauri::command]
async fn load_report(app: AppHandle, id: String) -> Result<Imported> {
    with_archive(app, move |archive| archive.load(&id)).await
}

#[tauri::command]
async fn remove_report(app: AppHandle, id: String) -> Result<()> {
    with_archive(app, move |archive| archive.remove(&id)).await
}

#[tauri::command]
async fn save_metadata(app: AppHandle, id: String, metadata: archive::Metadata) -> Result<()> {
    with_archive(app, move |archive| archive.save_metadata(&id, metadata)).await
}

#[tauri::command]
async fn export_report(app: AppHandle, id: String) -> Result<bool> {
    with_archive(app, move |archive| archive.export(&id)).await
}

#[tauri::command]
async fn read_references(app: AppHandle) -> Result<Vec<archive::Revision>> {
    with_archive(app, |archive| archive.read_references()).await
}

#[tauri::command]
async fn append_reference(
    app: AppHandle,
    expected: usize,
    item: serde_json::Value,
) -> Result<Vec<archive::Revision>> {
    with_archive(app, move |mut archive| {
        archive.append_reference(expected, item)
    })
    .await
}

async fn background<T: Send + 'static>(
    f: impl FnOnce() -> Result<T> + Send + 'static,
) -> Result<T> {
    tauri::async_runtime::spawn_blocking(move || updates::foreground(f))
        .await
        .map_err(|_| "Agent operation failed.")?
}

#[tauri::command]
async fn discover_agents() -> Result<Vec<agent::Device>> {
    background(agent::discover).await
}

#[tauri::command]
async fn pair_agent(app: AppHandle, id: String, code: String) -> Result<()> {
    let root = app.path().app_data_dir().map_err(|_| STORAGE_ERROR)?;
    background(move || {
        let _transaction = updates::transaction(&root)?;
        agent::pair(id, code)?;
        updates::pairing_changed(&root)
    })
    .await
}

#[tauri::command]
async fn forget_agent(app: AppHandle) -> Result<()> {
    let root = app.path().app_data_dir().map_err(|_| STORAGE_ERROR)?;
    background(move || {
        let _transaction = updates::transaction(&root)?;
        agent::forget()?;
        updates::pairing_changed(&root)
    })
    .await
}

#[tauri::command]
async fn agent_health(app: AppHandle) -> Result<Option<agent::Status>> {
    let root = app.path().app_data_dir().map_err(|_| STORAGE_ERROR)?;
    with_archive(app, move |archive| {
        updates::agent_control(|| {
            let status = agent::status(&archive)?;
            if let Some(current) = &status {
                updates::connected(&root, current);
            }
            updates::pending_run(status.as_ref().is_some_and(agent::Status::blocks_restart));
            Ok(status)
        })
    })
    .await
}

#[tauri::command]
async fn approve_agent_update(app: AppHandle, id: String) -> Result<()> {
    let root = app.path().app_data_dir().map_err(|_| STORAGE_ERROR)?;
    with_archive(app, move |archive| {
        let _transaction = updates::transaction(&root)?;
        updates::agent_update(|| agent::approve_agent_update(&archive, &id))
    })
    .await
}

#[tauri::command]
async fn start_run(app: AppHandle, settings: protocol::Settings) -> Result<protocol::Run> {
    let root = app.path().app_data_dir().map_err(|_| STORAGE_ERROR)?;
    with_archive(app, move |archive| {
        let _transaction = updates::transaction(&root)?;
        updates::agent_control(|| {
            let run = agent::Link::paired()?.start(settings, &archive)?;
            updates::pending_run(true);
            Ok(run)
        })
    })
    .await
}

#[tauri::command]
async fn cancel_run(id: String) -> Result<protocol::Run> {
    background(move || agent::Link::paired()?.cancel(&id)).await
}

#[tauri::command]
async fn sync_run(app: AppHandle, id: String, after: u32) -> Result<agent::Progress> {
    with_archive(app, move |mut archive| {
        agent::Link::paired()?.sync(&mut archive, &id, after)
    })
    .await
}

#[tauri::command]
async fn github_repository() -> Result<github::Repository> {
    tauri::async_runtime::spawn_blocking(github::repository)
        .await
        .map_err(|_| github::OFFLINE)?
}

#[tauri::command]
async fn github_revision(sha: String, pull: Option<github::Selection>) -> Result<github::Revision> {
    tauri::async_runtime::spawn_blocking(move || github::revision(sha, pull))
        .await
        .map_err(|_| github::OFFLINE)?
}

fn main() {
    tauri::Builder::default()
        .plugin(tauri_plugin_updater::Builder::new().build())
        .invoke_handler(tauri::generate_handler![
            updates::update_status,
            updates::check_update,
            updates::install_update,
            updates::update_everything,
            updates::update_progress,
            updates::dismiss_recovery,
            import_report,
            list_reports,
            load_report,
            remove_report,
            save_metadata,
            export_report,
            read_references,
            append_reference,
            github_repository,
            github_revision,
            discover_agents,
            pair_agent,
            forget_agent,
            agent_health,
            approve_agent_update,
            start_run,
            cancel_run,
            sync_run
        ])
        .build(tauri::generate_context!())
        .expect("Could not start VIOLETT Lab")
        .run(|_, event| {
            if updates::replacing() {
                match event {
                    tauri::RunEvent::ExitRequested { api, .. } => api.prevent_exit(),
                    tauri::RunEvent::WindowEvent {
                        event: tauri::WindowEvent::CloseRequested { api, .. },
                        ..
                    } => api.prevent_close(),
                    _ => {}
                }
            }
        });
}
