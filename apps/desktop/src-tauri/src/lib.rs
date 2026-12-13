pub mod commands;
pub mod media_scope;
pub mod process_tree;
pub mod sidecar;

use sidecar::{SidecarConfig, SidecarManager};
use std::sync::{
    atomic::{AtomicBool, Ordering},
    Arc,
};
use tauri::{Emitter, Manager};

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    let shutting_down = Arc::new(AtomicBool::new(false));
    let app = tauri::Builder::default()
        .plugin(tauri_plugin_dialog::init())
        .invoke_handler(tauri::generate_handler![
            commands::get_sidecar_connection,
            commands::request_media_url,
            commands::restart_sidecar,
            commands::reveal_in_folder
        ])
        .setup(|app| {
            let config = SidecarConfig::from_environment(app.path().app_data_dir()?)
                .map_err(std::io::Error::other)?;
            let manager = SidecarManager::new(config);
            let handle = app.handle().clone();
            manager.set_listener(move |state| {
                let _ = handle.emit("sidecar://state", state);
            });
            app.manage(manager.clone());
            tauri::async_runtime::spawn(async move {
                manager.start().await;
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
