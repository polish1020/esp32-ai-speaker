"""Build an offline dshmarket directory, with no runtime state or account details."""

from pathlib import Path
import argparse
import json
import tarfile
from urllib.parse import urlsplit

parser = argparse.ArgumentParser()
parser.add_argument("directory", type=Path)
parser.add_argument(
    "--url",
    required=True,
    help="HTTPS homepage of the private Web host, no login parameters",
)
args = parser.parse_args()
url = urlsplit(args.url)
if (
    url.scheme != "https"
    or not url.hostname
    or url.username
    or url.password
    or url.query
    or url.fragment
    or url.path not in ("", "/")
):
    parser.error("Pass the bare HTTPS origin")
root = args.directory.resolve()
src = Path(__file__).parent / "dsh-session-bridge"
manifest = json.loads((src / "package.json").read_text())
name, version = manifest["name"], manifest["version"]
tgz = root / "tarballs" / f"{name}-{version}.tgz"
tgz.parent.mkdir(parents=True, exist_ok=True)
with tarfile.open(tgz, "w:gz") as archive:
    for file in ["package.json", *manifest["files"]]:
        item = archive.gettarinfo(str(src / file), "package/" + file)
        if not item.isfile():
            raise ValueError("Only plain files may be bundled")
        item.uid = item.gid = 0
        item.uname = item.gname = ""
        item.mode = 0o644
        with (src / file).open("rb") as f:
            archive.addfile(item, f)
entry = dict(
    name=name,
    npm=name,
    description=manifest["description"],
    category="tools",
    owner="Local",
    url=args.url,
    version=version,
    tarball=tgz.relative_to(root).as_posix(),
)
source = dict(id="local-bridge", label="本机插件", file=str(root / "plugins.json"))
for file, doc in [
    ("plugins.json", {"plugins": [entry]}),
    ("policy.json", {"catalogs": [source]}),
]:
    (root / file).write_text(
        json.dumps(doc, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
print(tgz)
