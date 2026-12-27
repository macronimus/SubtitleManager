<h1>
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/harbor-dark.svg">
    <img src="assets/harbor-light.svg" alt="" width="44" height="44" align="absmiddle">
  </picture>
  SubtitleManager
</h1>

SubtitleManager scans library folders of Movies and TV shows then searches and downloads external subtitles.
Use the web app to find missing languages, compare provider results and save
subtitles beside your videos. You can also preview timing changes and restore
previous subtitle files.

![Dashboard showing movies with missing, complete and partial subtitle coverage](screenshots/dashboard.png)

<details>
<summary>See subtitle comparisons and automation settings</summary>

**Compare subtitles before downloading.** Preview a match beside your current
subtitle and check the language, provider and score.

![Media Details comparing two subtitle samples and listing English and Slovenian matches](screenshots/search.png)

**Schedule scans and downloads.** This example runs both every four hours
and limits each download run to ten items. You can change both schedules
in **Settings → Automation**.

![Automation settings in the light theme showing schedules, download limits and the next run preview button](screenshots/automation.png)

</details>

## Run with Docker Compose

The example uses `ghcr.io/macronimus/subtitlemanager:latest` for the latest
stable release. Docker Compose pulls the public image directly. No source
checkout or local build is needed.

You'll need Docker running Linux containers on an x86-64 host, Docker Compose
v2 or newer, and at least one video folder accessible to Docker. Start with
a copy of one video. The example grants write access to the mounted folders.

The `8000:8000` mapping publishes port 8000 on all host interfaces by default.
SubtitleManager has no sign-in screen and can modify files. Restrict access
to your trusted network and keep the port off the public internet.

1. Make a new folder called `subtitlemanager-home`. Save [compose.yaml](compose.yaml)
   there, or copy the example below into a file with that name.
2. Replace `/srv/videos/Movies` and `/srv/videos/TV Shows` with the absolute
   paths on your Docker host. On Windows, for example, use `C:/Videos/Movies`.
   Keep the quotes and the `/media/...` paths on the right. Remove the line
   for any folder you don't use.
3. Open a terminal in that folder and run the commands below the example.

```yaml
services:
  subtitlemanager:
    image: ghcr.io/macronimus/subtitlemanager:latest
    restart: unless-stopped
    ports:
      - "8000:8000"
    volumes:
      - "/srv/videos/Movies:/media/Movies:rw"
      - "/srv/videos/TV Shows:/media/TV Shows:rw"
      - config:/config
      - cache:/cache
      - logs:/logs

volumes:
  config:
  cache:
  logs:
```

```sh
docker compose config --quiet
docker compose pull
docker compose up -d
docker compose ps
```

Once the service is **healthy**, open [http://localhost:8000](http://localhost:8000)
on the Docker host. From another device on your network, use
`http://<host-ip>:8000` with the LAN address of your NAS or Docker host.
The health check tests the API. The scan below checks your media mount.

## Check your first video

1. In the setup wizard, add your mounted folders, such as `/media/Movies`
   and `/media/TV Shows`. Choose your subtitle languages and providers.
   The wizard preselects **Fully automatic** for new installations. Saving
   that choice schedules scans and downloads every six hours by default.
   Choose **Manual** if you want to start each job yourself.
   Select **Save and Scan** to open the Dashboard and scan the folders.
   Look for your video in **Media Library**. This check works without a
   provider account. **Save and Close** saves without starting a scan.
2. In **Settings → Providers**, choose a provider supporting your video type
   and language. Save any required credentials. Under **Test a search**, select
   the provider, click **Choose media**, select your video and languages, then
   **Run search test**. This sends a search without downloading a subtitle.
   Depending on the provider, searches may send filenames, sizes or video hashes.
3. In **Media Details → Subtitle candidates**, click **Search providers**.
   Choose a match, select **Download** and check for the new subtitle beside
   the video. Matches depend on provider availability and coverage.

Reopen the wizard from **Help → Setup wizard**. Existing installations keep
their settings. **Skip setup** and **Cancel** leave your configuration unchanged.
For read-only mounts, skip the wizard and add folders in **Settings → Library**.

## Find settings and manage exclusions

- Use **Search settings** to find and edit options across tabs. Type `@modified`
  to see settings that differ from their defaults. Select **Unsaved changes**
  to review pending edits and jump to a specific field before saving.
- In **Settings → Library → Exclusions**, add folders to skip them and their
  subfolders. Save your settings and scan again. Under **Excluded files**, you
  can exclude one video immediately or use **Edit paths in bulk**. After
  saving bulk edits, scan again to find videos you removed from the list.
- In **Media Files**, choose **Exclude this file** to skip a video during scans
  and downloads. Set **View** to **Excluded files** and choose **Restore** to
  rescan it. Folder exclusions still apply. Files stay on disk.

## Storage and permissions

| Container path | What to provide or keep |
| --- | --- |
| `/media/Movies` and `/media/TV Shows` | The app runs as UID and GID `1000:1000`. It needs to traverse folders and read videos. Saving or replacing subtitles also needs directory write permission. |
| `/config` | Writable volume with settings, provider credentials, library, history, recovery records and subtitle backups. Keep this volume and its backups private. |
| `/cache` | Writable working data. It can be recreated after a clean stop. |
| `/logs` | Writable storage for the current log and retained older files. |

The default `INFO` level groups repeated provider failures. For example,
`suppressed=3` means the same warning occurred three more times in that
worker run. **Settings → Providers → Statistics** still counts every attempt.
For individual tracebacks, temporarily switch to `DEBUG` in **Settings → System → Logging**.

In the **System Logs** download menu, choose **Download shown** for the loaded, filtered entries
or **Download all logs** for a ZIP archive with all retained logs in one text file.
Both downloads mask recognized credentials, email addresses and network details by default.
Directory paths and media names stay visible. Review the file before sharing it.

For scan-only use, change `:rw` to `:ro` on each media mount. Keep all three
named volumes writable. Check that the host folders exist first. Compose
can create empty directories for mistyped paths.
After a mount change run `docker compose up -d` again.

## Back up and update

1. Note the version shown in the app for rollback. Finish active jobs
   and run `docker compose stop`. Back up the entire
   `config` volume with your Docker volume backup tool. Save `compose.yaml`
   privately and back up your media and subtitles separately.
   The app's subtitle backups have retention limits.
2. Leave `:latest` in `compose.yaml`. In the same folder, run `docker compose pull`,
   then `docker compose up -d` and `docker compose ps`. Check for storage
   warnings and rescan a folder.
3. To roll back, stop the app, replace `latest` in `compose.yaml` with the
   version you recorded and restore the matching configuration backup.
   Run `docker compose pull` and `docker compose up -d`. Avoid
   `docker compose down -v` because it removes the named volumes.

## Troubleshooting

- **Image pull fails** — Check that Docker can reach `ghcr.io`, the image
  name and tag are correct, and your host supports Linux x86-64 containers.
- **Page won't open** — Run `docker compose ps` and
  `docker compose logs --tail=80 subtitlemanager`. If port 8000 is in use,
  change the mapping to `8080:8000`, run `docker compose up -d`
  and use port 8080 in the browser.
- **Empty scan** — Check the host folder exists, Docker can access it and the
  selected path starts with `/media`. Videos under 100 MB are skipped by
  default. For a small sample, set **Settings → Library → Scanning → Minimum
  Video Size** to 0 and rescan.
- **Search works but saving fails** — Check for a read-only mount and verify
  folder permissions for `1000:1000`. Check free space in both the media
  folder and the configuration volume.

## Build from source

From the top of this source tree, run:

    docker build -f docker/Dockerfile -t subtitlemanager:local .

To run this build, follow the Compose instructions above and change the
image in compose.yaml to **subtitlemanager:local** before starting it.
Skip the pull step for this locally built image.

To run the tests, create and activate a Python 3.11 or 3.12 virtual
environment, then run:

    python -m pip install -r requirements-dev.txt
    python -m unittest discover -s tests

## License

SubtitleManager is licensed under the [GNU General Public License, version 3 only](LICENSE)
(GPL-3.0-only) and comes without warranty. Dependencies retain their own
licenses. See [Software Stack & Licenses](docs/ABOUT.md) and [Changelog](CHANGELOG.md).
