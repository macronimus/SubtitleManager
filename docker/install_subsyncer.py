"""Install the pinned upstream binary and notices during the Docker build."""
import hashlib
import io
from pathlib import Path
import platform
import tarfile
from urllib.request import urlopen

VERSION = "0.2.1"
DIGESTS = {
    "x86_64": "983139a6cdada8e1c0d2a86ebbefb01ea8c94252afe1955e582cf0873c592c47",
    "aarch64": "2d19a4978aebd0d3dc40d076ff8500f7616ba541439919bf311017633dd47c54",
}


def install():
    arch = platform.machine()
    if arch not in DIGESTS:
        print("No pinned Subsyncer build for this architecture. Manual timing only.")
        return
    name = f"subsyncer-v{VERSION}-{arch}-unknown-linux-gnu"
    url = f"https://github.com/DaLukasDev/subsyncer/releases/download/v{VERSION}/{name}.tar.gz"
    with urlopen(url, timeout=90) as response:
        payload = response.read(24 * 1024 * 1024)
    if hashlib.sha256(payload).hexdigest() != DIGESTS[arch]:
        raise ValueError("Unexpected Subsyncer archive digest")
    docs = Path("/usr/local/share/doc/subsyncer")
    docs.mkdir(parents=True, exist_ok=True)
    with tarfile.open(fileobj=io.BytesIO(payload)) as archive:
        for member in archive:
            if not member.isfile():
                continue
            relative = Path(member.name).relative_to(name)
            if ".." in relative.parts:
                raise ValueError("Unexpected archive path")
            binary = str(relative) == "subsyncer"
            target = Path("/usr/local/bin/subsyncer") if binary else docs / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(archive.extractfile(member).read())
            target.chmod(0o755 if binary else 0o644)
    if not (docs / "LICENSE-MIT").is_file() or not Path("/usr/local/bin/subsyncer").is_file():
        raise ValueError("Missing Subsyncer binary or license")


if __name__ == "__main__":
    install()
