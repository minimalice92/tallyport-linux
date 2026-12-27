<!-- SPDX-License-Identifier: Apache-2.0 -->
<!-- The app's Help window shows the "How to use" and "What's next" sections of this file.
Keep both headings exactly as written, and use only headings, paragraphs, lists, bold,
italics, inline code, code blocks and links inside them (no tables or images). -->

<p align="center"><img src="../assets/icons/tallyport.svg" alt="Tallyport logo" width="64" height="64"></p>

<h1 align="center">Tallyport user guide (Linux)</h1>

Tallyport keeps an encrypted copy of your bank data on this PC and brings it up to date on its own. This guide is also in the app: choose **Help** in the tray menu, or press F1 in the window.

## How to use

Tallyport lives in the tray, next to the clock. If you don't see it, click the small arrow there to show hidden icons, and drag the icon out to keep it visible.

- **Click** the icon to open the Tallyport window.
- **Right-click** it for the menu: Sync now, Cancel sync while a sync runs, Stop waiting while a bank waits for you in your browser, Re-login to a bank when it needs you, Open Tallyport, Connections, Activity, Settings, Help, Pause syncing (For 1 hour, Until tomorrow, Until I resume) or Resume syncing, and Exit.
- **Hover** over it to see the status and how fresh your data is, for example "Up to date · data as of 9:14 AM".

Most days you don't need to do anything. Tallyport syncs at 00:00, 06:00, 12:00 and 18:00, when you sign in and after the PC wakes, and catches up on any sync it missed. A successful sync never shows a notification.

### What the tray colours mean

- **Green with a check: up to date.** Nothing to do.
- **Blue: syncing.** The tooltip and the menu show how far along it is. You can keep working, or choose **Cancel sync**: banks already synced keep their new data, and the next sync picks up the rest.
- **Amber with "!": a bank needs you.** Usually the bank wants you to log in again. Right-click the icon and choose **Re-login to** your bank. Your browser opens Plaid's page; sign in at your bank, and syncing carries on. This repairs the existing bank connection and never uses a new one. Amber also means no successful sync in the last 24 hours: check that the PC is online and that syncing isn't paused, then choose **Sync now**.
- **Red with "×": a sync failed.** Open **Activity** to see which bank and why. Every message says what to do and has **Copy details**, which copies only the error code and Plaid's request ID, never amounts or keys. Many problems, such as a bank that's briefly down, fix themselves on the next sync.

### The window

The window has a sidebar with **General**, **Connections**, **Activity** and **Settings**, and **Help** and **About** below them. Ctrl+1 to Ctrl+4 open the four pages, F1 opens Help, Ctrl+W closes the window and Ctrl+Q ends Tallyport.

- **General:** overall status, when the data is from, the next sync, a line per bank, and how many bank connections you have used out of 10. **Sync now** syncs straight away; tick **Also ask banks for the newest data (slower)** to make banks fetch fresh data first (slower, and available again a minute after use). "History still loading" means the bank is still delivering older transactions, which can take a few hours after you add it. **Check for updates** asks GitHub for a new version.
- **Connections:** your banks, and under each its accounts with name, group and whether they are tracked.
- **Activity:** every sync, newest first, and notices such as a new recurring charge. Filter by bank, or show only problems.
- **Settings:** sync times, startup, notifications, backups, CSV export, advanced settings and AI access. Each option has a line of explanation under it, and every change is saved at once. **Restore defaults** puts a group back the way it came.

Closing the window keeps Tallyport in the tray; choose **Exit** from the tray menu, or press Ctrl+Q, to stop it. Scheduled syncs keep running even when the window is closed.

### Adding a bank

Plaid's free Trial allows **10 bank connections, for good**. Removing one does not give the slot back, and connecting the same bank login twice uses two. Tallyport shows how many you have used and asks before each new one.

1. In **Connections**, choose **Add a bank**.
2. Your browser opens Plaid's page. Plaid may first ask for your phone number and a code; that is Plaid's own step.
3. Search for your bank and sign in. On the bank's sharing screen, **select every account you want to track**, including closed cards that still carry a balance.
4. Back in Tallyport, the accounts window opens before anything is synced. Give each account a name and a group (for example Personal or Family), and turn off **Track** for any account you don't want stored. Untracked accounts are never saved. The first sync starts once you confirm.

While you are in the browser, the window shows "Waiting for you in your browser". Syncing and other changes wait until you are done. **Stop waiting** ends the wait: if you are signing in to a bank right now, finish that first, because a sign-in that completes after you stop can use up a bank connection.

If you close Plaid's page before finishing, nothing is connected and no connection is used.

### Renaming banks and accounts

Click a bank's name or an account's name and type a new one; it is saved at once. Leave a bank's name empty to use the bank's own name again. Names and groups show everywhere your data is read.

### Groups

The **Groups** card on the Connections page sorts your accounts, for example Personal or Family.

- **Add a group** creates one; the group boxes under each bank's accounts also offer **New group…**.
- Click a group's name to rename it; every account in the group follows.
- **Remove** takes a group away, but only a group without accounts can be removed.
- Move an account by choosing another group in its **Group** box.

### Track off and Delete history

Turn **Track** off to stop tracking an account; it stays in the list but is never synced. Tallyport then asks whether to delete the account's history too. **Delete history** on an account's line does the same thing straight away. Deleted history is permanent: only a backup made before now still holds it, and it can't be brought back otherwise.

### Re-login, accounts, Replace and Remove bank

Each bank card has its own buttons:

- **Re-login:** when the bank asks you to sign in again. This uses no new connection.
- **Add or remove accounts:** you opened a new account at that bank, or want to stop sharing one. This uses no new connection.
- **Replace:** only when a bank forces a completely fresh link. You connect the bank again, confirm which new account matches each old one, and each account keeps one continuous history with its name and group. A replacement uses one of your 10 connections.
- **Remove bank:** Plaid stops sharing the bank's data. By default you keep the data already synced; turn **Keep the data already synced** off to delete the bank's accounts and transactions too. This does not give back a connection.

An account the bank closes stays in Tallyport with its history, marked closed at the bank.

### Settings

Every change is saved at once, and **Search settings** at the top finds any option by name.

- **Schedule:** the sync times. **Add a time** adds one, a click on a time removes it. A time that passes while the PC is off runs as soon as it is on again. **Pause syncing** stops automatic syncs for an hour, until tomorrow or until you resume. **Sync now** still works while paused. When the timer is not set up yet, the card shows **Set up**.
- **Backup:** choose a folder on another drive or in a synced cloud folder, how often to back up (**Back up automatically**) and how many backups to keep. **Back up now** makes one straight away. The **Backup passphrase** protects every backup; keep it somewhere safe, such as a password manager. **Restore a backup…** brings your data and every bank connection back, without connecting any bank again. The newest good backup is never deleted.
- **Export:** the default folder and date range for **Export to CSV…**, which saves any view of your data for Excel or Google Sheets. Amounts are exact, and each row says its currency; nothing is added up across currencies.
- **AI access:** on by default, so apps that work with MCP can read your data, read-only. Tick any group, such as Family, that the AI shouldn't see. **Connection details…** shows the address and token; **Set up an AI app…** copies the setting for Claude Desktop, Claude Code, LM Studio, Pi or Open WebUI.
- **Advanced:** **Plaid keys** (kept in your system keyring), **Data folder**, **Database key** (**Change key…** takes a moment), **Import from plaid-sync** for the older command-line tool, **Log detail** for bug reports, and a settings file that never holds keys or passwords.

### Notifications

Tallyport notifies you only when you need to act (a re-login, or consent at a bank that is about to run out), when a sync fails, and when a recurring charge is new or changes. A weekly summary is available but off. Choose which kinds you want in **Settings → Notifications**; the ones that need you are always on. Notifications arrive as desktop notifications from the tray icon; clicking one opens Tallyport.

### If Tallyport can't open your data

If your keyring is locked, Tallyport cannot read its keys and shows a window saying so. Unlock your keyring (KDE Wallet, GNOME Keyring or KeePassXC) and choose **Try again**; this is the usual fix. If the keys were reset or deleted, choose **Restore from a backup** and enter your backup passphrase: your data and every bank connection come back without connecting any bank again. If you have no backup, choose **Enter Plaid keys**. **Quit** closes the window.

## What's next

Your data is in an encrypted database on this PC, in a set of documented, read-only views. Here are ways to use it.

### Ask an AI app about your money

AI access is on by default, so apps that work with MCP can read your data and answer questions such as "How much did I spend on groceries last month?" or "Which subscriptions went up in price this year?". It is read-only.

- Open **Settings → AI access**, choose **Set up an AI app…** and your app (Claude Desktop, Claude Code, LM Studio, Pi or Open WebUI), and copy the setting it shows into that app.
- Untick any group, such as Family, that the AI shouldn't see.
- Use Tallyport in a chat without web browsing tools, so bank text can't steer the AI toward the internet.

The full guide is [AI access](https://github.com/minimalice92/tallyport/blob/master/docs/ai-access.md) online.

### Open it in a spreadsheet

Export any view to CSV (or use `--format csv` with the query command below) and open it in Excel, or import it into Google Sheets with **File → Import → Upload**. Good places to start:

- `v_monthly_by_category`: spending per month and category.
- `v_transactions`: every posted transaction.
- `v_balances_latest`: the latest balance of every account.
- `v_card_due`: card statement balances and due dates.
- `v_recurring`: subscriptions and bills with their next expected date.

### Query it

The command line runs read-only SQL over the views, as you, without you ever handling the database key. In the folder Tallyport runs from:

```
PYTHONPATH=src .venv/bin/python -m tallyport.cli query "SELECT month, category_primary, total, currency FROM v_monthly_by_category ORDER BY month DESC LIMIT 12"
PYTHONPATH=src .venv/bin/python -m tallyport.cli describe v_spending
```

Add `--format csv` or `--format json` for other formats. The [integration guide](https://github.com/minimalice92/tallyport/blob/master/docs/integration.md) online covers SQL, Python and more.

### Keep it healthy

- Glance at the tray now and then: green means all is well.
- Re-login when a bank asks; consent at some banks runs out after a while, and Tallyport warns you 14 and 3 days before.
- Make sure backups land somewhere other than this PC's own drive.
- When a new version is out, Tallyport shows a notice on the General tab. **Open the release page** shows what changed and how to get it. Updates never install on their own.
