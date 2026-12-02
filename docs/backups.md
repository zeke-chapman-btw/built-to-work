# Backups

The production app (app.builttoworkusa.com) makes a full copy of its data every night at 3 AM Eastern. Each copy holds every record and every uploaded file. It's saved to a Google Shared Drive, and an administrator downloads one to a hard drive once a month. Everything is managed in **Settings → Backups**, which only administrators can see.

The preview app is never backed up because it only holds test data.

## What a backup is

A backup is one `.zip` file named like `btw-backup-2026-12-03-0300.zip`, with the date and time in Eastern. It's locked with the **backup password** using AES-256 encryption. Without the password, nothing inside can be read, including file names.

The zip opens with 7-Zip (Windows), Keka or The Unarchiver (Mac), or WinZip, using the backup password. It doesn't need the app. Inside are four files:

| File | What it is |
| --- | --- |
| `READ-ME.txt` | What's inside, when it was made, the app version |
| `manifest.json` | Record and file counts, checksums, the app version (database migrations) |
| `database.jsonl` | Every record in the app, one per line, with exact timestamps |
| `files.zip` | Every uploaded file: participant documents, consents, W-9s and customer documents, SOP files, imports, pictures |

Sign-in sessions aren't included, so after a restore everyone signs in again.

## How it runs

- **Every night at 3 AM Eastern**, a background job inside the production web service makes the backup. It reopens the backup, checks every part against its checksum, then uploads it to the Shared Drive in 8 MB pieces. If it fails, it tries again an hour later, up to three times a night.
- **Google Drive keeps** every backup from the last 30 days, plus the first backup of each month for 12 months. Older ones go to the Shared Drive's trash, which Google empties after 30 days.
- **On the app's disk**, only the newest good backup is kept (`/var/data/backups`), for the Download button.
- **Reminders** (Settings → Reminders → Admin) go to the System alerts role, or to administrators if no one holds it:
  - *Monthly hard-drive backup*: 30 days after the last download, then weekly until someone downloads one.
  - *Nightly backup not working*: the morning after a backup fails, doesn't reach Google Drive, or hasn't finished in 36 hours.

## Monthly hard-drive copy

1. Plug in the backup hard drive.
2. Go to Settings → Backups and press **Download backup**.
3. Copy the file from Downloads to the hard drive, then delete it from Downloads.
4. Unplug the drive and store it somewhere safe, away from the office computer.

## One-time setup

### Backup password (any administrator)

1. Go to Settings → Backups → **Set password**. Use at least 12 characters; a short sentence works well.
2. Save the password in the company password manager **before** saving it in the app.

The app stores the password encrypted and never shows it again. If the password is changed later, older backups still need the old password, so keep both.

### Google Drive (Google Workspace admin, about 10 minutes)

The app uses a "robot" Google account, called a service account. It can only reach the one Shared Drive it's added to. Robot accounts have no storage of their own, so the folder **must** be in a Shared Drive, not someone's My Drive.

1. In Google Drive, create a Shared Drive named **BTW App Backups**. Add only the people who should be able to open backups.
2. In Google Cloud console (the Built to Work project), go to APIs & Services → Library → **Google Drive API** → Enable.
3. Go to IAM & Admin → Service accounts → **Create service account**. Name it `btw-app-backups` and skip the optional steps.
4. Open the new account → Keys → Add key → Create new key → **JSON**. A `.json` file downloads. Treat it like a password.
5. Copy the robot's address (it ends in `iam.gserviceaccount.com`). In the Shared Drive, go to Manage members, add that address and choose **Content manager**.
   - If Google says sharing outside the organization isn't allowed, open the Admin console → Apps → Google Workspace → Drive and Docs → Sharing settings. Allow it for this Shared Drive, or allow the robot account's address.
6. In the app, go to Settings → Backups → **Connect Google Drive**. Choose the `.json` file and paste the Shared Drive's address (or a folder inside it). Saving uploads and removes a small test file.
7. Delete the `.json` file from Downloads.

## Getting data back

### A mistake in the last few days

Use Render's point-in-time recovery, which is the quickest option. In Render, open btw-production-db → Recovery → **Restore database** and pick a time just before the mistake. Render makes a *new* database and leaves the current one alone. Then you can either point the app at the new database, or copy the needed records across. Render keeps 3 days on the Hobby plan and 7 days on Pro.

Uploaded files: Render takes a daily snapshot of the disk and keeps it for 7 days (btw-production → Disks → Snapshots).

### Anything older, or the whole app lost

You need:

- the backup file
- the backup password
- someone comfortable with Render (or Claude)

1. **Get the right app version.** Open the backup with 7-Zip and look at `READ-ME.txt` for the app version (a git commit). The database layout has to match, so the restore must run on that version. If you're restoring an older backup into a newer app, deploy that older version first, restore, then deploy the newest version again. Its migrations bring the data up to date.
2. **Have an empty, migrated database.** For a full rebuild, create the services from `render-production.yaml` (Render → Blueprints). The first deploy runs migrations.
3. **Put the backup file on the server.** In Render → btw-production → Shell, download it from Google Drive. One way: share it with a temporary link and run `curl -L -o /var/data/restore.zip "<link>"`. Or upload it somewhere the shell can reach.
4. **Check it**, which changes nothing:
   ```
   python manage.py check_backup /var/data/restore.zip
   ```
5. **Restore it:**
   ```
   python manage.py restore_backup /var/data/restore.zip
   ```
   It asks for the backup password. It refuses to touch a database that already has data, unless you add `--replace-everything`. That option wipes the current data first and asks you to type REPLACE. Use `--database-only` or `--files-only` to restore just one part.
6. Delete `/var/data/restore.zip` and any temporary share link.

### Getting one document or record back without restoring

Open the backup with 7-Zip. Uploaded documents are inside `files.zip`, sorted into folders by type. Records are in `database.jsonl`, one per line, and can be searched in a text editor by name or email.

## Notes for developers

- Code lives in `apps/backups/`:
  - `archive.py` builds, checks and restores backups
  - `drive.py` handles Google Drive
  - `service.py` runs backups and the nightly timer, which starts from `gunicorn.conf.py`
  - `serializer.py` is jsonl with full-precision times
- The nightly timer only runs on Render (`RENDER_SERVICE_ID`) and never on the preview (`BTW_PREVIEW_GATE_ENABLED=true`). Set `BTW_BACKUP_WORKER=false` to turn it off.
- A restore pauses the app's own Postgres integrity triggers while loading, inside one transaction, because they check rows one at a time before related rows exist. Foreign keys are still checked at commit.
- Signal handlers must skip `raw=True` saves so a restore doesn't re-run side effects (see `participants/qualification_signals.py`).
- Commands:
  - `backup_now` makes a backup by hand
  - `check_backup <file>` checks a backup
  - `restore_backup <file>` restores one
- Tested end to end: backing up a sample-filled app, then restoring into a fresh database, gives a byte-identical data export (`pg_dump --data-only`) and identical files.
