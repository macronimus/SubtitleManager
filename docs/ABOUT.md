# Software Stack & Licenses

## SubtitleManager

SubtitleManager is free software under the GNU General Public License,
version 3 only (GPL-3.0-only). You may redistribute and modify it under
those terms. It comes without warranty, including any implied warranty
of merchantability or fitness for a particular purpose. See the [full
license](https://www.gnu.org/licenses/gpl-3.0.html) or the LICENSE file
in the source tree and application directory.

Third-party components retain their own licenses. The summary below
describes selected components and does not replace their notices.

## Core Stack
- **Backend:** [FastAPI](https://fastapi.tiangolo.com/)
- **ASGI server:** [Uvicorn](https://www.uvicorn.org/)
- **Task scheduling:** [APScheduler](https://apscheduler.readthedocs.io/)
- **Subtitle engine:** [subliminal](https://github.com/Diaoul/subliminal)
- **Language handling:** [babelfish](https://github.com/Diaoul/babelfish)
- **Embedded subtitle detection:** [enzyme](https://github.com/Diaoul/enzyme) and `ffprobe` (FFmpeg)
- **Frontend:** Plain HTML, CSS, and vanilla JavaScript
- **Runtime target:** Docker (Linux) and native Windows for development

## Primary Runtime Components
- Python 3.11
- Docker base image: `python:3.11-slim-trixie`
- System multimedia packages (Docker): `ffmpeg`, `libmediainfo0v5`
- Uvicorn (base package, no `[standard]` extras in container)
- Pydantic (settings and request validation)

## License Summary
- **subliminal 2.8.0:** MIT License
- **Subsyncer 0.2.1:** MIT or Apache License 2.0
- **FFmpeg/ffprobe:** License depends on the build. Run `ffmpeg -L` in the image.
- **MediaInfoLib:** BSD 2-Clause, with separate notices for bundled components
- **GuessIt:** LGPL v3
- **chardet:** LGPL v2.1 license text
- **certifi:** MPL 2.0
- **FastAPI:** MIT License
- **APScheduler:** MIT License
- **Pydantic:** MIT License

## Dependency License Sources
- Check `requirements.txt` for exact dependency versions used in this project.
- Subsyncer licenses and third-party notices are in `/usr/local/share/doc/subsyncer` in the Docker image.
- Debian packages include notices in `/usr/share/doc/<package>/copyright`. Python package distributions include license files and metadata in their installation directories.
- For full license texts and notices, see upstream project repositories and package metadata.
