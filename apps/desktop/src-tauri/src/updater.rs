//! The native side owns the checked release and signed package; the webview never supplies URLs.
use crate::sidecar::SidecarManager;
use serde::Serialize;
use std::time::Duration;
use tauri::{ipc::Channel, Manager, State};
use tauri_plugin_updater::{Update, UpdaterExt};
use tokio::sync::Mutex;

#[derive(Default)]
pub struct AppUpdater {
    operation: Mutex<()>,
    pending: Mutex<Option<PendingUpdate>>,
}
struct PendingUpdate {
    update: Update,
    bytes: Option<Vec<u8>>,
}

#[derive(Clone, Serialize)]
pub struct AppUpdateInfo {
    configured: bool,
    current_version: String,
    version: Option<String>,
    notes: Option<String>,
    downloaded: bool,
}
#[derive(Clone, Serialize)]
pub struct AppUpdateProgress {
    downloaded: u64,
    total: Option<u64>,
}

impl AppUpdater {
    async fn info(&self, app: &tauri::AppHandle) -> AppUpdateInfo {
        let pending = self.pending.lock().await;
        AppUpdateInfo {
            configured: true,
            current_version: app.package_info().version.to_string(),
            version: pending.as_ref().map(|p| p.update.version.clone()),
            notes: pending.as_ref().and_then(|p| p.update.body.clone()),
            downloaded: pending.as_ref().is_some_and(|p| p.bytes.is_some()),
        }
    }
}

#[tauri::command]
pub async fn get_app_update(
    app: tauri::AppHandle,
    state: State<'_, AppUpdater>,
) -> Result<AppUpdateInfo, String> {
    Ok(state.info(&app).await)
}

#[tauri::command]
pub async fn check_app_update(
    app: tauri::AppHandle,
    state: State<'_, AppUpdater>,
) -> Result<AppUpdateInfo, String> {
    let _operation = state.operation.try_lock().map_err(|_| "UPDATE_BUSY")?;
    let updater = app
        .updater_builder()
        .timeout(Duration::from_secs(30))
        .build()
        .map_err(|_| "UPDATE_CONFIGURATION")?;
    let found = updater.check().await.map_err(|e| {
        log::warn!("update check failed: {e}");
        "UPDATE_CHECK_FAILED"
    })?;
    let mut pending = state.pending.lock().await;
    // A refresh of the same release keeps its already verified download.
    if pending.as_ref().map(|p| &p.update.version) != found.as_ref().map(|u| &u.version) {
        *pending = found.map(|update| PendingUpdate {
            update,
            bytes: None,
        });
    }
    drop(pending);
    Ok(state.info(&app).await)
}

#[tauri::command]
pub async fn download_app_update(
    app: tauri::AppHandle,
    state: State<'_, AppUpdater>,
    on_progress: Channel<AppUpdateProgress>,
) -> Result<AppUpdateInfo, String> {
    let _operation = state.operation.try_lock().map_err(|_| "UPDATE_BUSY")?;
    let update = state
        .pending
        .lock()
        .await
        .as_ref()
        .ok_or("UPDATE_CHECK_REQUIRED")?
        .update
        .clone();
    let mut downloaded = 0;
    let bytes = update
        .download(
            |chunk, total| {
                downloaded += chunk as u64;
                let _ = on_progress.send(AppUpdateProgress { downloaded, total });
            },
            || {},
        )
        .await
        .map_err(|e| {
            log::warn!("update download failed: {e}");
            "UPDATE_DOWNLOAD_FAILED"
        })?;
    if let Some(pending) = state.pending.lock().await.as_mut() {
        pending.bytes = Some(bytes);
    }
    Ok(state.info(&app).await)
}

#[tauri::command]
pub async fn install_app_update(
    app: tauri::AppHandle,
    state: State<'_, AppUpdater>,
) -> Result<(), String> {
    let _operation = state.operation.try_lock().map_err(|_| "UPDATE_BUSY")?;
    let mut pending = state.pending.lock().await;
    let pending = pending.as_mut().ok_or("UPDATE_CHECK_REQUIRED")?;
    let bytes = pending.bytes.as_ref().ok_or("UPDATE_DOWNLOAD_REQUIRED")?;
    let manager = app.state::<SidecarManager>().inner().clone();
    manager.shutdown().await;
    if let Err(error) = pending.update.install(bytes) {
        log::warn!("update installation failed: {error}");
        manager.start().await;
        return Err("UPDATE_INSTALL_FAILED".into());
    }
    // On Windows the installer exits this process itself. macOS restarts the new app here.
    #[cfg(not(windows))]
    {
        app.restart();
    }
    #[cfg(windows)]
    {
        Ok(())
    }
}
