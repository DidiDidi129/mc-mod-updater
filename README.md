# MC Mod Updater

> **Use at your own risk.** This project is fully vibe-coded and has had no human review.

MC Mod Updater checks Modrinth for the latest releases compatible with your Minecraft version and downloads them only if every project has a match. It supports mods, plugins, and datapacks.

## Usage

Requires Python 3.10 or newer. No extra packages are needed.

Create a text file such as `mods.txt` with one Modrinth link per line:

```text
# Fabric mods
https://modrinth.com/mod/sodium
https://modrinth.com/mod/lithium
```

Run the script with the text file and target Minecraft version:

```bash
python3 modrinth_downloader.py mods.txt 1.21.1 --loader fabric
```

- The script accepts `/mod/`, `/plugin/`, `/datapack/`, and `/project/` links. Blank lines and lines starting with `#` are ignored.
- `--loader` filters by loader or server platform, such as `fabric`, `neoforge`, or `paper`. Omit it to match by Minecraft version alone. For `/datapack/` links, the script falls back to a compatible datapack if there is no release for the requested loader. Use `--loader datapack` to request datapack files specifically.
- The progress bar shows which project is being checked. If any project has no compatible release, the script lists the missing projects and downloads nothing.

## Downloads and updates

Files are saved in `downloads/` next to the script. `downloads/versions.json` records each file's Modrinth version, Minecraft version, loader filter, and SHA-512 checksum.

Run the same command again to check for updates. Matching files are reused after checksum verification, and missing or newer compatible files are downloaded. Older files with different filenames remain in `downloads/`.
