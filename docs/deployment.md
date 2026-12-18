# Deployment to the table PC

Every merge to `main` updates the app on the table PC and restarts it. No one has to touch the PC.

```
merge to main -> GitHub runs .github/workflows/deploy.yml
              -> the runner on the table PC runs scripts/deploy.ps1
              -> new app and dependencies are staged and checked
              -> the app switches releases and the screen reconnects
```

The current release keeps running while staging and startup import checks run. If switching files or
starting the scheduled task fails, the deploy restores the previous app and Python environment. It
copies the app files into the existing directory and leaves any app-local data in place. The
runner needs space for both releases during deployment. A rollback failure keeps the staged files
under the app directory for manual recovery.

## What is where on the PC
| Path | What |
|---|---|
| `C:\apps\office-pool-trainer\app` | Copy of the repo, replaced on every deploy |
| `C:\apps\office-pool-trainer\.venv` | Python environment |
| `C:\apps\office-pool-trainer\config` | Local settings for this PC. Never touched by a deploy, never in git |
| `C:\apps\office-pool-trainer\deployed-version.txt` | Commit from the last successful deployment |
| `C:\apps\office-pool-trainer\data` | Local app data, kept across deployments and outside git |
| `C:\apps\office-pool-trainer\data\pool-trainer.sqlite3` | Players, games, scores, tournaments and app settings |
| `C:\apps\office-pool-trainer\data\backups` | The 14 latest daily snapshots of the score database |
| `C:\apps\office-pool-trainer\data\shot-replays.sqlite3` | Archive of the latest 100 saved replays |
| `C:\apps\office-pool-trainer\data\table.json` | Table calibration, paired with `table-empty.png`. If the camera moves or the lighting changes permanently, delete `table.json` and restart the app task with the lamp on and the table clear. See [how calibration works](shot-detection.md#how-it-works) |
| `C:\apps\office-pool-trainer\data\sounds` | Sound files of your own for the screen, such as `foul.mp3` (see [Sounds of your own](#sounds-of-your-own)) |
| `C:\apps\office-pool-trainer\logs\web.log` | The app's log: cameras connecting, frame rates, errors (kept to about 4 MB) |
| `C:\apps\office-pool-trainer\edge-profile` | The screen browser's own Edge profile |

The folder is the `-AppDir` argument of both scripts, so it can be changed.

## One-time setup (on the table PC)

1. Install **Git** and **Python 3.12** (with the `py` launcher) for the account that will run the runner.
2. Create the app tasks. They start at logon, in the logged-in user's session so the screen appears on the
   monitor. Run this in an **administrator** PowerShell (Windows only lets administrators register tasks
   that start at logon; otherwise it stops with *Access is denied*):
   ```
   powershell -ExecutionPolicy Bypass -File scripts\install-app-task.ps1 -Camera 0 -Delay 10
   ```
   This registers two tasks: `OfficePoolTrainer` runs the app (`replay\web.py`, no console window, listening
   on the office network for the phone remote, with its database in `data\`), and
   `OfficePoolTrainerScreen` opens Microsoft Edge in kiosk mode (full screen, no address bar) on the screen
   page. Edge first shows *Starting the pool trainerâ€¦* and opens the screen as soon as the app answers. Edge
   is allowed to play sound without a click first, for the screen's sound effects (off until someone turns
   them on with the switch on the remote).
   Add `-Stroke <phone stream URL>` for the stroke camera and `-ExtraArgs '--rotate 180'` for any other
   option. Run the script again to change them. Keep the phone's address in the task on this PC. Once the
   app files and Python environment have been deployed, use the command the script prints to start both
   tasks without signing out.

   Running it again replaces the whole command line, so pass every option again, not only the new one.
   To see what the app task runs now:
   ```
   (Get-ScheduledTask OfficePoolTrainer).Actions.Arguments
   ```
   For the office table, use `-Camera 0 -ExtraArgs '--crop 469,300,1002,722 --straighten'`
   (see [camera.md](camera.md)); the script adds `--data` and `--host 0.0.0.0` itself.

   For a second USB camera over the snooker table, append `--snooker-camera 1` inside `-ExtraArgs`
   using its actual device index. Choose Snooker in game setup to check the feed. Use
   `--snooker-crop x,y,w,h` and `--snooker-rotate 180` as needed for that camera. Both cameras stay
   open so the screen can switch immediately and keep a separate replay buffer for each table.

   The script also adds the Windows Firewall rule that lets phones reach the remote (see
   [Phones on the office Wi-Fi](#phones-on-the-office-wi-fi)). `-LocalOnly` keeps the app on this PC instead.

   **Run it again when a deploy says so.** A deploy restarts the app task but never sets it up again, so when
   the script starts setting up something new (as it did when phones got the remote), the PC keeps the old
   setup until someone runs the script again. The script records which setup it ran (the number in
   `scripts\app-task-version.txt`, copied to `config\`), and every deploy compares it with its own. If it is
   older, the deploy's page in GitHub Actions shows the warning *Table PC setup is out of date* until you run the
   script again, with the same options as before. Whoever changes `install-app-task.ps1` to set up something
   new raises that number in the same PR.

   The kiosk window has no title bar. The controls bar along the top of the screen has *Minimise* and
   *Close*, as well as replay and live. `Alt+F4` closes it too. The script creates the desktop shortcut
   described under [Opening the screen](#opening-the-screen).

   To go back to the old OpenCV window, add `-Screen window`; that also removes the Edge task and the
   shortcut.
3. Install the runner. On GitHub open *Settings > Actions > Runners > New self-hosted runner* (Windows) and
   follow the download steps. Then, in the runner folder (for example `C:\actions-runner`):
   ```
   .\config.cmd --url https://github.com/lukabutinar03-dotcom/office-pool-trainer --token <ONE-TIME-TOKEN> --labels table-pc --runasservice --windowslogonaccount "<PC-NAME>\<USER>"
   ```
   The registration token is shown on that GitHub page and works once. Never put it in the repo.
   Run the service as the same user as step 2, so the deploy can restart that user's task and find Python.
4. Set the PC to **log in automatically** and to start on its own after a power cut. The screen needs a
   logged-in desktop.
5. In *Settings > Actions > Runners*, check that the runner is **Idle**. Watch the *Deploy* run after the
   next approved PR merges into `main`. On a fresh PC this installs the app and Python environment.

## Opening the screen

Double-click **Pool trainer screen** on the Windows desktop to reopen the full-screen display. The office
table PC's shortcut starts the app task if needed, then opens the display. Rerunning
`install-app-task.ps1` recreates the standard shortcut, which opens the display and relies on the app task
that starts at sign-in.

If the standard shortcut gets stuck on *Starting the pool trainerâ€¦*, start the app task in PowerShell,
then reopen the shortcut:

```powershell
Start-ScheduledTask -TaskName OfficePoolTrainer
```

If the app still fails to start, check `logs\web.log` in the install folder.

## Score backups and recovery

The app saves one snapshot per local calendar day while it is running. It checks at startup and every
five minutes. Filenames are dated, for example `pool-trainer-2026-12-17.sqlite3`. SQLite includes committed
scores from the running app, and the app checks each snapshot before publishing it. The snapshot contains
players, games, scores, fouls, tournaments and settings. Replay footage and full-game recordings are stored
in separate files.

To keep a copy off the PC, create a private folder dedicated to these backups on a different machine
or a removable drive you can take away. The account that runs the app needs write access to that folder.
In `data`, create a UTF-8 file named `score-backup-copy.txt` containing only the folder's absolute
Windows path or UNC path, without quotes. The app picks up the file on its next check, verifies each
copied snapshot, and keeps the latest 14 in the copy folder. If the folder goes offline, local snapshots
continue and the app retries the copy. Check `logs\web.log` and confirm that a dated file appears in
the copy folder. Keep the snapshots private because they contain player names.

Rotation counts verified snapshots. If today's local snapshot is damaged, the app takes a fresh one
from the live database. If an off-PC copy is damaged, the app replaces it when a verified local
snapshot for that date is available.

To restore a verified snapshot on the table PC:

1. Stop the `OfficePoolTrainer` task in Task Scheduler and wait until it has stopped. Use the name you
   configured at setup if it differs.
2. Move the current `pool-trainer.sqlite3` and any accompanying `pool-trainer.sqlite3-wal` and
   `pool-trainer.sqlite3-shm` files together to a separate folder for safekeeping.
3. Copy the chosen dated snapshot into `data` and name the copy `pool-trainer.sqlite3`.
4. Start the task and check the players, scores and game history. The restored database reflects the
   moment that snapshot was taken. Keep the previous files until you've confirmed the restore.

## Sounds of your own
The screen makes its own sounds, but plays a file instead when there is one in
`C:\apps\office-pool-trainer\data\sounds`, named after the moment: `pot`, `foul`, `replay`, `win` or
`sound-on`, as `.mp3`, `.ogg`, `.wav` or `.m4a` (at most 5 MB). For example, for a foul:
1. Download the sound on the table PC and save it as `foul.mp3` in that folder (make the folder if it isn't
   there).
2. Within a few seconds the next foul plays it. No restart and no deploy are needed. The sound switch on the
   remote still has to be on.

In snooker, `pot` plays a semitone higher for every point the ball is worth (a black is half an octave above a
red). Delete or rename the file to get the built-in sound back. A file the browser can't play is skipped, and the
built-in sound plays instead. These files stay on this PC only: never commit them, because the repo is public.

## Phones on the office Wi-Fi
The remote is a web page that phones open on the table PC, from the QR code under the table picture. So the
app listens on the office network (`--host 0.0.0.0`) and Windows must let the phones in. `install-app-task.ps1`
passes `--host 0.0.0.0` and adds the firewall rule *Office pool trainer* for the port set by `-Port`
(8000 by default), on private networks only.

1. `Get-NetConnectionProfile` must show the office network as **Private**. The rule only applies there, and the
   app must never be reachable from a public network. The script warns when no network is Private.
2. On a phone on the office Wi-Fi, scan the QR code on the screen. The remote's *Start game* page means it
   works. A timeout means the network profile is not Private, or the Wi-Fi keeps devices apart.
3. If the QR code shows `localhost` or the wrong address, use `ipconfig` to find the PC's office-network
   IPv4 address. Add `--remote-url http://<address>:8000/` to `-ExtraArgs`, using the actual app port if
   you changed it.

Anyone on the office network can then open the screen and use the remote. That is accepted in
[decision 0002](decisions/0002-stage-2-web-app-on-the-table-pc.md).

## Safety: this repo is public and the runner is a real machine
Anyone can open a pull request, and a workflow in a pull request can run commands. On a self-hosted runner that
means commands on the table PC. So:

- `deploy.yml` triggers **only on `push` to `main`**. Never add `pull_request` or `pull_request_target` to it.
- In *Settings > Actions > General > Fork pull request workflows*, choose **Require approval for all outside
  collaborators**.
- Keep branch protection on `main` (PR, 1 approval, CI green). Only reviewed code reaches the deploy.
- Review any change to `.github/workflows/` and `scripts/deploy.ps1` as carefully as code that runs on your own PC,
  because it does.
- The runner needs no secrets. Do not add any to the repo or the workflow.

## If a deploy fails
Open the failed *Deploy* run on GitHub for the log. The workflow runs the script with
`-ExecutionPolicy Bypass`, so the PC's PowerShell execution policy does not need to change. The old app files stay in place if the dependency install fails.
If the screen stays on *Starting the pool trainerâ€¦* or *Reconnectingâ€¦*, check `logs\web.log` and follow
[Opening the screen](#opening-the-screen).
For a manual deploy on the table PC, run `scripts\deploy.ps1` from a clean checkout of the reviewed
`origin/main` revision you intend to deploy. To stop auto-deploys, disable the *Deploy* workflow in the
Actions tab or stop the runner service.
