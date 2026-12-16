"""Start or stop the two loopback services in this macOS login session."""

import os, plistlib, subprocess, sys
from pathlib import Path

root = Path(__file__).resolve().parent
domain = "gui/" + str(os.getuid())
(root / "data").mkdir(exist_ok=True)
for name in ["site", "editor"]:
    label = "local.slopletter." + name
    plist = root / "data" / (label + ".plist")
    if sys.argv[1:] == ["stop"]:
        subprocess.run(["launchctl", "bootout", domain + "/" + label])
    elif sys.argv[1:] == ["start"]:
        config = dict(
            Label=label,
            ProgramArguments=[sys.executable, str(root / "website.py")]
            + (["--editor"] if name == "editor" else []),
            WorkingDirectory=str(root),
            RunAtLoad=True,
            KeepAlive={"SuccessfulExit": False},
            ThrottleInterval=20,
            StandardErrorPath=str(root / "data" / (name + ".log")),
            Umask=63,
        )
        plist.write_bytes(plistlib.dumps(config))
        subprocess.run(["launchctl", "bootstrap", domain, str(plist)], check=True)
    else:
        raise SystemExit("Use start or stop")
