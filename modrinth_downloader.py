#!/usr/bin/env python3
"""Check Minecraft mod, plugin, and datapack compatibility on Modrinth."""

import argparse
import hashlib
import json
import os
import re
import shutil
import sys
from contextlib import ExitStack, contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit
from urllib.request import Request, urlopen


API = "https://api.modrinth.com/v2"
USER_AGENT = "mc-mod-updater/1.0 (Modrinth mod downloader)"
DOWNLOADS = Path(__file__).resolve().parent / "downloads"
MANIFEST_NAME = "versions.json"
LOCK_NAME = ".modrinth-versions.lock"


def open_url(url):
    return urlopen(Request(url, headers={"User-Agent": USER_AGENT}), timeout=30)


def read_projects(path):
    projects = {}
    for line_number, line in enumerate(path.read_text(encoding="utf-8-sig").splitlines(), 1):
        link = line.strip()
        if not link or link.startswith("#"):
            continue
        url = urlsplit(link)
        match = re.fullmatch(
            r"/(mod|plugin|project|datapack)/([A-Za-z0-9_-]+)(?:/version/[^/]+)?/?",
            url.path,
        )
        if (
            url.scheme != "https"
            or url.netloc.lower() not in {"modrinth.com", "www.modrinth.com"}
            or not match
        ):
            raise ValueError(
                f"{path}:{line_number}: expected a Modrinth mod, plugin, datapack, or project link: {link}"
            )
        kind, project = match.groups()
        if kind == "datapack" or project not in projects:
            projects[project] = (link, kind)
    if not projects:
        raise ValueError(f"{path}: no Modrinth project links found")
    return projects


def find_mod_file(project, minecraft_version, loader):
    filters = {"game_versions": json.dumps([minecraft_version])}
    if loader:
        filters["loaders"] = json.dumps([loader])
    try:
        with open_url(f"{API}/project/{project}/version?{urlencode(filters)}") as response:
            versions = json.load(response)
    except HTTPError as error:
        if error.code == 404:
            return None
        raise

    for version in sorted(versions, key=lambda entry: entry["date_published"], reverse=True):
        files = version["files"]
        if files:
            file = next((file for file in files if file["primary"]), files[0])
            return {
                **file,
                "project_id": version["project_id"],
                "version_id": version["id"],
                "version_number": version["version_number"],
                "minecraft_version": minecraft_version,
                "loader": loader,
            }
    return None


def show_check_progress(completed, total, project=None):
    bar_width = 20
    filled = completed * bar_width // total
    bar = "#" * filled + "-" * (bar_width - filled)
    status = f"Checking {completed + 1}/{total}: {project}" if project else f"Checked {total}/{total}"
    line = f"[{bar}] {status}"
    if sys.stdout.isatty():
        width = max(1, shutil.get_terminal_size().columns - 1)
        print(f"\r{line[:width].ljust(width)}", end="", flush=True)
    else:
        print(line, flush=True)


def check_projects(projects, minecraft_version, loader):
    files = []
    missing = []
    total = len(projects)
    try:
        for completed, (project, (link, kind)) in enumerate(projects.items()):
            show_check_progress(completed, total, project)
            file = find_mod_file(project, minecraft_version, loader)
            if file is None and kind == "datapack" and loader not in (None, "datapack"):
                file = find_mod_file(project, minecraft_version, "datapack")
            if file is None:
                missing.append(link)
            else:
                files.append(file)
        show_check_progress(total, total)
    finally:
        if sys.stdout.isatty():
            print(flush=True)
    return files, missing


def sha512(path):
    digest = hashlib.sha512()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


@contextmanager
def lock_downloads():
    with (DOWNLOADS.parent / LOCK_NAME).open("a+b") as lock:
        if os.name == "nt":
            import msvcrt

            lock.seek(0)
            msvcrt.locking(lock.fileno(), msvcrt.LK_LOCK, 1)
        else:
            import fcntl

            fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def update_downloads(files):
    by_name = {}
    for file in files:
        name = file["filename"]
        key = name.casefold()
        if (
            not name
            or key in {".", "..", MANIFEST_NAME}
            or any(char in name for char in "/\\:\0")
        ):
            raise ValueError(f"Modrinth returned an invalid filename: {name!r}")
        if key in by_name and by_name[key]["hashes"]["sha512"] != file["hashes"]["sha512"]:
            raise ValueError(f"Different mod files share the filename {name!r}")
        by_name.setdefault(key, file)

    manifest = DOWNLOADS / MANIFEST_NAME
    try:
        records = json.loads(manifest.read_text(encoding="utf-8"))
    except FileNotFoundError:
        records = {}
    if not isinstance(records, dict) or not all(isinstance(record, dict) for record in records.values()):
        raise ValueError(f"Invalid version record in {manifest}")

    updated_records = records.copy()
    pending = []
    for file in by_name.values():
        name = file["filename"]
        destination = DOWNLOADS / name
        expected_hash = file["hashes"]["sha512"]
        updated_records[name] = {
            "project_id": file["project_id"],
            "version_id": file["version_id"],
            "version_number": file["version_number"],
            "minecraft_version": file["minecraft_version"],
            "loader": file["loader"],
            "sha512": expected_hash,
        }
        if destination.is_symlink() or (destination.exists() and not destination.is_file()):
            raise ValueError(f"A different file already exists at {destination}")
        if destination.exists():
            current_hash = sha512(destination)
            if current_hash == expected_hash:
                print(f"Already downloaded: {name}", flush=True)
                continue
            previous = records.get(name, {})
            if previous.get("project_id") != file["project_id"] or previous.get("sha512") != current_hash:
                raise ValueError(f"A different file already exists at {destination}")
            pending.append((file, current_hash))
        else:
            pending.append((file, None))

    if not pending and updated_records == records:
        return

    DOWNLOADS.mkdir(exist_ok=True)
    with TemporaryDirectory(prefix=".modrinth-", dir=DOWNLOADS) as directory:
        staging = Path(directory)
        artifacts = staging / "files"
        artifacts.mkdir()
        for file, _ in pending:
            name = file["filename"]
            print(f"Downloading {name} ...", flush=True)
            with open_url(file["url"]) as response, (artifacts / name).open("wb") as output:
                shutil.copyfileobj(response, output)
            if sha512(artifacts / name) != file["hashes"]["sha512"]:
                raise ValueError(f"Checksum failed for {name}")

        staged_manifest = staging / MANIFEST_NAME
        staged_manifest.write_text(json.dumps(updated_records, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        backups = staging / "backups"
        backups.mkdir()
        with ExitStack() as rollback:
            for file, previous_hash in pending:
                name = file["filename"]
                destination = DOWNLOADS / name
                if previous_hash is None:
                    destination.hardlink_to(artifacts / name)
                    rollback.callback(destination.unlink)
                else:
                    if destination.is_symlink() or sha512(destination) != previous_hash:
                        raise ValueError(f"File changed during download: {destination}")
                    backup = backups / name
                    backup.hardlink_to(destination)
                    (artifacts / name).replace(destination)
                    rollback.callback(backup.replace, destination)
            staged_manifest.replace(manifest)
            rollback.pop_all()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("links", type=Path, help="text file with one Modrinth project link per line")
    parser.add_argument("minecraft_version", help="Minecraft version, for example 1.21.1")
    parser.add_argument("--loader", type=str.lower, help="loader or server platform, e.g. fabric or paper")
    args = parser.parse_args()

    try:
        projects = read_projects(args.links)
        with lock_downloads():
            files, missing = check_projects(projects, args.minecraft_version, args.loader)
            if missing:
                target = args.minecraft_version
                if args.loader:
                    target += f" ({args.loader})"
                print(f"No matching file for Minecraft {target}:", file=sys.stderr)
                for link in missing:
                    print(f"  {link}", file=sys.stderr)
                print("No files were downloaded.", file=sys.stderr)
                return 1
            update_downloads(files)
    except (OSError, URLError, ValueError, KeyError) as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1

    print(f"All {len(projects)} projects are available in {DOWNLOADS}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
