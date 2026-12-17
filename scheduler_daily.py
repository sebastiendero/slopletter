"""Generate a recurring local schedule or run one private discovery pass."""

import argparse
import datetime as dt
import fcntl
import importlib
import json
import plistlib
import shlex
import sqlite3
import sys
from contextlib import closing
from pathlib import Path

ROOT = Path(__file__).resolve().parent
LABEL = "local.slopletter.daily6am"


def _write_briefing(reports, day, briefing, markdown):
    payload = json.dumps(briefing, ensure_ascii=False, indent=2) + "\n"
    for name, content in [
        (f"daily-{day}.md", markdown),
        ("latest-briefing.json", payload),
    ]:
        dest = reports / name
        tmp = dest.with_suffix(".tmp")
        tmp.write_text(content, encoding="utf-8")
        tmp.replace(dest)


def run_daily_pipeline(root=None, now=None):
    root = Path(root or ROOT).resolve()
    now = now if now is not None else dt.datetime.now()
    if isinstance(now, (float, int)):
        now = dt.datetime.fromtimestamp(now)
    day = now.date().isoformat()
    timestamp = int(now.timestamp())
    data, reports = root / "data", root / "reports"
    data.mkdir(parents=True, exist_ok=True)
    reports.mkdir(exist_ok=True)
    steps = {}
    report = {"date": day, "steps": steps}
    with (data / "lock").open("w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return {**report, "status": "busy"}
        for module, name in [
            ("osint_sources", "collect_all"),
            ("osint_feeds", "collect_extended"),
            ("scout", "run"),
            ("signals_repo", "refresh"),
            ("confrontation", "build_daily_briefing"),
        ]:
            try:
                source = importlib.import_module(module)
                action = getattr(source, name, None)
                with closing(sqlite3.connect(data / "scout.db")) as db, db:
                    if module == "scout" and action is None:
                        source.initialize(db)
                        action = source.collect
                    if action is None:
                        steps[module] = {"status": "skipped"}
                        continue
                    result = action(db, timestamp)
                    if module == "confrontation":
                        markdown = source.render_briefing_markdown(result)
                        _write_briefing(reports, day, result, markdown)
                step = {"status": "ok"}
                if module == "signals_repo" and isinstance(result, tuple):
                    step["observations"], step["failures"] = result
                    if step["failures"]:
                        step["status"] = "partial"
                elif module in ("osint_sources", "osint_feeds") and isinstance(result, dict):
                    step["health"] = result
                    if any(feed.get("error") for feed in result.values()):
                        step["status"] = "partial"
                elif module == "scout" and isinstance(result, dict):
                    step["health"] = result
                    if any(not str(value).isdigit() for value in result.values()):
                        step["status"] = "partial"
                steps[module] = step
            except ModuleNotFoundError as exc:
                if exc.name == module:
                    steps[module] = {"status": "skipped"}
                else:
                    steps[module] = {"status": "error", "error": str(exc)}
            except Exception as exc:  # noqa: BLE001 - isolate each upstream failure
                steps[module] = {"status": "error", "error": str(exc)}
    report["status"] = (
        "ok" if all(s["status"] == "ok" for s in steps.values()) else "partial"
    )
    return report


def _command(root):
    return [sys.executable, str(root / "scheduler_daily.py"), "--run-now"]


def build_launchd_plist(root, hour=6, minute=0, label=LABEL):
    dt.time(hour, minute)
    root = Path(root).resolve()
    config = {
        "Label": label,
        "ProgramArguments": _command(root),
        "WorkingDirectory": str(root),
        "EnvironmentVariables": {"PATH": "/opt/homebrew/bin:/usr/bin:/bin"},
        "StartCalendarInterval": {"Hour": hour, "Minute": minute},
        "StandardOutPath": str(root / "data/daily.log"),
        "StandardErrorPath": str(root / "data/daily.err"),
        "Umask": 63,
    }
    return plistlib.dumps(config).decode()


def build_cron_line(root, hour=6, minute=0):
    dt.time(hour, minute)
    root = Path(root).resolve()
    command = f"cd {shlex.quote(str(root))} && {shlex.join(_command(root))}"
    return f"{minute} {hour} * * * " + command.replace("%", r"\%")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--write-plist", action="store_true")
    parser.add_argument("--print-cron", action="store_true")
    parser.add_argument("--run-now", action="store_true")
    args = parser.parse_args()
    if not any(vars(args).values()):
        parser.print_help()
    if args.write_plist:
        path = ROOT / "data" / (LABEL + ".plist")
        path.parent.mkdir(exist_ok=True)
        path.write_text(build_launchd_plist(ROOT))
        print(path)
    if args.print_cron:
        print(build_cron_line(ROOT))
    if args.run_now:
        print(json.dumps(run_daily_pipeline(), indent=2))


if __name__ == "__main__":
    main()
