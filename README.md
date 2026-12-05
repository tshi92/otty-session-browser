# otty-session-browser

A Claude Code plugin that adds a **Claude** tab to the [Otty](https://otty.sh) terminal's Details panel (`⌘⇧R`). The tab lists your past Claude Code sessions with fzf, shows a preview of each, and opens the one you double-click in a terminal tab that you left waiting. You can search everything you wrote in a session and tag sessions across folders.

Otty's left sidebar can only hold tabs, so the session list goes in the Details panel instead.

```
  ⏎/dbl-click open  ^T tags  ^Y id
  ^O here  ^A all  ^R refresh
Here>                                         11/11
───────────────────────────────────────────────────
▌ running  Fix flaky upload test app (18) #ci
▌ 3h ago   Refactor auth middleware app (7)
───────────────────────────────────────────────────
Fix flaky upload test
Tags  #ci
Dir   ~/Git/app  main
Proj  ~/Git/app
Time  2026-11-18 15:57 → 1m ago   Prompts 18
▍ First prompt
…
```

## Requirements

- macOS (the copy keys use `pbcopy`)
- Otty 1.6 or later, with Claude Code enabled under Settings ▸ Agents
- `fzf` and `python3` (`brew install fzf`); tested with fzf 0.70

## Install

```bash
/plugin marketplace add tshi92/otty-session-browser   # or a local path to this folder
/plugin install otty-session-browser@otty-session-browser
```

Then ask Claude something like *"add my Claude session history to Otty"*. The skill shows you a dry run first and installs once you confirm.

You can also run the installer yourself:

```bash
bash skills/otty-session-browser/scripts/install.sh --dry-run
bash skills/otty-session-browser/scripts/install.sh [--lang en|zh] [--days N] [--id ID --title TITLE]
bash skills/otty-session-browser/scripts/install.sh --uninstall [--id ID]
```

## Open in a normal terminal

Otty doesn't let a panel view create tabs, or type into other terminals unless you turn on `ipc-allow-send-keys`. This plugin doesn't bypass either rule and doesn't need that setting. Instead, a terminal opts in. Run this in an ordinary tab and leave it there:

```bash
~/.config/otty/views/claude-history/claude-history --wait     # add --lang zh for Chinese
```

Then double-click a session (or press `⏎`) in the panel:

| Situation | What happens |
|---|---|
| The session is already open in Otty | switches to it |
| A terminal is waiting | switches to it, then runs `cd <dir>` and `claude --resume <id>` there |
| No terminal is waiting | copies that command to the clipboard |

When Claude exits, the tab waits again. For several sessions at once, leave several tabs waiting. The panel hands over a session id only, never a command. Sessions start with your default Claude Code permission mode.

## Find a session

- **Projects.** A session belongs to the folders it actually worked in (files it read or edited, folders it `cd`'d into), mapped to their git repo or to a folder under Downloads, Desktop, Documents, iCloud Drive or `~`. So a session started from `~` still shows up in the panel of the repo it worked on. Each row ends with that folder's name in grey. Resuming still uses the folder the session was started in, which is where `claude --resume` expects it.
- **Search.** Typing matches titles, project paths, tags and every prompt you wrote in the session (all words must appear, case-insensitive). The preview then lists the matching prompts. Claude's replies aren't searched.
- **Running.** Sessions open in an Otty pane show `running` instead of their age.

## Tags

Select a session and press `^T` to open its tag page:

| Key | Action |
|---|---|
| type a name, `⏎` | create the tag (or add an existing one) and stay on the page; several names at once are fine |
| `Tab` | add or remove the tag under the cursor |
| `^E` | pick a colour for the tag under the cursor |
| `⏎` on an empty input, or `Esc` | back to the list |

Changes are saved at once. A tagged session's title is drawn in the colour of its first tag, and its tags follow the row as `#name`. In the search, `#name` (or the first letters of it) lists the sessions with that tag across all folders, and `#` alone lists every tagged session.

Tags are stored in `~/.local/share/otty-session-browser/tags.json`, apart from the code and the cache, so reinstalling or uninstalling keeps them. Colours can be set there too: `"colors": {"ci": "blue"}`, by name (red, orange, yellow, green, teal, cyan, blue, navy, purple, magenta, pink, brown, gray) or as a 0–255 colour number.

## Keys

Click the panel first so it has focus. `^` means Control.

| Key | Action |
|---|---|
| type | search titles, tags and prompts; `#tag` filters by tag |
| double-click / `⏎` | open in a waiting terminal (see above) |
| `^T` | tag the session (see above) |
| `^O` | resume inside the panel |
| `^Y` | copy the session id |
| `^A` | switch between this folder and all projects |
| `^R` | refresh |

## Update

```bash
claude plugin marketplace update otty-session-browser
claude plugin update otty-session-browser@otty-session-browser
```

Then, in a new session, ask Claude to *"update my Otty session panel"* (it re-runs the installer) and press `^C` once in each open panel to load the new script. Otty runs one panel process per folder, so each one needs it; restarting Otty also works.

## Language

- `--lang en` or `--lang zh` fixes the UI language.
- Without `--lang`, Chinese is used when `LANG` or the first entry of macOS AppleLanguages starts with `zh`; otherwise English.
- `CH_LANG=en|zh` in the environment also sets it.

## Changelog

### 1.2.0

- Sessions are listed under the projects they worked in, not only the folder they were started from.
- Search covers every prompt in a session, and the preview shows the matching ones.
- Tags: `^T` tags a session, `^E` colours a tag, `#tag` finds tagged sessions across folders.
- Sessions running in an Otty pane are marked.
- `^C` in a panel reloads it with the installed script, so updates no longer need an Otty restart.
- Fixed: running `^T` or `^O` briefly showed the panel's launch command.
- Fixed: an index cache that couldn't be written (for example a read-only folder) emptied the list.

### 1.1.0

- Double-click or `⏎` opens the session in a waiting terminal (`--wait`), or switches to it if it's already open.
- Fixed: double-click could pick the row above the one clicked.
- Fixed: prompts that start with pasted text were dropped.
- Fixed: "copied" was shown when nothing was selected.
- Fixed: concurrent index rebuilds could fail.
- Fixed: `--uninstall --dry-run` said shared code would be removed while another view used it.

## License

MIT
