<!-- SPDX-License-Identifier: Apache-2.0 -->
<div align="center">
  <p><img src="assets/icons/tallyport.svg" alt="Tallyport logo" width="96" height="96"></p>
  <h1>Tallyport for Linux</h1>
  <p><strong>An encrypted copy of your bank data, kept current on your own Linux desktop.</strong></p>
</div>

> [!NOTE]
> **Beta.** On Linux, Tallyport runs from a source checkout — there is no installer package yet. The Windows app lives in the [tallyport repository](https://github.com/minimalice92/tallyport); this repository is its Linux port. Version 1.0 follows after a month of real-bank use.

Tallyport keeps an encrypted copy of your bank data on your own PC, kept current through [Plaid](https://plaid.com) with your own free Plaid account. It syncs transactions, balances, credit card and loan details, investments and recurring charges on a schedule, and lets a spreadsheet, a script or an AI app read them without ever touching your bank or Plaid.

This is the Linux port of the Windows tray app: the same engine, database and MCP server, with every platform seam replaced by its Linux counterpart — a StatusNotifierItem tray icon, systemd user timers, `flock` locks, and the Secret Service (your keyring) instead of Credential Manager. The full guide is [docs/linux.md](docs/linux.md).

**Tallyport is not affiliated with or endorsed by Plaid Inc.** Plaid's name is used only to say what the app connects to.

- **Read-only.** It asks Plaid only for read access. It can never move money.
- **Private.** Everything stays on your PC in an encrypted database. The database key and bank connection tokens live in your Secret Service keyring, never in a file. No telemetry, ever.
- **Quiet.** systemd user timers sync at 00:00, 06:00, 12:00 and 18:00 and catch up after sleep (`Persistent=true`); the tray speaks up only when you have something to do.
- **Open.** Your data is in documented views you can query with SQL, export to CSV, or share with an AI app. Works with MCP.

Tallyport is a fork of [mbafford/plaid-sync](https://github.com/mbafford/plaid-sync) by Matthew Bafford, whose cursor-based sync engine it keeps. Thank you.

## What you need

- Python 3.14 (the project requires `>=3.14,<3.15`).
- A desktop that shows StatusNotifierItem tray icons — GNOME (with the AppIndicator extension), KDE Plasma, Xfce and most others — with a D-Bus session bus.
- A Secret Service implementation (GNOME Keyring, KeePassXC) unlocked at login. If the keyring is locked, the app cannot open its data.
- A free Plaid account with the Trial plan, about ten minutes to set up plus Plaid's approval. See [Set up Plaid](docs/plaid-setup.md).
- Banks in the United States or Canada (Plaid's Trial supports only those).

## Install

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

CI also builds a wheel and sdist on every push; they are run artifacts, not a system package. To use the wheel, install it beside the locked runtime requirements:

```bash
pip install --require-hashes --no-deps -r requirements/runtime.txt dist/tallyport-*.whl
```

## Run it

```bash
PYTHONPATH=src .venv/bin/python -m tallyport.cli tray
```

The tray icon appears in your system tray. One process shows the tray icon and the window: `tray` starts it in the tray, `gui` opens the window (or shows the window of the running one), and `tray --quit` ends it. **Click** the icon to open the Tallyport window: a sidebar with General, Connections, Activity and Settings, and Help and About below them. **Right-click** it for the menu: Sync now, Re-login to a bank when it needs you, Open Tallyport, Connections, Activity, Settings, Help, Pause syncing and Exit. The icon carries four states: ok (green), syncing (blue), warning (amber) and error (red, with a desktop notification).

The console CLI works the same as on Windows:

```bash
PYTHONPATH=src .venv/bin/python -m tallyport.cli query "SELECT * FROM accounts"
PYTHONPATH=src .venv/bin/python -m tallyport.cli describe
PYTHONPATH=src .venv/bin/python -m tallyport.cli views
```

## Your first bank

The first-run wizard runs the first time the window opens: Plaid keys, a backup passphrase and folder, the sync times, then your first bank — the same steps as on Windows. Keys can also be set from the command line; `keys set` prompts for the Plaid client ID and secret, so secrets never touch the command line or the shell history:

```bash
PYTHONPATH=src .venv/bin/python -m tallyport.cli keys set
PYTHONPATH=src .venv/bin/python -m tallyport.worker link   # opens Plaid Link in your browser
```

Adding a bank opens Plaid's page in your browser; Plaid may first ask for your phone number and a one-time code — that is Plaid's own step. Then search for your bank, sign in, and select every account you want to track. To try Tallyport without spending a real connection, use **Sandbox** keys and connect a test bank with the username `user_good` and password `pass_good`. `tallyport notify SUMMARY [--body TEXT]` sends a desktop notification.

## The 10-connection limit: read this first

Plaid's free Trial allows **10 bank connections, for good**. Each bank login you connect uses one. **Removing a bank connection does not give the slot back**, and connecting the same bank login twice uses two.

- Connect each bank once. To track a new account at a bank you already connected, add the account to the existing connection; that never uses a new one.
- Keep a few connections in reserve for a bank that later forces a fresh link.
- Never click **Get production access** in the Plaid Dashboard. It permanently ends the free Trial.

## Start at login

```bash
PYTHONPATH=src .venv/bin/python -m tallyport.cli autostart enable
PYTHONPATH=src .venv/bin/python -m tallyport.cli autostart disable
```

`enable` writes `~/.config/autostart/tallyport.desktop` (or `$XDG_CONFIG_HOME/autostart`), which any desktop following the autostart spec launches at login. The entry bakes in this checkout's interpreter and `src` folder — move or delete the checkout and run `enable` again.

## Syncing

Scheduled syncs are systemd **user** units (a oneshot service plus a timer) at the same times as Windows, with `Persistent=true` covering catch-up after sleep:

```bash
systemctl --user list-timers 'tallyport*'
```

A sync run is the worker itself: `PYTHONPATH=src .venv/bin/python -m tallyport.worker sync` (and `link`, `relogin`, `status`). The Settings tab registers the timer units when you change the sync times; the timer runs a small wrapper script, `~/.local/state/tallyport/sync-worker.sh`, that execs the worker's scheduled sync.

## Network connections

Tallyport talks only to Plaid's API (`sandbox.plaid.com` or `production.plaid.com`) and Plaid Link (`cdn.plaid.com`, loaded by your browser), for syncing and connecting banks, and to `api.github.com` once a day to check for a new release. Nothing about you or your data is sent. The MCP connection listens only on `127.0.0.1` unless you allow other devices. There is no telemetry or analytics. See [PRIVACY.md](PRIVACY.md).

## Where things live

| What | Where |
| --- | --- |
| Database, logs, progress | `~/.local/share/tallyport` (or `$XDG_DATA_HOME/tallyport`) |
| Database key, Plaid keys and tokens | Secret Service: `tallyport/db-key`, `tallyport/client-id`, `tallyport/secret/<environment>`, `tallyport/item/<id>` |
| Autostart entry | `~/.config/autostart/tallyport.desktop` (or `$XDG_CONFIG_HOME/autostart`) |
| Apps-menu entry | `~/.local/share/applications/tallyport.desktop` (or `$XDG_DATA_HOME/applications`) |
| Sync schedule | systemd user units `tallyport-sync.*`, run through `~/.local/state/tallyport/sync-worker.sh` |

## Uninstall

Run `autostart disable` and `menu-entry disable`, then remove the checkout and its `.venv`. To start over, also delete `~/.local/share/tallyport` and the `tallyport/*` Secret Service entries (your keyring app manages them). You can revoke Tallyport's access to any bank at [my.plaid.com](https://my.plaid.com).

## What is not on Linux yet

- A system package: the wheel and sdist are run artifacts; there is no deb or AppImage yet, and the release assets stay Windows-only.

## More documentation

- [Linux guide](docs/linux.md) · [Set up Plaid](docs/plaid-setup.md) · [User guide](docs/user-guide-linux.md) · [Troubleshooting](docs/troubleshooting.md) · [Security](docs/security.md)
- [Integration guide](docs/integration.md) · [Schema reference](docs/schema.md) · [AI access](docs/ai-access.md)
- For contributors: [Development](docs/development.md) · [Architecture](docs/architecture.md) · [CONTRIBUTING.md](CONTRIBUTING.md)

## License

Tallyport is licensed under the [Apache License 2.0](LICENSE). Files that came from plaid-sync keep their MIT notice; see [NOTICE](NOTICE). Bundled third-party software and its licenses are listed in [THIRD-PARTY-NOTICES.txt](THIRD-PARTY-NOTICES.txt). The Tallyport name and icon are not licensed for other products; see [TRADEMARKS.md](TRADEMARKS.md). Report security problems privately as described in [SECURITY.md](SECURITY.md).

Plaid is a trademark of Plaid Inc. Tallyport is not affiliated with or endorsed by Plaid Inc.
