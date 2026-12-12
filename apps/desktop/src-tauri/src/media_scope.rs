use std::path::{Path, PathBuf};

#[derive(Debug, thiserror::Error)]
pub enum ScopeError {
    #[error("media file or project root does not exist")]
    Missing,
    #[error("media path is outside the project root")]
    OutsideRoot,
    #[error("media path is not a file")]
    NotAFile,
    #[error("could not grant media access: {0}")]
    Grant(String),
}

fn canonical(path: &Path) -> Result<PathBuf, ScopeError> {
    let path = std::fs::canonicalize(path).map_err(|_| ScopeError::Missing)?;
    #[cfg(windows)]
    {
        // Tauri's asset URLs use regular Windows/UNC paths, not verbatim prefixes.
        let value = path.to_string_lossy();
        if let Some(rest) = value.strip_prefix(r"\\?\UNC\") {
            return Ok(PathBuf::from(format!(r"\\{rest}")));
        }
        if let Some(rest) = value.strip_prefix(r"\\?\") {
            return Ok(PathBuf::from(rest));
        }
    }
    Ok(path)
}

pub fn validate_grant(project_root: &Path, file_path: &Path) -> Result<PathBuf, ScopeError> {
    let root = canonical(project_root)?;
    let file = canonical(file_path)?;
    if !file.starts_with(&root) {
        return Err(ScopeError::OutsideRoot);
    }
    if !file.metadata().map_err(|_| ScopeError::Missing)?.is_file() {
        return Err(ScopeError::NotAFile);
    }
    Ok(file)
}

pub fn grant_file(
    scope: &tauri::scope::fs::Scope,
    project_root: &Path,
    file_path: &Path,
) -> Result<PathBuf, ScopeError> {
    let canonical = validate_grant(project_root, file_path)?;
    scope
        .allow_file(&canonical)
        .map_err(|e| ScopeError::Grant(e.to_string()))?;
    Ok(canonical)
}

#[cfg(test)]
mod tests {
    use super::*;
    use tauri::Manager;
    #[test]
    fn grants_exact_file_only() {
        let dir = tempfile::tempdir().unwrap();
        let a = dir.path().join("a.mp4");
        let b = dir.path().join("b.mp4");
        std::fs::write(&a, b"a").unwrap();
        std::fs::write(&b, b"b").unwrap();
        let app = tauri::test::mock_app();
        let scope = app.asset_protocol_scope();
        let canonical = grant_file(&scope, dir.path(), &a).unwrap();
        assert!(scope.is_allowed(canonical));
        assert!(!scope.is_allowed(&b));
        assert!(!scope.is_allowed(dir.path()));
    }
    #[test]
    fn rejects_directory() {
        let dir = tempfile::tempdir().unwrap();
        assert!(matches!(
            validate_grant(dir.path(), dir.path()),
            Err(ScopeError::NotAFile)
        ));
    }
    #[test]
    fn rejects_missing_file() {
        let dir = tempfile::tempdir().unwrap();
        assert!(matches!(
            validate_grant(dir.path(), &dir.path().join("missing")),
            Err(ScopeError::Missing)
        ));
    }
    #[test]
    fn rejects_path_outside_root() {
        let root = tempfile::tempdir().unwrap();
        let outside = tempfile::NamedTempFile::new().unwrap();
        assert!(matches!(
            validate_grant(root.path(), outside.path()),
            Err(ScopeError::OutsideRoot)
        ));
    }
    #[cfg(unix)]
    #[test]
    fn rejects_symlink_escape() {
        let root = tempfile::tempdir().unwrap();
        let outside = tempfile::NamedTempFile::new().unwrap();
        let link = root.path().join("link.mp4");
        std::os::unix::fs::symlink(outside.path(), &link).unwrap();
        assert!(matches!(
            validate_grant(root.path(), &link),
            Err(ScopeError::OutsideRoot)
        ));
    }
}
