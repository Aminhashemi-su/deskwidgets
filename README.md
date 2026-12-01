<div align="center">

# Desk Lite Widgets

**Your calendar and to-do list, right on your Windows desktop.**<br>
The simple, phone-style widgets for Outlook, Google Calendar and Microsoft To Do that Windows never had.

<a href="https://apps.microsoft.com/detail/9NBJ3HT2FZ6N?mode=direct">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="https://get.microsoft.com/images/en-us%20light.svg">
    <img src="https://get.microsoft.com/images/en-us%20dark.svg" alt="Get it from Microsoft" width="220">
  </picture>
</a>

<sub>Light · Fast · Private &nbsp;—&nbsp; about 15 MB of memory in Task Manager, on screen in under a second, 0% CPU when idle</sub>

</div>

<br>

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/screenshot-dark.png">
  <img src="docs/screenshot-light.png" alt="The calendar card in Up Next and Month layouts, and the To Do card">
</picture>

<sub>Screenshot with example data.</sub>

## What it does

- **Calendar:** shows your personal Outlook calendars, plus optional read-only Google calendars. Switch instantly between **Up Next** (today and upcoming days) and **Month** layouts, with colour-coded calendars, ISO week numbers, live `Now` indicator, and calendar filtering.
- **To Do:** shows one Microsoft To Do list at a time. Add, rename, mark important, drag to reorder (or right-click to move/reset order), complete with a 2-second undo window, and delete with a 5-second undo bar.
- **Several Microsoft accounts:** add more personal Microsoft accounts from the card menu and switch between them; each account keeps its own To Do list. Sign in always lets you pick the account.
- **Windows Widgets board:** add **Agenda**, **Month** and **To Do** widgets to the Widgets board (Win+W). Each leads with what's next — your next event in its calendar colour, or your top task — and you can tick tasks off right there. The board talks to the same running app, so there's no second sign-in; if the app isn't running, Windows starts it in the background and it quits again after 10 idle minutes.
- **Fits into Windows 11:** follows the Windows light or dark theme automatically, offers optional translucent Glass mode, stays on the desktop after Win+D, supports Pin on top and one-click card stacking, and runs quietly from the system tray with no taskbar button.
- **Light:** about 15 MB of memory in Task Manager, cards on screen in well under a second, and 0% CPU while idle.

### On the Windows Widgets board

<p>
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/widgets/AgendaDark.png">
    <img src="assets/widgets/AgendaLight.png" alt="Agenda widget: the next event large, then the rest of the week" width="240">
  </picture>
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/widgets/TodoDark.png">
    <img src="assets/widgets/TodoLight.png" alt="To Do widget: the top task highlighted, with rings to tick tasks off" width="240">
  </picture>
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/widgets/MonthDark.png">
    <img src="assets/widgets/MonthLight.png" alt="Month widget: this month with a dot on busy days" width="240">
  </picture>
</p>

<sub>Open the Widgets board with Win+W, choose <b>Add widgets</b>, and pick Desk Lite. Shown with example data. Lightweight by design: the board draws Desk Lite cards about as fast as plain text cards.</sub>

## Why Python

The app is built in plain Python 3.14 with `tkinter`, `ctypes`, WinHTTP, and Microsoft's signed `pymsalruntime` broker runtime — no heavy browser engine, no custom compiled binaries, and full compatibility with Windows Smart App Control.

## Privacy

- Outlook calendars are read-only (`Calendars.Read`). To Do uses `Tasks.ReadWrite` so you can edit tasks.
- Microsoft sign-in goes through the Windows Account Manager (WAM) broker; no Microsoft tokens are written to disk.
- Optional Google Calendar access is strictly read-only (`calendar.readonly`). Sign-in uses your system browser with PKCE and a one-time loopback redirect on `127.0.0.1` (no OAuth libraries), and the refresh token is encrypted for your Windows user via DPAPI.
- If you add Desk Lite widgets to the Windows Widgets board, the event and task titles they show are handed to Windows' own widget host on your PC, which may keep the last card it drew. Widget actions only work on items the widget is showing, and are refused while your PC is locked.
- Nothing is sent anywhere except Microsoft (and Google when configured). Event titles, task titles, and Microsoft account names and emails are never written to disk; `state.json` stores only window layout/preferences, calendar/task IDs, and the Windows broker ID of the account you last used (so the app reopens with it).

Full policy: [aminhashemi.com/deskwidgets/privacy](https://aminhashemi.com/deskwidgets/privacy)

## Install from Microsoft Store

The easiest way to get it: one click, signed by Microsoft, and updated automatically.

<a href="https://apps.microsoft.com/detail/9NBJ3HT2FZ6N?mode=direct">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="https://get.microsoft.com/images/en-us%20light.svg">
    <img src="https://get.microsoft.com/images/en-us%20dark.svg" alt="Get Desk Lite Widgets from Microsoft" width="180">
  </picture>
</a>

Published by **Norvan** as [Desk Lite Widgets – Calendar & To Do for Outlook](https://apps.microsoft.com/detail/9NBJ3HT2FZ6N).

## Run from source

You need Windows 11 and Python 3.14 (64-bit) (`pymsalruntime` currently publishes Windows wheels up to `cp314`).

```powershell
py -V:3.14 -m venv .venv
.venv\Scripts\pip.exe install --require-hashes -r requirements.txt
.venv\Scripts\pythonw.exe run.pyw
```

The app signs in with a personal Microsoft account. The client ID in `deskwidgets/config.py` belongs to my own app registration. To use your own:

1. In the Microsoft Entra admin center, create an app registration for **Personal Microsoft accounts only**.
2. Add the platform **Mobile and desktop applications** with this redirect URI:
   `ms-appx-web://Microsoft.AAD.BrokerPlugin/<your-client-id>`
3. Add the delegated Microsoft Graph permissions `Calendars.Read` and `Tasks.ReadWrite`.
4. Put your client ID in `deskwidgets/config.py`.

### Google Calendar (optional)

The Store build includes its own Google client, so users only choose **Connect Google Calendar** from the calendar card's **…** menu. To use your own client when running from source:

1. In Google Cloud, create an OAuth client of type **Desktop app** with the `calendar.readonly` scope.
2. Save its JSON file as `%LocalAppData%\DeskLiteWidgets\google_client.json`.
3. On the calendar card, open the **…** menu and choose **Connect Google Calendar**.

To bundle a client into an MSIX build, put the file at `packaging/google_client.json` (git-ignored) or point `DESKLITE_GOOGLE_CLIENT` at it. Without one, the build leaves Google out.

## Building the MSIX package

The Store MSIX manifest and asset/packaging scripts live under `packaging/msix/` and `tools/`. With `MakeAppx.exe` from the Windows SDK (or `Microsoft.Windows.SDK.BuildTools` unpacked under `tools/.sdk/`):

```powershell
.venv\Scripts\python.exe -m tools.make_msix_assets
.venv\Scripts\python.exe -m tools.make_widget_screenshots
.venv\Scripts\python.exe -m tools.build_msix
```

This stages an isolated self-contained Python 3.14 + `tkinter` + `pymsalruntime` bundle, runs a clean-environment smoke test from `C:\Windows\System32`, strips temporary files/bytecode, and outputs `dist\DeskLiteWidgets-<version>-x64.msix`.

The package depends on Microsoft's **Windows App Runtime 1.8** framework (the Store installs it automatically) for the Widgets board. `packaging/msix/Microsoft.Windows.Widgets.winmd` is interface metadata from the MIT-licensed Windows App SDK; the manifest points Windows' built-in marshaler at it so the board can call the widget provider. The build checks its SHA-256.

### Testing the widgets locally

With **Developer Mode** on, stage a side-by-side copy that has its own identity, so it never touches an installed Store copy:

```powershell
.venv\Scripts\python.exe -m tools.build_msix --dev
Add-AppxPackage -Register dist\msix_stage_dev\AppxManifest.xml
```

Quit any running Store copy first (both share the single-instance lock), then open the Widgets board and add **Desk Lite (Dev)** widgets. After a manifest change, remove the dev package (`Get-AppxPackage *DeskLite*.Dev | Remove-AppxPackage`) before registering again.

## Tests

```powershell
.venv\Scripts\python.exe -m unittest
```

## Author

Amin Hashemi · [aminhashemi.com](https://aminhashemi.com) · [LinkedIn](https://www.linkedin.com/in/aminhashemi)

More about this project: [aminhashemi.com/projects/deskwidgets](https://aminhashemi.com/projects/deskwidgets)

## License

MIT. See [LICENSE](LICENSE).
