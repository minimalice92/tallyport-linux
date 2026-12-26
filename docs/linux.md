<!-- SPDX-License-Identifier: Apache-2.0 -->
<p align="center"><img src="../assets/icons/tallyport.svg" alt="Tallyport logo" width="64" height="64"></p>

<h1 align="center">Linux</h1>

Tallyport on Linux keeps the same engine, database and MCP server as Windows, and replaces every platform seam with its Linux counterpart: the tray is a StatusNotifierItem icon, scheduled syncs are systemd user units, locks are `flock` files, and secrets live in the Secret Service (your keyring) instead of Credential Manager.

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

The lock is platform-aware: wxPython and pywin32 install only on Windows, secretstorage only on Linux, so the same command works everywhere.

The Linux package lane (`.github/workflows/linux-package.yml`) also builds a wheel and an sdist on pushes and `v*` tags, uploaded as run artifacts with checksums. The wheel carries the code and the `tallyport` command; its runtime dependencies are the locked requirements, installed beside it:

```bash
pip install --require-hashes --no-deps -r requirements/runtime.txt dist/tallyport-*.whl
```

## Run it

```bash
PYTHONPATH=src .venv/bin/python -m tallyport.cli tray
```

The tray icon appears in your system tray. **Click** it to open the dashboard in your browser — a read-only control panel served on `127.0.0.1` (the tray tooltip shows the exact URL; the MCP HTTP port defaults to 47815). **Right-click** it for the menu: Open Dashboard, and Quit. The tooltip and icon status mirror the tray's Active/Passive state; when the dashboard stops unexpectedly the icon turns red and the desktop gets a notification.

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

Scheduled syncs are systemd **user** units (a oneshot service plus a timer), registered by the worker's `register-task` command and named after the app. The defaults are the same times as Windows — 00:00, 06:00, 12:00 and 18:00 — and `Persistent=true` covers catch-up after sleep, like the Windows "catch up on missed runs" rule. Check them with:

```bash
systemctl --user list-timers 'tallyport*'
```

Sync runs are the worker itself: `PYTHONPATH=src .venv/bin/python -m tallyport.worker sync` (and `link`, `relogin`, `status`, … — see `contracts/worker.py`). The Windows first-run wizard is not part of the Linux tray; add banks and enter Plaid keys through these commands, and read data through the CLI or MCP tools as in [AI access](ai-access.md).

## Where things live

| What | Where |
| --- | --- |
| Database, logs, progress | `~/.local/share/tallyport` (or `$XDG_DATA_HOME/tallyport`) |
| Database key, Plaid keys and tokens | Secret Service, targets `tallyport/db-key`, `tallyport/client-id`, `tallyport/secret/<environment>`, `tallyport/item/<id>` |
| Autostart entry | `~/.config/autostart/tallyport.desktop` (or `$XDG_CONFIG_HOME/autostart`) |
| Sync schedule | systemd user units `tallyport-sync.*` |

## Windows → Linux

| Windows | Linux |
| --- | --- |
| Windows Credential Manager (DPAPI) | Secret Service (GNOME Keyring, KeePassXC) |
| Task Scheduler | systemd user service + timer |
| wxPython tray window | StatusNotifierItem icon + dbusmenu |
| Named mutexes | `flock` lock files |
| `%LOCALAPPDATA%\tallyport` | `~/.local/share/tallyport` |
| Inno Setup installer | run from a checkout (no installer artifact yet) |

## What is not on Linux yet

- A system package: the lane builds a wheel and sdist, but there is no deb or AppImage yet, and the release assets stay Windows-only.
- The wx window UI (tabs, tray colours, notifications). The Linux tray shows status in its tooltip and menu; the dashboard is the window.
- The first-run wizard and in-app update check.

Problems? Start with [Troubleshooting](troubleshooting.md#linux); the security model is unchanged — see [Security](security.md).