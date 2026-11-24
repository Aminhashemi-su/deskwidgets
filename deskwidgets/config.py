"""Constants. The client id is not a secret."""

CLIENT_ID = "74109b9c-a1f9-4aaf-a34e-5a30ea5997f8"
AUTHORITY = "https://login.microsoftonline.com/consumers"
SCOPES = ["Calendars.Read", "Tasks.ReadWrite"]

CALENDAR_REFRESH_SEC = 10 * 60
TASK_REFRESH_SEC = 3 * 60
FOCUS_REFRESH_SEC = 60
EDIT_SETTLE_SEC = 2
