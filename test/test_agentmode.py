"""Runs the real tool against its own dummy processes only.

Every look at the system is replaced or filtered, so no other process, setting
or display is touched.  Usage: /usr/bin/python3 test/test_agentmode.py
"""
import importlib.machinery
import importlib.util
import json
import os
import pty
import select
import signal
import subprocess
import sys
import tempfile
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


def test_art():
    sizes = {len(line) for on in (True, False) for agents in (0, 1, 5, 12, 120)
             for percent in (None, 0, 3, 50, 100) for frame in range(60)
             for line in am.art(percent, on, agents, agents // 2, frame)}
    check("art keeps its shape", len(sizes) == 1)
    narrow = {len(line) for line in am.art(50, True, 12, 3, 0, 50)}
    check("art fits a small window", max(narrow) <= 50)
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
    finally:
        am.cmd_off()
        for p in (agent, app):
            os.killpg(p.pid, signal.SIGCONT)
            os.killpg(p.pid, signal.SIGKILL)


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


tests = {"rules": test_rules, "art": test_art, "mode": test_mode, "menu": test_menu}
for name in sys.argv[1:] or tests:
    tests[name]()
print("\n%s" % ("FAILED: " + ", ".join(failed) if failed else "all passed"))
sys.exit(bool(failed))
