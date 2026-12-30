# RAPR AI — full guide

This is the detailed guide: running from source, Telegram setup, every command, and how each feature works.
For the quick install, see the [README](../README.md#install).

## Prerequisites

| Requirement | Notes |
|-------------|-------|
| Windows 10/11, macOS, or Linux | The Windows installer and the Mac / server one-liners in the [README](../README.md#install) set all of this up for you. These steps are for running from source. |
| Python 3.10+ | [python.org](https://www.python.org/downloads/) — tick "Add to PATH" during install |
| A Telegram account | To create the bot and receive messages |
| Claude Code installed | `claude` must be on your PATH (or whichever AI CLIs you want to use) |

---

## Step 1 — Create a Telegram Bot

1. Open Telegram and search for **@BotFather**
2. Send `/newbot`
3. Choose a name (e.g. `My RAPR AI`)
4. Choose a username ending in `bot` (e.g. `my_raprai_bot`)
5. BotFather replies with a token:
   ```
   123456789:ABCDefgh-XXXXXXXXXXXXXXXXXXXXXXX
   ```
   Copy it — you'll need it in Step 3.

6. *(Optional)* Give your bot Kelvin's face: send `/setuserpic` to **@BotFather**, pick your bot, and upload `frontend2/assets/kelvin/avatar.png`.

> **Kelvin, always around.** On Windows RAPR starts quietly when you sign in (tray menu: **Start on Login**; set `RAPR_NO_AUTOSTART=1` in `.env` to never turn it on by itself), so Kelvin is there after a restart too. He stays awake while you're at your PC and only naps after 10 minutes without keyboard or mouse. He speaks up in a speech bubble when something is for you: your brief and check-ins, approvals, and finished work or errors while RAPR's window is closed. Click the bubble to open that part of RAPR. **Click Kelvin to ask him anything** (or `@codex …` to pick the AI); the session you have open answers, or Kelvin picks an AI, and the answer appears in his bubble.
>
> **Desktop Kelvin.** On Windows a small Kelvin sits on your desktop. Double-click him to open RAPR. Drag him anywhere, scroll the mouse wheel over him to resize (small, medium, large), hover and click ✕ to hide him, or right-click for *Hide for 1 hour* and *Show → Only while AI works* (he then appears only when an AI is working or needs your approval). The same choices are in the tray menu (**Kelvin on desktop**) and **Settings → Personalization**.

> **Kelvin stickers.** Kelvin, the RAPR AI penguin, can also send a sticker when a long task or pipeline finishes, when a run fails, and alongside approval requests. It's off by default: turn on **Settings → Personalization → Kelvin stickers on Telegram**.

---

## Step 2 — Find your Telegram User ID

1. Open Telegram and search for **@userinfobot**
2. Send `/start`
3. It replies with your numeric user ID (e.g. `987654321`)

   Copy it — this whitelists only you to control the bot.

---

## Step 3 — Set up the project

Open a Command Prompt in the project folder and run:

```bat
setup.bat
```

This will:
- Check that Python is installed
- Install all Python dependencies (`python-telegram-bot`, `fastapi`, `uvicorn`, `python-dotenv`)
- Copy `.env.example` → `.env`

---

## Step 4 — Configure `.env`

Open `.env` in any text editor and fill in the required values (or use the setup wizard at `http://localhost:8000/setup` on first run):

```env
TELEGRAM_BOT_TOKEN=123456789:ABCDefgh-XXXXXXXXXXXXXXXXXXXXXXX
ALLOWED_USER_IDS=987654321
```

> **Note:** API keys and tokens are automatically migrated to an encrypted vault on first run. After migration, `.env` entries show `vault-managed` as a placeholder — the real values are Fernet-encrypted in SQLite.

All available settings:

| Variable | Required | Description |
|----------|----------|-------------|
| `TELEGRAM_BOT_TOKEN` | ✅ | Token from @BotFather (Step 1) |
| `ALLOWED_USER_IDS` | ✅ | Your user ID from @userinfobot (Step 2). Comma-separate for multiple users. |
| `SESSION_CWD` | — | Default working directory when a new session is created (defaults to the folder where you run the script) |
| `OUTPUT_IDLE_TIMEOUT` | — | Seconds of silence before assuming output is done (default: `1.5`) |
| `OUTPUT_MAX_WAIT` | — | Hard cap in seconds before returning whatever was received (default: `60`) |
| `OUTPUT_NO_RESPONSE` | — | Seconds to wait if no output arrives at all (default: `5`) |
| `WEB_PORT` | — | Port for the web UI (default: `8000`) |
| `WEB_HOST` | — | Host to bind the web server to (default: `127.0.0.1`) |
| `CLAUDE_TIMEOUT` | — | Max seconds to wait for any AI response (default: `600`). Increase for long tasks. |

---

## Step 5 — Run

Double-click **`launch.bat`**, or run it from the command line:

```bat
:: Start with the default working directory (from .env or the script folder)
launch.bat

:: Start in a specific project folder
launch.bat C:\projects\myapp
launch.bat "C:\My Projects\website"
```

Your browser opens automatically at **http://localhost:8000**. The Telegram bot is active at the same time.

> **Tip — per-project shortcuts:** Right-click `launch.bat` → *Create shortcut*, open the shortcut properties, and append your project path to the **Target** field:
> ```
> C:\...\raprai\launch.bat  C:\projects\website
> ```
> Give each shortcut a different name and pin them to your taskbar.

---

## Sessions — the core concept

RAPR AI is built around sessions. Each session is an independent process with its own AI, working directory, and conversation history. You can run as many as you like simultaneously.

**Focused session** — only one session is "focused" at a time. All typing (in Telegram or the web UI) goes to the focused session. You can switch focus at any moment.

**Session states:**
- 🟢 Running (shell, no AI active)
- 🟡 Running with an AI (Claude / Gemini / Codex)
- 🔴 Stopped

**Resuming a stopped session** — you can restart any stopped session. You can also switch it to a different AI when you resume — e.g. start a session with Claude Code, stop it, resume it under Gemini.

---

## Web UI

```
┌──────────────────────────────────────────────────────────────┐
│  ◈ RAPR AI                                   ≡  ●      │  ← header (history / connection)
│──────────────────────────────────────────────────────────────│
│  📁  2 sessions ·  C:\projects\webapp              [🔍]      │  ← dir bar (focused session CWD)
│──────────────────────────────────────────────────────────────│
│                                                              │
│                                 You   [🤖 Claude #1]  12:34 │
│                    ┌──────────────────────────────────┐      │
│                    │  refactor the auth module        │      │
│                    └──────────────────────────────────┘      │
│                                                              │
│  Claude Code  🤖 Claude #1                          12:34   │
│  ┌──────────────────────────────────────────────────┐        │
│  │  I'll start by reading the current auth files…   │        │
│  └──────────────────────────────────────────────────┘        │
│                                                              │
│  🤖 Claude #1…  ● ● ●                                        │  ← per-session thinking indicator
│                                                              │
│──────────────────────────────────────────────────────────────│
│  [🤖 Claude #1 ▾]  Type a message…                  [Send]  │  ← session picker + input
└──────────────────────────────────────────────────────────────┘
```

### Session picker chip (bottom-left)

Click the chip (shows the focused session's emoji and name) to open the sessions menu:

- **Active sessions** — all running/stopped sessions listed. Tick marks the focused one. Tap any to switch focus.
- **New Session** — create a new session with Claude Code, any loaded integration, or a raw shell.
- **Focused Session controls** — interrupt, stop, or clear history for the current session.

### Switching a chat to another AI

Open the AI menu next to the message box and choose **Switch this chat to…**. The chat, its folder and its waiting messages stay. The new AI gets the recent conversation (up to 10 exchanges, long ones shortened) with your next message, and an AI you come back to gets what it missed. Each AI uses the model you last chose for it. **Clear chat** makes every AI forget the conversation.

### Sending more while the AI works

A message you send while the session is busy waits its turn, up to 20 per session (from Telegram and the other chat apps too). In the app they are listed above the message box:

- **Stop & send** stops the current task and sends that message now.
- **Edit** takes it back into the message box; **✕** removes it.
- If you press Stop, a run fails or a budget runs out, the rest go **on hold** until you click **Resume** or send something new.

Waiting messages aren't kept when RAPR restarts. Press **↑** in an empty message box to bring back what you sent before, **↓** to go forward again.

### When an AI reaches its usage limit

Another AI you've set up takes over, as when an AI can't be reached. If you have no other AI, the others are out of usage too, or you turned switching off (**Settings → Auto-Switch AI**), your message waits: it goes back to the front of the queue and runs again by itself about a minute after the reset. RAPR tells you the time, in the chat and on Telegram or WhatsApp if you wrote from there. The AI is told that part of the work may already be done.

- **Try now** doesn't wait. Switching the chat to another AI also goes on at once.
- RAPR has to be running then: waiting messages aren't kept when it restarts. If the computer is asleep, the message runs after it wakes up.
- RAPR waits up to 6 hours, which covers the 5-hour limits. For longer waits, or when the AI doesn't say when it resets, you get the error instead. Change it with `LIMIT_WAIT_HOURS` in `.env`; `0` turns it off.
- After three tries that hit the limit, the message goes on hold. Agents, pipelines and schedules don't wait.

### Review and undo what a message changed

When a message changes files in a project that uses git, a card in the chat shows how many. **Review** shows every changed line; **Undo** puts the files back the way they were before that message, and **Redo** brings the changes back.

- Your commits, branches and staged files are never touched. Undo only changes files, so commits the AI made stay.
- RAPR won't undo while an AI is working in the project, or when one of the files was edited since, so newer work isn't lost.
- If another session was working in the same project at the same time, the review says so: some of the changes may be from there.
- Files git ignores aren't included. The last 30 messages of each open session can be undone, until RAPR restarts.
- To turn it off, set `TURN_REVIEW=0` in `.env`.

### Commit, push and open a pull request

In a project that uses git, **Commit** next to the project folder shows the changed files. Tick the ones you want, check the message and, if you like, name a new branch. Then commit, commit and push, or also open a pull request.

- Nothing is committed or pushed until you press a button, and RAPR never force-pushes. Files you staged yourself but didn't tick stay out of the commit.
- RAPR uses your own git sign-in. Pull requests work for projects on github.com and need a branch other than the default one. With the [GitHub CLI](https://cli.github.com) signed in, RAPR opens the pull request; without it, you get GitHub's page, filled in, to finish there. With a remote called `upstream`, pull requests go to that project.
- RAPR won't commit while an AI is working in the project.

### A separate copy of the project for a chat

Tick **In a separate copy of the project** in the AI menu before you start a chat. The AI then works in its own folder in `~/.rapr-copies`, on its own branch (`rapr/…`), so chats running at the same time don't change each other's files.

- The copy starts from your last commit. Uncommitted changes and files git ignores (`.env`, `node_modules`) aren't in it, so you may have to install packages there again.
- **Commit → Add to project** puts what the copy changed into your project folder, not committed. If your project changed in the same places, nothing is added and RAPR says which files clash.
- Deleting the chat deletes the copy only if everything in it is in your project or pushed. Otherwise it stays, and RAPR tells you where. To delete one yourself, run `git worktree remove --force <folder>` in your project.

### Changing the working directory

Click the path in the directory bar, type a new path, and press **Enter**. This changes the CWD for the focused session only. Other sessions keep their own directories.

---

## Telegram — how multi-session works

Telegram stays simple. There is always one focused session. All your messages go there.

**To switch which session you're talking to:**
Tap the **📋 Sessions** button (or send `/status`) → tap any session from the list.

**To create a new session:**
Tap **➕ New Session** → pick an AI.

**Session controls keyboard** — appears below most session-related replies:

| Button | What it does |
|--------|-------------|
| **📋 All Sessions** | Lists all sessions; tap one to focus it |
| **📁 Change Dir** | Opens the folder browser for the focused session |
| **🔀 Switch AI** | Changes the AI of the focused session and keeps the conversation |
| **⏸ Interrupt** | Sends Ctrl+C to the focused session |
| **⏹ Stop Session** | Stops the focused session (keeps history) |
| **🗑 End & Delete** | Stops and permanently removes the focused session |

---

## Commands

### Telegram commands

**Session management**

| Command | What it does |
|---------|-------------|
| `/launch` | Creates a new raw shell session |
| `/claude` | Creates a new Claude Code session |
| `/gemini` | Creates a new Gemini session |
| `/codex` | Creates a new Codex session |
| `/status` | Lists all sessions with status, AI, and directory |
| `/kelvin` | Is RAPR on? Uptime, what's running, approvals waiting, next schedule, keep-awake. No reply means RAPR is off or the PC is asleep |
| `/brief` | Your latest brief, with a button per item: ▶ hands it to its AI, ✕ drops it, ✅/❌ answers an approval. `/brief now` puts a fresh one together |
| `/stop` | Stops the focused session |
| `/interrupt` | Sends Ctrl+C to the focused session |
| `/stop_ai` | Removes the AI from the focused session (keeps terminal running as shell) |
| `/clear` | Clears the conversation of the focused session, for every AI |

**Group chats**

| Command | What it does |
|---------|-------------|
| `/group` | Lists your group chats as buttons; tap one to enter it, or ➕ New group to tick AI sessions and create one |
| `/group <number>` | Enters that group: your messages (typed or voice) now go to every member, and each reply comes back signed by the AI that wrote it |
| `/group new <name>: 1 3` | Creates a group from AI sessions 1 and 3 (`/group new` lists them) |
| `/group who` / `/group stop` / `/group leave` | Members, stop the replies in progress, back to a single session (tapping a session also leaves) |

Inside a group, start a message with `@Name` (or `@all`) to choose who answers.

**Directory control**

| Command | What it does |
|---------|-------------|
| `/cwd` | Shows the focused session's current working directory |
| `/cwd <path>` | Changes the focused session's working directory |
| `/browse` | Opens the interactive folder browser |

**Utility**

| Command | What it does |
|---------|-------------|
| `/cmd <text>` | Runs a shell command in the focused session |
| `/timeout` | Shows the current AI response timeout |
| `/timeout <seconds>` | Sets the AI response timeout |
| `/start` | Shows help text |

**Chat history**

| Command | What it does |
|---------|-------------|
| `/history` | Shows your last 5 saved messages |
| `/history <n>` | Shows last n messages, max 20 |
| `/resume` | Creates a new session with context from your most recent saved session |
| `/resume <date>` | Creates a new session with context from a specific date |
| `/clear_context` | Discards any pending resume context |

### Natural language shortcuts

You don't need to memorise commands. These plain-text phrases work too:

| Type this | What happens |
|-----------|-------------|
| `menu` / `help` / `?` | Opens the main menu |
| `sessions` / `list sessions` | Shows all sessions |
| `new claude` / `start claude` | Creates a new Claude Code session |
| `new gemini` / `start gemini` | Creates a new Gemini session |
| `stop` / `kill` / `quit` | Stops the focused session |
| `interrupt` / `cancel` / `ctrl+c` | Sends Ctrl+C |
| `resume` / `continue` | Resumes the most recent saved session |
| `folder` / `cwd` / `directory` | Shows the current directory |
| `status` / `session status` | Lists all sessions |

---

## Working with multiple sessions

The real power is running sessions in parallel. A typical multi-session workflow:

```
1. Create a Claude Code session in C:\projects\webapp
   → Ask Claude to plan a refactor

2. Without stopping Claude, create a Gemini session in C:\projects\data
   → Ask Gemini to analyse the database schema in parallel

3. Claude finishes → switch back to it, review the plan
   → Files appear in Telegram from both sessions independently

4. Stop the Gemini session
   → Claude session keeps running, history preserved

5. Resume the Gemini session later with a different working directory
   → Pick Codex as the AI this time
```

Each session's files, CWD, and conversation history are completely independent. Stopping one never affects another.

---

## Your brief and Needs you

Every morning RAPR puts one short list of what needs you in front of you, the way an assistant would, but built from **all** the AIs you already use.

**Where it looks**

- **Inside RAPR**, at no cost: approvals waiting for you, sessions you left unfinished, and what your scheduled tasks answered (failures first).
- **Through your AIs' own apps.** Each AI keeps its own connections: Claude Code has your claude.ai connectors (Gmail, Google Calendar, Slack, Drive…) and the MCP servers you added to it; Codex and Gemini have theirs. RAPR doesn't need a second copy of any of them, or of their sign-ins: it asks the AI that has the app to look. Pick several AIs, or the same AI twice, and the brief covers several accounts (a work Gmail through Claude, a personal one through Codex) and more apps than any one AI reaches.

**Set it up:** **Settings → Your brief**.

1. **Send my brief** at a time you choose (08:00 by default), and optionally **Check in again** every 2, 3 or 4 hours until 9 pm. A check-in only arrives when something new needs you.
2. **Ask these AIs to look**: each line is one AI and what it should look at, in plain words, for example *Claude Code: my Gmail, calendar and Slack* or *Codex: GitHub, with the gh command: pull requests waiting for my review and failing checks*. Add a folder to run it inside a project, so it checks that repository. Under the list, RAPR suggests lines from the apps each AI already has.
3. **What your AIs can reach** lists every AI's connected apps, and RAPR's own (Packages). **Check again** asks the AIs afresh.

**How it arrives:** on Telegram, with a button per item; on WhatsApp, Discord and Slack as a numbered list; as a phone notification; and in the app under **Needs you**, the first section of the sidebar. The bell's badge counts what's waiting.

**One tap to hand it off.** Each item can carry a next step (draft the reply, fix the failing test, review the pull request). **▶ Hand to Claude** (or Codex, or whichever AI found it) starts a session with that AI, with the item and its link as the task. On WhatsApp, Discord or Slack reply `/do 2`; `/skip 2` drops an item, `/brief` shows the latest brief and `/brief now` puts a fresh one together. Approvals in the brief can be answered right there.

**What it costs and what it can do:** the looks run on your own AI plans and count toward their usage, like any other task; inside-RAPR items cost nothing. The looks only read: if an AI tries to send or change something during one, RAPR refuses it and tells the AI to list it as a suggestion. When you hand an item off, anything that AI then wants to send or change asks you first (below). While the brief is on, the old Heartbeat check-in stays quiet so you don't get both. Turn the brief off in the same place.

## Ask before an AI acts in your apps

When an AI wants to **send an email, post a message, comment, merge, pay, sign or delete** something in a connected app, it asks you first, like a risky command does: in the app (the banner and **Needs you**), on Telegram, WhatsApp and your phone (on Discord and Slack, `/approvals` lists them). You see which AI, which app, and the details (recipient, subject, channel, pull request…). Reading never asks. With no answer within 10 minutes (**Wait for my answer**), the action is skipped and the AI is told it's waiting for your OK, so it can carry on with the rest.

This covers:

- **Claude Code**, through a hook RAPR adds when it starts Claude: RAPR's own MCP servers, the MCP servers you added to Claude Code, and your claude.ai connectors.
- **Any AI calling tools through RAPR itself**: RAPR's tool loop and its local tool endpoint.
- **ACP agents** already ask through their own permission requests.

Codex and Gemini call the apps in their own settings directly, including RAPR's apps (RAPR copies them there), so those calls follow Codex's and Gemini's own approval settings.

**Your rules decide first.** **Settings → Approvals & audit** rules now apply to every tool call: `allow` + `slack.*post` lets Slack posts through without asking, `deny` + `merge` never lets an AI merge, `ask` + `postgres.*query` asks even for a tool that only reads. The description a rule matches names the AI, the action and the app, e.g. *Claude wants to send email in Gmail*. Every decision is in the audit log. To stop asking altogether, set **Ask before acting in your apps** to *Don't ask (only my rules)*.

### Sessions you start in a terminal

RAPR can also answer the permission prompts of **Claude Code and Codex sessions you started yourself**, outside RAPR. Turn them on under **Settings → Approvals & audit → Terminal sessions**. When Claude Code or Codex wants to run a command, edit a file or use a tool and asks for permission, the prompt also appears in RAPR (the banner and **Needs you**), on Telegram, WhatsApp and your phone. It looks like *Claude Code in shop wants to run a command (terminal session)*, with the command or the file.

- **The terminal keeps its own prompt.** Answer wherever is closer. If you answer in the terminal, RAPR takes its copy away.
- **Nothing waits on RAPR.** With no answer (RAPR closed, nobody answers within **Wait for my answer**, at most an hour), the terminal prompt decides as usual.
- **Only when I'm away** (the default) asks only when you haven't touched the keyboard or mouse for a minute. Where RAPR can't tell (a server, some Linux desktops without `xprintidle`), it always asks. Set **Ask about terminal sessions** to *Always* to be asked every time.
- **Your rules apply:** a `deny` rule that matches refuses the prompt in the terminal, an `allow` rule allows it.
- Claude Code's *questions* to you (AskUserQuestion) stay in the terminal.

RAPR adds a small `curl` hook to `~/.claude/settings.json` (or `$CLAUDE_CONFIG_DIR`) and `~/.codex/hooks.json` (or `$CODEX_HOME`), keeps everything else in those files and leaves a `.rapr.bak` copy next to them. The hook reads RAPR's address and a key from a file in RAPR's data folder (`agent_hooks/`), so the AI's settings never hold the key, and the hook follows RAPR to a new port by itself. Only this computer, with that key, can answer. Turn it off in the same place to remove the hooks.

Start a new Claude Code or Codex session after turning it on. **Codex** asks you to trust a new hook once: run `/hooks` in Codex (older Codex releases also need `codex_hooks = true` under `[features]` in `~/.codex/config.toml`). Codex doesn't tell RAPR when you answer in its terminal, so a Codex prompt answered there stays in RAPR until it times out.

## Group chats

Open **👥 Group Chats** in the header (or the sidebar section), pick any of your open AI sessions, and chat with all of them at once.

- Each message gets up to 3 rounds and 10 replies. Members answer one at a time and read each other's replies, so they build on each other instead of repeating.
- Long chats: each AI gets its own view of the chat, sized to it. Online AIs (Claude, Codex, Gemini…) see up to the amount set in **Settings → Group Chats → Context per online AI** (default 200,000 tokens). It is used as set, so raise it to 1,000,000 or more as models' windows grow; only a smaller window you set for a particular AI under AI Context Windows (or a service with a fixed smaller window, like Groq) caps it. Offline models (Ollama, LM Studio) see a share of their window, 50% by default (**Share for offline models**). Changes apply from the next reply. Older messages are summarised in the background by Claude, or the strongest paid AI you have set up, into short write-once summaries that are merged in levels as the chat grows; exact names, file paths, numbers and links are kept word for word. An AI with room to spare reads the older messages themselves instead of the summaries, so big-window AIs miss nothing.
- **Room facts**: with each summary RAPR also keeps a short list of decisions, requirements and who is doing what, shown to every AI.
- **Getting details back**: an AI that needs the exact words behind a summary asks for them (it replies `(recall b3)`) and is asked again with those messages shown; AIs with RAPR's MCP tools can call `group_recall` / `group_search` instead. Every message is kept on disk, so nothing summarised is lost.
- The pill in the group header shows how full the tightest AI's context is; click it to see each AI's numbers, the room facts, pins and every summary (with **Show messages** to read what it covers).
- **Pin** a message (hover it) to keep it in front of every AI however long the chat gets, for example a requirement or a decision. Pins appear under the group's header; up to 10. **Clear** removes messages, pins, summaries and room facts.
- `@Name` (full name, name without spaces, or first word) or `@all` picks who answers; a member can pull another in the same way. A member with nothing to add replies `(pass)` and stays quiet.
- A new message or **Stop** ends the replies in progress. Groups are saved, and a member keeps answering from its saved AI/model/folder even after its session is closed.
- The same group can be used from the web UI, Telegram and WhatsApp at once; every app that's in the group sees every message.
- Kelvin shows a crew for the group while it answers: one Kelvin per member in its AI's beanie, working, done or waiting. It also counts as work for the tray, keep-awake, `/kelvin` and the "done" sticker.

---

## Bake-offs and RAPR Arena

Pick **🧪 Bake-off (compare AIs)** in the AI menu, choose a project folder, a task, 2 to 4 AIs and (optionally) a test command. Each AI works in its own copy of the project; the board shows each attempt's time, files and lines changed, test result and diff. **Merge this one** applies the winner to your project; **Discard all** throws every copy away.

Once you've merged a winner (or discarded them all), **🏆 Share result** opens a card you can share:

- **Copy text**, **Download image** or **Post on X**. These stay on your computer until you post them.
- **Publish to RAPR Arena** adds the result to the public leaderboard at [raprai.com/arena](https://www.raprai.com/arena), where everyone's bake-offs show which AI wins which kind of task, and gives you a link to a page for your result.
  - What's sent: the AIs and models, how long each took, files and lines changed, whether your tests passed, which one you merged, the kind of task (which you can change), the main language and RAPR's version. **Exactly what gets sent** in the dialog shows the request before you press Publish.
  - Never sent: your code, file names, folder paths or what the AIs said. The task text is only included if you tick the box, and you can edit it first.
  - Nothing is sent until you press **Publish**. `ARENA_URL` in `.env` points RAPR at a different Arena server.

Finished bake-offs are kept (the numbers only, not the code), so they count toward your monthly recap.

## Use RAPR from your coding agent (MCP)

RAPR is also an MCP server, so the AI you're coding with can call the others. The `rapr mcp` command comes with the Windows and Mac installs; from a source checkout, use `python /path/to/raprai/rapr_mcp.py` wherever you see `rapr mcp` below.

The other AIs need their own command-line tools on this computer. If Claude Code or Codex came only with its extension for Cursor or Windsurf, RAPR uses the copy inside the extension. A separate install of the command-line tool, when you have one, comes first.

### Without installing the app

You don't need the RAPR app for this. With [uv](https://docs.astral.sh/uv/getting-started/installation/) installed, use this command wherever you see `rapr mcp` below (Windows included, no `cmd /c`):

```
uvx --from git+https://github.com/rawalrahul/raprai rapr-mcp
```

For example: `claude mcp add --scope user rapr -- uvx --from git+https://github.com/rawalrahul/raprai rapr-mcp`. It installs only the MCP server and one small package (python-dotenv), not the app. Every tool works except `latest_brief`, because briefs are made by the app. Your data goes in the same folder the app uses, so installing the app later keeps your bake-off history. To update, run `uv cache clean rapr-mcp` and restart your MCP client. If you installed it with `uv tool install git+https://github.com/rawalrahul/raprai` instead (your client then runs `rapr-mcp`), update with `uv tool upgrade rapr-mcp`. The README's [Update, reset or remove](../README.md#update-reset-or-remove-the-mcp-server) section explains which you have.

### Claude Code

```
claude mcp add --scope user rapr -- rapr mcp
```

On Windows: `claude mcp add --scope user rapr -- cmd /c rapr mcp`. `--scope user` makes RAPR available in every project; leave it out to add RAPR to the current project only. Check it with `claude mcp list` (it should say *Connected*), or `/mcp` inside Claude Code.

### Codex

```
codex mcp add rapr -- rapr mcp
```

On Windows: `codex mcp add rapr -- cmd /c rapr mcp`. Codex stops waiting for a tool after 60 seconds, so RAPR answers within 50: a review or question that takes longer comes back with an id, and Codex calls `agent_status` to wait for the answer (relays, teams and bake-offs already work this way). If you'd rather each review come back in one call, give RAPR more time: open `~/.codex/config.toml` (on Windows `%USERPROFILE%\.codex\config.toml`), add the `tool_timeout_sec` line to the `[mcp_servers.rapr]` section the command wrote, and set `RAPR_MCP_ANSWER_WAIT` (seconds) a little below it:

```toml
[mcp_servers.rapr]
command = "rapr"
args = ["mcp"]
tool_timeout_sec = 600
```

Check it with `codex mcp list`, or `/mcp` inside Codex.

### Antigravity

In the agent panel, open the **…** menu → **MCP Servers** → **Manage MCP Servers** → **View raw config**, and add RAPR to `mcpServers`:

```json
{ "mcpServers": { "rapr": { "command": "rapr", "args": ["mcp"] } } }
```

Without the app: `"command": "uvx", "args": ["--from", "git+https://github.com/rawalrahul/raprai", "rapr-mcp"]`. The Antigravity CLI (`agy`) reads the same file.

### Grok

```
grok mcp add rapr -- rapr mcp
```

Check it with `grok mcp doctor rapr`. Grok also picks up servers you added to Claude Code with `--scope user`, so if you did that already, there's nothing to do.

### Usage ribbon

RAPR asks each AI's own service for its usage, live, the way the AI's own usage page does. Nothing is estimated and no tokens are spent (`helm/usage_readers.py`):

- **Claude**: claude.ai's usage service (`api.anthropic.com/api/oauth/usage`, what Claude Code's `/usage` shows), with Claude Code's own sign-in from `~/.claude/.credentials.json` (on a Mac, the keychain) or `CLAUDE_CODE_OAUTH_TOKEN`: the 5-hour and weekly windows, and weekly Opus/Sonnet where your plan has them.
- **Codex**: `codex app-server`, which the Codex IDE extension uses: `account/read` says ChatGPT plan or API key, `account/rateLimits/read` gives the windows (what `/status` shows). RAPR never touches Codex's sign-in.
- **Gemini**: with a Google sign-in, each model's daily quota from Google's Code Assist service (what `/stats` shows), with Gemini CLI's sign-in in `~/.gemini`.
- **Local models** have no limit. **Other AIs** have no usage service to ask: the ribbon lists them and shows RAPR's own counters (tasks, time, tokens, marked `~` where estimated).

A sign-in is only read, never refreshed (that would replace the AI's own and could sign it out); if it has expired, the ribbon says so until the AI renews it the next time it runs. Each answer goes only to that AI's own service. Readings are refreshed every two minutes while the app is open, and at once when you open the ribbon or the Usage panel; they are kept in `~/.config/rapr/mcp-usage.json` (or the file named by `RAPR_MCP_USAGE_FILE`) for the Claude Code band. `RAPR_USAGE_READERS=0` turns the asking off. Between readings, each Claude run's `rate_limit_event` and each Codex run's session file update the numbers too.

**Plan or API key.** Only a subscription has 5-hour and weekly windows. RAPR keeps how each AI is paid for and never mixes the two: Claude: a claude.ai sign-in is a plan, `ANTHROPIC_API_KEY` without one (or Bedrock, Vertex, Foundry) is API; Codex: its app-server's `account/read`; Gemini: the sign-in type in `~/.gemini/settings.json`. On an API key the ribbon drops any windows kept from before and shows **API key** and the money spent. There is no made-up cap for anyone: only a `USAGE_CAP_MIN_<AI>` you set yourself is shown, as "of your cap". On a plan, Claude's `total_cost_usd` is a list price nobody is billed, so it isn't counted as money spent.

**Will it run out before it resets?** From how much of a window is used and how far into the window you are, RAPR works out the pace so far. If at that pace the window fills up before it resets, the window shows it in red: *5h 60% → full in 1h 20m* (hover for the time it runs out). Opened, the ribbon also says *on pace* when you're using about all of a window by its reset. The pace is the average since the window started, so a quiet hour after a busy one makes the next forecast calmer; in the first 4% of a window (12 minutes of 5 hours, under 7 hours of a week) it's too early to tell. The Claude Code band and the `usage` MCP tool show the same forecast (`helm/usage_forecast.py`).

A window whose reset time has passed shows 0% until the AI reports again. Three places show it:

- **In Claude Code**, a band above the prompt. Add it with `/plugin marketplace add rawalrahul/raprai`, then `/plugin install rapr-usage@raprai`. Claude's windows and this session's cost come straight from Claude Code (`$.session.usage()`); Codex's and what RAPR ran today come from the file. `/rapr-usage band` hides or shows it; `/rapr-usage details` adds reset times and a row per AI. It needs Claude Code 2.1.290 or later, in the terminal or the desktop app (not under `claude -p`).
- **In any MCP client**, the `usage` tool answers with the same numbers as text.
- **In the RAPR app**, the ribbon above the message box once you're in a session (click it for every AI, asked live), and the Usage panel.

### Cursor, Windsurf and other MCP clients

Add a server with the command `rapr` and the argument `mcp` (on Windows: command `cmd`, arguments `/c rapr mcp`). For example, in Cursor's `~/.cursor/mcp.json`:

```json
{ "mcpServers": { "rapr": { "command": "rapr", "args": ["mcp"] } } }
```

### Using it

Ask in plain words: *"get a second opinion from Codex on my changes"*, *"ask Antigravity how it would structure this"*, *"plan this with Claude, have Codex build it, and Claude review it"*, *"run a bake-off between Claude and Codex on this task, with pytest -q"*. From Codex, Antigravity or Grok, ask for the other AIs the same way.

| Tool | What it does |
|---|---|
| `second_opinion` | Another AI reviews your uncommitted changes (or the last commit, or changes since a branch you name) and reports bugs and risks, most serious first. |
| `ask_agent` | Sends any question or task to another AI and returns its reply. |
| `agent_status`, `cancel_agent` | Wait for (or stop) a `second_opinion` or `ask_agent` that was still running when it answered: those answer within 50 seconds, with the reply or with an id. |
| `start_relay`, `relay_status`, `merge_relay`, `discard_relay` | One task down a line of AIs: a planner, an executor, a reviewer and a fixer, each any AI you like (see below). |
| `start_team`, `team_status`, `merge_team`, `discard_team` | One plan split into parts, each part done by a different AI at the same time while you do your own; then merged (see below). |
| `start_bakeoff`, `bakeoff_status`, `merge_bakeoff`, `discard_bakeoff` | The same bake-off as in the app: 2 to 4 AIs, each in its own copy of the project as it is now (your uncommitted work included). Merge the one you like: it goes into your files on top of your own work, not committed. |
| `list_agents` | The AIs that are installed and set up on this computer. |
| `latest_brief` | What needs you, from your latest brief in the RAPR app: approvals, unfinished work, scheduled results and what your AIs found in their apps. |

- **It runs on your computer.** Your MCP client starts `rapr mcp` itself and talks to it over stdin/stdout. Nothing is hosted, and the RAPR app doesn't need to be open. The AIs run through their own command-line tools with your sign-ins, as in a bake-off.
- **Your files are safe by default.** `second_opinion` and `ask_agent` run the other AI in a temporary copy of the project, including your uncommitted changes. If it edits anything, you get the diff back; your files don't change. Pass `allow_edits` to `ask_agent` to let it work in the real folder.
- The other AI takes as long as it takes, usually a minute or a few, but every RAPR tool answers within 50 seconds, inside any client's time limit. `second_opinion` and `ask_agent` give the reply if it's ready by then, or an id that `agent_status` waits on. Relays and bake-offs run in the background: `start_bakeoff` returns an id, and `bakeoff_status` waits up to 50 seconds per call (inside Codex's time limit, even without `tool_timeout_sec`), so your AI calls it again until the results are in. `relay_status` and `team_status` work the same way. While something runs, these give a short progress report (who did what, a line of each reply); the plan, reviews and diffs come in full once it has finished, so waiting doesn't fill your AI's context. Bake-offs from MCP are kept like the app's, so they count in your monthly recap.
- **Long answers are cut, not lost.** An answer over about 60,000 characters (Claude Code refuses tool answers over 25,000 tokens) is cut, and the whole text is saved to a file in your temp folder (`rapr-mcp-output`, kept a day) that the answer names, so your AI can read the rest. Set `RAPR_MCP_OUTPUT_CHARS` to change the limit.
- **Stopping works.** If you stop your AI while a `second_opinion` or `ask_agent` is running (Esc in Claude Code), the other AI is stopped too and its copy removed. When the MCP client closes, running AIs are stopped and the copies of relays, teams and bake-offs that weren't merged are removed, bake-off branches included. Clients that ask for progress get a note every 15 seconds while a tool works.

#### Relays: plan, build, review, fix

A relay gives each AI one job. You pick who does what:

| Role | What it does | If you leave it out |
|---|---|---|
| `planner` | Reads the project and writes a plan. It can't change files. | Pass your own `plan` instead, or neither, and the executor works from the task alone. |
| `executor` | Carries out the plan. | Required. |
| `reviewer` | Reviews the change and ends with *approved* or *changes needed*. It can't change files. | The planner reviews. |
| `fixer` | Fixes what the reviewer found (it sees the plan too). Then the reviewer looks again, checking its own earlier findings against what the fixer did and said. | The executor fixes. |

Any AI from `list_agents` can take any role, and one AI can take several: plan with Claude, build with Codex, review with Claude; or plan with Grok, build with Antigravity, review with Codex. `fix_rounds` (0 to 3, default 1) is how many times it goes back to the fixer when the reviewer still wants changes. With a `test_command` (say `pytest -q`), the tests run after each build and fix, and the reviewer sees the result.

Everything happens in one copy of your project, starting from your uncommitted work. `relay_status` shows the plan, what each AI said, the review and the diff (in full once the relay has finished; pass `include_diff` to see them sooner); nothing in your project changes until `merge_relay`, which applies the result without staging or committing it. `discard_relay` stops a running relay and throws it away. A relay usually takes 10 minutes or more, and it ends if your MCP client closes.

#### Teams: split a plan between AIs (and you)

When a plan has parts that can be done separately, give each to a different AI with `start_team`: say *"give the API part of PLAN.md to Claude and the UI part to Codex; I'll write the tests myself"*. Each part is an AI and its task (1 to 6 parts; the same AI can take more than one). Pass the whole `plan` too, so each AI sees how its part fits; each is also told what the other parts are, so it stays out of them.

The AIs work at the same time, each in its own copy of your project, while you work on your own part in the project itself. `team_status` shows each part's progress, what it said, its diff, and any file that more than one part changed. `merge_team` applies the finished parts one after another on top of what's in your project now, your own work included, without staging or committing; pass `parts` to merge only some, in your order. A part that clashes (it changed the same lines as your work or as a part merged before it) is skipped, reported and kept, so you can read its diff and make that change by hand or with `ask_agent`. In a folder that isn't a git repository, a part is skipped if any file it changed also changed in your project meanwhile. `discard_team` throws away whatever isn't merged. Like a relay, a team ends if your MCP client closes.


**🐧 Your month with RAPR** (top of the **Usage** panel, or in the AI menu) turns a month of work into a card: tasks sent, AI replies, active days and longest streak, your AI crew and its MVP, bake-offs judged, tasks sent from your phone, and a title for the month ("The Conductor", "Night Owl", "Local Hero"…). Use **‹ Previous** to look back. At the start of each month RAPR offers last month's recap once.

- It's worked out on your computer from your chat history, group chats and bake-offs. Nothing is uploaded; the image only leaves your computer if you post it.
- Dollar figures are estimates from the text you saw (about 4 characters per token, at API list prices). "Saved" is local AI work (Ollama and other local models) priced as if Claude's API had done it. AIs also read files and run tools you don't see, so real figures are higher; the card says "at least".

---

## Computer use (let an AI drive your screen)

Turn on **Settings → Computer Use → Enabled** and an AI can move the mouse, type, press keys and open apps on this computer. Pick **Fast desktop control** too and it gets a fresh screenshot after every step instead of going through its command-line tool, which is several times faster.

Fast desktop control works with an API key for Claude, Gemini or OpenAI, or **for free on a model that runs on your own computer**, so nothing is paid for and the screen never leaves it. That's RAPR's free answer to paid screen agents like OpenAI's Skydive:

1. Install [Ollama](https://ollama.com) and pull a model that can both see and call tools: `ollama pull qwen3-vl` (about 6 GB; `qwen3-vl:4b` for smaller machines, `qwen3-vl:30b` for stronger ones). `mistral-small3.1` works too.
2. Start an Ollama session with that model (`/model qwen3-vl`) and tell it what to do: "open Settings and turn on dark mode".
3. Prefer LM Studio, llama.cpp or vLLM? Serve a computer-use model there (Holo3.1, UI-TARS…), set it as **Local AI** under LLM Provider Setup and turn on **Local AI can see images**.

Talk to it instead of typing with the composer's voice button: the free local voice (your browser's or Whisper on this PC, with Kokoro reading the replies) hands your words to the session.

How it works: the screenshot is scaled down to 1280 px wide (`COMPUTER_USE_LOCAL_MAX_WIDTH`) and only the latest two stay in the conversation, so small models keep up. Qwen3-VL answers with positions on a 0 to 1000 grid, other models in pixels; RAPR turns both into real screen positions. If clicks land in the wrong place, set **Local model screen positions** to Pixels or 0 to 1000. Before it sends, posts, buys, pays or deletes anything, the AI is told to stop and ask you. Move the mouse into a screen corner to stop it at once.

## WhatsApp

Free WhatsApp control through [neonize](https://github.com/krypton-byte/neonize) (whatsmeow): RAPR joins your WhatsApp as a linked device, the same way WhatsApp Web does. No Meta developer account, no per-message fees.

1. **Settings → WhatsApp → Link WhatsApp**.
2. On your phone: WhatsApp → Settings → **Linked devices** → **Link a device**, and scan the QR code.
3. Open your **"Message yourself"** chat and type. Your message goes to the focused session (or the group chat you're in) and the reply comes back there.

| Message | What it does |
|---------|-------------|
| any text | Sent to the focused session, or to your group chat |
| `/sessions`, `/use 2` | List sessions, switch to session 2 |
| `/new claude` | Start a session (any AI: `gemini`, `codex`, `ollama`, …) |
| `/group …` | Group chats, same commands as on Telegram |
| `/brief`, `/brief now` | Your latest brief, or a fresh one |
| `/do 2`, `/skip 2` | Hand brief item 2 to its AI, or drop it |
| `/approvals`, `/approve <id>`, `/deny <id>` | Actions waiting for your OK |
| `/status`, `/help` | What's running; the command list |

RAPR only acts on your "Message yourself" chat and on numbers you add under **Also accept messages from** (for when RAPR is linked to a spare number). Chats with other people, groups and statuses are ignored. **Unlink** in Settings, or removing the device on your phone, disconnects it. WhatsApp's terms don't cover unofficial clients, so a dedicated or spare number is the safest choice.

---

## File Auto-Send

When an AI creates a file in the session's working directory, RAPR AI detects it and sends it to Telegram automatically. The message includes which session produced the file.

| File type | Extensions | Telegram action |
|-----------|-----------|----------------|
| Photo | `.png` `.jpg` `.jpeg` `.gif` `.webp` `.bmp` | Sent as photo |
| Animated GIF | `.gif` | Sent as animation |
| Video | `.mp4` `.mov` `.avi` `.mkv` `.webm` | Sent as video |
| Document | `.pdf` `.pptx` `.ppt` `.docx` `.doc` `.xlsx` `.xls` `.csv` `.html` `.htm` `.zip` `.tar` `.gz` `.txt` `.md` | Sent as document |

Files up to **50 MB** are supported. The web UI also shows a clickable link at `http://localhost:8000/files/<filename>`.

---

## Chat History

Every session is auto-saved to the SQLite database (`raprai.db`). Nothing to configure.

### Web UI — 📂 History button

Click the history icon in the header to open the modal. Each saved session shows its name (or date) and message count.

Click a session row to expand it:

| Button | What it does |
|--------|-------------|
| **👁 View** | Replays the session in the chat window (read-only). Click **↩ Back to Live** to return. |
| **▶ Resume with context** | Creates a new session with the last 10 exchanges injected as context. |
| **✎ Rename** | Sets a custom name (e.g. *"Portfolio site project"*). Press **Enter** to save. |
| **🗑** | Permanently deletes that day's log file. |

### Telegram

```
You:  /resume
Bot:  ✅ Resumed: "Portfolio site project" (10 exchanges loaded)
      📁 Directory restored: C:\projects\myapp
      🤖 Claude Code re-activated — just type to continue.

You:  now add dark mode to the navbar
Bot:  📎 Context injected. Thinking…
      (Claude responds with full context of the previous session)
```

### Notes

- History is not AI memory — each CLI is stateless. Resume works by loading conversation summaries and recent messages as context for your next session.
- All data is stored in `raprai.db` (SQLite with WAL mode). Legacy `chat_logs/` files are auto-migrated on first run.
- Custom session names are stored in the database alongside chat history.
- Use the Cloud Backup feature (Settings → Cloud Backup) to back up the database to OneDrive, Google Drive, Dropbox, or a local folder.

---

## Adding AI integrations

RAPR AI supports two ways to add new AI integrations:

### From the Settings UI (recommended)

Open Settings (gear icon) → scroll to "Add Custom AI Integration" → fill in the key, name, command template, and optional fields → click Add. The new AI appears immediately in the session picker — no restart needed.

Command templates support `{prompt}` and `{model}` placeholders. Enable "Pipe prompt via stdin" if your CLI reads from stdin instead of command-line arguments.

### From the integrations/ folder

Drop a `.py` file into the `integrations/` folder and restart. Each file defines KEY, NAME, EMOJI, COLOR, and a `build_command(prompt)` function. See `integrations/_template.py` for the format.

---

## Shared AI Memory

RAPR AI maintains a persistent memory store that all AI sessions share. Knowledge learned in one AI session is available to all others.

**How it works:** Relevant memories are automatically injected into AI prompts based on keyword matching. Memories can be added manually or extracted automatically at session end.

**Adding memories:**
- Type `/remember <fact>` in any chat session
- Use the Memory panel in the sidebar to quick-add entries
- When a session ends, an AI reads what you typed (never the AI's replies) next to the memories that look related, and adds new lasting facts, updates ones that changed, or archives ones that are no longer true. One-off requests like "fix this bug" are skipped, and pinned memories are never touched. It uses Ollama if it's running on your computer; otherwise, for a Claude session, Claude's small Haiku model (your messages already went to Anthropic). Anything else falls back to simple phrase matching ("remember: …", "my name is …"). A conversation is never sent somewhere it didn't already go. Choose with `MEMORY_EXTRACTOR` in `.env`: `auto` (default), `ollama`, `claude`, `regex` or `off`.

**Memory categories:** preference, fact, project, person, decision, instruction

**Memory panel:** Open from the sidebar to browse, search, pin, archive, or delete memories. Pinned memories are always injected into AI prompts.

---

## RAPR Packages

Browse, search, and one-click install packages (MCP servers, skills, plugins) from the unified RAPR Packages sidebar panel. The Installed tab shows all detected skills, plugins, and MCP servers in one view. The Browse tab lets you discover and install new packages from the catalog.

Upload `.raprpkg` files to install from local packages. Each `.raprpkg` is a ZIP with a `manifest.json` describing the package type, dependencies, and metadata. Installs are atomic with automatic rollback on failure.

### Add any MCP server

Any app that has an MCP server can be connected without waiting for RAPR to support it. In the RAPR Packages panel, click **+ Add MCP server** and pick one of:

- **Server URL**: paste the app's hosted MCP URL (usually ending in `/mcp` or `/sse`) and choose how to sign in:
  - *Sign in with my account*: a sign-in page for the app opens; approve access and you're done.
  - *API key or token*: sent as `Authorization: Bearer <key>`.
  - *Custom headers*: for apps that want something like `X-API-Key`.
  - *Sign in with a code*: for a RAPR running on a server with no browser (the app must support the OAuth device flow).
  - *No sign-in needed*.
- **Command**: a server RAPR starts on this computer (for example `npx -y @modelcontextprotocol/server-github`), with environment variables for its API keys.
- **Paste JSON**: the `mcpServers` snippet apps publish for Claude Desktop or Cursor. Every server in it is added.

Once a server is connected, every AI in RAPR can use its tools: Claude Code gets it through `--mcp-config`, Codex and Gemini through their own config files, and Ollama and the API AIs (Groq, OpenRouter...) through RAPR's tool calling. Each server's card shows its status, the reason if it couldn't connect, and **Reconnect** / **Sign in again** and **Remove** buttons.

Remote servers are bridged with [`mcp-remote`](https://www.npmjs.com/package/mcp-remote), so they need Node.js. Keys, tokens and URLs are stored encrypted in RAPR's vault; the server list is kept in RAPR's data folder (`custom_mcp_servers.json`), so updates don't remove it.

---

## Cloud Backup

Back up the full RAPR AI database to cloud storage or a local folder. Configure from Settings → Cloud Backup.

Supported providers: OneDrive, Google Drive, Dropbox, and local/network folder. Each provider uses OAuth 2.0 for authentication (tokens stored in the encrypted vault). The local provider requires no authentication — just set a folder path.

No OAuth apps are bundled: to use OneDrive, Google Drive or Dropbox, register your own app with the provider and set its credentials in `.env` (`BACKUP_GDRIVE_CLIENT_ID`, `BACKUP_GDRIVE_CLIENT_SECRET`, etc. — see `.env.example`) or in Settings → Cloud Backup.

Schedule automatic backups (daily or weekly at a chosen time), or trigger a manual backup with the "Backup Now" button. Each backup is a ZIP containing the SQLite database, a SHA-256 checksum, and a manifest with table row counts. Job history shows status, size, and timestamps for recent backups.

---

## Running on startup (optional)

To start automatically when you log into Windows:

1. Press `Win + R`, type `shell:startup`, press Enter
2. Create a shortcut pointing to:
   ```
   pythonw "C:\path\to\raprai\web_app.py"
   ```
   (`pythonw` runs Python without a visible console window.)

---

## Project files

```
RAPR-AI/
├── web_app.py            # Main entry point (Web UI + Telegram bot + session manager)
├── requirements.txt      # Python dependencies
├── .env                  # Your config (secrets auto-migrated to encrypted vault)
├── .env.example          # Config template
├── setup.bat             # One-time setup (install deps, create .env)
├── launch.bat            # Daily launcher — accepts optional path argument
├── helm/                 # Core application package
│   ├── ai_runner/        # AI session management (core.py, ollama.py)
│   ├── frontend/         # Modular web UI (template.html, styles.css, JS modules)
│   ├── packages/         # RAPR Packages system (installer, catalog)
│   ├── mcp/              # MCP server management
│   ├── web_routes/       # FastAPI route modules
│   ├── db.py             # SQLite database (WAL mode, FTS5)
│   ├── cloud_backup/     # Cloud backup system (OneDrive, GDrive, Dropbox, local)
│   ├── db_migrate.py     # Schema migrations (currently v8)
│   ├── integrations.py   # AI integration loader (file-based + custom JSON)
│   ├── memory.py         # Shared AI memory system (encrypted at rest)
│   ├── token_vault.py    # Fernet-encrypted credential vault
│   ├── security.py       # Security constants and helpers
│   ├── plugins.py        # Plugin system
│   └── skills.py         # Skill registry
├── integrations/         # AI plugin definitions (one .py per AI)
│   ├── _template.py      # Template for new integrations
│   ├── gemini.py
│   └── codex.py
├── raprai.db             # SQLite database (auto-created)
├── README.md             # This file
└── chat_logs/            # Legacy (migrated to SQLite)
```

---

## Troubleshooting

**Bot doesn't respond**
- Check the console for errors
- Make sure `TELEGRAM_BOT_TOKEN` is correct in `.env`
- Only user IDs listed in `ALLOWED_USER_IDS` can use the bot

**Web UI not opening**
- Make sure port 8000 is free (`WEB_PORT` in `.env` to change it)
- Navigate to `http://localhost:8000` manually if the browser didn't open

**Session says "stopped" when I try to type**
- Tap the session in the list → choose **Resume** and pick an AI to restart it

**Files not being sent to Telegram**
- The file must be created inside the session's working directory
- Files over 50 MB cannot be sent via Telegram Bot API
- Send any message to the bot first if you've only been using the web UI — the bot needs to know your chat ID

**Output is cut off**
- Long output is split into multiple messages automatically (3,800 chars each)
- Increase `OUTPUT_MAX_WAIT` in `.env` if responses are being truncated

**Claude/Codex/Gemini not found**
- Make sure the CLI is installed and on your system PATH
- Test by opening `cmd.exe` manually and typing `claude` (or `codex`/`gemini`)

**Working directory change not taking effect**
- Make sure the path exists before switching
- Use full absolute paths (e.g. `C:\Users\me\projects`) not relative ones
- Each session has its own CWD — changing it in one session doesn't affect others

**A new AI in the same chat doesn't know everything that was said**
- It gets the last 10 exchanges, and long ones are shortened. For something older, paste it or ask it to read the file.

---

