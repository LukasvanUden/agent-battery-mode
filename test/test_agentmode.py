"""Runs the real tool against its own dummy processes only.

Every look at the system is replaced or filtered, so no other process, setting
or display is touched.  Usage: /usr/bin/python3 test/test_agentmode.py
"""
import importlib.machinery
import importlib.util
import fcntl
import json
import os
import pty
import re
import select
import signal
import struct
import subprocess
import sys
import tempfile
import termios
import time

sys.dont_write_bytecode = True
TOOL = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "bin", "agentmode")
loader = importlib.machinery.SourceFileLoader("agentmode", TOOL)
am = importlib.util.module_from_spec(importlib.util.spec_from_loader("agentmode", loader))
loader.exec_module(am)

# Own names, so that an Agent Battery Mode running on this Mac ignores the test.
subprocess.call(["taskpolicy", "-B", "-p", str(os.getpid())])
tmp = tempfile.mkdtemp()
am.STATE_DIR, am.CONFIG = tmp + "/state", tmp + "/config.json"
am.AGENTS = {"testagent"}
am.TICK, am.SCAN, am.APP_GRACE, am.WORK_GRACE = 0.5, 1, 2, 1
FRONT, LIGHT = tmp + "/front", tmp + "/light"
failed = []


def check(text, value):
    print(("ok      " if value else "FAILED  ") + text, flush=True)
    if not value:
        failed.append(text)


def write(path, text):
    with open(path, "w") as f:
        f.write(str(text))


def read(path):
    with open(path) as f:
        return f.read()


def wait(condition, seconds=25):
    end = time.time() + seconds
    while time.time() < end:
        if condition():
            return True
        time.sleep(0.2)
    return False


def dummy(script):
    return subprocess.Popen(["bash", "-c", script], start_new_session=True)


def ps(args):
    out = subprocess.run(["ps", "-Axo", "pri=,stat=,args="], capture_output=True, text=True).stdout
    for line in out.splitlines():
        t = line.split(None, 2)
        if len(t) == 3 and t[2] == args:
            return int(t[0]), t[1]


def slow(args):
    return ps(args)[0] <= 4


def frozen(args):
    return ps(args)[1].startswith("T")


def test_rules():
    check("tells MCP servers from work",
          am.is_mcp("npm exec @playwright/mcp@latest")
          and am.is_mcp('/bin/sh -c exec 3<&0; "$@" & watcher sh npx x')
          and not am.is_mcp("/bin/zsh -c source /x/shell-snapshots/a.sh && grep mcp .")
          and not am.is_mcp("node scripts/run.mjs start"))
    am.AGENTS = {"codex", "gemini", "grok"}
    check("recognises agents that are scripts",
          am.program("node", "node /x/bin/codex.js --yolo") == "codex"
          and am.program("node", "node --max-old-space-size=8192 /opt/homebrew/bin/gemini") == "gemini"
          and am.program("/Users/x/.grok/bin/grok", "grok") == "grok"
          and am.program("node", "node server.js") == "node")
    am.AGENTS = {"testagent"}
    calls = []
    real, am.subprocess.call = am.subprocess.call, lambda c: calls.append(c) or 0
    am.set_lid(True)
    am.set_lid(False)
    am.subprocess.call = real
    check("lid switch uses pmset", [c[-1] for c in calls] == ["1", "0"]
          and calls[0][:4] == ["sudo", "pmset", "-a", "disablesleep"])

    light = [0.25]
    real, am.brightness = am.brightness, lambda new=None: light.append(new) if new else light[-1]
    am.restore({"boot": "before the battery died", "brightness": [0.8, 0.25],
                "slowed": {}, "frozen": {"1": "x"}, "slow_before": []})
    am.brightness = real
    check("brightness is back after a power cut", light[-1] == 0.8)


def test_power():
    def watts(load, charger, battery, amperage):
        values = {"SystemLoad": load, "SystemPowerIn": charger, "BatteryPower": battery,
                  "InstantAmperage": amperage, "Voltage": 12106}
        text = "\n".join('"%s" = %d' % (k, v % 2**64) for k, v in values.items())
        real, am.run = am.run, lambda *command: text if command[0] == "ioreg" else "InternalBattery 80%;"
        result = am.power()
        am.run = real
        return result
    check("power: on battery", watts(16500, 0, -16500, -1363) == (16.5, 0, 80))
    check("power: on the charger, battery full", watts(30000, 30000, 0, 0) == (30, 30, 80))
    check("power: charging", watts(31700, 52600, 20900, 1726) == (31.7, 52.6, 80))
    # Real values from a MacBook Pro that drew more than 32.8 W from its battery.
    check("power: more than 16 bits can hold", [round(watts(-b, 0, b, a)[0], 1) for b, a in (
          (18851, -3956), (2800, -4502), (23300, -3577))] == [46.7, 62.7, 42.2])


def test_plan():
    old = "Thu Jan  1 00:00:00 2026"
    procs = {pid: {"ppid": ppid, "pri": 31, "start": old, "path": path,
                   "name": path.rsplit("/", 1)[-1], "args": path} for pid, ppid, path in (
        (10, 1, "testagent"), (11, 10, "node"), (12, 11, "Test Browser"),    # opened by the agent
        (20, 1, "/Applications/Adobe Photoshop/Photoshop"), (21, 20, "helper"),
        (30, 1, "/Library/Adobe/sync"), (40, 1, "Notes"), (50, 1, "Chrome"),
        (60, 1, "Terminal"), (70, 1, "node"), (80, 1, "Music"))}
    apps = {pid: {"name": procs[pid]["name"], "bundle": bundle} for pid, bundle in (
        (12, "test.browser"), (20, "com.adobe.photoshop"), (40, "com.apple.notes"),
        (50, "com.google.chrome"), (60, "com.apple.terminal"), (80, "com.apple.music"))}
    config = dict(am.DEFAULTS)
    slow, freeze = am.plan(procs, apps, 20, {80}, config)
    check("full: agent work, background browser and services are slowed",
          slow == {11, 12, 30, 50, 70})
    check("full: the Adobe app you use stays fast, an agent's browser is not frozen",
          set(freeze) == {40})
    slow, background = am.plan(procs, apps, 20, {80}, config, "light")
    check("light: agent work stays fast, only services are slowed at once", slow == {30})
    check("light: background apps make room, music and terminal do not",
          set(background) == {40, 50})
    slow, background = am.plan(procs, apps, 40, {80}, dict(config, never_touch=["Chrome"]), "light")
    check("light: never_touch counts here too", set(background) == {20} and slow == {30})


    calls = []
    real, am.quietly = am.quietly, lambda command: calls.append(command)
    am.change(1, 1, config, {"mode": "off"}, None)      # only remembers light
    remembered = am.load_config()["mode"] == "light" and not calls
    am.change(0, 1, config, {"mode": "off"}, None)
    am.change(1, 1, config, {"mode": "light"}, None)
    am.change(0, 1, config, {"mode": "full"}, None)
    am.quietly = real
    os.remove(am.CONFIG)
    check("menu: the mode is remembered while off", remembered)
    check("menu: on, other mode, off", calls == [["on", "light"], ["on", "full"], ["off"]])


def test_art():
    sizes = {len(line) for on in (True, False) for agents in (0, 1, 5, 12, 120)
             for percent in (None, 0, 3, 50, 100) for frame in range(60)
             for line in am.art(percent, on, agents, agents // 2, frame)}
    check("art keeps its shape", len(sizes) == 1)
    narrow = {len(line) for line in am.art(50, True, 12, 3, 0, 50)}
    check("art fits a small window", max(narrow) <= 50)
    procs = {i: {"ppid": 2 if path == "helper of Mail" else -1, "path": path, "name": path.rsplit("/", 1)[-1]} for i, path in enumerate((
        "/Applications/Utilities/Adobe Creative Cloud/Core Sync.app/Contents/Core Sync",
        "/Library/Application Support/Adobe/helper", "/System/Applications/Mail.app/Contents/Mail",
        "node", "helper of Mail", "/x/An App With A Very Long Name.app/Contents/x"))}
    items = am.groups(procs, procs)
    check("status counts helpers with their app", items[0] == "Adobe ×2" and "Mail ×2" in items)
    lines = am.box([("Title", ["x" * 99, ""]), ("Second", am.in_columns(items)),
                    ("Third", am.in_columns([]))])
    check("status box keeps its shape", {len(line) for line in lines} == {64})
    procs = {pid: {"ppid": ppid, "name": name, "args": args} for pid, ppid, name, args in (
        (10, 1, "testagent", ""), (11, 10, "zsh", "zsh -c make"),       # runs a command
        (20, 1, "testagent", ""), (21, 20, "npm", "npm exec some-mcp"),  # only an MCP server
        (12, 11, "testagent", ""), (30, 1, "node", "node x"))}           # nested, unrelated
    check("counts open and busy agents", am.count_agents(procs) == (2, 1))


def test_mode():
    write(FRONT, 0)
    write(LIGHT, 0.8)
    agent = dummy("exec -a testagent bash -c 'zsh -c \"sleep 301; true\" & "
                  "(exec -a mcp-server sleep 302) & (exec -a dev-server sleep 306) & sleep 303; true'")
    app = dummy("exec -a TestApp bash -c 'sleep 304 & sleep 305; true'")
    everything = am.processes

    def only_ours():
        procs = everything()
        ours = am.descendants(procs, [agent.pid, app.pid])
        ours |= {os.getpid(), (am.read_json("state.json") or {}).get("watcher", -1)}
        return {p: v for p, v in procs.items() if p in ours}

    def light(new=None):
        if new is not None:
            write(LIGHT, new)
        return float(read(LIGHT))

    am.processes, am.brightness = only_ours, light
    am.dock_apps = lambda: {app.pid: {"name": "TestApp", "bundle": "test.app"}}
    am.frontmost = lambda: int(read(FRONT) or 0)
    am.busy_pids = lambda: set()
    am.idle_seconds = lambda: 0
    try:
        time.sleep(1.5)
        am.cmd_on()
        check("agent work moves to the efficiency cores", wait(lambda: slow("sleep 301")))
        check("so does a dev server started directly", wait(lambda: slow("dev-server 306")))
        check("app and its child are frozen", wait(lambda: frozen("sleep 304") and frozen("sleep 305")))
        check("MCP server is left alone", not slow("mcp-server 302") and not frozen("mcp-server 302"))
        check("agent is left alone", everything()[agent.pid]["pri"] > 4)
        check("display is dimmed", light() == 0.25)
        write(FRONT, app.pid)
        check("app wakes up when it comes to the front", wait(lambda: not frozen("sleep 304")))
        write(FRONT, 0)
        check("and freezes again afterwards", wait(lambda: frozen("sleep 304")))
        am.save_config(dict(am.DEFAULTS, brightness=0.1, freeze_apps=False))
        check("changed settings apply at once",
              wait(lambda: light() == 0.1 and not frozen("sleep 304")))
        am.save_config(am.DEFAULTS)
        am.cmd_off()
        check("off: app runs", not frozen("sleep 304") and not frozen("sleep 305"))
        check("off: work is fast again", not slow("sleep 301") and not slow("dev-server 306"))
        check("off: brightness is back", light() == 0.8)
        check("off: no state left", am.read_json("state.json") is None)
        am.cmd_on()
        wait(lambda: frozen("sleep 304") and slow("sleep 301"))
        os.kill(am.read_json("state.json")["watcher"], signal.SIGKILL)
        check("crash: app wakes up by itself", wait(lambda: not frozen("sleep 304")))
        check("crash: work is fast again", wait(lambda: not slow("sleep 301")))
        check("crash: no state left", wait(lambda: am.read_json("state.json") is None))

        am.cmd_on("light")
        check("light: is on at once", am.current_mode() == "light")
        check("light: background app is slowed", wait(lambda: slow("sleep 304") and slow("sleep 305")))
        check("light: but not frozen", not frozen("sleep 304") and not frozen("sleep 305"))
        check("light: agent work stays fast", not slow("sleep 301") and not slow("dev-server 306"))
        check("light: display is left alone", light() == 0.8)
        write(FRONT, app.pid)
        check("light: app is fast when it comes to the front",
              wait(lambda: not slow("sleep 304") and not slow("sleep 305")))
        write(FRONT, 0)
        wait(lambda: slow("sleep 304"))
        am.cmd_on("full")
        check("light to full: work is slowed, app is frozen",
              wait(lambda: slow("sleep 301") and frozen("sleep 304")) and am.current_mode() == "full")
        am.cmd_on("light")
        check("full to light: work is fast, app runs", am.current_mode() == "light"
              and wait(lambda: not slow("sleep 301") and not frozen("sleep 304")))
        wait(lambda: slow("sleep 304"))
        am.cmd_off()
        check("light off: app is fast again", not slow("sleep 304") and not slow("sleep 305"))
        am.cmd_on()
        check("on without a mode uses the last one", am.current_mode() == "light")
    finally:
        am.cmd_off()
        for p in (agent, app):
            os.killpg(p.pid, signal.SIGCONT)
            os.killpg(p.pid, signal.SIGKILL)


def test_usage():
    procs = {pid: {"ppid": ppid, "name": name, "path": name, "args": args, "start": "x"}
             for pid, ppid, name, args in (
                 (10, 1, "testagent", ""), (11, 10, "npm", "npm exec some-mcp"),
                 (12, 10, "zsh", "zsh -c x"), (13, 12, "ruby", ""), (30, 1, "Notes", ""))}
    real = am.processes, am.counters
    used = {pid: (100.0, 100.0, 2**30) for pid in procs}
    am.processes, am.counters = lambda: procs, used.get
    sample, usage = am.measure(None)
    check("usage: nothing to show before the second look", usage is None)
    cores = os.cpu_count()
    used[13] = (100.0 + 4 * cores, 120.0, 2 * 2**30)
    used[30] = (900.0, 900.0, 9 * 2**30)                    # not an agent's
    procs[14], used[14] = dict(procs[13], start="y"), (cores, 10.0, 2**30)     # new
    usage = am.measure((sample[0] - 10, sample[1]))[1]
    check("usage: counts agents and their work since the last look",
          abs(usage["cpu"] - 0.5) < 0.01 and abs(usage["watts"] - 3) < 0.05
          and usage["ram"] == 6 * 2**30)
    am.processes, am.counters = real

    def plain(line):
        return re.sub(r"\033\[\d+m", "", line)
    much = {"cpu": 1, "watts": 123.4, "ram": 99 * 2**30}
    check("usage: one line that fits", all(len(plain(am.usage_line(u, w, c))) <= c
          for u in (None, much, dict(much, cpu=0, watts=0, ram=0)) for w in (0, 30) for c in (60, 80, 120)))
    check("usage: bars match the values", re.split(" {2,}", plain(am.usage_line(
          {"cpu": 0.5, "watts": 10, "ram": 0}, 20, 120)))[2:] ==
          ["CPU █████░░░░░ 50%", "RAM ░░░░░░░░░░ 0.0 GB", "Power █████░░░░░ 10.0 W"])

    start, clock = am.counters(os.getpid()), os.times()
    block = bytearray(b"x") * (200 * 2**20)
    while os.times().user - clock.user < 0.5:
        pass
    end, now = am.counters(os.getpid()), os.times()
    seconds = now.user + now.system - clock.user - clock.system
    check("usage: CPU time, energy and memory from macOS are right",
          abs(end[0] - start[0] - seconds) < 0.1 and end[1] > start[1]
          and 0.9 < (end[2] - start[2]) / len(block) < 1.3)


def test_window():
    """The real menu in windows of different heights. It must never scroll."""
    for height in (50, 32, 24, 18, 12, 6):
        pid, fd = pty.fork()
        if pid == 0:
            os.environ["HOME"], os.environ["TERM"] = tempfile.mkdtemp(), "xterm-256color"
            fcntl.ioctl(0, termios.TIOCSWINSZ, struct.pack("HHHH", height, 70, 0, 0))
            os.execv("/usr/bin/python3", ["/usr/bin/python3", TOOL])
        screen, end = "", time.time() + 15
        while (screen.count("\033[H") < 3 or height == 50 and " GB" not in screen) and time.time() < end:
            if select.select([fd], [], [], 0.2)[0]:
                screen += os.read(fd, 65536).decode(errors="replace")
        os.write(fd, b"q")
        wait(lambda: select.select([fd], [], [], 0)[0] and not os.read(fd, 65536)
             or os.waitpid(pid, os.WNOHANG)[0] == pid)
        if height == 50:
            check("menu shows what the agents use", "Agents use" in screen and " GB" in screen)
        frames = screen.split("\033[H")[1:-1]
        check("menu fits %d lines" % height, len(frames) >= 2 and all(
            f.count("\n") < height and "> Agent Battery Mode" in f for f in frames))
    for selected in range(8):
        lines = ["", "head"] + [("  > " if i == selected else "    ") + "row" for i in range(8)]
        shown = am.fit(["art"], lines, 4)
        check("small window follows row %d" % selected, len(shown) == 4 and "  > row" in shown)


def test_menu():
    """The real menu in a pseudo terminal, with its own home folder."""
    home = tempfile.mkdtemp()
    pid, fd = pty.fork()
    if pid == 0:
        os.environ["HOME"] = home
        os.environ["TERM"] = "xterm-256color"
        os.execv("/usr/bin/python3", ["/usr/bin/python3", TOOL])
    screen = [""]

    def shows(text, seconds=15):
        end = time.time() + seconds
        while time.time() < end:
            if text in screen[0]:
                return True
            if select.select([fd], [], [], 0.2)[0]:
                try:
                    screen[0] += os.read(fd, 65536).decode(errors="replace")
                except OSError:
                    return text in screen[0]
        return False

    def press(keys):
        screen[0] = ""
        os.write(fd, keys.encode())

    down, enter = "\033[B", "\r"
    check("menu opens with the art", (shows("agents open") or shows("agent open")) and shows("q: quit"))
    for _ in range(2):
        press(down)
        shows("q: quit")
    press(enter)
    awake = home + "/.local/state/agentmode/awake.json"
    check("menu: keep awake starts caffeinate", wait(lambda: os.path.exists(awake)))
    caffeinate = json.loads(read(awake))["pid"]
    shows("q: quit")
    press("\033[D")
    check("menu: and stops it", wait(lambda: not os.path.exists(awake)))
    shows("q: quit")
    for _ in range(2):          # skips the lid row without changing it
        press(down)
        shows("q: quit")
    press(enter)
    config = home + "/.config/agentmode.json"
    check("menu: saves a setting", wait(lambda: os.path.exists(config))
          and json.loads(read(config))["brightness"] == 0.5)
    shows("Saved.")
    press("q")
    shows("\033[?1049l")        # the menu only ends once its last output was read
    check("menu: q quits", wait(lambda: os.waitpid(pid, os.WNOHANG)[0] == pid))
    out = subprocess.run(["ps", "-o", "stat=", "-p", str(caffeinate)],
                         capture_output=True, text=True).stdout
    check("menu: no caffeinate left", out.strip() in ("", "Z"))


tests = {"rules": test_rules, "power": test_power, "plan": test_plan, "art": test_art, "mode": test_mode, "menu": test_menu,
         "window": test_window, "usage": test_usage}
for name in sys.argv[1:] or tests:
    tests[name]()
print("\n%s" % ("FAILED: " + ", ".join(failed) if failed else "all passed"))
sys.exit(bool(failed))
