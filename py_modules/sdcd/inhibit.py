"""Keeps Steam from starting its screensaver or suspending the Deck while it's a controller.

Steam doesn't see the Deck's input while we have the controller. It does take the standard
org.freedesktop.ScreenSaver requests on the desktop user's session bus, like a video player
sends. That bus only accepts its own user, so KeepAwake (in the root daemon) runs this module
as that user. The request ends with the process, so nothing is left behind after a crash.
"""
import logging
import os
import pwd
import select
import subprocess
import sys
import threading

log = logging.getLogger("sdcd.inhibit")

NAME = "org.freedesktop.ScreenSaver"
PATHS = ("/ScreenSaver", "/org/freedesktop/ScreenSaver")
INTERVAL = 20  # seconds; Steam's shortest preset timer is a minute


class KeepAwake:
    """Runs the helper while enabled."""

    def __init__(self):
        self.proc: "subprocess.Popen | None" = None
        self.lock = threading.Lock()

    def set(self, on: bool):
        with self.lock:
            running = self.proc is not None and self.proc.poll() is None
            if on and not running:
                try:
                    self.proc = self._spawn()
                except (OSError, KeyError, subprocess.SubprocessError) as e:
                    self.proc = None
                    log.warning("could not start the keep awake helper: %s", e)
            elif not on and self.proc is not None:
                proc, self.proc = self.proc, None
                try:
                    proc.stdin.close()  # the helper exits when its stdin closes
                except OSError:
                    pass
                try:
                    proc.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait()

    @staticmethod
    def _spawn() -> subprocess.Popen:
        user = pwd.getpwnam(os.environ.get("DECKY_USER") or "deck")
        env = {**os.environ, "HOME": user.pw_dir, "USER": user.pw_name,
               "XDG_RUNTIME_DIR": f"/run/user/{user.pw_uid}"}
        # stdout is the plugin's JSON channel, so the helper only gets stderr (the log).
        return subprocess.Popen([sys.executable, "-m", "sdcd.inhibit"], stdin=subprocess.PIPE,
                                stdout=subprocess.DEVNULL, env=env, cwd="/",
                                user=user.pw_uid, group=user.pw_gid, extra_groups=[])


class Inhibitor:
    """The request to Steam. refresh() makes it, and makes it again if Steam restarted."""

    def __init__(self, bus):
        self.bus = bus
        self.owner = None
        self.iface = None
        self.can_simulate = True
        self.last_error = None

    def refresh(self):
        import dbus
        try:
            owner = str(self.bus.get_name_owner(NAME))
            if owner != self.owner:
                self._inhibit(dbus)
                self.owner, self.can_simulate, self.last_error = owner, True, None
                log.info("keep awake: Steam accepted the request")
        except dbus.DBusException as e:
            self.owner = None
            if str(e) != self.last_error:  # not on every try
                self.last_error = str(e)
                log.warning("keep awake: Steam did not take the request: %s", e)
            return
        if self.can_simulate:
            try:
                self.iface.SimulateUserActivity()
            except dbus.DBusException as e:
                self.can_simulate = False
                log.info("keep awake: no SimulateUserActivity, using only the request: %s", e)

    def _inhibit(self, dbus):
        for i, path in enumerate(PATHS):
            try:
                self.iface = dbus.Interface(self.bus.get_object(NAME, path, introspect=False), NAME)
                self.iface.Inhibit("Deck as Controller", "The Deck is in use as a controller",
                                   signature="ss")
                return
            except dbus.DBusException:
                if i == len(PATHS) - 1:
                    raise


def main():
    logging.basicConfig(stream=sys.stderr, level=logging.INFO, format="%(name)s: %(message)s")
    import dbus
    import dbus.bus
    inhibitor = None
    while True:
        try:
            if inhibitor is None:
                inhibitor = Inhibitor(dbus.bus.BusConnection(f"unix:path=/run/user/{os.getuid()}/bus"))
            inhibitor.refresh()
        except dbus.DBusException as e:
            log.warning("keep awake: no session bus: %s", e)
        if select.select([sys.stdin], [], [], INTERVAL)[0]:
            return  # the daemon closed our stdin, or is gone


if __name__ == "__main__":
    main()
