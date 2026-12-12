<div align="center">

<img src="web/icon.svg" width="88" alt="Ember logo">

# Ember

**Know how much of your Claude Code allowance is left, and use it well before it resets.**

![Python 3.12+](https://img.shields.io/badge/Python-3.12%2B-3776AB?logo=python&logoColor=white)
![Windows 11](https://img.shields.io/badge/Windows-11-0078D4)
![No dependencies](https://img.shields.io/badge/dependencies-none-2ea44f)
![Runs on your computer](https://img.shields.io/badge/runs-on%20your%20computer-c15f3c)

[Features](#features) · [Screenshots](#screenshots) · [Quick start](#quick-start) · [How it works](#how-it-works) · [Privacy](#privacy-and-security) · [Troubleshooting](#troubleshooting)

<br>

<img src="docs/screenshots/home.png" width="900" alt="Ember home page showing weekly and 5-hour usage, a suggested task and tips">

</div>

> All screenshots use made-up demo data.

## Why Ember

A Claude Pro or Max plan gives you a weekly and a 5-hour allowance. It is easy to run out in the
middle of something, or to reach the reset with half of it unused. Ember puts both numbers on one
page, forecasts where you are heading, and suggests what to work on next.

It is a small local web app written in plain Python and JavaScript. There is nothing to
`pip install`, no account to create and no server in the cloud.

## Features

| Page | What you get |
|---|---|
| **Home** | An analytics dashboard: weekly and 5-hour usage, a weekly burn-up chart with forecast, today's tokens, 7-day charts by day, project and model, the next task, tips and how full each recent session is |
| **Usage** | Tokens by day, project, model and skill, cache reads vs. writes, and your most expensive sessions |
| **Planner** | To do / Doing / Done board with size, priority and due date, one-click prompt copying, spare-allowance jobs and a `TODO` scanner |
| **Library** | Your prompt library with search and tags, plus the skills, slash commands and subagents you have and how often you use them |
| **Setup** | MCP servers, hooks, plugins, `CLAUDE.md` files and alert settings |
| **History** | Past weeks, project handoff, daily recap, weekly report and recent sessions |

**Windows notifications** tell you when a session's context or your 5-hour window is nearly full,
and when a lot of the week is about to go unused.

## Screenshots

<table>
  <tr>
    <td width="50%"><img src="docs/screenshots/usage.png" alt="Usage page with token totals, cache bar and expensive sessions"></td>
    <td width="50%"><img src="docs/screenshots/planner.png" alt="Planner page with a suggested task and a three-column board"></td>
  </tr>
  <tr>
    <td align="center"><b>Usage</b>: where your tokens go</td>
    <td align="center"><b>Planner</b>: what to do next</td>
  </tr>
  <tr>
    <td width="50%"><img src="docs/screenshots/home-dark.png" alt="Home page in dark mode"></td>
    <td valign="middle"><b>Light and dark</b><br><br>Follows your Windows setting, or switch with the <b>Theme</b> button.</td>
  </tr>
</table>

## Quick start

### You need

- **Windows** (built and tested on Windows 11)
- **Python 3.12 or newer**
- **Claude Code** signed in with a Claude subscription, either the VS Code extension or the `claude` command
- Microsoft Edge, for the app window (without it Ember opens in your default browser)

### Install

```bash
git clone https://github.com/Antonius-Ricky/Ember.git
cd Ember
python install.py
```

Then open **Ember** from your desktop or Start menu. It starts the server on port `8765` if needed
and opens in its own window.

`install.py` also builds a small `Ember.exe` with the C# compiler that ships with Windows. It runs
your installed Python inside it, so Task Manager shows **Ember** rather than Python. Run
`install.py` again after upgrading Python.

Prefer not to install shortcuts? Run it from a terminal:

```bash
python dashboard.py --open
```

### Get your first reading

Press **Refresh usage** on Home. That's it.

## Everyday use

### Keep your numbers fresh

The page updates itself every 30 seconds, but Claude Code only saves a new usage reading when
`/usage` runs. **Refresh usage** runs it for you in a few seconds (opening `/usage` in VS Code does
the same). Each card shows how old its reading is, and Claude Code saves at most about one a minute.

You can also type the percentages in by hand under **Enter usage by hand**.

### Plan your week

1. Add tasks in **Planner** with a size (**S**, **M**, **L**), a priority and a ready-made prompt.
2. Read **What should I do now?** It skips tasks that don't fit what is left, puts near deadlines
   first, then favors bigger jobs when you are behind pace and smaller ones when you are ahead.
3. Press **Copy prompt** and paste it into Claude Code. Large tasks get `/plan` in front.
4. Press **Start** and **Done** as you go.

Ember learns what each size costs you from the change in weekly usage between **Start** and
**Done**. Press **Refresh usage** just before each. Until three tasks of a size are measured, it
shows a guess.

### Start a fresh session without losing your place

Long sessions re-send a lot of context with every reply. When you switch tasks:

1. Open **History → Project handoff** and press **Build summary**. It is made from your local logs,
   so it uses no tokens.
2. Paste it into a new session.

The summary shows what you worked on, not why. For decisions and reasons, use
**Copy end-of-session prompt** first, which has Claude write a `HANDOFF.md`.

### Alerts

| Alert | When | Repeats |
|---|---|---|
| Context filling up | A session used in the last hour reaches **75%** or **90%** | Once per level per session |
| 5-hour limit | The window reaches **75%** or **90%** | Once per level per window |
| Unused allowance | Under **36 hours** to the weekly reset with **20%** or more likely unused | At most every 12 hours |

Alerts appear only while Ember is running, and you can change the levels on **Setup**.

## How it works

```mermaid
flowchart LR
    subgraph PC["Your computer"]
        CC["Claude Code"]
        LOGS["Session logs<br/>~/.claude/projects"]
        CACHE["Usage cache<br/>~/.claude.json"]
        EMBER["Ember<br/>127.0.0.1:8765"]
        DATA["data/<br/>tasks, prompts, history"]
        UI["Ember window"]
        TOAST["Windows notifications"]
        CC -->|writes| LOGS
        CC -->|writes| CACHE
        LOGS --> EMBER
        CACHE --> EMBER
        EMBER <--> DATA
        EMBER <--> UI
        EMBER --> TOAST
        EMBER -.->|"Refresh usage runs /usage"| CC
    end
    CC <-->|your sign-in| API["Anthropic"]
```

| Shown | Comes from |
|---|---|
| Weekly and 5-hour % | The cached reading in `~/.claude.json`, or what you type in |
| Tokens, projects, context | Session logs in `~/.claude/projects` |
| Skill and plugin use | The logs and counters Claude Code keeps |

Claude Code logs each reply on several lines, so Ember counts every reply once. Claude Code also
deletes old logs, so Ember keeps its own small history in `data/`.

## Privacy and security

**Ember itself makes no network requests and never reads your login.**

- Listens on `127.0.0.1` only and checks the `Host` header.
- Every change needs a matching `Origin` and a CSRF token that is new each time Ember starts.
- Strict Content Security Policy. File and log text is shown as text, never as HTML.
- From MCP and hook settings it reads only names, types, hosts and program names, never keys,
  arguments or environment values.
- `.credentials.json` is never opened.
- Text that looks like a secret is hidden in TODOs, prompts, session titles, summaries and
  `CLAUDE.md` views.

**The one command it runs.** **Refresh usage** starts your own Claude Code with a fixed `/usage`,
with no tools, MCP servers or project settings, and only when you click. Claude Code contacts
Anthropic with your sign-in. It used no tokens when tested (version 2.1.345), and the button
switches itself off if a run ever does.

**Please keep in mind**

- There is no password. Any program or user on your computer can open the page, so don't run Ember
  on a shared machine.
- Secret hiding recognizes common formats only. Read a summary before you share it.
- `data/` holds your session titles, project paths, recent prompts and tasks. It is in
  `.gitignore`; keep it that way.

## Good to know

- The usage cache format is not documented by Claude Code. An update could change it, and then you
  would enter numbers by hand until Ember is fixed.
- Forecasts, task costs and tips are **estimates**. Claude Code doesn't say how tokens map to plan
  limits, and chats on claude.ai share the same allowance.
- Context window sizes aren't in the logs. Check yours with `/context` and set them on **Setup**.
- macOS and Linux are untested. Notifications and shortcuts are Windows only.

## Commands

| Command | What it does |
|---|---|
| `python install.py` | Builds `Ember.exe` and adds desktop and Start menu shortcuts |
| `python install.py --startup` | Also starts Ember, with no window, when you sign in |
| `python install.py --remove` | Removes every shortcut it made |
| `python dashboard.py --open` | Runs in a terminal and opens your browser |
| `python dashboard.py --port 9000` | Uses another port (the shortcut always uses 8765) |
| `python dashboard.py --test-notify` | Sends a test notification |
| `python -m unittest` | Runs the tests, which use made-up data only |

To stop Ember, use **Setup → Stop Ember**. Closing the window leaves it running so alerts still arrive.

## Troubleshooting

<details>
<summary><b>"Another program is using port 8765"</b></summary>

Close that program, or run `python dashboard.py --port 9000 --open`.
</details>

<details>
<summary><b>No reading, or an old one</b></summary>

Press **Refresh usage**. If that fails, open `/usage` in Claude Code, or enter the numbers by hand.
</details>

<details>
<summary><b>"Claude Code wasn't found"</b></summary>

Install the Claude Code extension for VS Code, or make sure `claude` is on your `PATH`.
</details>

<details>
<summary><b>No notifications</b></summary>

Run `python dashboard.py --test-notify`. If nothing appears, open Windows **Settings → System →
Notifications**, turn **Do not disturb** off and allow **Windows PowerShell**.
</details>

<details>
<summary><b>"Expired page. Reload and try again."</b></summary>

Ember restarted since the page was opened. Press <kbd>F5</kbd>.
</details>

## Project layout

```text
dashboard.py     starts the server
Ember.pyw        opens the app window
install.py       Windows shortcuts
ember/           server, log reading, forecasts, planner, alerts
web/             the page: HTML, CSS, JavaScript, icon
tests/           unit tests with made-up data
data/            your data, created on first run (not committed)
```

---

<div align="center">
<sub>Ember is an independent project. It is not made or endorsed by Anthropic.<br>
Claude and Claude Code are trademarks of Anthropic.</sub>
</div>
