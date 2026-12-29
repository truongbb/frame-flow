import pytest

from frameflow.api.capabilities import probe_capabilities
from frameflow.config import SidecarSettings, recap_enabled


@pytest.mark.parametrize(("flag", "expected"), [(None, False), ("0", False), ("true", True)])
def test_recap_flag_from_environment(monkeypatch, tmp_path, flag, expected):
    monkeypatch.setenv("FRAMEFLOW_APP_DATA", str(tmp_path))
    monkeypatch.setenv("FRAMEFLOW_API_TOKEN", "x" * 32)
    if flag is None:
        monkeypatch.delenv("FRAMEFLOW_AI_RECAP_STUDIO", raising=False)
    else:
        monkeypatch.setenv("FRAMEFLOW_AI_RECAP_STUDIO", flag)
    monkeypatch.setattr("frameflow.api.capabilities._output", lambda _argv: None)
    settings = SidecarSettings.from_env()
    assert recap_enabled(settings) is expected
    assert probe_capabilities(settings)[0].ai_recap_studio is expected
