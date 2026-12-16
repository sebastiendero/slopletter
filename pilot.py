"""Generate a bounded launchd schedule for the current login session."""

import datetime as dt
import plistlib
import sys
import os
from pathlib import Path

root = Path(__file__).resolve().parent
label = "local.slopletter.discovery"
data = root / "data"
expiry = data / "pilot-end"
if __name__ == "__main__":
    if "--run" in sys.argv:
        if dt.date.today() <= dt.date.fromisoformat(expiry.read_text()):
            os.execv(sys.executable, [sys.executable, str(root / "scout.py")])
    else:
        data.mkdir(exist_ok=True)
        days = [dt.date.today() + dt.timedelta(days=i) for i in range(1, 5)]
        expiry.write_text(days[-1].isoformat())
        schedule = [
            dict(Month=d.month, Day=d.day, Hour=h, Minute=0)
            for d in days
            for h in (8, 18)
        ]
        config = dict(
            Label=label,
            ProgramArguments=[sys.executable, str(root / "pilot.py"), "--run"],
            EnvironmentVariables={"PATH": "/opt/homebrew/bin:/usr/bin:/bin"},
            StartCalendarInterval=schedule,
            StandardOutPath=str(data / "pilot.log"),
            StandardErrorPath=str(data / "pilot.err"),
        )
        (data / "pilot.plist").write_bytes(plistlib.dumps(config))
        print(schedule)
