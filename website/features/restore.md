---
title: Restore a backup
---

# Restore a backup

`precursor restore` puts a backup written by [Settings → Backup](/reference/configuration#backup)
back into an instance's data directory, on the same machine or on another one.

```powershell
precursor restore D:\Backups\Precursor --dry-run
precursor restore D:\Backups\Precursor --stop
precursor --instance work restore D:\Backups\Precursor --snapshot 20261201-031500
```

## What it does

1. **Reads the backup and checks it** before writing anything: the snapshot must
   be a healthy SQLite database, and its schema revision must be one this
   Precursor knows. A snapshot written by a newer Precursor is refused, with
   the advice to update first.
2. **Refuses while the instance runs.** Stop it (`precursor service stop`), or
   pass `--stop`; it is not started again afterwards.
3. **Copies the current data aside** to `<data dir>/restore-backups/<timestamp>/`
   (the database and the folders about to be overwritten) and prints where.
   `--no-safety-copy` skips it.
4. **Merges, never deletes.** Blobs missing from the instance are added. The
   definitions archive (and the canvas archive, when the backup has one) is
   extracted over the folder: same-named files are replaced, other files stay.
5. **Swaps the database last**, removing the old `-wal` and `-shm` files first.

`--snapshot` is `latest` (default), a snapshot file name or its timestamp. The
archives matching it are the ones written in the same run.

`--dry-run` lists what would change and writes nothing.

## After a restore on another machine

Settings stored in the database can name paths of the old machine: the backup
folder, and the folders attached to workspaces. The command warns about each one
that does not exist here, or that is a path of another system: a macOS or Linux
path such as `/Users/you/OneDrive/Backups` on Windows, or a `C:\...` path on
macOS or Linux. Precursor never uses such a path, even when a folder of that
name happens to be on the current drive: backups stop with an error in
**Settings → Backup** until you pick a folder, and the workspace shows as missing.

- **The backup folder:** pick a folder on this machine in **Settings → Backup**.
- **An attached folder:** open the workspace in **Files**. A workspace whose
  folder isn't on this machine shows a banner; **Change folder…** (in the banner,
  or the folder icon in the workspace's bar) takes the folder's path here. The
  workspace keeps its id, so links into it (canvases, artifacts) still work.
  See [Moving an attached folder](/features/workspaces#moving-an-attached-folder).

Files of local workspaces are not restored by the command. With
[Back up local workspaces](/reference/configuration#backup) on, the backup
holds one archive per workspace (`workspaces/<slug>/workspace-<slug>-<timestamp>.zip`,
an attached folder only when it is ticked **Include in backups**): unzip each
into the matching workspace folder. Git workspaces are never backed up; clone
them again. To move a whole instance, follow
[move an instance to another machine](/features/gateway#move-an-instance-to-another-machine).

## Doing it by hand

Stop Precursor, delete `precursor.db-wal` and `precursor.db-shm`, copy
`db/precursor-<timestamp>.db` over `precursor.db`, copy `blobs/` into the data
directory's `blobs/`, and unzip `definitions/definitions-<timestamp>.zip` into
the definitions folder. The command does exactly this, with the safety checks.
