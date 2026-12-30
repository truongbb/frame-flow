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

/// Resolves a project-relative folder or file for "reveal in folder". Rejects absolute paths, any `..`, prefix or root
/// component and backslash-separated input; the canonical target must exist and stay inside the canonical root.
/// An empty `rel_path` means the project root itself.
pub fn validate_reveal_target(project_root: &Path, rel_path: &str) -> Result<PathBuf, ScopeError> {
    use std::path::Component;
    if rel_path.contains('\\') || rel_path.contains('\0') {
        return Err(ScopeError::OutsideRoot);
    }
    let rel = Path::new(rel_path);
    if rel.is_absolute()
        || rel
            .components()
            .any(|c| !matches!(c, Component::Normal(_) | Component::CurDir))
    {
        return Err(ScopeError::OutsideRoot);
    }
    let root = canonical(project_root)?;
    let target = canonical(&root.join(rel))?;
    if !target.starts_with(&root) {
        return Err(ScopeError::OutsideRoot);
    }
    Ok(target)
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
    fn grants_unicode_project_path_after_relocation() {
        let dir = tempfile::tempdir().unwrap();
        let original = dir.path().join("project");
        std::fs::create_dir(&original).unwrap();
        std::fs::write(original.join("thumbnail 01.jpg"), b"image").unwrap();
        let destination = dir.path().join("ổ khác");
        std::fs::create_dir(&destination).unwrap();
        let root = destination.join("Lữ Khách Đồng Quê");
        std::fs::rename(&original, &root).unwrap();
        let image = root.join("thumbnail 01.jpg");
        let app = tauri::test::mock_app();
        let scope = app.asset_protocol_scope();
        let granted = grant_file(&scope, &root, &image).unwrap();
        assert!(granted.ends_with(Path::new("ổ khác/Lữ Khách Đồng Quê/thumbnail 01.jpg")));
        #[cfg(windows)]
        assert!(!granted.to_str().unwrap().starts_with(r"\\?\"));
        assert!(scope.is_allowed(&granted));
        assert!(!scope.is_allowed(&root));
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
    #[test]
    fn reveal_accepts_root_and_nested_directory() {
        let dir = tempfile::tempdir().unwrap();
        let root = canonical(dir.path()).unwrap();
        assert_eq!(validate_reveal_target(dir.path(), "").unwrap(), root);
        std::fs::create_dir_all(dir.path().join("outputs/s1")).unwrap();
        assert_eq!(
            validate_reveal_target(dir.path(), "outputs/s1").unwrap(),
            root.join("outputs/s1")
        );
        std::fs::write(dir.path().join("outputs/s1/final.mp4"), b"v").unwrap();
        assert!(validate_reveal_target(dir.path(), "outputs/s1/final.mp4").is_ok());
    }
    #[test]
    fn reveal_rejects_parent_and_absolute_components() {
        let dir = tempfile::tempdir().unwrap();
        std::fs::create_dir_all(dir.path().join("outputs")).unwrap();
        for bad in [
            "../x",
            "/etc",
            "outputs/../../x",
            "outputs/..",
            "C:\\x",
            "outputs\\..\\..\\x",
        ] {
            assert!(
                matches!(
                    validate_reveal_target(dir.path(), bad),
                    Err(ScopeError::OutsideRoot)
                ),
                "{bad} must be rejected"
            );
        }
    }
    #[test]
    fn reveal_rejects_symlink_escape() {
        let root = tempfile::tempdir().unwrap();
        let outside = tempfile::tempdir().unwrap();
        std::fs::create_dir_all(root.path().join("outputs")).unwrap();
        #[cfg(unix)]
        let linked = std::os::unix::fs::symlink(outside.path(), root.path().join("outputs/link"));
        #[cfg(windows)]
        let linked =
            std::os::windows::fs::symlink_dir(outside.path(), root.path().join("outputs/link"));
        if linked.is_err() {
            return; // symlink creation not permitted on this machine
        }
        assert!(matches!(
            validate_reveal_target(root.path(), "outputs/link"),
            Err(ScopeError::OutsideRoot)
        ));
    }
    #[test]
    fn reveal_rejects_missing_path() {
        let dir = tempfile::tempdir().unwrap();
        assert!(matches!(
            validate_reveal_target(dir.path(), "outputs/nope"),
            Err(ScopeError::Missing)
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
