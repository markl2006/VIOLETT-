mod archive;
mod report;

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
    tauri::async_runtime::spawn_blocking(move || operation(Archive::open(&root)?))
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
    with_archive(app, |archive| archive.list()).await
}

#[tauri::command]
async fn load_report(app: AppHandle, id: String) -> Result<Imported> {
    with_archive(app, move |archive| archive.load(&id)).await
}

#[tauri::command]
async fn remove_report(app: AppHandle, id: String) -> Result<()> {
    with_archive(app, move |archive| archive.remove(&id)).await
}

fn main() {
    tauri::Builder::default()
        .invoke_handler(tauri::generate_handler![
            import_report,
            list_reports,
            load_report,
            remove_report
        ])
        .run(tauri::generate_context!())
        .expect("Could not start VIOLETT Lab");
}
