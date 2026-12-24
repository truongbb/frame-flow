from datetime import UTC, datetime
from pathlib import Path

import pytest


@pytest.fixture(autouse=True)
def _no_real_ollama(monkeypatch):
    """Tests never reach a real Ollama daemon: the default loopback port is a closed one."""
    from frameflow.providers import translation_ollama

    monkeypatch.setattr(translation_ollama, "DEFAULT_BASE_URL", "http://127.0.0.1:9")


from frameflow.db.connection import Database
from frameflow.db.migrate import migrate
from frameflow.db.repositories.artifacts import insert_artifact
from frameflow.db.repositories.batches import insert_batch
from frameflow.db.repositories.extractions import insert_extraction
from frameflow.db.repositories.presets import insert_preset, insert_preset_asset
from frameflow.db.repositories.projects import insert_project
from frameflow.db.repositories.segments import insert_segments
from frameflow.db.repositories.sources import insert_source_video, set_active_extraction
from frameflow.domain.artifact import Artifact
from frameflow.domain.batch import Batch
from frameflow.domain.enums import JobAttemptState, JobState
from frameflow.domain.extraction import Extraction
from frameflow.domain.hashing import sha256_bytes, sha256_json
from frameflow.domain.preset import Preset, PresetAsset, default_preset_value
from frameflow.domain.project import Project
from frameflow.domain.segment import Segment, segment_content_hash
from frameflow.domain.source import SourceVideo
from frameflow.domain.time import FrozenClock
from frameflow.domain.types import new_id
from frameflow.jobs.events import EventPublisher
from frameflow.jobs.service import (
    cancel_job,
    create_job,
    enqueue_job,
    start_attempt,
    transition_job,
)


@pytest.fixture
def frozen_clock():
    return FrozenClock(datetime(2026, 12, 11, 8, tzinfo=UTC))


@pytest.fixture
def app_data_dir(tmp_path):
    p = tmp_path / "app-data"
    for d in ["logs", "presets", "tmp"]:
        (p / d).mkdir(parents=True)
    return p


@pytest.fixture
def publisher(frozen_clock):
    return EventPublisher(frozen_clock, record=True)


@pytest.fixture
def app_db(app_data_dir, publisher, frozen_clock):
    db = Database(app_data_dir / "frameflow.db", publisher=publisher, clock=frozen_clock)
    migrate(db)
    yield db
    db.close()


@pytest.fixture
def project_root(tmp_path):
    p = tmp_path / "Dự án thử"
    p.mkdir()
    return p


@pytest.fixture
def project(app_db, project_root):
    with app_db.transaction() as tx:
        return insert_project(
            tx,
            Project(
                id=new_id(),
                name="Project",
                root_path=str(project_root),
                created_at=tx.now_iso,
                updated_at=tx.now_iso,
            ),
        )


@pytest.fixture
def make_project(app_db, tmp_path):
    def make(**overrides):
        root = tmp_path / new_id()
        root.mkdir()
        with app_db.transaction() as tx:
            return insert_project(
                tx,
                Project(
                    **{
                        "id": new_id(),
                        "name": "Project",
                        "root_path": str(root),
                        "created_at": tx.now_iso,
                        "updated_at": tx.now_iso,
                        **overrides,
                    }
                ),
            )

    return make


@pytest.fixture
def make_preset(app_db):
    def make(**overrides):
        asset = overrides.pop("watermark_asset_id", None)
        values = default_preset_value().model_dump()
        if asset:
            from frameflow.domain.enums import WatermarkKind
            from frameflow.domain.render import Watermark
            from frameflow.domain.types import NormalizedRect

            values["render_spec_defaults"]["watermarks"] = [
                Watermark(
                    id=new_id(),
                    kind=WatermarkKind.image,
                    image_artifact_id=asset,
                    rect=NormalizedRect(x=0, y=0, width=0.2, height=0.2),
                )
            ]
        with app_db.transaction() as tx:
            return insert_preset(
                tx,
                Preset(
                    **{
                        **values,
                        "id": new_id(),
                        "revision": 1,
                        "created_at": tx.now_iso,
                        "updated_at": tx.now_iso,
                        **overrides,
                    }
                ),
            )

    return make


@pytest.fixture
def make_preset_asset(app_db, app_data_dir, make_preset):
    def make(*, kind, content, ext, preset=None):
        preset = preset or make_preset()
        aid = new_id()
        rel = f"presets/{preset.id}/assets/{aid}{ext}"
        p = app_data_dir / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(content)
        with app_db.transaction() as tx:
            return insert_preset_asset(
                tx,
                PresetAsset(
                    id=aid,
                    owner_preset_id=preset.id,
                    kind=kind,
                    rel_path=rel,
                    sha256=sha256_bytes(content),
                    size_bytes=len(content),
                    created_at=tx.now_iso,
                ),
            )

    return make


@pytest.fixture
def make_batch(app_db, project):
    def make(**overrides):
        with app_db.transaction() as tx:
            return insert_batch(
                tx,
                Batch(
                    **{
                        "id": new_id(),
                        "project_id": project.id,
                        "input_count": 1,
                        "created_at": tx.now_iso,
                        **overrides,
                    }
                ),
            )

    return make


@pytest.fixture
def make_source_video(app_db, project):
    def make(**overrides):
        with app_db.transaction() as tx:
            return insert_source_video(
                tx,
                SourceVideo(
                    **{
                        "id": new_id(),
                        "project_id": project.id,
                        "platform": "local",
                        "source_ref": "synthetic",
                        "created_at": tx.now_iso,
                        "updated_at": tx.now_iso,
                        **overrides,
                    }
                ),
            )

    return make


@pytest.fixture
def source_with_active_set(app_db, make_source_video):
    src = make_source_video(duration_ms=5000)
    with app_db.transaction() as tx:
        ext = Extraction(
            id=new_id(),
            source_video_id=src.id,
            mode="embedded",
            config_revision=1,
            status="no_content",
            created_at=tx.now_iso,
        )
        insert_extraction(tx, ext)
        src = set_active_extraction(tx, src.id, ext.id)
        seg = Segment(
            id=new_id(),
            extraction_id=ext.id,
            source_video_id=src.id,
            ordinal=0,
            start_ms=0,
            end_ms=1000,
            source_text="你好",
            content_hash=segment_content_hash("你好", None, 0, 1000, True),
            updated_at=tx.now_iso,
        )
        insert_segments(tx, [seg])
        return src, seg


@pytest.fixture
def make_artifact(app_db, project):
    def make(*, kind, rel_path, content, source_video_id=None, project_override=None, **extra):
        proj = extra.get("project") or project_override or project
        p = Path(proj.root_path) / rel_path
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(content)
        with app_db.transaction() as tx:
            return insert_artifact(
                tx,
                Artifact(
                    id=new_id(),
                    project_id=proj.id,
                    source_video_id=source_video_id,
                    kind=kind,
                    path=rel_path,
                    sha256=sha256_bytes(content),
                    size_bytes=len(content),
                    producer_step="synthetic",
                    producer_config_hash=sha256_json({}),
                    created_at=tx.now_iso,
                ),
            )

    return make


@pytest.fixture
def make_job(app_db, make_source_video):
    def make(**overrides):
        state = JobState(overrides.pop("state", "created"))
        kind = overrides.pop("kind", "extract")
        source = (
            make_source_video() if kind not in ("tool_update", "model_install", "cleanup") else None
        )
        defaults = {
            "kind": kind,
            "project_id": source.project_id if source else None,
            "source_video_id": source.id if source else None,
            "input_snapshot_hash": "a" * 64,
        }
        defaults.update(overrides)
        with app_db.transaction() as tx:
            job = create_job(tx, **defaults)
            if state in (
                JobState.queued,
                JobState.running,
                JobState.failed,
                JobState.completed,
                JobState.waiting_review,
            ):
                job = enqueue_job(tx, job.id)
            if state in (
                JobState.running,
                JobState.failed,
                JobState.completed,
                JobState.waiting_review,
            ):
                job, _ = start_attempt(tx, job.id)
            if state in (JobState.failed, JobState.completed, JobState.waiting_review):
                job = transition_job(
                    tx,
                    job.id,
                    state,
                    attempt_state=JobAttemptState.failed
                    if state != "completed"
                    else JobAttemptState.completed,
                )
            if state == JobState.cancelled:
                job = cancel_job(tx, job.id)
        return job

    return make


@pytest.fixture
def attempt(app_db, make_job):
    job = make_job(state="queued")
    with app_db.transaction() as tx:
        _, a = start_attempt(tx, job.id)
    return a


@pytest.fixture
def make_snapshot_body(project, source_with_active_set, make_artifact):
    def make(**overrides):
        from frameflow.domain.render import (
            PinnedArtifact,
            RenderSnapshotBody,
            SnapshotSegment,
            default_render_spec_value,
        )

        src, seg = source_with_active_set
        art = make_artifact(
            kind="source",
            rel_path=f"sources/{new_id()}.mp4",
            content=b"synthetic-source",
            source_video_id=src.id,
        )
        values = {
            "project_id": project.id,
            "source_video_id": src.id,
            "source_artifact": PinnedArtifact(artifact_id=art.id, sha256=art.sha256),
            "extraction_id": src.active_extraction_id,
            "extraction_config_revision": 1,
            "editor_revision": 1,
            "segments": [
                SnapshotSegment(
                    **{
                        k: v
                        for k, v in seg.model_dump().items()
                        if k in SnapshotSegment.model_fields
                    }
                )
            ],
            "render_spec_revision": 1,
            "render_spec": default_render_spec_value(),
            "voice_artifacts": [],
            "voice_track": None,
            "assets": [],
            "separation": [],
            "renderer": {"engine": "synthetic"},
        }
        values.update(overrides)
        return RenderSnapshotBody(**values)

    return make


@pytest.fixture
def job_context(app_db, app_data_dir):
    """Start a job attempt exactly as the worker will and return a real JobContext."""
    from frameflow.db.repositories.jobs import get_job
    from jobs_fakes import FakeJobContext

    def start(job):
        current = get_job(app_db.connection(), job.id)
        if current.state == JobState.created:
            with app_db.transaction() as tx:
                enqueue_job(tx, job.id)
        return FakeJobContext.start(app_db, job.id, app_data_dir=app_data_dir)

    return start


@pytest.fixture
def keystore():
    from frameflow.security.keystore import MemoryKeyStore

    return MemoryKeyStore()


@pytest.fixture
def sidecar_settings(app_data_dir):
    import os

    from frameflow.config import SidecarSettings

    ffmpeg_dir = os.environ.get("FRAMEFLOW_FFMPEG_DIR")
    return SidecarSettings(
        app_data_dir=app_data_dir,
        api_token="test-frameflow-token-" + "z" * 32,
        allowed_origins=("tauri://localhost",),
        ffmpeg_dir=Path(ffmpeg_dir) if ffmpeg_dir else None,
    )


@pytest.fixture
def ffmpeg_tools(sidecar_settings):
    from frameflow.media.tools import resolve_ffmpeg_tools

    return resolve_ffmpeg_tools(sidecar_settings)


@pytest.fixture(scope="session")
def synthetic_media(tmp_path_factory):
    """Tiny generated clips; tests using it carry @pytest.mark.requires_ffmpeg."""
    import os
    import shutil

    from media_helpers import generate

    exe = ".exe" if os.name == "nt" else ""
    configured = os.environ.get("FRAMEFLOW_FFMPEG_DIR")
    ffmpeg = str(Path(configured) / f"ffmpeg{exe}") if configured else shutil.which("ffmpeg")
    if not ffmpeg:
        pytest.skip("FFmpeg not available")
    root = tmp_path_factory.mktemp("synthetic-media")
    clips = {
        "h264_mp4": root / "clip.mp4",
        "mpeg4_mkv": root / "clip.mkv",
    }
    generate(
        ffmpeg,
        clips["h264_mp4"],
        "-f",
        "lavfi",
        "-i",
        "testsrc2=size=320x240:rate=25:duration=2",
        "-f",
        "lavfi",
        "-i",
        "sine=frequency=440:duration=2",
        "-c:v",
        "libx264",
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "aac",
        "-shortest",
        "-movflags",
        "+faststart",
    )
    generate(
        ffmpeg,
        clips["mpeg4_mkv"],
        "-f",
        "lavfi",
        "-i",
        "testsrc2=size=640x480:rate=25:duration=2",
        "-f",
        "lavfi",
        "-i",
        "sine=frequency=330:duration=2",
        "-c:v",
        "mpeg4",
        "-c:a",
        "pcm_s16le",
        "-shortest",
    )
    return clips


FAKE_YTDLP_SCRIPT = Path(__file__).parent.parent / "fixtures" / "tools" / "fake_ytdlp.py"


def fake_script_bytes(version: str, *, version_output: str | None = None) -> bytes:
    text = FAKE_YTDLP_SCRIPT.read_text(encoding="utf-8")
    text = text.replace('VERSION = "2026.11.01"', f"VERSION = {version_output or version!r}")
    return text.encode("utf-8")


class FakeYtDlp:
    def __init__(self, tmp_path, monkeypatch):
        self.script = FAKE_YTDLP_SCRIPT
        self.scenarios_path = tmp_path / "fake-ytdlp-scenarios.json"
        self.log_path = tmp_path / "fake-ytdlp-log.jsonl"
        self._scenarios = {}
        self.scenarios_path.write_text("{}")
        monkeypatch.setenv("FAKE_YTDLP_SCENARIOS", str(self.scenarios_path))
        monkeypatch.setenv("FAKE_YTDLP_LOG", str(self.log_path))

    def scenario(self, url, **fields):
        import json

        self._scenarios[url] = fields
        self.scenarios_path.write_text(json.dumps(self._scenarios, ensure_ascii=False))

    def calls(self):
        import json

        if not self.log_path.exists():
            return []
        return [json.loads(line) for line in self.log_path.read_text().splitlines() if line]

    def install(self, db, app_data_dir, version="2026.11.01", *, active=True):
        from frameflow.db.repositories.tool_installs import (
            activate_tool_install,
            insert_tool_install,
        )
        from frameflow.domain.tools import ToolInstall
        from frameflow.tools.ytdlp import ytdlp_asset_name

        rel = f"tools/yt-dlp/{version}/{ytdlp_asset_name()}"
        dest = app_data_dir / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        data = fake_script_bytes(version)
        dest.write_bytes(data)
        with db.transaction() as tx:
            install = insert_tool_install(
                tx,
                ToolInstall(
                    id=new_id(),
                    tool="yt-dlp",
                    version=version,
                    sha256=sha256_bytes(data),
                    path=rel,
                    installed_at=tx.now_iso,
                    is_active=False,
                ),
            )
            if active:
                install = activate_tool_install(tx, "yt-dlp", install.id)
        return install


@pytest.fixture
def fake_ytdlp(tmp_path, monkeypatch):
    return FakeYtDlp(tmp_path, monkeypatch)


@pytest.fixture
def ytdlp_tool(app_data_dir):
    import sys

    from frameflow.tools.ytdlp import YtDlpTool

    def launcher(p):
        return [sys.executable, str(p)]

    return YtDlpTool(app_data_dir, launcher=launcher)


class FakeReleaseSource:
    def __init__(self):
        self.release = None
        self.files = {}
        self.fetches = []

    def publish(self, *, version, binary, sums=None, omit_sum=False):
        from frameflow.tools.releases import Release
        from frameflow.tools.ytdlp import ytdlp_asset_name

        asset = ytdlp_asset_name()
        base = f"https://github.com/yt-dlp/yt-dlp/releases/download/{version}/"
        digest = sums if sums is not None else sha256_bytes(binary)
        lines = [] if omit_sum else [f"{digest}  {asset}"]
        lines.append(f"{'0' * 64}  yt-dlp_other")
        self.files = {base + asset: binary, base + "SHA2-256SUMS": "\n".join(lines).encode()}
        self.release = Release(
            version=version,
            assets={asset: base + asset, "SHA2-256SUMS": base + "SHA2-256SUMS"},
        )

    def latest(self):
        assert self.release is not None
        return self.release

    def recent(self):
        assert self.release is not None
        return [self.release]

    def by_version(self, version):
        assert self.release is not None and self.release.version == version
        return self.release

    def fetch(self, url, dest, *, cancel, max_bytes):
        from frameflow.errors import ToolUpdateFailed

        self.fetches.append(url)
        cancel.raise_if_cancelled()
        data = self.files[url]
        if len(data) > max_bytes:
            raise ToolUpdateFailed("too large")
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(data)


@pytest.fixture
def fake_release_source():
    return FakeReleaseSource()


@pytest.fixture
def source_services(
    app_db, app_data_dir, keystore, ytdlp_tool, fake_ytdlp, sidecar_settings, fake_release_source
):
    """Real services over the fake yt-dlp (installed as the active version)."""
    from frameflow.media.sources.credentials import CredentialStore
    from frameflow.media.sources.services import SourceServices
    from frameflow.media.tools import resolve_ffmpeg_tools

    fake_ytdlp.install(app_db, app_data_dir)
    return SourceServices(
        app_data_dir=app_data_dir,
        ffmpeg=resolve_ffmpeg_tools(sidecar_settings),
        tool=ytdlp_tool,
        credentials=CredentialStore(app_db, app_data_dir, keystore),
        releases=fake_release_source,
        disabled_platforms=frozenset(),
    )


@pytest.fixture
def downloaded_source_factory(app_db, make_source_video, source_services, job_context):
    """Run the real download handler for a local file and return the refreshed source."""
    from frameflow.db.repositories.sources import get_source_video
    from frameflow.domain.enums import JobKind
    from frameflow.media.sources.base import SourceInput, parse_source_input
    from frameflow.media.sources.download_job import handle_download
    from frameflow.media.sources.services import source_job_input_hash

    def make(path):
        ref = parse_source_input(SourceInput(kind="file", value=str(path)))
        src = make_source_video(platform="local", source_ref=ref.source_ref)
        with app_db.transaction() as tx:
            job = create_job(
                tx,
                kind=JobKind.download,
                project_id=src.project_id,
                source_video_id=src.id,
                input_snapshot_hash=source_job_input_hash(JobKind.download, src),
            )
        out = handle_download(job_context(job), services=source_services)
        assert out.state == "completed", out
        return get_source_video(app_db.connection(), src.id)

    return make


@pytest.fixture
def proxy_job(app_db):
    from frameflow.domain.enums import JobKind
    from frameflow.media.sources.services import source_job_input_hash

    def make(source):
        with app_db.transaction() as tx:
            return create_job(
                tx,
                kind=JobKind.proxy,
                project_id=source.project_id,
                source_video_id=source.id,
                input_snapshot_hash=source_job_input_hash(JobKind.proxy, source),
            )

    return make


@pytest.fixture
def app_context(sidecar_settings, app_db, publisher, frozen_clock, keystore, source_services):
    from frameflow.api.capabilities import CapabilityProbes
    from frameflow.api.context import AppContext

    return AppContext(
        sidecar_settings,
        app_db,
        publisher,
        frozen_clock,
        CapabilityProbes(),
        keystore=keystore,
        source_services=source_services,
    )


@pytest.fixture
def api_client(app_context, sidecar_settings):
    from fastapi.testclient import TestClient
    from frameflow.api.app import create_app

    with TestClient(
        create_app(sidecar_settings, context=app_context),
        headers={"Authorization": f"Bearer {sidecar_settings.api_token}"},
        client=("127.0.0.1", 50000),
        raise_server_exceptions=False,
    ) as client:
        yield client


@pytest.fixture
def unauthenticated_client(app_context, sidecar_settings):
    from fastapi.testclient import TestClient
    from frameflow.api.app import create_app

    with TestClient(
        create_app(sidecar_settings, context=app_context),
        client=("127.0.0.1", 50000),
        raise_server_exceptions=False,
    ) as client:
        yield client


@pytest.fixture
def project_headers(project):
    return {"X-FrameFlow-Project": project.id}


def png_bytes(size=(4, 3), fmt="PNG", mode="RGBA"):
    import io

    from PIL import Image

    buf = io.BytesIO()
    Image.new(mode, size, (200, 100, 50, 255) if mode == "RGBA" else (200, 100, 50)).save(buf, fmt)
    return buf.getvalue()


from extraction_fixtures import fake_registry, installed  # noqa: F401  (M3 fixtures)


@pytest.fixture
def extract_setup(ffmpeg_tools, installed):  # noqa: F811
    from extraction_fixtures import ExtractSetup

    return ExtractSetup(tools=ffmpeg_tools, registry=installed("fake-asr-1", "fake-ocr-1"))


@pytest.fixture
def downloaded_source(
    app_db, project, make_source_video, make_artifact, ffmpeg_tools, tmp_path_factory
):
    """A downloaded 3 s clip (tone audio) with saved ASR extraction settings."""
    from extraction_fixtures import register_source_file, save_config
    from media_fixtures import make_clip

    clip = make_clip(ffmpeg_tools, tmp_path_factory.mktemp("clip") / "c.mp4", duration_s=3.0)
    src = make_source_video(duration_ms=3000)
    src = register_source_file(app_db, project, src, clip, make_artifact=make_artifact)
    save_config(app_db, src.id, mode="asr")
    return src


# --- M5: render fixtures ---


@pytest.fixture(scope="session")
def make_media(tmp_path_factory):
    """Cached lavfi-generated media bytes; tests using it carry @pytest.mark.requires_ffmpeg.

    ``kind``: "quadrants" (red/green/blue/black quadrants), "grid", "tone" (WAV),
    "silent_video" (no audio) or "rotated" (quadrants with a 90° display matrix).
    """
    import os
    import shutil

    from media_helpers import generate

    exe = ".exe" if os.name == "nt" else ""
    configured = os.environ.get("FRAMEFLOW_FFMPEG_DIR")
    ffmpeg = str(Path(configured) / f"ffmpeg{exe}") if configured else shutil.which("ffmpeg")
    root = tmp_path_factory.mktemp("render-media")
    cache: dict[tuple[str, float, tuple[int, int], bool], bytes] = {}

    def make(kind, *, seconds, size=(320, 240), audio=True):
        key = (kind, float(seconds), tuple(size), bool(audio))
        if key in cache:
            return cache[key]
        if not ffmpeg:
            pytest.skip("FFmpeg not available")
        w, h = size
        dest = root / f"{kind}-{seconds}-{w}x{h}-{int(audio)}.{'wav' if kind == 'tone' else 'mp4'}"
        sine = ["-f", "lavfi", "-i", f"sine=frequency=440:sample_rate=48000:duration={seconds}"]
        if kind == "tone":
            generate(ffmpeg, dest, *sine, "-c:a", "pcm_s16le")
        else:
            if kind == "grid":
                video = f"color=c=white:s={w}x{h}:r=25:d={seconds},drawgrid=w=20:h=20:t=1:c=black"
            elif kind in ("quadrants", "rotated"):
                video = (
                    f"color=c=black:s={w}x{h}:r=25:d={seconds},format=rgb24,"
                    "geq=r='255*lt(X,W/2)*lt(Y,H/2)':g='255*gte(X,W/2)*lt(Y,H/2)'"
                    ":b='255*lt(X,W/2)*gte(Y,H/2)'"
                )
            elif kind == "silent_video":
                video = f"testsrc2=size={w}x{h}:rate=25:duration={seconds}"
            else:
                raise ValueError(f"unknown media kind {kind!r}")
            with_audio = audio and kind != "silent_video"
            plain = dest.with_suffix(".plain.mp4") if kind == "rotated" else dest
            generate(
                ffmpeg,
                plain,
                "-f",
                "lavfi",
                "-i",
                video,
                *(sine if with_audio else []),
                "-c:v",
                "libx264",
                "-pix_fmt",
                "yuv420p",
                *(["-c:a", "aac", "-shortest"] if with_audio else ["-an"]),
                "-movflags",
                "+faststart",
            )
            if kind == "rotated":
                generate(
                    ffmpeg, dest, "-display_rotation:v:0", "90", "-i", str(plain), "-c", "copy"
                )
        cache[key] = dest.read_bytes()
        return cache[key]

    return make


@pytest.fixture
def bundled_test_font(tmp_path, monkeypatch):
    """Stand in for the unshipped Noto Sans (M5 font blocker) with an installed TrueType font.

    The registry entry keeps the family name; only its bytes and pinned hash come from the
    local font, so the render pipeline exercises the same copy/pin/verify path.
    """
    import shutil

    from frameflow.domain.hashing import sha256_file as _sha256_file
    from frameflow.media.render import fonts as fonts_module
    from render_fixtures import find_test_font

    found = find_test_font()
    if found is None:
        pytest.skip("No TrueType font installed to stand in for the bundled font")
    font_dir = tmp_path / "bundled-fonts"
    font_dir.mkdir()
    family = fonts_module.DEFAULT_FONT_FAMILY
    file_name = fonts_module.BUNDLED_FONTS[family].file_name
    shutil.copyfile(found, font_dir / file_name)
    (font_dir / fonts_module.LICENSE_FILE_NAME).write_text("test licence", encoding="utf-8")
    entry = fonts_module.BundledFont(family, file_name, _sha256_file(font_dir / file_name))
    monkeypatch.setattr(fonts_module, "FONTS_DIR", font_dir)
    monkeypatch.setattr(fonts_module, "BUNDLED_FONTS", {family: entry})
    return entry


@pytest.fixture
def render_spec_value():
    from frameflow.domain.render import Transform, default_render_spec_value

    value = default_render_spec_value()
    return value.model_copy(update={"transform": Transform(target_width=180, target_height=320)})


@pytest.fixture
def render_ready_source(app_db, project, make_media, bundled_test_font, render_spec_value):
    from render_fixtures import build_render_ready_source

    return build_render_ready_source(
        app_db, project, make_media("quadrants", seconds=4), spec_value=render_spec_value
    )


class FakeMonotonic:
    def __init__(self, start: float = 1000.0) -> None:
        self.now = start

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


@pytest.fixture
def fake_monotonic():
    return FakeMonotonic()


@pytest.fixture
def fake_handlers():
    from frameflow.domain.enums import JobKind
    from frameflow.jobs.handlers import HandlerOutcome

    return {kind: (lambda ctx: HandlerOutcome("completed")) for kind in JobKind}


@pytest.fixture
def worker(app_db, app_data_dir, fake_handlers, fake_monotonic, frozen_clock):
    from frameflow.jobs.worker import JobWorker

    w = JobWorker(
        app_db,
        app_data_dir=app_data_dir,
        resolve_handler=fake_handlers.__getitem__,
        clock=frozen_clock,
        monotonic=fake_monotonic,
    )
    yield w
    w.stop(timeout_s=5)


@pytest.fixture
def render_runtime(ffmpeg_tools):
    from frameflow.errors import FfmpegUnavailable
    from frameflow.media.render.encoder import EncoderChoice, ffmpeg_version
    from frameflow.media.render.execute import RenderRuntime

    try:
        version = ffmpeg_version(ffmpeg_tools)
    except FfmpegUnavailable:
        pytest.skip("FFmpeg >= 7 not available")
    return RenderRuntime(
        tools=ffmpeg_tools,
        encoder=EncoderChoice(name="libx264", hardware=False),
        ffmpeg_version=version,
    )


@pytest.fixture
def full_render(render_runtime):
    """Skip (with the reason) when this FFmpeg build lacks libass/freetype render filters."""
    from frameflow.media.render.encoder import missing_render_filters

    missing = [
        f for f in missing_render_filters(render_runtime.tools) if f in ("subtitles", "drawtext")
    ]
    if missing:
        pytest.skip(
            "FFmpeg build lacks render filters "
            + ", ".join(missing)
            + "; set FRAMEFLOW_FFMPEG_DIR to a full build (e.g. /opt/homebrew/opt/ffmpeg-full/bin)"
        )
    return render_runtime


@pytest.fixture
def worker_with_render(worker, fake_handlers, render_runtime):
    from frameflow.media.render.handlers import make_preview_render_handler, make_render_handler

    fake_handlers["render"] = make_render_handler(render_runtime)
    fake_handlers["preview_render"] = make_preview_render_handler(render_runtime)
    return worker
