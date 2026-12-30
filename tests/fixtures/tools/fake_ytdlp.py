"""Scenario-driven stand-in for the standalone yt-dlp executable (stdlib only).

Scenarios come from $FAKE_YTDLP_SCENARIOS (JSON keyed by the URL after "--"). A scenario
may hold top-level fields and per-mode overrides under "inspect" / "download":
  info, media, stderr, exit_code, sleep_s, echo_cookies_to_stderr, print_path.
Each call appends {"argv", "mode", "cookie_file_existed"} to $FAKE_YTDLP_LOG; cookie
contents are never logged.
"""

import json
import os
import shutil
import sys
import time

VERSION = "2026.11.01"


def main(argv):
    if argv == ["--version"]:
        print(VERSION)
        return 0
    url = argv[argv.index("--") + 1] if "--" in argv else ""
    mode = "inspect" if "--dump-single-json" in argv else "download"
    cookie_path = argv[argv.index("--cookies") + 1] if "--cookies" in argv else None
    log_path = os.environ.get("FAKE_YTDLP_LOG")
    if log_path:
        with open(log_path, "a", encoding="utf-8") as log:
            log.write(
                json.dumps(
                    {
                        "argv": argv,
                        "mode": mode,
                        "cookie_file_existed": bool(cookie_path and os.path.isfile(cookie_path)),
                    }
                )
                + "\n"
            )
    scenarios = {}
    if os.environ.get("FAKE_YTDLP_SCENARIOS"):
        with open(os.environ["FAKE_YTDLP_SCENARIOS"], encoding="utf-8") as f:
            scenarios = json.load(f)
    scenario = dict(scenarios.get(url, {}))
    scenario.update(scenario.pop(mode, {}) or {})
    scenario.pop("inspect", None)
    scenario.pop("download", None)
    for progress in scenario.get("progress", []):
        print("frameflow-progress:" + json.dumps(progress), flush=True)
    if scenario.get("sleep_s"):
        time.sleep(float(scenario["sleep_s"]))
    if scenario.get("echo_cookies_to_stderr") and cookie_path:
        with open(cookie_path, encoding="utf-8") as f:
            for line in f:
                parts = line.rstrip("\n").split("\t")
                if len(parts) == 7:
                    sys.stderr.write(f"debug cookie {parts[5]} value {parts[6]}\n")
    if scenario.get("stderr"):
        sys.stderr.write(scenario["stderr"] + "\n")
    code = int(scenario.get("exit_code", 0))
    if code:
        return code
    if mode == "inspect":
        print(json.dumps(scenario.get("info", {"id": "fake-id", "title": "fake", "duration": 1.0})))
        return 0
    template = argv[argv.index("-o") + 1]
    media = scenario.get("media")
    if not media:
        sys.stderr.write("ERROR: fake scenario has no media\n")
        return 1
    ext = os.path.splitext(media)[1].lstrip(".")
    dest = template.replace("%(ext)s", ext)
    shutil.copyfile(media, dest)
    if scenario.get("thumbnail"):
        shutil.copyfile(scenario["thumbnail"], template.replace("%(ext)s", "jpg"))
    print(scenario.get("print_path", dest))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
