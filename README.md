# Agent Battery Mode

**Your Mac powers down. Your AI agents keep working.**

```
                  ╭────────────────────────────────────╮
   ╭─────────╮    │ ╭─┴─╮ ╭─┴─╮ ╭─┴─╮ ╭─┴─╮ ╭─┴─╮      │
   │      z  │    │ │o o│ │ oo│ │oo │ │- -│ │- -│  +2  ├╮
   │   z     │    │ ╰┬─┬╯ ╰┴─┴╯ ╰┬─┬╯ ╰┬─┬╯ ╰┬─┬╯      ├╯
   ╰─────────╯    │ ██████████░░░░░░░░░░░░░░░░░░   34% │
  ▀▀▀▀▀▀▀▀▀▀▀▀▀   ╰────────────────────────────────────╯
                    7 agents open, 3 running commands

  Agent Battery Mode   10.8 W used, 0.0 W from the charger
  Agents use   CPU █░░░░░░░░░ 12%   RAM ████░░░░░░ 6.7 GB   Power █░░░░░░░░░ 1.5 W

  > Agent Battery Mode       on               off restores everything
    Mode                     full             slow down and freeze the rest
    Keep Mac awake           off              caffeinate
    Run with lid closed      off              asks for your password

    In full mode
    Dim display to           25 %
    Display off after        5 min            without input
    Freeze background apps   on
    Stop Colima when idle    off              10 min without containers
```

That is the menu, and it shows real data: your charge, and one robot per open agent. Robots that
are awake are running a command right now. The others are thinking or waiting for you, which looks
the same from outside.

The line below shows what your agents and everything they started use right now: their share of all
CPU cores, of the memory and of the power your Mac draws. macOS counts all three per process. Power
is CPU power only, display and graphics are not in it.

Coding with AI agents drains a MacBook fast. Most of that is not the agent itself, it is what
the agent starts: tests, builds, dev servers, headless browsers, a Docker VM. macOS runs all of
it on the fast, power-hungry cores.

`agentmode` moves that work to the efficiency cores, dims the display and freezes the apps you
are not using. One command switches it on, one restores everything.

## Two modes

| | Full | Light |
|---|---|---|
| For | on battery, only the agents matter | you keep working next to your agents |
| Agents | fast cores | fast cores |
| Their tests, builds, dev servers | efficiency cores | fast cores |
| Apps in the background | frozen | efficiency cores, still running |
| The app in front | fast | fast |
| Cloud sync and updaters | efficiency cores | efficiency cores |
| Display | dimmed, then off | left alone |

Light mode is about performance for your agents, not about battery. What it saves is not measured
yet.

## Install

```bash
npm install -g agent-battery-mode
```

With nvm, npm installs into the Node version that is active right now. To have `agentmode` in all of
them, add `--prefix ~/.local` and make sure `~/.local/bin` is in your `PATH`.

Needs a Mac with Apple silicon and Apple's Command Line Tools (`xcode-select --install`).
No admin rights (only the lid switch asks for your password), nothing running while the mode is
off, no dependencies: it is one readable Python script.

## Use

```bash
agentmode            # menu
agentmode on               # in the mode you used last, full at first
agentmode on light         # light mode, also switches over from full
agentmode on full          # and back
agentmode off              # restores everything
agentmode status           # power draw, what is slowed down or frozen
agentmode preview          # what "on" would do, without changing anything
agentmode bench            # measure the efficiency cores on your own Mac
```

The mode keeps running when you quit the menu or close the terminal, until you turn it off or
restart. `agentmode status` shows whether it is on:

```
╭─ Agent Battery Mode ─────────────────────────────────────────╮
│  Mode           ● on, light                                  │
│  Keep awake     ● on                                         │
│  Lid closed     ● keeps running                              │
│                                                              │
│  Agents         8 open, 5 running commands                   │
│  Power          17.6 W used, 17.6 W from the charger         │
│  Battery        ████████████████████ 100%                    │
├─ Efficiency cores: 35 processes ─────────────────────────────┤
│  Adobe ×13            Dropbox ×9           Spotify ×6        │
│  Google Drive ×5      FigmaAgent           Mail              │
╰──────────────────────────────────────────────────────────────╯
```

Two more switches, in the menu or as commands:

```bash
agentmode awake on        # keep the Mac awake (caffeinate). "display" keeps the display on too
agentmode lid on          # keep running with the lid closed (pmset disablesleep, asks for sudo)
```

They are independent of the battery mode. `lid on` even survives a restart, so switch it off when
you are done: your Mac does not sleep in your bag either, mind the heat and the battery.

## What it saves

All numbers are for full mode.

Measured on one 14" MacBook Pro (M2 Pro, macOS 26.1, Low Power Mode already on), with Claude Code
agents working:

| | Off | On |
|---|---|---|
| Whole Mac, 5 minute average | 16.5 W | 10.8 W |

The same work on the efficiency cores used about 65 % less CPU energy and took about 1.5 times as
long (`agentmode bench`, four processes).

This is one Mac and one run with a changing workload, not a lab result. Your numbers will differ.
Pull requests with your own measurements are welcome.

## Which agents

| Agent | |
|---|---|
| Claude Code | in daily use |
| Codex | detection checked with a real Codex process |
| Grok Build, Gemini CLI, opencode, Cursor CLI, Copilot CLI, Amp, Droid, Goose, aider, Qwen, Kimi, Kiro, Crush, OpenClaw | recognised by name, not tested yet |

Something missing? Add its command name to `agents` in the settings, or open a pull request.
Terminals and editors are never frozen, so an agent the tool does not know keeps running too. Its
tests and builds may still move to the efficiency cores.

## What full mode does

| What | How |
|---|---|
| Agents (Claude Code, Codex, ...), MCP servers, terminals, editors | left alone |
| Tests, builds, dev servers, VMs, cloud sync, background browsers | efficiency cores (`taskpolicy`) |
| Other apps in the background for 20 seconds | frozen (`SIGSTOP`), woken when you click them |
| Apps playing audio, in a call or keeping the Mac awake | not frozen |
| Display | dimmed to 25 %, off after 5 minutes without input |
| The Mac itself | stays awake |

A small watcher keeps sorting, because agents start new processes all the time. If it crashes, a
second process notices and restores everything.

## Good to know

- **Work takes longer in full mode.** You have only a few efficiency cores. With many builds and tests in
  parallel, strict test timeouts can fail even though the code is fine.
- **Frozen means frozen.** A frozen app does nothing, so no notifications and no syncing until you
  click it. If something hangs: `agentmode off`.
- **Dimming uses a private Apple framework** and may break with a macOS update.
- **It does not replace a charger.** With the display off my Mac still needed around 6 W. A 2.5 W
  USB port was not enough. I tried.
- **Tested on one Mac so far.** Try `agentmode preview` first.

## Settings

Change them in the menu or in `~/.config/agentmode.json`. Light mode only uses `agents` and
`never_touch`.

```json
{
  "mode": "full",
  "brightness": 0.25,
  "display_off_after": 300,
  "freeze_apps": true,
  "stop_idle_colima": false,
  "agents": ["my-agent"],
  "never_touch": ["Notion"],
  "quit_apps": ["Creative Cloud"]
}
```

## Test

```bash
npm test
```

The tests only touch their own dummy processes.

## License

MIT
