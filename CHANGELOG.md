# Changelog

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
