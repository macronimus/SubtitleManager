# Changelog

## [1.15.1] - 2026-12-27

### Fixed
- An empty list of excluded files now shows **No excluded files**. You can add the first file or clear the last entry without seeing a load error.

### Changed
- **Settings → Library → Exclusions** shows separate counts and lists for folders and individual videos. You can search file paths, exclude or restore a single video, or choose **Edit paths in bulk**. Existing exclusions carry over.
- **Media Files → View** now offers **Library** and **Excluded files**. Choose **Exclude this file** to skip a video, **Restore** to rescan it, or **Manage exclusions** to open Settings.
- Unsaved bulk edits survive a trip to the Dashboard. Save or discard them before excluding or restoring individual files.
- **Last scan by folder** distinguishes videos skipped by a folder rule from individually excluded files. Each excluded folder control now has an accessible label that includes its path.
- Settings search still recognizes **Ignored media** and **Ignored items**. Help links directly to Exclusions.

## [1.15.0] - 2026-12-27

### Added
- **Search settings** filters controls across all six tabs as you type. Matching words are highlighted, collapsed groups open automatically and each tab shows its result count. Edit a setting directly in the results.
- Use the filter button or type `@modified` to find settings that differ from their defaults. Combine it with a search term to narrow the results.
- **Unsaved changes** shows what you edited since the last save. Select an entry to jump to the field, even inside a collapsed group. Amber markers identify pending edits, and the review hides credential values.

### Changed
- **Media Files** now has a **View** selector for **Library**, **Ignored media** and **Remove individual**. It replaces the separate Ignored Items panel. You can also open the ignore list from **Settings → Library**.
- Search the full list of ignored paths and step through matches while editing. To bring back one video, search or sort the paginated **Remove individual** list and choose **Remove from list**. SubtitleManager rescans the file and leaves it on disk.
- **Media Files**, **Subtitle Health**, **Missing / Upgrade** and **Downloaded Subtitles Inventory** keep the page size and navigation controls below the results. Changing pages returns you to the top of the results.

### Fixed
- Restored the border around the Media Files list. Aligned the Inventory search and filter controls with the other sections and fixed the layout of labeled Inventory rows on phones.

## [1.14.2] - 2026-12-26

### Fixed
- Legacy OpenSubtitles and VIP now close the connection locally after logout. This removes the spurious XML-RPC `close` error that appeared even after successful downloads.
- Opening the expanded System Logs view keeps the Dashboard in place.

### Changed
- At the default `INFO` level, repeated provider failures produce a warning and a repeat count per worker run. Provider statistics still count every attempt. Use `DEBUG` for individual tracebacks, item timings and detailed worker logs.
- **Download all logs** now streams a ZIP archive containing one text file. **Download shown** still saves filtered entries as plain text. Both System Logs views group these options in the download menu.
- Updated the filters, pagination and selection controls in **Missing / Upgrade** to match the Dashboard.

## [1.14.1] - 2026-12-26

### Added
- In System Logs, **Download shown** saves the loaded, filtered entries as text. **Download all logs** includes the current log, retained rotated files and buffered entries without requiring you to load the history first.
- **Redact sensitive information** is on by default for both downloads. It masks recognized credentials, email addresses and network details. Directory paths and media names remain visible, so review the file before sharing it.

### Changed
- Expanding a Dashboard section scrolls its heading to the top of the view. Restoring saved sections and refreshing data leave the page in place.

## [1.14.0] - 2026-12-24

### Added
- A six-step setup wizard guides new Docker installations through choosing media folders, subtitle languages, providers and automation. Reopen it from **Help → Setup wizard** to edit your saved settings.
- **Save and Scan** opens the Dashboard while the first scan runs. **Save and Close** saves without starting a scan. Skipping or cancelling leaves your settings unchanged.
- New installations start with **Fully automatic** selected in the wizard. Saving that choice schedules scans and downloads every six hours by default. Existing installations keep their schedules.

### Fixed
- Prevented duplicate UTF-8 byte order marks (BOMs) when downloading subtitles. The selected output encoding now determines whether to write a BOM. Fixes #1.
- Subtitle Health rechecks existing subtitles for duplicate BOMs and can remove the extras when keeping one leaves a healthy subtitle. Other affected files are flagged for review. The repair history identifies BOM removal separately from timing corrections.

## [1.13.1] - 2026-12-24

### Changed
- The GitHub Compose example mounts Movies and TV Shows directly. Edit the host paths in the Compose file to get started.
- Release images show the three-part application version. Docker builds exclude local Python caches and development documentation.
