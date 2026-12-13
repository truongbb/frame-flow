use serde::{Deserialize, Serialize};
use std::{
    fs, io,
    path::{Path, PathBuf},
};
#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
pub struct DesktopSettings {
    pub schema_version: u32,
    pub models_dir: Option<PathBuf>,
}
pub const SETTINGS_SCHEMA: u32 = 1;
impl Default for DesktopSettings {
    fn default() -> Self {
        Self {
            schema_version: SETTINGS_SCHEMA,
            models_dir: None,
        }
    }
}
pub fn load_desktop_settings(app_data: &Path) -> DesktopSettings {
    let p = app_data.join("desktop-settings.json");
    let Ok(raw) = fs::read_to_string(p) else {
        return DesktopSettings {
            schema_version: SETTINGS_SCHEMA,
            models_dir: None,
        };
    };
    match serde_json::from_str::<DesktopSettings>(&raw) {
        Ok(s) if s.schema_version == SETTINGS_SCHEMA => s,
        _ => DesktopSettings {
            schema_version: SETTINGS_SCHEMA,
            models_dir: None,
        },
    }
}
pub fn save_desktop_settings(app_data: &Path, s: &DesktopSettings) -> io::Result<()> {
    fs::create_dir_all(app_data)?;
    let tmp = app_data.join(format!("desktop-settings-{:016x}.tmp", rand_seed()));
    let result = (|| {
        use std::io::Write;
        let mut file = fs::OpenOptions::new()
            .create_new(true)
            .write(true)
            .open(&tmp)?;
        file.write_all(&serde_json::to_vec_pretty(s)?)?;
        file.sync_all()?;
        drop(file);
        atomic_replace(&tmp, &app_data.join("desktop-settings.json"))
    })();
    if result.is_err() {
        let _ = fs::remove_file(tmp);
    }
    result
}
fn atomic_replace(tmp: &Path, dest: &Path) -> io::Result<()> {
    #[cfg(windows)]
    {
        use std::os::windows::ffi::OsStrExt;
        use windows_sys::Win32::Storage::FileSystem::{MoveFileExW, MOVEFILE_REPLACE_EXISTING};
        let mut a: Vec<u16> = tmp
            .as_os_str()
            .encode_wide()
            .chain(std::iter::once(0))
            .collect();
        let mut b: Vec<u16> = dest
            .as_os_str()
            .encode_wide()
            .chain(std::iter::once(0))
            .collect();
        if unsafe { MoveFileExW(a.as_mut_ptr(), b.as_mut_ptr(), MOVEFILE_REPLACE_EXISTING) } == 0 {
            return Err(io::Error::last_os_error());
        }
        return Ok(());
    }
    #[cfg(not(windows))]
    {
        fs::rename(tmp, dest)
    }
}
pub fn default_models_dir(local: &Path) -> PathBuf {
    local.join("models")
}
#[derive(Debug, thiserror::Error)]
pub enum ModelsDirError {
    #[error("models folder path must be absolute")]
    NotAbsolute,
    #[error("models folder does not exist")]
    Missing,
    #[error("models path is not a directory")]
    NotADirectory,
    #[error("models folder is not writable")]
    NotWritable,
    #[error("models folder cannot be inside the app bundle")]
    InsideAppBundle,
}
pub fn validate_models_dir(path: &Path, resource: &Path) -> Result<PathBuf, ModelsDirError> {
    if !path.is_absolute() {
        return Err(ModelsDirError::NotAbsolute);
    }
    if !path.exists() {
        return Err(ModelsDirError::Missing);
    }
    if !path.is_dir() {
        return Err(ModelsDirError::NotADirectory);
    }
    let c = path.canonicalize().map_err(|_| ModelsDirError::Missing)?;
    let r = resource
        .canonicalize()
        .unwrap_or_else(|_| resource.to_path_buf());
    if c.starts_with(&r) {
        return Err(ModelsDirError::InsideAppBundle);
    }
    #[cfg(target_os = "macos")]
    if let Some(bundle) = r
        .parent()
        .and_then(Path::parent)
        .filter(|p| p.extension().is_some_and(|x| x == "app"))
    {
        if c.starts_with(bundle) {
            return Err(ModelsDirError::InsideAppBundle);
        }
    }
    let probe = c.join(format!(".frameflow-write-probe-{:016x}", rand_seed()));
    fs::write(&probe, b"x").map_err(|_| ModelsDirError::NotWritable)?;
    let _ = fs::remove_file(probe);
    Ok(c)
}
fn rand_seed() -> u64 {
    let mut bytes = [0u8; 8];
    getrandom::getrandom(&mut bytes).expect("secure random unavailable");
    u64::from_ne_bytes(bytes)
}
#[cfg(test)]
mod tests {
    use super::*;
    use tempfile::tempdir;
    #[test]
    fn roundtrip() {
        let d = tempdir().unwrap();
        let s = DesktopSettings {
            schema_version: 1,
            models_dir: Some(d.path().join("m")),
        };
        save_desktop_settings(d.path(), &s).unwrap();
        assert_eq!(load_desktop_settings(d.path()), s)
    }
    #[test]
    fn replaces_existing_file() {
        let d = tempdir().unwrap();
        let a = DesktopSettings {
            schema_version: 1,
            models_dir: Some(d.path().join("a")),
        };
        let b = DesktopSettings {
            schema_version: 1,
            models_dir: Some(d.path().join("b")),
        };
        save_desktop_settings(d.path(), &a).unwrap();
        save_desktop_settings(d.path(), &b).unwrap();
        assert_eq!(load_desktop_settings(d.path()), b);
    }
    #[test]
    fn corrupt_defaults() {
        let d = tempdir().unwrap();
        fs::write(d.path().join("desktop-settings.json"), b"{bad").unwrap();
        assert_eq!(load_desktop_settings(d.path()).models_dir, None)
    }
    #[test]
    fn validate() {
        let d = tempdir().unwrap();
        let m = d.path().join("models");
        fs::create_dir(&m).unwrap();
        let resource = d.path().join("bundle");
        fs::create_dir(&resource).unwrap();
        assert_eq!(
            validate_models_dir(&m, &resource).unwrap(),
            m.canonicalize().unwrap()
        );
        assert!(matches!(
            validate_models_dir(Path::new("relative"), d.path()),
            Err(ModelsDirError::NotAbsolute)
        ));
    }
}
