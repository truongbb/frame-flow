use frameflow_desktop::sidecar::{SidecarConfig, SidecarManager, SidecarState};
use std::{path::PathBuf, time::Duration};
use tokio::time::{sleep, Instant};

fn fixture(name: &str, args: &[&str]) -> (SidecarManager, tempfile::TempDir) {
    let dir = tempfile::tempdir().unwrap();
    let root = PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../../..");
    let mut command = vec![
        "python3".into(),
        root.join("tests/fixtures/sidecars")
            .join(name)
            .to_string_lossy()
            .into_owned(),
    ];
    command.extend(args.iter().map(|v| v.to_string()));
    let config = SidecarConfig {
        command,
        app_data: dir.path().into(),
        allowed_origins: vec!["tauri://localhost".into()],
        startup_timeout: Duration::from_secs(5),
        environment: vec![],
        env_remove: vec![],
    };
    (SidecarManager::new(config), dir)
}

#[cfg(unix)]
fn alive(pid: u32) -> bool {
    unsafe { libc::kill(pid as i32, 0) == 0 }
}

#[cfg(unix)]
async fn wait_gone(pid: u32) {
    let deadline = Instant::now() + Duration::from_secs(3);
    while alive(pid) && Instant::now() < deadline {
        sleep(Duration::from_millis(50)).await;
    }
    assert!(!alive(pid), "process {pid} still alive");
}

#[tokio::test]
async fn authenticated_health_and_graceful_shutdown() {
    let (manager, _dir) = fixture("fake_sidecar.py", &[]);
    assert!(matches!(manager.start().await, SidecarState::Ready { .. }));
    let conn = manager.connection().unwrap();
    let client = reqwest::Client::builder().no_proxy().build().unwrap();
    assert_eq!(
        client
            .get(format!("{}/health", conn.base_url))
            .send()
            .await
            .unwrap()
            .status(),
        401
    );
    assert_eq!(
        client
            .get(format!("{}/health", conn.base_url))
            .bearer_auth(&conn.token)
            .send()
            .await
            .unwrap()
            .status(),
        200
    );
    #[cfg(unix)]
    let pid = manager.pid().unwrap();
    manager.shutdown().await;
    assert!(manager.connection().is_none());
    #[cfg(unix)]
    wait_gone(pid).await;
}

#[cfg(unix)]
#[tokio::test]
async fn token_not_in_child_argv() {
    let (manager, _dir) = fixture("fake_sidecar.py", &[]);
    manager.start().await;
    let conn = manager.connection().unwrap();
    let output = std::process::Command::new("ps")
        .args(["-o", "args=", "-p", &manager.pid().unwrap().to_string()])
        .output()
        .unwrap();
    assert!(!String::from_utf8_lossy(&output.stdout).contains(&conn.token));
    manager.shutdown().await;
}

#[tokio::test]
async fn forced_kill_when_graceful_shutdown_ignored() {
    let (manager, _dir) = fixture("stubborn_sidecar.py", &[]);
    manager.start().await;
    #[cfg(unix)]
    let pid = manager.pid().unwrap();
    let started = Instant::now();
    manager.shutdown().await;
    assert!(started.elapsed() < Duration::from_secs(8));
    #[cfg(unix)]
    wait_gone(pid).await;
}

#[tokio::test]
async fn crash_after_ready_reports_exit_and_stderr() {
    let (manager, _dir) = fixture("crashing_sidecar.py", &[]);
    assert!(matches!(manager.start().await, SidecarState::Ready { .. }));
    let deadline = Instant::now() + Duration::from_secs(4);
    while matches!(manager.state(), SidecarState::Ready { .. }) && Instant::now() < deadline {
        sleep(Duration::from_millis(50)).await;
    }
    match manager.state() {
        SidecarState::Unavailable {
            exit_code,
            stderr_tail,
            ..
        } => {
            assert_eq!(exit_code, Some(7));
            assert!(stderr_tail.iter().any(|line| line.contains("boom")));
        }
        state => panic!("unexpected {state:?}"),
    }
}

#[tokio::test]
async fn busy_port_retries_once_then_unavailable() {
    let held = std::net::TcpListener::bind("127.0.0.1:0").unwrap();
    let dir = tempfile::tempdir().unwrap();
    let root = PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../../..");
    let marker = dir.path().join("attempts");
    let config = SidecarConfig {
        command: vec![
            "python3".into(),
            root.join("tests/fixtures/sidecars/fake_sidecar.py")
                .to_string_lossy()
                .into(),
        ],
        app_data: dir.path().into(),
        allowed_origins: vec![],
        startup_timeout: Duration::from_secs(5),
        environment: vec![
            (
                "FRAMEFLOW_SIDECAR_PORT".into(),
                held.local_addr().unwrap().port().to_string(),
            ),
            (
                "FRAMEFLOW_TEST_ATTEMPTS".into(),
                marker.to_string_lossy().into(),
            ),
        ],
        env_remove: vec![],
    };
    let manager = SidecarManager::new(config);
    assert!(
        matches!(manager.start().await,SidecarState::Unavailable {reason,..} if reason.contains("SIDECAR_BIND_FAILED"))
    );
    assert_eq!(std::fs::read_to_string(marker).unwrap().lines().count(), 2);
}

#[tokio::test]
async fn api_version_mismatch_is_incompatible() {
    for args in [["--api-version", "99"], ["--health-version", "99"]] {
        let (manager, _dir) = fixture("stubborn_sidecar.py", &args);
        assert_eq!(
            manager.start().await,
            SidecarState::Incompatible {
                expected_api_version: 1,
                actual_api_version: 99
            }
        );
        assert!(manager.pid().is_none());
    }
}

#[cfg(unix)]
#[tokio::test]
async fn drop_kills_child() {
    let (manager, _dir) = fixture("stubborn_sidecar.py", &[]);
    manager.start().await;
    let pid = manager.pid().unwrap();
    drop(manager);
    wait_gone(pid).await;
}

#[cfg(unix)]
#[tokio::test]
async fn forced_shutdown_kills_descendants() {
    let file = tempfile::NamedTempFile::new().unwrap();
    let file_path = file.path().to_str().unwrap();
    let (manager, _dir) = fixture("stubborn_sidecar.py", &["--grandchild-pid-file", file_path]);
    assert!(matches!(manager.start().await, SidecarState::Ready { .. }));
    let grandchild: u32 = std::fs::read_to_string(file.path())
        .unwrap()
        .parse()
        .unwrap();
    assert!(alive(grandchild));
    manager.shutdown().await;
    // A killed grandchild can briefly remain as an adopted zombie. It cannot
    // execute or retain resources beyond its process-table entry.
    let output = std::process::Command::new("ps")
        .args(["-o", "stat=", "-p", &grandchild.to_string()])
        .output()
        .unwrap();
    let stat = String::from_utf8_lossy(&output.stdout);
    assert!(
        !alive(grandchild) || stat.trim().starts_with('Z'),
        "descendant {grandchild} remains running: {stat}"
    );
}

#[tokio::test]
async fn restart_rotates_secret() {
    let (manager, _dir) = fixture("fake_sidecar.py", &[]);
    manager.start().await;
    let before = manager.connection().unwrap();
    assert!(matches!(
        manager.restart().await,
        SidecarState::Ready { .. }
    ));
    assert_ne!(before.token, manager.connection().unwrap().token);
    manager.shutdown().await;
}

#[tokio::test]
async fn stderr_redacts_launch_token() {
    let (manager, dir) = fixture("fake_sidecar.py", &["--mode", "leaky"]);
    manager.start().await;
    let token = manager.connection().unwrap().token;
    manager.shutdown().await;
    let log = std::fs::read_to_string(dir.path().join("logs/sidecar-stderr.log")).unwrap();
    assert!(log.contains("[REDACTED]"));
    assert!(!log.contains(&token));
}

#[tokio::test]
async fn launches_real_sidecar_when_configured() {
    if std::env::var_os("FRAMEFLOW_SIDECAR_CMD").is_none() {
        return;
    }
    let dir = tempfile::tempdir().unwrap();
    let manager = SidecarManager::new(SidecarConfig::from_environment(dir.path().into()).unwrap());
    let state = manager.start().await;
    assert!(matches!(state, SidecarState::Ready { .. }), "{state:?}");
    let conn = manager.connection().unwrap();
    let response = reqwest::Client::builder()
        .no_proxy()
        .build()
        .unwrap()
        .get(format!("{}/health", conn.base_url))
        .bearer_auth(conn.token)
        .send()
        .await
        .unwrap();
    assert_eq!(response.status(), 200);
    manager.shutdown().await;
}
