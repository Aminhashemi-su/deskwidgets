# DeskWidgets

Desktop widgets for Windows 11: an Outlook calendar card and a Microsoft To Do card that sit on the desktop, like the widgets on macOS.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/screenshot-dark.png">
  <img src="docs/screenshot-light.png" alt="The calendar card in Up Next and Month layouts, and the To Do card">
</picture>

<sub>Screenshot with example data.</sub>

## What it does

- **Calendar:** shows your Outlook calendars and, optionally, your Google calendars. There are two layouts: Up Next (today and the coming days) and Month. Each calendar has its own colour, and you can hide the ones you don't need.
- **To Do:** shows one Microsoft To Do list. You can add, rename, complete and delete tasks, and mark them important.
- **Fits into Windows:** follows the light or dark theme, stays on the desktop after Win+D, and runs from the tray with no taskbar button.
- **Light:** under 20 MB of memory and no CPU use when idle.

## Why Python

My PC runs Windows Smart App Control, which blocks unsigned programs, including anything I compile myself. The signed `python.exe` running `.py` files is allowed. So the app is plain Python with `tkinter` and `ctypes`, and it doesn't need any certificates or changes to Windows security settings.

## Privacy

- Outlook calendars are read-only. To Do needs write access so you can edit tasks.
- Microsoft sign-in goes through the Windows account broker, and no Microsoft token is saved to disk.
- Google access is read-only. The Google refresh token is encrypted for your Windows user (DPAPI).
- Nothing is sent anywhere except Microsoft and Google. Event titles, task titles and email addresses are never written to disk.

Full policy: [aminhashemi.com/deskwidgets/privacy](https://aminhashemi.com/deskwidgets/privacy)

## Setup

You need Windows 11 and Python 3.14 (64-bit). The `pymsalruntime` package has no wheel for 3.15 yet.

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

1. In Google Cloud, create an OAuth client of type **Desktop app** with the `calendar.readonly` scope.
2. Save its JSON file as `%LocalAppData%\DeskWidgets\google_client.json`.
3. On the calendar card, open the **…** menu and choose **Connect Google Calendar**.

## Tests

```powershell
.venv\Scripts\python.exe -m unittest
```

## Author

Amin Hashemi · [aminhashemi.com](https://aminhashemi.com) · [LinkedIn](https://www.linkedin.com/in/aminhashemi)

More about this project: [aminhashemi.com/projects/deskwidgets](https://aminhashemi.com/projects/deskwidgets)

## License

MIT. See [LICENSE](LICENSE).
