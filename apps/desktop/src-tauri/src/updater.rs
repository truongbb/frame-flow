//! The native side owns the checked release and signed package; the webview never supplies URLs.
use crate::sidecar::SidecarManager;
use serde::Serialize;
use std::time::Duration;
use tauri::{ipc::Channel, Manager, State};
use tauri_plugin_updater::{Error, Update, UpdaterExt};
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

/// The package is verified after the last byte, so a signature problem looks like a failed download
/// at 100%. Distinguish verification failures from transfer failures without bypassing verification.
fn download_error_code(error: &Error) -> &'static str {
    match error {
        Error::Minisign(_)
        | Error::Base64(_)
        | Error::SignatureUtf8(_)
        | Error::SignedVersionMismatch { .. }
        | Error::MissingSignedVersion => "UPDATE_SIGNATURE_INVALID",
        _ => "UPDATE_DOWNLOAD_FAILED",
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
            download_error_code(&e)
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

#[cfg(test)]
mod tests {
    use super::*;
    use base64::{engine::general_purpose::STANDARD, Engine};
    use minisign_verify::{PublicKey, Signature};

    // The key in builds made before 4b5bfef, and the published signature of the v1.1.3 macOS
    // package, which was made with the rotated key.
    const OLD_PUBKEY: &str = "dW50cnVzdGVkIGNvbW1lbnQ6IG1pbmlzaWduIHB1YmxpYyBrZXk6IDFGMEUxQkZGQTk1QzhFNTMKUldSVGpseXAveHNPSDhZOWFkMmVpcTBJL1NETlJCSGdSdG40TVo0c0xIMDRkQUFjYVVIcTY1WjcK";
    const V1_1_3_SIGNATURE: &str = "dW50cnVzdGVkIGNvbW1lbnQ6IHNpZ25hdHVyZSBmcm9tIHRhdXJpIHNlY3JldCBrZXkKUlVTMC8yU1F5MFZtU0hOc0dVV2Yyd1IxQTR4b1NlUmIrcTdBd1l5cWJSVEdXdkV0MEpYQ3BHZ0lMZzlTWDFiQjZ6dUVld0lJV21IWFpBS1ZEaGdCd3d2Q3BpdUZFNDhOU0FBPQp0cnVzdGVkIGNvbW1lbnQ6IHRpbWVzdGFtcDoxNzk4Mjg2ODg2CWZpbGU6RnJhbWVGbG93LmFwcC50YXIuZ3oKOTRTQTI3NCs5OUxLb3Z3VmJUeldWWDhpTmRIbzZWaHJOclU3dVJ3eXlGY3BoczJZUUtEZG5FemxIaC9QUEtJVWFFSktjR1dXOTAxYXJVdEMvb3BGQmc9PQo=";

    fn decode(value: &str) -> String {
        String::from_utf8(STANDARD.decode(value).unwrap()).unwrap()
    }

    #[test]
    fn a_release_signed_with_a_rotated_key_is_reported_as_a_signature_problem() {
        let key = PublicKey::decode(&decode(OLD_PUBKEY)).unwrap();
        let signature = Signature::decode(&decode(V1_1_3_SIGNATURE)).unwrap();
        let error = key.verify(b"any package", &signature, true).unwrap_err();
        assert!(matches!(error, minisign_verify::Error::UnexpectedKeyId));
        assert_eq!(
            download_error_code(&Error::Minisign(error)),
            "UPDATE_SIGNATURE_INVALID"
        );
    }

    #[test]
    fn a_transfer_problem_stays_a_download_failure() {
        assert_eq!(
            download_error_code(&Error::Network("connection reset".into())),
            "UPDATE_DOWNLOAD_FAILED"
        );
    }
}
