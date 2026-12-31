use crate::{
    desktop_settings::{self, DesktopSettings},
    sidecar::{AppPaths, SidecarConfig},
};
use crate::{
    media_scope::{grant_file, validate_reveal_target, ScopeError},
    sidecar::{SidecarConnection, SidecarManager, SidecarState},
};
use serde::{Deserialize, Serialize};
use std::{
    path::{Path, PathBuf},
    time::Duration,
};
use tokio::sync::Mutex as AsyncMutex;
pub type DesktopPaths = AppPaths;
pub struct DesktopControl {
    pub paths: DesktopPaths,
    pub settings: std::sync::Mutex<DesktopSettings>,
    pub operation: AsyncMutex<()>,
}
use tauri::{AppHandle, Manager, State};
use tauri_plugin_notification::NotificationExt;

/// Shows one operating-system notification. The window only asks for it while it is not focused,
/// so JavaScript gets no direct notification permission: it can only reach this command.
#[tauri::command]
pub fn notify_os(app: AppHandle, title: String, body: String) -> Result<(), String> {
    app.notification()
        .builder()
        .title(title)
        .body(body)
        .show()
        .map_err(|e| e.to_string())
}

#[tauri::command]
pub fn get_sidecar_connection(
    manager: State<'_, SidecarManager>,
) -> Result<SidecarConnection, String> {
    manager
        .connection()
        .ok_or_else(|| "sidecar is not ready".into())
}

#[derive(Deserialize)]
struct MediaAccessResponse {
    artifact_id: String,
    transport: String,
    file_path: Option<String>,
    project_root: Option<String>,
    sha256: String,
}

#[derive(Serialize)]
pub struct MediaGrant {
    artifact_id: String,
    file_path: String,
    sha256: String,
}

#[tauri::command]
pub async fn request_media_url(
    app: tauri::AppHandle,
    manager: State<'_, SidecarManager>,
    control: State<'_, DesktopControl>,
    project_id: String,
    artifact_id: String,
) -> Result<MediaGrant, String> {
    let result = request_media_grant(&app, &manager, project_id, artifact_id).await;
    if let Err(error) = &result {
        record_media_failure(&control.paths.app_data_dir, error).await;
    }
    result.map_err(|error| error.to_string())
}

// Error messages in this type are safe to write to disk. Keep paths, IDs, tokens,
// and raw HTTP/OS errors out of these variants.
#[derive(Debug, thiserror::Error)]
enum MediaRequestFailure {
    #[error("{0}")]
    Step(&'static str),
    #[error("engine media request returned HTTP {0}")]
    EngineStatus(u16),
}

static MEDIA_LOG_LOCK: AsyncMutex<()> = AsyncMutex::const_new(());
const MEDIA_LOG_LIMIT: u64 = 64 * 1024;

async fn record_media_failure(app_data: &Path, error: &MediaRequestFailure) {
    use std::time::{SystemTime, UNIX_EPOCH};
    use tokio::{fs, io::AsyncWriteExt};

    let _guard = MEDIA_LOG_LOCK.lock().await;
    let dir = app_data.join("logs");
    if fs::create_dir_all(&dir).await.is_err() {
        return;
    }
    let path = dir.join("desktop-media.log");
    let seconds = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap_or_default()
        .as_secs();
    let line = format!("unix_s={seconds} request_media_url: {error}\n");
    let size = fs::metadata(&path)
        .await
        .map(|meta| meta.len())
        .unwrap_or(0);
    let rotate = size + line.len() as u64 > MEDIA_LOG_LIMIT;
    if let Ok(mut file) = fs::OpenOptions::new()
        .create(true)
        .write(true)
        .append(!rotate)
        .truncate(rotate)
        .open(path)
        .await
    {
        let _ = file.write_all(line.as_bytes()).await;
        let _ = file.flush().await;
    }
}

async fn request_media_grant(
    app: &tauri::AppHandle,
    manager: &SidecarManager,
    project_id: String,
    artifact_id: String,
) -> Result<MediaGrant, MediaRequestFailure> {
    use MediaRequestFailure::{EngineStatus, Step};
    let connection = manager.connection().ok_or(Step("sidecar is not ready"))?;
    let response = reqwest::Client::builder()
        .no_proxy()
        .timeout(Duration::from_secs(10))
        .build()
        .map_err(|_| Step("could not initialize media request"))?
        .post(format!("{}/media-access", connection.base_url))
        .bearer_auth(connection.token)
        .header("X-FrameFlow-Project", project_id)
        .json(&serde_json::json!({"artifact_id":artifact_id}))
        .send()
        .await
        .map_err(|_| Step("engine media request failed"))?;
    if !response.status().is_success() {
        return Err(EngineStatus(response.status().as_u16()));
    }
    let media: MediaAccessResponse = response
        .json()
        .await
        .map_err(|_| Step("invalid media access response"))?;
    if media.artifact_id != artifact_id || media.transport != "asset" {
        return Err(Step("unexpected media access grant"));
    }
    let file = media
        .file_path
        .ok_or(Step("media file missing from engine response"))?;
    let root = media
        .project_root
        .ok_or(Step("project root missing from engine response"))?;
    let path = grant_file(
        &app.asset_protocol_scope(),
        Path::new(&root),
        Path::new(&file),
    )
    .map_err(|error| {
        Step(match error {
            ScopeError::Missing => "native media file or project root is missing",
            ScopeError::OutsideRoot => "native media path is outside the project root",
            ScopeError::NotAFile => "native media path is not a file",
            ScopeError::Grant(_) => "native asset scope could not grant the file",
        })
    })?;
    Ok(MediaGrant {
        artifact_id: media.artifact_id,
        file_path: path
            .to_str()
            .ok_or(Step("media path is not valid Unicode"))?
            .into(),
        sha256: media.sha256,
    })
}

#[tauri::command]
pub async fn restart_sidecar(manager: State<'_, SidecarManager>) -> Result<SidecarState, String> {
    Ok(manager.restart().await)
}
#[derive(Serialize)]
pub struct ModelsDirState {
    pub path: String,
    pub is_default: bool,
}
#[tauri::command]
pub fn get_models_dir(control: State<'_, DesktopControl>) -> Result<ModelsDirState, String> {
    let s = control.settings.lock().unwrap().clone();
    let p = s
        .models_dir
        .clone()
        .unwrap_or_else(|| desktop_settings::default_models_dir(&control.paths.app_local_data_dir));
    Ok(ModelsDirState {
        path: p.to_string_lossy().into_owned(),
        is_default: s.models_dir.is_none(),
    })
}
#[tauri::command]
pub async fn set_models_dir(
    path: Option<String>,
    control: State<'_, DesktopControl>,
    manager: State<'_, SidecarManager>,
) -> Result<SidecarState, String> {
    let _guard = control.operation.lock().await;
    let selected = path.map(PathBuf::from);
    let mut effective = selected
        .clone()
        .unwrap_or_else(|| desktop_settings::default_models_dir(&control.paths.app_local_data_dir));
    if selected.is_some() {
        effective = desktop_settings::validate_models_dir(&effective, &control.paths.resource_dir)
            .map_err(|e| e.to_string())?;
    }
    let previous = control.settings.lock().unwrap().clone();
    let next = DesktopSettings {
        schema_version: desktop_settings::SETTINGS_SCHEMA,
        models_dir: selected.map(|_| effective.clone()),
    };
    let config = if cfg!(debug_assertions) && std::env::var_os("FRAMEFLOW_SIDECAR_CMD").is_some() {
        let mut c = SidecarConfig::from_environment(control.paths.app_data_dir.clone())
            .map_err(|e| e.to_string())?;
        c.environment.push((
            "FRAMEFLOW_MODELS_DIR".into(),
            effective.to_string_lossy().into_owned(),
        ));
        c
    } else {
        SidecarConfig::bundled(&control.paths, &next).map_err(|e| e.to_string())?
    };
    let previous_config = manager.config();
    desktop_settings::save_desktop_settings(&control.paths.app_data_dir, &next)
        .map_err(|e| e.to_string())?;
    let result = manager.restart_with(config).await;
    if !matches!(&result, SidecarState::Ready { .. }) {
        let rollback =
            desktop_settings::save_desktop_settings(&control.paths.app_data_dir, &previous);
        *control.settings.lock().unwrap() = previous;
        manager.restart_with(previous_config).await;
        rollback.map_err(|e| format!("engine restart failed and settings rollback failed: {e}"))?;
        return Err("engine restart failed; previous models folder kept".into());
    }
    *control.settings.lock().unwrap() = next;
    Ok(result)
}

/// Opens one web link in the default browser. Only http and https are accepted, so a saved source
/// link can never start a local program or file. JavaScript gets no opener permission of its own.
#[tauri::command]
pub fn open_external_url(url: String) -> Result<(), String> {
    let parsed = reqwest::Url::parse(url.trim()).map_err(|_| "invalid link".to_string())?;
    if !matches!(parsed.scheme(), "http" | "https") {
        return Err("only web links can be opened".into());
    }
    tauri_plugin_opener::open_url(parsed.as_str(), None::<&str>)
        .map_err(|_| "could not open the link".to_string())
}

#[derive(Deserialize)]
struct ProjectRoot {
    root_path: String,
}

/// Opens a project folder (or reveals a file) in the system file manager. The project root comes from the engine,
/// and `rel_path` must resolve inside it. JavaScript gets no opener permission; only this command calls the opener.
#[tauri::command]
pub async fn reveal_in_folder(
    manager: State<'_, SidecarManager>,
    project_id: String,
    rel_path: String,
) -> Result<(), String> {
    let connection = manager.connection().ok_or("sidecar is not ready")?;
    let mut url =
        reqwest::Url::parse(&connection.base_url).map_err(|_| "invalid engine address")?;
    url.path_segments_mut()
        .map_err(|_| "invalid engine address")?
        .clear()
        .push("projects")
        .push(&project_id);
    let response = reqwest::Client::builder()
        .no_proxy()
        .timeout(Duration::from_secs(10))
        .build()
        .map_err(|_| "could not initialize project request")?
        .get(url)
        .bearer_auth(connection.token)
        .send()
        .await
        .map_err(|_| "engine project request failed")?;
    if !response.status().is_success() {
        return Err(format!(
            "engine project request returned {}",
            response.status()
        ));
    }
    let project: ProjectRoot = response
        .json()
        .await
        .map_err(|_| "invalid project response")?;
    let target = validate_reveal_target(Path::new(&project.root_path), &rel_path)
        .map_err(|e| e.to_string())?;
    let opened = if target.is_dir() {
        tauri_plugin_opener::open_path(&target, None::<&str>)
    } else {
        tauri_plugin_opener::reveal_item_in_dir(&target)
    };
    opened.map_err(|_| "could not open the folder".to_string())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[tokio::test]
    async fn media_failure_log_appends_safe_diagnostics_and_caps_growth() {
        let dir = tempfile::tempdir().unwrap();
        let path = dir.path().join("logs/desktop-media.log");
        record_media_failure(dir.path(), &MediaRequestFailure::EngineStatus(404)).await;
        record_media_failure(
            dir.path(),
            &MediaRequestFailure::Step("native media path is not a file"),
        )
        .await;
        let lines = std::fs::read_to_string(&path).unwrap();
        let mut lines = lines.lines();
        assert!(lines
            .next()
            .unwrap()
            .ends_with("request_media_url: engine media request returned HTTP 404"));
        assert!(lines
            .next()
            .unwrap()
            .ends_with("request_media_url: native media path is not a file"));
        assert!(lines.next().is_none());
        std::fs::write(&path, vec![b'x'; MEDIA_LOG_LIMIT as usize]).unwrap();
        record_media_failure(dir.path(), &MediaRequestFailure::EngineStatus(409)).await;
        let lines = std::fs::read_to_string(path).unwrap();
        assert_eq!(lines.lines().count(), 1);
        assert!(lines
            .trim_end()
            .ends_with("request_media_url: engine media request returned HTTP 409"));
    }
}
