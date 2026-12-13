use crate::{
    desktop_settings::{self, DesktopSettings},
    sidecar::SidecarConfig,
};
use crate::{
    media_scope::{grant_file, validate_reveal_target},
    sidecar::{SidecarConnection, SidecarManager, SidecarState},
};
use serde::{Deserialize, Serialize};
use std::{
    path::{Path, PathBuf},
    time::Duration,
};
use tokio::sync::Mutex as AsyncMutex;
#[derive(Clone)]
pub struct DesktopPaths {
    pub resource_dir: PathBuf,
    pub app_data_dir: PathBuf,
    pub app_local_data_dir: PathBuf,
}
pub struct DesktopControl {
    pub paths: DesktopPaths,
    pub settings: std::sync::Mutex<DesktopSettings>,
    pub operation: AsyncMutex<()>,
}
use tauri::{Manager, State};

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
    project_id: String,
    artifact_id: String,
) -> Result<MediaGrant, String> {
    let connection = manager.connection().ok_or("sidecar is not ready")?;
    let response = reqwest::Client::builder()
        .no_proxy()
        .timeout(Duration::from_secs(10))
        .build()
        .map_err(|_| "could not initialize media request")?
        .post(format!("{}/media-access", connection.base_url))
        .bearer_auth(connection.token)
        .header("X-FrameFlow-Project", project_id)
        .json(&serde_json::json!({"artifact_id":artifact_id}))
        .send()
        .await
        .map_err(|_| "engine media request failed")?;
    if !response.status().is_success() {
        return Err(format!(
            "engine media request returned {}",
            response.status()
        ));
    }
    let media: MediaAccessResponse = response
        .json()
        .await
        .map_err(|_| "invalid media access response")?;
    if media.artifact_id != artifact_id || media.transport != "asset" {
        return Err("unexpected media access grant".into());
    }
    let file = media.file_path.ok_or("media file is missing")?;
    let root = media.project_root.ok_or("media project root is missing")?;
    let path = grant_file(
        &app.asset_protocol_scope(),
        Path::new(&root),
        Path::new(&file),
    )
    .map_err(|e| e.to_string())?;
    Ok(MediaGrant {
        artifact_id: media.artifact_id,
        file_path: path
            .to_str()
            .ok_or("media path is not valid Unicode")?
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
        SidecarConfig::bundled(
            control.paths.resource_dir.clone(),
            control.paths.app_data_dir.clone(),
            control.paths.app_local_data_dir.clone(),
            &next,
        )
        .map_err(|e| e.to_string())?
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
