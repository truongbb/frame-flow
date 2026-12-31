pub mod commands;
pub mod desktop_settings;
pub mod media_scope;
pub mod process_tree;
pub mod runtime_manifest;
pub mod sidecar;
pub mod updater;

use sidecar::{AppPaths, SidecarConfig, SidecarManager};
use std::sync::{
    atomic::{AtomicBool, Ordering},
    Arc, Mutex,
};
use tauri::{Emitter, Manager};

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    let shutting_down = Arc::new(AtomicBool::new(false));
    let app = tauri::Builder::default()
        .plugin(tauri_plugin_dialog::init())
        .plugin(tauri_plugin_notification::init())
        .plugin(tauri_plugin_updater::Builder::new().build())
        .manage(updater::AppUpdater::default())
        .invoke_handler(tauri::generate_handler![
            commands::get_sidecar_connection,
            commands::notify_os,
            commands::open_external_url,
            commands::request_media_url,
            commands::restart_sidecar,
            commands::reveal_in_folder,
            commands::get_models_dir,
            commands::set_models_dir,
            updater::get_app_update,
            updater::check_app_update,
            updater::download_app_update,
            updater::install_app_update
        ])
        .setup(|app| {
            #[cfg(windows)]
            updater::remove_old_installers(&app.package_info().name);
            let paths = AppPaths {
                resource_dir: app.path().resource_dir()?,
                app_data_dir: app.path().app_data_dir()?,
                app_local_data_dir: app.path().app_local_data_dir()?,
            };
            let settings = desktop_settings::load_desktop_settings(&paths.app_data_dir);
            let configured =
                if cfg!(debug_assertions) && std::env::var_os("FRAMEFLOW_SIDECAR_CMD").is_some() {
                    let mut c = SidecarConfig::from_environment(paths.app_data_dir.clone())
                        .map_err(std::io::Error::other)?;
                    let models = settings.models_dir.clone().unwrap_or_else(|| {
                        desktop_settings::default_models_dir(&paths.app_local_data_dir)
                    });
                    c.environment.push((
                        "FRAMEFLOW_MODELS_DIR".into(),
                        models.to_string_lossy().into_owned(),
                    ));
                    Ok(c)
                } else {
                    SidecarConfig::bundled(&paths, &settings)
                };
            let failure = configured.as_ref().err().cloned();
            let config = configured.unwrap_or(
                SidecarConfig::from_environment(paths.app_data_dir.clone())
                    .map_err(std::io::Error::other)?,
            );
            let manager = SidecarManager::new(config);
            let handle = app.handle().clone();
            manager.set_listener(move |state| {
                let _ = handle.emit("sidecar://state", state);
            });
            app.manage(manager.clone());
            app.manage(commands::DesktopControl {
                paths,
                settings: Mutex::new(settings),
                operation: tokio::sync::Mutex::new(()),
            });
            tauri::async_runtime::spawn(async move {
                if let Some(reason) = failure {
                    manager.set_unavailable(reason);
                } else {
                    manager.start().await;
                }
            });
            Ok(())
        })
        .build(tauri::generate_context!())
        .expect("could not initialize FrameFlow");
    app.run(move |handle, event| match event {
        tauri::RunEvent::ExitRequested { api, .. } => {
            if !shutting_down.swap(true, Ordering::SeqCst) {
                api.prevent_exit();
                let manager = handle.state::<SidecarManager>().inner().clone();
                let handle = handle.clone();
                tauri::async_runtime::spawn(async move {
                    manager.shutdown().await;
                    handle.exit(0);
                });
            }
        }
        tauri::RunEvent::Exit => {
            handle.state::<SidecarManager>().terminate_now();
        }
        _ => {}
    });
}
