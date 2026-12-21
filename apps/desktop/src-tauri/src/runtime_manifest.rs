use serde::Deserialize;
use std::{
    collections::BTreeMap,
    fs,
    path::{Path, PathBuf},
};

pub const RUNTIME_MANIFEST_SCHEMA_VERSION: u32 = 1;
#[derive(Debug, Deserialize, Clone)]
pub struct RuntimeManifest {
    pub schema_version: u32,
    pub mechanism: String,
    pub target: String,
    pub app_version: String,
    pub sidecar_argv: Vec<String>,
    pub cli_argv: Vec<String>,
    pub ffmpeg_dir: String,
    pub bundled_tools_dir: String,
    pub env: BTreeMap<String, String>,
}
#[derive(Debug, thiserror::Error)]
pub enum ManifestError {
    #[error("runtime manifest is missing")]
    Missing,
    #[error("runtime manifest is malformed: {0}")]
    Malformed(String),
    #[error("unsupported runtime manifest schema {0}")]
    UnsupportedSchema(u32),
    #[error("unsafe runtime manifest path: {0}")]
    UnsafePath(String),
    #[error("disallowed runtime environment key: {0}")]
    DisallowedEnv(String),
}
fn safe_relative(value: &str) -> Result<PathBuf, ManifestError> {
    let p = Path::new(value);
    if value.is_empty()
        || value.contains(':')
        || p.is_absolute()
        || value.contains('\\')
        || p.components().any(|c| {
            matches!(
                c,
                std::path::Component::ParentDir
                    | std::path::Component::RootDir
                    | std::path::Component::Prefix(_)
                    | std::path::Component::CurDir
            )
        })
    {
        return Err(ManifestError::UnsafePath(value.into()));
    }
    Ok(p.to_path_buf())
}
fn host_target() -> &'static str {
    if cfg!(all(target_os = "macos", target_arch = "aarch64")) {
        "aarch64-apple-darwin"
    } else if cfg!(all(target_os = "windows", target_arch = "x86_64")) {
        "x86_64-pc-windows-msvc"
    } else {
        "unknown"
    }
}
pub fn validate_manifest_for_host(
    resource_dir: &Path,
    m: &RuntimeManifest,
) -> Result<(), ManifestError> {
    if m.target != host_target() {
        return Err(ManifestError::Malformed(format!(
            "runtime target {} does not match host {}",
            m.target,
            host_target()
        )));
    }
    let exe = match (m.mechanism.as_str(), m.target.as_str()) {
        ("pyinstaller", "aarch64-apple-darwin") => "runtime/sidecar/frameflow-sidecar",
        ("pyinstaller", "x86_64-pc-windows-msvc") => "runtime/sidecar/frameflow-sidecar.exe",
        ("pbs-uv", "aarch64-apple-darwin") => "runtime/python/bin/python3",
        ("pbs-uv", "x86_64-pc-windows-msvc") => "runtime/python/python.exe",
        _ => {
            return Err(ManifestError::Malformed(
                "unsupported runtime mechanism/target".into(),
            ))
        }
    };
    let (s, c) = if m.mechanism == "pbs-uv" {
        (
            vec![exe, "-I", "-B", "-X", "utf8", "-m", "frameflow.sidecar"],
            vec![exe, "-I", "-B", "-X", "utf8", "-m", "frameflow"],
        )
    } else {
        (vec![exe], vec![exe])
    };
    if m.sidecar_argv != s || m.cli_argv != c {
        return Err(ManifestError::Malformed(
            "runtime argv does not match mechanism/target".into(),
        ));
    }
    if m.env.len() != 1
        || m.env.get("FRAMEFLOW_RUNTIME_MECHANISM").map(String::as_str)
            != Some(m.mechanism.as_str())
    {
        return Err(ManifestError::Malformed(
            "runtime environment does not match mechanism".into(),
        ));
    }
    if m.ffmpeg_dir != "ffmpeg" || m.bundled_tools_dir != "tools" {
        return Err(ManifestError::Malformed(
            "tool directory names do not match runtime contract".into(),
        ));
    }
    let root = resource_dir
        .canonicalize()
        .map_err(|e| ManifestError::Malformed(e.to_string()))?;
    for rel in [
        &m.sidecar_argv[0],
        &m.cli_argv[0],
        &m.ffmpeg_dir,
        &m.bundled_tools_dir,
    ] {
        let p = resource_dir
            .join(rel)
            .canonicalize()
            .map_err(|e| ManifestError::Malformed(format!("bundle path {rel}: {e}")))?;
        if !p.starts_with(&root) {
            return Err(ManifestError::UnsafePath(rel.clone()));
        }
    }
    if !resource_dir.join(&m.sidecar_argv[0]).is_file()
        || !resource_dir.join(&m.ffmpeg_dir).is_dir()
        || !resource_dir.join(&m.bundled_tools_dir).is_dir()
    {
        return Err(ManifestError::Malformed(
            "runtime executable must be file; ffmpeg/tools must be directories".into(),
        ));
    }
    Ok(())
}
pub fn load_runtime_manifest(resource_dir: &Path) -> Result<RuntimeManifest, ManifestError> {
    let path = resource_dir.join("runtime/manifest.json");
    let raw = fs::read_to_string(&path).map_err(|e| {
        if e.kind() == std::io::ErrorKind::NotFound {
            ManifestError::Missing
        } else {
            ManifestError::Malformed(e.to_string())
        }
    })?;
    let m: RuntimeManifest =
        serde_json::from_str(&raw).map_err(|e| ManifestError::Malformed(e.to_string()))?;
    if m.schema_version != RUNTIME_MANIFEST_SCHEMA_VERSION {
        return Err(ManifestError::UnsupportedSchema(m.schema_version));
    }
    if m.sidecar_argv.is_empty() || m.cli_argv.is_empty() {
        return Err(ManifestError::Malformed("argv must not be empty".into()));
    }
    for v in [
        &m.sidecar_argv[0],
        &m.cli_argv[0],
        &m.ffmpeg_dir,
        &m.bundled_tools_dir,
    ] {
        safe_relative(v)?;
    }
    for k in m.env.keys() {
        if k != "FRAMEFLOW_RUNTIME_MECHANISM" {
            return Err(ManifestError::DisallowedEnv(k.clone()));
        }
    }
    Ok(m)
}
pub fn resolve_argv(resource_dir: &Path, argv: &[String]) -> Vec<String> {
    argv.iter()
        .enumerate()
        .map(|(i, v)| {
            if i == 0 {
                resource_dir.join(v).to_string_lossy().into_owned()
            } else {
                v.clone()
            }
        })
        .collect()
}
#[cfg(test)]
mod tests {
    use super::*;
    use tempfile::tempdir;
    fn write(d: &Path, v: &str) {
        fs::create_dir_all(d.join("runtime")).unwrap();
        fs::write(d.join("runtime/manifest.json"), v).unwrap();
    }
    const BASE: &str = r#"{"schema_version":1,"mechanism":"pbs-uv","target":"aarch64-apple-darwin","app_version":"0.1","sidecar_argv":["runtime/python/bin/python3","-I","-B","-X","utf8","-m","frameflow.sidecar"],"cli_argv":["runtime/python/bin/python3","-I","-B","-X","utf8","-m","frameflow"],"ffmpeg_dir":"ffmpeg","bundled_tools_dir":"tools","env":{"FRAMEFLOW_RUNTIME_MECHANISM":"pbs-uv"}}"#;
    #[test]
    fn parses_and_resolves() {
        let d = tempdir().unwrap();
        write(d.path(), BASE);
        let m = load_runtime_manifest(d.path()).unwrap();
        assert_eq!(
            resolve_argv(d.path(), &m.sidecar_argv)[0],
            d.path()
                .join("runtime/python/bin/python3")
                .to_string_lossy()
        );
    }
    #[test]
    fn rejects_unsafe() {
        for v in ["/usr/bin/x", "../x", "", ".", "./runtime/python", "C:x"] {
            let d = tempdir().unwrap();
            let s = BASE.replace("runtime/python/bin/python3", v);
            write(d.path(), &s);
            assert!(matches!(
                load_runtime_manifest(d.path()),
                Err(ManifestError::UnsafePath(_))
            ));
        }
    }
    #[test]
    fn rejects_schema_and_env() {
        let d = tempdir().unwrap();
        write(
            d.path(),
            &BASE.replace("\"schema_version\":1", "\"schema_version\":2"),
        );
        assert!(matches!(
            load_runtime_manifest(d.path()),
            Err(ManifestError::UnsupportedSchema(2))
        ));
        let d = tempdir().unwrap();
        write(
            d.path(),
            &BASE.replace("FRAMEFLOW_RUNTIME_MECHANISM", "PYTHONPATH"),
        );
        assert!(matches!(
            load_runtime_manifest(d.path()),
            Err(ManifestError::DisallowedEnv(_))
        ));
    }
}
