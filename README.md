# SubtitleManager

SubtitleManager scans movies and TV shows for embedded and external subtitles.
Use the web app to find missing languages, compare provider results and save
subtitles beside your videos. You can also preview timing changes and restore
previous subtitle files.

![Dashboard showing movies with missing, complete and partial subtitle coverage](screenshots/dashboard.png)

*Screenshots use a fictional library and simulated provider results.*

<details>
<summary>See subtitle comparisons and automation settings</summary>

**Compare subtitles before downloading.** Preview a match beside your current
subtitle and check the language, provider and score.

![Media Details comparing two subtitle samples and listing English and Slovenian matches](screenshots/search.png)

**Schedule scans and downloads.** This example runs both every four hours
and limits each download run to ten items. Both schedules start disabled.

![Automation settings in the light theme showing schedules, download limits and the next run preview button](screenshots/automation.png)

</details>

## Run with Docker Compose

The example targets the proposed **1.13.0** image. Use it once that tag is
public. You won't need a GitHub account, a source checkout or a local build.

You'll need Docker running Linux containers on an x86-64 host, Docker Compose
v2 or newer, and an existing folder of videos accessible to Docker. Start with
a copy of one video. The example grants write access to the selected folder.

The `8000:8000` mapping publishes port 8000 on all host interfaces by default.
SubtitleManager has no sign-in screen and can modify files. Restrict access
to your trusted network and keep the port off the public internet.

1. Make a new folder called `subtitlemanager-home`. Save [compose.yaml](compose.yaml)
   there, or copy the example below into a file with that name.
2. Save [.env.example](.env.example) as `.env` in the same folder. Set
   `MEDIA_DIR` to an **absolute path on the Docker host**, for example
   `MEDIA_DIR=/srv/videos` or `MEDIA_DIR=C:/Videos`. Quote paths containing spaces.
3. Open a terminal in that folder and run the commands below the example.

```yaml
services:
  subtitlemanager:
    image: ghcr.io/macronimus/subtitlemanager:1.13.0
    restart: unless-stopped
    ports:
      - "8000:8000"
    volumes:
      - "${MEDIA_DIR:?Set MEDIA_DIR to an existing absolute media folder in .env}:/media:rw"
      # For separate libraries, replace the /media bind above with these two mounts.
      # - "/srv/videos/Movies:/media/Movies:rw"
      # - "/srv/videos/TV Shows:/media/TV Shows:rw"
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

1. On **Dashboard**, add `/media` or select individual folders such as
   `/media/Movies` and `/media/TV Shows`.
   Select your subtitle languages and click **Save and scan**. Look for your
   video in **Media Library** and open its details. This check works without
   a provider account.
2. In **Settings → Providers**, choose a provider supporting your video type
   and language. Save any required credentials. Under **Test a search**, select
   the provider, click **Choose media**, select your video and languages, then
   **Run search test**. This sends a search without downloading a subtitle.
   Depending on the provider, searches may send filenames, sizes or video hashes.
3. In **Media Details → Subtitle candidates**, click **Search providers**.
   Choose a match, select **Download** and check for the new subtitle beside
   the video. Matches depend on provider availability and coverage. Automatic
   scans and downloads start disabled.

## Storage and permissions

| Container path | What to provide or keep |
| --- | --- |
| `/media` | Your host folder. The app runs as UID and GID `1000:1000`. It needs to traverse folders and read videos. Saving or replacing subtitles also needs directory write permission. |
| `/config` | Writable volume with settings, provider credentials, library, history, recovery records and subtitle backups. Keep this volume and its backups private. |
| `/cache` | Writable working data. It can be recreated after a clean stop. |
| `/logs` | Writable diagnostics. Logs can contain media paths. Redact them before sharing. |

For scan-only use, change `:rw` to `:ro` on each media mount. Keep all three
named volumes writable. For separate libraries, remove the `MEDIA_DIR` line
and uncomment the two example mounts. Edit the host paths on the left and
add `/media/Movies` and `/media/TV Shows` on Dashboard. Check that the host
folders exist first. Compose can create empty directories for mistyped paths.
After a mount change run `docker compose up -d` again.

## Back up and update

1. Finish active jobs and run `docker compose stop`. Back up the entire
   `config` volume with your Docker volume backup tool. Save `compose.yaml`
   and `.env` privately and back up your media and subtitles separately.
   The app's subtitle backups have retention limits.
2. In the same folder, change the image tag in `compose.yaml` to a published
   version. Run `docker compose pull`, then `docker compose up -d` and
   `docker compose ps`. Keeping the project name and container paths stable
   lets the app reuse its volumes and library.
3. Check storage warnings and rescan a folder. To roll back, stop the app,
   restore the previous Compose file and matching configuration backup, then
   run `docker compose up -d`. Avoid `docker compose down -v` because it
   removes the named volumes.

## Troubleshooting

- **Pull denied or tag missing** — Check that the exact image tag is public
  and that your host supports the published architecture.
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
