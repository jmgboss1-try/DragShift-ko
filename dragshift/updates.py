"""Update check + one-click update for the Mac install made by install-mac-ko.sh.

The installer records which commit it installed (COMMIT, next to the package). We ask GitHub
for the newest commit on main; if it differs there is an update. Installing simply runs that
same installer, which quits this app and opens the new one.

Uses /usr/bin/curl rather than urllib: python.org's Python has no certificates until the user
runs "Install Certificates.command", and curl also honours the system proxy setup."""
from __future__ import annotations

import os
import re
import subprocess
import sys
import threading
from pathlib import Path

from PySide6.QtCore import QObject, QTimer, Signal

REPO = "jmgboss1-try/dragshift-ko"
DOWNLOAD_PAGE = f"https://github.com/{REPO}/releases/latest"
FIRST_CHECK_MS = 5_000
CHECK_EVERY_MS = 6 * 60 * 60 * 1000
APP_DIR = Path(__file__).resolve().parent.parent
SHA = re.compile(r"[0-9a-f]{40}")


def supported() -> bool:
    """Only the script-installed Mac app can replace itself."""
    return sys.platform == "darwin" and bool(os.environ.get("DRAGSHIFT_KO_LAUNCHER"))


def installed_commit() -> str:
    """'' when unknown (installed before commits were recorded)."""
    try:
        return (APP_DIR / "COMMIT").read_text().strip()
    except OSError:
        return ""


RUNNING = installed_commit()    # read once: the file changes under us while an update installs


def _curl(*args: str) -> str:
    r = subprocess.run(["/usr/bin/curl", "-fsSL", "--connect-timeout", "10", "--max-time", "60", *args],
                       capture_output=True, text=True)
    if r.returncode:
        raise RuntimeError(r.stderr.strip() or f"curl exit {r.returncode}")
    return r.stdout


def latest_commit() -> str:
    sha = _curl("-H", "Accept: application/vnd.github.sha",
                f"https://api.github.com/repos/{REPO}/commits/main").strip()
    if not SHA.fullmatch(sha):
        raise RuntimeError("unexpected answer from GitHub")
    return sha


def relaunch():
    """Open the (new) app once this process is gone."""
    launcher = os.environ.get("DRAGSHIFT_KO_LAUNCHER", "")
    app = Path.home() / "Applications" / "DragShift 한글.app"
    subprocess.Popen(["/bin/bash", "-c", 'sleep 2; open "$1" || exec "$2"', "relaunch", str(app), launcher],
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                     cwd="/", start_new_session=True)


def _marker() -> Path:
    return APP_DIR.parent / "updating"      # outside app/, which the installer replaces


def just_updated() -> bool:
    """True once, on the first start after a successful in-app update."""
    m = _marker()
    try:
        old = m.read_text().strip()
        m.unlink()
    except OSError:
        return False
    return installed_commit() not in ("", old)


def run_installer(sha: str) -> int:
    """Normally never returns on success, because the installer quits this app. Returns 0 if it
    finished and we are still here; anything else means it failed."""
    # A file, not `bash -c <text>`: the installer runs `pkill -f "[-]m dragshift"`, which would
    # match (and kill) a bash whose command line contains the script itself.
    script = APP_DIR.parent / "update.sh"
    _curl("-o", str(script), f"https://raw.githubusercontent.com/{REPO}/{sha}/install-mac-ko.sh")
    _marker().write_text(RUNNING)
    code = -1
    env = dict(os.environ, LANG="en_US.UTF-8")
    env.pop("DRAGSHIFT_KO_LAUNCHER", None)
    env.pop("__PYVENV_LAUNCHER__", None)
    try:
        with open(APP_DIR.parent / "update.log", "w", encoding="utf-8") as log:
            # own session, output to a file: it must outlive us, as the installer quits this app
            code = subprocess.Popen(["/bin/bash", str(script)], stdin=subprocess.DEVNULL, stdout=log,
                                    stderr=subprocess.STDOUT, env=env, cwd="/",
                                    start_new_session=True).wait()
    finally:
        if code != 0:
            _marker().unlink(missing_ok=True)
    return code


class Updater(QObject):
    available = Signal(str, bool)        # commit, asked for by the user
    up_to_date = Signal()                # only after a manual check
    check_failed = Signal()              # only after a manual check
    install_failed = Signal()
    restart_needed = Signal()            # installed, but this old version is still running

    def __init__(self, parent=None):
        super().__init__(parent)
        self.latest = ""                 # commit of a waiting update
        self.installing = False
        self._checking = False
        self.timer = QTimer(self, interval=CHECK_EVERY_MS, timeout=self.check)

    def start(self):
        QTimer.singleShot(FIRST_CHECK_MS, self.check)
        self.timer.start()

    def check(self, manual: bool = False):
        if self.installing or (self._checking and not manual):
            return
        self._checking = True
        threading.Thread(target=self._check, args=(manual,), daemon=True).start()

    def _check(self, manual: bool):
        try:
            sha = latest_commit()
            if sha != RUNNING:
                self.latest = sha
                self.available.emit(sha, manual)
            else:
                self.latest = ""
                if manual:
                    self.up_to_date.emit()
        except Exception as e:  # offline etc.: stay quiet unless the user asked
            print(f"update check failed: {e}", flush=True)
            if manual:
                self.check_failed.emit()
        finally:
            self._checking = False

    def install(self):
        if self.installing or not self.latest:
            return
        self.installing = True
        threading.Thread(target=self._install, daemon=True).start()

    def _install(self):
        try:
            code = run_installer(self.latest)
            print(f"update: installer ended with exit code {code}", flush=True)
            if code == 0 and installed_commit() != RUNNING:
                self.restart_needed.emit()
                return
        except Exception as e:
            print(f"update failed: {e}", flush=True)
        self.installing = False
        self.install_failed.emit()
