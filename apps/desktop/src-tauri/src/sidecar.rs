use crate::process_tree::{self, ProcessTree};
use crate::{
    desktop_settings::{default_models_dir, DesktopSettings},
    runtime_manifest::{load_runtime_manifest, resolve_argv, validate_manifest_for_host},
};
use base64::{engine::general_purpose::URL_SAFE_NO_PAD, Engine};
use serde::{Deserialize, Serialize};
use std::{
    collections::VecDeque,
    path::PathBuf,
    process::Stdio,
    sync::{Arc, Mutex},
    time::Duration,
};
use tokio::{
    io::{AsyncBufReadExt, AsyncWriteExt, BufReader},
    process::{Child, ChildStdin, Command},
    time::{sleep, Instant},
};

pub const EXPECTED_API_VERSION: u32 = 1;
type StateListener = Arc<dyn Fn(SidecarState) + Send + Sync>;

#[derive(Clone, Debug, Serialize, Deserialize, PartialEq, Eq)]
#[serde(tag = "state", rename_all = "snake_case")]
pub enum SidecarState {
    Starting,
    Ready {
        port: u16,
    },
    Unavailable {
        reason: String,
        exit_code: Option<i32>,
        stderr_tail: Vec<String>,
    },
    Incompatible {
        expected_api_version: u32,
        actual_api_version: u32,
    },
    ShuttingDown,
}

#[derive(Clone, Serialize)]
pub struct SidecarConnection {
    pub base_url: String,
    pub ws_url: String,
    pub token: String,
    pub state: SidecarState,
}

#[derive(Debug, Deserialize)]
pub struct ReadyInfo {
    pub port: u16,
    pub pid: u32,
    pub api_version: u32,
    pub schema_version: u32,
}

#[derive(Debug, thiserror::Error)]
#[error("invalid sidecar readiness line")]
pub struct ReadyLineError;

pub fn parse_ready_line(line: &str) -> Result<ReadyInfo, ReadyLineError> {
    let payload = line
        .strip_prefix("FRAMEFLOW_READY ")
        .ok_or(ReadyLineError)?;
    let ready: ReadyInfo = serde_json::from_str(payload).map_err(|_| ReadyLineError)?;
    if ready.port == 0 || ready.pid == 0 {
        return Err(ReadyLineError);
    }
    Ok(ready)
}

pub fn generate_token() -> Result<String, String> {
    let mut bytes = [0; 32];
    getrandom::getrandom(&mut bytes).map_err(|_| "secure token generation failed".to_owned())?;
    Ok(URL_SAFE_NO_PAD.encode(bytes))
}

/// The first launch loads large libraries from disk, which took over a minute on a busy Mac.
/// An engine that exits is reported at once, so this only bounds one that hangs.
const STARTUP_TIMEOUT: Duration = Duration::from_secs(180);

#[derive(Clone)]
pub struct SidecarConfig {
    pub command: Vec<String>,
    pub app_data: PathBuf,
    pub allowed_origins: Vec<String>,
    pub startup_timeout: Duration,
    /// Extra environment is primarily useful for deterministic lifecycle fixtures.
    pub environment: Vec<(String, String)>,
    pub env_remove: Vec<String>,
}
#[derive(Clone)]
pub struct AppPaths {
    pub resource_dir: PathBuf,
    pub app_data_dir: PathBuf,
    pub app_local_data_dir: PathBuf,
}

impl SidecarConfig {
    pub fn from_environment(app_data: PathBuf) -> Result<Self, String> {
        let command: Vec<String> = if cfg!(debug_assertions) {
            match std::env::var("FRAMEFLOW_SIDECAR_CMD") {
                Ok(value) => serde_json::from_str(&value)
                    .map_err(|_| "FRAMEFLOW_SIDECAR_CMD must be a JSON argv array".to_owned())?,
                Err(_) => Vec::new(),
            }
        } else {
            Vec::new()
        };
        let mut allowed_origins = vec![
            "tauri://localhost".into(),
            "http://tauri.localhost".into(),
            "https://tauri.localhost".into(),
        ];
        if cfg!(debug_assertions) {
            allowed_origins.push("http://localhost:1420".into());
        }
        Ok(Self {
            command,
            app_data,
            allowed_origins,
            // The bundled PBS runtime may spend tens of seconds importing its
            // provider SDKs on a cold launch before it emits FRAMEFLOW_READY.
            startup_timeout: STARTUP_TIMEOUT,
            environment: Vec::new(),
            env_remove: Vec::new(),
        })
    }
    pub fn bundled(paths: &AppPaths, settings: &DesktopSettings) -> Result<Self, String> {
        let m = load_runtime_manifest(&paths.resource_dir)
            .map_err(|e| format!("runtime manifest: {e}"))?;
        validate_manifest_for_host(&paths.resource_dir, &m)
            .map_err(|e| format!("runtime manifest: {e}"))?;
        let argv = resolve_argv(&paths.resource_dir, &m.sidecar_argv);
        let ffmpeg = paths.resource_dir.join(&m.ffmpeg_dir);
        let tools = paths.resource_dir.join(&m.bundled_tools_dir);
        let models = settings
            .models_dir
            .clone()
            .unwrap_or_else(|| default_models_dir(&paths.app_local_data_dir));
        let mut environment = m.env.into_iter().collect::<Vec<_>>();
        environment.extend([
            // AI Recap Studio ships in the desktop build. Keep the environment
            // override here so the runtime manifest contract stays unchanged;
            // local sidecar/test launches can still opt in explicitly.
            (String::from("FRAMEFLOW_AI_RECAP_STUDIO"), String::from("1")),
            (
                String::from("FRAMEFLOW_FFMPEG_DIR"),
                ffmpeg.to_string_lossy().into_owned(),
            ),
            (
                String::from("FRAMEFLOW_BUNDLED_TOOLS_DIR"),
                tools.to_string_lossy().into_owned(),
            ),
            (
                String::from("FRAMEFLOW_MODELS_DIR"),
                models.to_string_lossy().into_owned(),
            ),
        ]);
        Ok(Self {
            command: argv,
            app_data: paths.app_data_dir.clone(),
            allowed_origins: vec![
                "tauri://localhost".into(),
                "http://tauri.localhost".into(),
                "https://tauri.localhost".into(),
            ],
            // Keep the installed app tolerant of a cold Python import while
            // still failing promptly on a genuinely unavailable sidecar.
            startup_timeout: STARTUP_TIMEOUT,
            environment,
            env_remove: [
                "PYTHONPATH",
                "PYTHONHOME",
                "PYTHONSTARTUP",
                "PYTHONUSERBASE",
                "VIRTUAL_ENV",
                "CONDA_PREFIX",
            ]
            .into_iter()
            .map(String::from)
            .collect(),
        })
    }
}

struct ManagedProcess {
    child: Child,
    stdin: Option<ChildStdin>,
    tree: ProcessTree,
}
struct Inner {
    config: Mutex<SidecarConfig>,
    state: Mutex<SidecarState>,
    connection: Mutex<Option<SidecarConnection>>,
    process: Mutex<Option<ManagedProcess>>,
    stderr: Mutex<VecDeque<String>>,
    listener: Mutex<Option<StateListener>>,
    operation: tokio::sync::Mutex<()>,
    client: reqwest::Client,
}

impl Drop for Inner {
    fn drop(&mut self) {
        if let Some(mut process) = self.process.get_mut().unwrap().take() {
            process.stdin.take();
            process.tree.terminate();
            let _ = process.child.start_kill();
        }
    }
}

#[derive(Clone)]
pub struct SidecarManager {
    inner: Arc<Inner>,
}

impl SidecarManager {
    pub fn new(config: SidecarConfig) -> Self {
        Self {
            inner: Arc::new(Inner {
                config: Mutex::new(config),
                state: Mutex::new(SidecarState::Starting),
                connection: Mutex::new(None),
                process: Mutex::new(None),
                stderr: Mutex::new(VecDeque::new()),
                listener: Mutex::new(None),
                operation: tokio::sync::Mutex::new(()),
                client: reqwest::Client::builder()
                    .no_proxy()
                    .timeout(Duration::from_secs(2))
                    .build()
                    .expect("HTTP client initialization"),
            }),
        }
    }

    pub fn set_listener(&self, listener: impl Fn(SidecarState) + Send + Sync + 'static) {
        *self.inner.listener.lock().unwrap() = Some(Arc::new(listener));
    }

    fn set_state(&self, state: SidecarState) {
        *self.inner.state.lock().unwrap() = state.clone();
        let listener = self.inner.listener.lock().unwrap().clone();
        if let Some(listener) = listener {
            listener(state);
        }
    }

    pub fn state(&self) -> SidecarState {
        self.inner.state.lock().unwrap().clone()
    }
    pub fn connection(&self) -> Option<SidecarConnection> {
        if !matches!(self.state(), SidecarState::Ready { .. }) {
            return None;
        }
        self.inner.connection.lock().unwrap().clone()
    }
    pub fn pid(&self) -> Option<u32> {
        self.inner
            .process
            .lock()
            .unwrap()
            .as_ref()
            .and_then(|p| p.child.id())
    }

    fn unavailable(&self, reason: impl Into<String>, exit_code: Option<i32>) -> SidecarState {
        let state = SidecarState::Unavailable {
            reason: reason.into(),
            exit_code,
            stderr_tail: self.inner.stderr.lock().unwrap().iter().cloned().collect(),
        };
        self.set_state(state.clone());
        state
    }

    pub async fn start(&self) -> SidecarState {
        let _operation = self.inner.operation.lock().await;
        self.start_locked().await
    }
    async fn start_locked(&self) -> SidecarState {
        if self.inner.process.lock().unwrap().is_some() {
            return self.state();
        }
        self.set_state(SidecarState::Starting);
        self.inner.stderr.lock().unwrap().clear();
        if self.inner.config.lock().unwrap().command.is_empty() {
            return self.unavailable("sidecar not bundled", None);
        }
        for attempt in 0..2 {
            match self.launch().await {
                Ok(ready) => {
                    let state = SidecarState::Ready { port: ready.port };
                    self.set_state(state.clone());
                    self.watch();
                    return state;
                }
                Err(LaunchError::Incompatible(actual)) => {
                    self.force_stop().await;
                    let state = SidecarState::Incompatible {
                        expected_api_version: EXPECTED_API_VERSION,
                        actual_api_version: actual,
                    };
                    self.set_state(state.clone());
                    return state;
                }
                Err(LaunchError::Failed {
                    reason,
                    exit_code,
                    retry,
                }) => {
                    self.force_stop().await;
                    if attempt == 0 && retry {
                        continue;
                    }
                    return self.unavailable(reason, exit_code);
                }
            }
        }
        unreachable!()
    }

    async fn launch(&self) -> Result<ReadyInfo, LaunchError> {
        let config = self.inner.config.lock().unwrap().clone();
        let token = generate_token().map_err(LaunchError::fatal)?;
        let mut command = Command::new(&config.command[0]);
        for key in &config.env_remove {
            command.env_remove(key);
        }
        command
            .args(&config.command[1..])
            .envs(config.environment.iter().cloned())
            .env("FRAMEFLOW_API_TOKEN", &token)
            .env("FRAMEFLOW_APP_DATA", &config.app_data)
            .env(
                "FRAMEFLOW_ALLOWED_ORIGINS",
                config.allowed_origins.join(","),
            )
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(Stdio::piped());
        process_tree::configure(&mut command);
        let mut child = command
            .spawn()
            .map_err(|e| LaunchError::fatal(format!("sidecar spawn failed: {e}")))?;
        let tree = match ProcessTree::attach(&child) {
            Ok(tree) => tree,
            Err(e) => {
                let _ = child.kill().await;
                return Err(LaunchError::fatal(format!(
                    "sidecar process isolation failed: {e}"
                )));
            }
        };
        let stdout = child.stdout.take().unwrap();
        let stderr = child.stderr.take().unwrap();
        let stdin = child.stdin.take();
        *self.inner.process.lock().unwrap() = Some(ManagedProcess { child, stdin, tree });
        let weak = Arc::downgrade(&self.inner);
        let log_path = config.app_data.join("logs/sidecar-stderr.log");
        let redaction_token = token.clone();
        tokio::spawn(async move {
            if let Some(parent) = log_path.parent() {
                let _ = tokio::fs::create_dir_all(parent).await;
            }
            let mut file = tokio::fs::OpenOptions::new()
                .create(true)
                .append(true)
                .open(log_path)
                .await
                .ok();
            let mut lines = BufReader::new(stderr).lines();
            while let Ok(Some(line)) = lines.next_line().await {
                let line = line.replace(&redaction_token, "[REDACTED]");
                if let Some(inner) = weak.upgrade() {
                    let mut tail = inner.stderr.lock().unwrap();
                    tail.push_back(line.clone());
                    if tail.len() > 200 {
                        tail.pop_front();
                    }
                } else {
                    break;
                }
                if let Some(file) = file.as_mut() {
                    let _ = file.write_all(format!("{line}\n").as_bytes()).await;
                }
            }
        });
        let deadline = Instant::now() + config.startup_timeout;
        let mut lines = BufReader::new(stdout).lines();
        let ready = loop {
            let next = tokio::time::timeout_at(deadline, lines.next_line()).await;
            match next {
                Err(_) => return Err(LaunchError::fatal("sidecar readiness timeout")),
                Ok(Err(_)) => return Err(LaunchError::fatal("sidecar stdout read failed")),
                Ok(Ok(None)) => {
                    let code = self.exit_code().await;
                    return Err(LaunchError::Failed {
                        reason: "sidecar exited before readiness".into(),
                        exit_code: code,
                        retry: true,
                    });
                }
                Ok(Ok(Some(line))) if line.starts_with("FRAMEFLOW_ERROR ") => {
                    let message = line
                        .strip_prefix("FRAMEFLOW_ERROR ")
                        .unwrap()
                        .replace(&token, "[REDACTED]");
                    let code = self.exit_code().await;
                    return Err(LaunchError::Failed {
                        reason: message,
                        exit_code: code,
                        retry: true,
                    });
                }
                Ok(Ok(Some(line))) if line.starts_with("FRAMEFLOW_READY ") => {
                    break parse_ready_line(&line)
                        .map_err(|_| LaunchError::fatal("malformed sidecar readiness line"))?
                }
                _ => {}
            }
        };
        // Always drain stdout, including on a failed health check.
        tokio::spawn(async move { while let Ok(Some(_)) = lines.next_line().await {} });
        if ready.api_version != EXPECTED_API_VERSION {
            return Err(LaunchError::Incompatible(ready.api_version));
        }
        let base_url = format!("http://127.0.0.1:{}", ready.port);
        loop {
            if Instant::now() >= deadline {
                return Err(LaunchError::fatal("sidecar health timeout"));
            }
            if let Some(code) = self.try_exit() {
                return Err(LaunchError::Failed {
                    reason: "sidecar exited before health readiness".into(),
                    exit_code: code,
                    retry: true,
                });
            }
            if let Ok(response) = self
                .inner
                .client
                .get(format!("{base_url}/health"))
                .bearer_auth(&token)
                .send()
                .await
            {
                if response.status().is_success() {
                    if let Ok(health) = response.json::<Health>().await {
                        if health.api_version != EXPECTED_API_VERSION {
                            return Err(LaunchError::Incompatible(health.api_version));
                        }
                        break;
                    }
                }
            }
            sleep(Duration::from_millis(200)).await;
        }
        *self.inner.connection.lock().unwrap() = Some(SidecarConnection {
            base_url,
            ws_url: format!("ws://127.0.0.1:{}/events", ready.port),
            token,
            state: SidecarState::Ready { port: ready.port },
        });
        Ok(ready)
    }

    fn try_exit(&self) -> Option<Option<i32>> {
        self.inner
            .process
            .lock()
            .unwrap()
            .as_mut()
            .and_then(|p| p.child.try_wait().ok().flatten())
            .map(|status| status.code())
    }

    async fn exit_code(&self) -> Option<i32> {
        // FRAMEFLOW_ERROR can precede the process exit by a few milliseconds.
        for _ in 0..10 {
            if let Some(code) = self.try_exit() {
                return code;
            }
            sleep(Duration::from_millis(10)).await;
        }
        None
    }

    fn watch(&self) {
        let weak = Arc::downgrade(&self.inner);
        let watched_pid = self.pid();
        tokio::spawn(async move {
            loop {
                sleep(Duration::from_millis(50)).await;
                let Some(inner) = weak.upgrade() else {
                    break;
                };
                let manager = Self { inner };
                if !matches!(manager.state(), SidecarState::Ready { .. })
                    || manager.pid() != watched_pid
                {
                    break;
                }
                if let Some(code) = manager.try_exit() {
                    // Let the stderr reader consume the pipe's final buffered lines.
                    sleep(Duration::from_millis(20)).await;
                    if matches!(manager.state(), SidecarState::Ready { .. }) {
                        manager.inner.process.lock().unwrap().take();
                        manager.inner.connection.lock().unwrap().take();
                        manager.unavailable("sidecar exited unexpectedly", code);
                    }
                    break;
                }
            }
        });
    }

    async fn force_stop(&self) {
        let process = self.inner.process.lock().unwrap().take();
        if let Some(mut process) = process {
            process.stdin.take();
            process.tree.terminate();
            let _ = process.child.wait().await;
        }
        self.inner.connection.lock().unwrap().take();
    }

    pub fn terminate_now(&self) {
        if let Some(mut process) = self.inner.process.lock().unwrap().take() {
            process.stdin.take();
            process.tree.terminate();
            let _ = process.child.start_kill();
        }
        self.inner.connection.lock().unwrap().take();
    }

    pub async fn shutdown(&self) {
        let _operation = self.inner.operation.lock().await;
        self.shutdown_locked().await;
    }
    async fn shutdown_locked(&self) {
        self.set_state(SidecarState::ShuttingDown);
        let connection = self.inner.connection.lock().unwrap().take();
        if let Some(connection) = connection {
            let _ = self
                .inner
                .client
                .post(format!("{}/shutdown", connection.base_url))
                .bearer_auth(connection.token)
                .send()
                .await;
        }
        if let Some(process) = self.inner.process.lock().unwrap().as_mut() {
            process.stdin.take();
        }
        let deadline = Instant::now() + Duration::from_secs(5);
        while Instant::now() < deadline {
            let running = self.inner.process.lock().unwrap().is_some();
            if !running || self.try_exit().is_some() {
                break;
            }
            sleep(Duration::from_millis(50)).await;
        }
        self.force_stop().await;
    }

    pub async fn restart(&self) -> SidecarState {
        let config = self.config();
        self.restart_with(config).await
    }
    pub async fn restart_with(&self, config: SidecarConfig) -> SidecarState {
        let _operation = self.inner.operation.lock().await;
        self.shutdown_locked().await;
        *self.inner.config.lock().unwrap() = config;
        self.start_locked().await
    }
    pub fn config(&self) -> SidecarConfig {
        self.inner.config.lock().unwrap().clone()
    }
    pub fn set_unavailable(&self, reason: String) {
        self.unavailable(reason, None);
    }
}

#[derive(Deserialize)]
struct Health {
    api_version: u32,
}
enum LaunchError {
    Incompatible(u32),
    Failed {
        reason: String,
        exit_code: Option<i32>,
        retry: bool,
    },
}
impl LaunchError {
    fn fatal(reason: impl Into<String>) -> Self {
        Self::Failed {
            reason: reason.into(),
            exit_code: None,
            retry: false,
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn parses_ready_line() {
        let r = parse_ready_line(
            r#"FRAMEFLOW_READY {"port":51234,"pid":42,"api_version":1,"schema_version":3}"#,
        )
        .unwrap();
        assert_eq!(
            (r.port, r.pid, r.api_version, r.schema_version),
            (51234, 42, 1, 3)
        );
    }
    #[test]
    fn rejects_malformed_ready_line() {
        for line in [
            "FRAMEFLOW_READY {}",
            "hello",
            r#"FRAMEFLOW_READY {"port":0,"pid":1,"api_version":1,"schema_version":1}"#,
        ] {
            assert!(parse_ready_line(line).is_err());
        }
    }
    #[test]
    fn generated_token_is_43_url_safe_chars_and_unique() {
        let a = generate_token().unwrap();
        let b = generate_token().unwrap();
        assert_eq!(a.len(), 43);
        assert_ne!(a, b);
        assert!(a
            .chars()
            .all(|c| c.is_ascii_alphanumeric() || c == '-' || c == '_'));
    }
}
