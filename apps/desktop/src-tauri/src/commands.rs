use crate::{
    media_scope::grant_file,
    sidecar::{SidecarConnection, SidecarManager, SidecarState},
};
use serde::{Deserialize, Serialize};
use std::{path::Path, time::Duration};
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
