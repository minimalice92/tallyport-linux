<!-- SPDX-License-Identifier: Apache-2.0 -->
<p align="center"><img src="../assets/icons/tallyport.svg" alt="Tallyport logo" width="64" height="64"></p>

<h1 align="center">Linux</h1>

Tallyport on Linux keeps the same engine, database and MCP server as Windows, and replaces every platform seam with its Linux counterpart: the tray is a StatusNotifierItem icon, the window is a Qt window (PySide6-Essentials), scheduled syncs are systemd user units, locks are `flock` files, and secrets live in the Secret Service (your keyring) instead of Credential Manager.

## What you need

- Python 3.14 (the project requires `>=3.14,<3.15`).
- A desktop that shows StatusNotifierItem tray icons — GNOME (with the AppIndicator extension), KDE Plasma, Xfce and most others. The tray needs a D-Bus session bus.
- A Secret Service implementation — GNOME Keyring, KeePassXC — unlocked at login. Tallyport stores its database key and Plaid tokens there; if the keyring is locked, the app cannot open its data.
- A free Plaid account, same as on Windows: see [Set up Plaid](plaid-setup.md).

## Install

There is no Linux installer yet; run from a checkout.

```bash
git clone https://github.com/minimalice92/tallyport-linux && cd tallyport-linux
python3.14 -m venv .venv
.venv/bin/python -m pip install --require-hashes --no-deps -r requirements/runtime.txt -r requirements/dev.txt
```

The lock is platform-aware: wxPython and pywin32 install only on Windows, secretstorage and PySide6-Essentials only on Linux, so the same command works everywhere.

After installing, leave an apps-menu entry that opens the window:

```bash
PYTHONPATH=src .venv/bin/python -m tallyport.cli menu-entry enable
```

It writes `<app-id>.desktop` into `$XDG_DATA_HOME/applications` (or `~/.local/share/applications`), running `... -m tallyport.cli gui` from this checkout. `menu-entry disable` removes it again; `autostart enable` is the separate login entry that runs the tray.

The Linux package lane (`.github/workflows/linux-package.yml`) also builds a wheel and an sdist on pushes and `v*` tags, uploaded as run artifacts with checksums. The wheel carries the code and the `tallyport` command; its runtime dependencies are the locked requirements, installed beside it:

```bash
pip install --require-hashes --no-deps -r requirements/runtime.txt dist/tallyport-*.whl
```

## Run it

```bash
PYTHONPATH=src .venv/bin/python -m tallyport.cli tray
```

The tray icon appears in your system tray. **Click** it to open the Tallyport window — General, Connections, Accounts and Settings tabs, the Linux counterpart of the wx window. Without PySide6 installed the click falls back to the read-only web dashboard on `127.0.0.1` (the tray tooltip shows the exact URL; the MCP HTTP port defaults to 47815). **Right-click** it for the menu: Open Dashboard, and Quit.

The icon carries the same four states as the Windows tray — ok (teal), syncing (blue, while the worker holds the sync lock), warning (amber, when a connection needs attention) and error (red, when the dashboard stops unexpectedly, with a desktop notification) — and the tooltip names the state and the dashboard URL. You can also open the window directly: `PYTHONPATH=src .venv/bin/python -m tallyport.cli gui`.

Everything else is the same console CLI as Windows:

```bash
PYTHONPATH=src .venv/bin/python -m tallyport.cli query "SELECT * FROM accounts"
PYTHONPATH=src .venv/bin/python -m tallyport.cli describe
PYTHONPATH=src .venv/bin/python -m tallyport.cli views
```

The Linux-specific commands are `keys status|set` — the Plaid keys in the secret store; `set` prompts, so secrets never touch the command line or the shell history — and `notify SUMMARY [--body TEXT]`, one desktop notification.

## Start at login

```bash
PYTHONPATH=src .venv/bin/python -m tallyport.cli autostart enable
PYTHONPATH=src .venv/bin/python -m tallyport.cli autostart disable
```

`enable` writes `~/.config/autostart/tallyport.desktop` (or `$XDG_CONFIG_HOME/autostart`), which any desktop following the autostart spec launches at login. The entry runs the same `tray` command above, with this checkout's interpreter and `src` folder baked in — move or delete the checkout and run `enable` again.

## Syncing

Scheduled syncs are systemd **user** units (a oneshot service plus a timer), registered from the Settings tab and named after the app (the worker's `register-task` command needs the packed executable and is for Windows builds). The defaults are the same times as Windows — 00:00, 06:00, 12:00 and 18:00 — and `Persistent=true` covers catch-up after sleep, like the Windows "catch up on missed runs" rule. Check them with:

```bash
systemctl --user list-timers 'tallyport*'
```

Sync runs are the worker itself: `PYTHONPATH=src .venv/bin/python -m tallyport.worker sync` (and `link`, `relogin`, `status`, … — see `contracts/worker.py`). The first-run wizard runs the first time the window opens: Plaid keys, backup passphrase and folder, sync times, then the first bank — the same steps as the Windows wizard. The Settings tab re-registers the systemd timer when you change the sync times; the timer runs a small wrapper script, `~/.local/state/tallyport/sync-worker.sh` (or `$XDG_STATE_HOME/tallyport`), that execs the worker's scheduled sync.

## Where things live

| What | Where |
| --- | --- |
| Database, logs, progress | `~/.local/share/tallyport` (or `$XDG_DATA_HOME/tallyport`) |
| Database key, Plaid keys and tokens | Secret Service, targets `tallyport/db-key`, `tallyport/client-id`, `tallyport/secret/<environment>`, `tallyport/item/<id>` |
| Autostart entry | `~/.config/autostart/tallyport.desktop` (or `$XDG_CONFIG_HOME/autostart`) |
| Sync schedule | systemd user units `tallyport-sync.*`, run through `~/.local/state/tallyport/sync-worker.sh` |
| Window and tray locks | `~/.local/state/tallyport/tray.lock`, `gui.lock` (or `$XDG_STATE_HOME/tallyport`) |

## Windows → Linux

| Windows | Linux |
| --- | --- |
| Windows Credential Manager (DPAPI) | Secret Service (GNOME Keyring, KeePassXC) |
| Task Scheduler | systemd user service + timer |
| wxPython tray and window | StatusNotifierItem icon + dbusmenu, and a Qt window (PySide6-Essentials) |
| Named mutexes | `flock` lock files |
| `%LOCALAPPDATA%\tallyport` | `~/.local/share/tallyport` |
| Inno Setup installer | run from a checkout (no installer artifact yet) |

## What is not on Linux yet

- A system package: the lane builds a wheel and sdist, but there is no deb or AppImage yet, and the release assets stay Windows-only.

Problems? Start with [Troubleshooting](troubleshooting.md#linux); the security model is unchanged — see [Security](security.md).