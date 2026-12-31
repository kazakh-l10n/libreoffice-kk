"""Download or upload this repository's PO files through wlc."""

import argparse
import re
import subprocess
import sys
from contextlib import nullcontext
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import quote, urlsplit


ROOT = Path(__file__).resolve().parent
TRANSLATIONS = ROOT / "translation"
TEAM_LINK = re.compile(r'^"Language-Team: [^\r\n<]*<([^>]+)>', re.MULTILINE)
VOLATILE_HEADERS = ("PO-Revision-Date", "X-Generator", "X-POOTLE-MTIME")
VOLATILE_KEYS = {f'"{name}'.encode("ascii") for name in VOLATILE_HEADERS}
PO_HEADER = re.compile(rb'(?m)^(?:\xef\xbb\xbf)?msgid ""\r?\nmsgstr ""\r?\n((?:"[^\r\n]*"(?:\r?\n|\Z))*)')


def without_volatile_headers(content):
    content = content.replace(b"\r\n", b"\n")
    header = PO_HEADER.search(content)
    if header is None:
        return content
    lines = header[1].splitlines(keepends=True)
    stable = b"".join(line for line in lines if line.partition(b":")[0] not in VOLATILE_KEYS)
    return content[:header.start(1)] + stable + content[header.end(1):]


def strip_export_headers(content, project):
    header = PO_HEADER.search(content)
    if header is None:
        return content
    prefixes = (b'"X-Generator:', b'"X-POOTLE-MTIME:')
    if project == "libo_help-master":
        prefixes += (b'"POT-Creation-Date:',)
    lines = header[1].splitlines(keepends=True)
    kept = b"".join(line for line in lines if not line.startswith(prefixes))
    return content[:header.start(1)] + kept + content[header.end(1):]


def stable_download(local, downloaded, project):
    if project == "libo_help-master":
        local = strip_export_headers(local, project)
        downloaded = strip_export_headers(downloaded, project)
    if without_volatile_headers(local) == without_volatile_headers(downloaded):
        return local

    local_header = PO_HEADER.search(local)
    remote_header = PO_HEADER.search(downloaded)
    if local_header is None or remote_header is None:
        return downloaded

    previous = {}
    for line in local_header[1].splitlines():
        key = line.partition(b":")[0]
        if key in VOLATILE_KEYS:
            previous[key] = line

    newline = b"\r\n" if b"\r\n" in remote_header[0] else b"\n"
    lines = []
    for line in remote_header[1].splitlines(keepends=True):
        key = line.partition(b":")[0]
        if key not in VOLATILE_KEYS:
            lines.append(line)
        elif key in previous:
            ending = line[len(line.rstrip(b"\r\n")):]
            lines.append(previous.pop(key) + ending)
    if previous and lines and not lines[-1].endswith(b"\n"):
        lines[-1] += newline
    lines.extend(line + newline for line in previous.values())
    return downloaded[:remote_header.start(1)] + b"".join(lines) + downloaded[remote_header.end(1):]


def target_for(path, args, content=None):
    if content is None:
        content = (ROOT / path).read_bytes()
    header = PO_HEADER.search(content)
    # Gettext can split a single header field across multiple quoted lines.
    fields = header[1].decode("utf-8") if header else ""
    link = TEAM_LINK.search(re.sub(r'(?<!\\n)"\r?\n"', "", fields))
    if link:
        url = urlsplit(link[1])
        api = urlsplit(args.url)
        prefix = api.path.rstrip("/").removesuffix("/api") + "/projects/"
        if url.netloc == api.netloc and url.path.startswith(prefix):
            parts = url.path[len(prefix):].strip("/").split("/")
            if (
                len(parts) >= 3
                and parts[0] == args.project
                and parts[-1] == args.language
                and all(re.fullmatch(r"[A-Za-z0-9_-]+", part) for part in parts)
            ):
                return "/".join(parts)
    raise ValueError(f"{path}: Language-Team must link to a translation in {args.project}/{args.language}")


def resolve_commit(revision):
    return subprocess.check_output(
        ["git", "rev-parse", "--verify", "--end-of-options", f"{revision}^{{commit}}"],
        cwd=ROOT, text=True,
    ).strip()


def selected_files(args):
    if args.command == "push" and args.commit:
        parents = subprocess.check_output(
            ["git", "show", "-s", "--format=%P", args.commit], cwd=ROOT, text=True,
        ).split()
        changed = subprocess.check_output(
            [
                "git", "diff-tree", "--root", "--no-commit-id", "-r", "--name-only", "-z",
                "--no-renames", "--diff-filter=AM", *parents[:1], args.commit, "--", "translation",
            ],
            cwd=ROOT,
        )
        return [Path(path.decode("utf-8")) for path in changed.split(b"\0") if path.endswith(b".po")]
    if args.command == "push" and args.base:
        commit = resolve_commit(args.base)
        changed = subprocess.check_output(
            [
                "git", "diff", "--numstat", "-z", "--no-renames", "--diff-filter=AM",
                *(f'--ignore-matching-lines=^"{name}:' for name in VOLATILE_HEADERS),
                commit, "--", "translation",
            ],
            cwd=ROOT,
        )
        candidates = [
            Path(record.split(b"\t", 2)[2].decode("utf-8"))
            for record in changed.split(b"\0") if record
        ]
        return [path for path in candidates if path.suffix == ".po"]
    if args.file:
        files = []
        for file in args.file:
            path = ROOT / file
            if path.suffix != ".po" or not path.is_file() or not path.resolve().is_relative_to(TRANSLATIONS):
                raise ValueError(f"{file}: specify a PO file under translation/")
            files.append(path.relative_to(ROOT))
        return sorted(set(files))
    return sorted(path.relative_to(ROOT) for path in TRANSLATIONS.rglob("*.po"))


def get_translation(client, endpoint, language):
    from wlc import Translation

    data = client.get(endpoint)
    if not isinstance(data, dict) or data.get("language_code") != language or not data.get("file_url"):
        raise ValueError("Weblate returned unexpected translation metadata")
    return Translation(weblate=client, **data)


def transfer(args, target, path):
    project, *component, language = target.split("/")
    if args.command == "push" and len(component) == 1:
        command = [
            "upload", "--input", path, "--method", "translate",
            "--conflicts", "replace-translated", "--fuzzy", "process",
        ]
        subprocess.run(["wlc", "--url", args.url, *command, target], cwd=ROOT, check=True)
        return

    try:
        from requests.exceptions import RequestException, Timeout
        from wlc import Weblate, WeblateException
        from wlc.config import WeblateConfig, WLCConfigurationError
        from wlc.const import UPLOAD_RESULT_FIELDS
    except ImportError:
        raise ValueError("Install wlc in the Python environment running this script") from None

    # The REST API expects category separators to be encoded twice. Passing
    # that path as a wlc CLI object fails its object-path validation.
    encoded_component = quote(quote("/".join(component), safe=""), safe="")
    try:
        config = WeblateConfig()
        config.load()
        config.cli_url = args.url
        client = Weblate(config=config)
        endpoint = f"translations/{project}/{encoded_component}/{language}/"
        translation = get_translation(client, endpoint, language)
        if args.command == "pull":
            path.write_bytes(translation.download(convert="po" if args.convert_po else None))
        else:
            with path.open("rb") as source:
                result = translation.upload(source, method="translate", conflicts="replace-translated", fuzzy="process")
            if not UPLOAD_RESULT_FIELDS.issubset(result):
                raise ValueError("Weblate returned no upload result")
    except Timeout:
        if args.command == "pull":
            raise ValueError(f"{target}: Weblate timed out during download.") from None
        raise ValueError(f"{target}: Weblate timed out during upload. Check whether it saved before retrying.") from None
    except (RequestException, WeblateException, WLCConfigurationError) as error:
        raise ValueError(f"{target}: {error}") from None


def check_clean_catalogs(catalogs):
    paths = [path.as_posix() for path, _ in catalogs]
    tracked = subprocess.check_output(["git", "ls-files", "-z", "--", *paths], cwd=ROOT)
    tracked_paths = {Path(name.decode("utf-8")) for name in tracked.split(b"\0") if name}
    for path, _ in catalogs:
        if path not in tracked_paths:
            raise ValueError(f"{path.as_posix()} is untracked. Commit it or use --output.")
    # A restored CRLF file can appear modified in status even when its
    # normalized contents match the index. Check each diff independently.
    for options in (["--cached"], []):
        dirty = subprocess.check_output(
            ["git", "diff", "--no-ext-diff", "--name-only", "-z", *options, "--", *paths],
            cwd=ROOT,
        )
        if dirty:
            first = dirty.split(b"\0", 1)[0].decode("utf-8")
            raise ValueError(f"{first} has local Git changes. Commit them or use --output.")


def pull(args, catalogs):
    output = args.output.resolve() if args.output else None
    if output is not None:
        if output.exists():
            raise ValueError(f"{output} already exists. Choose a new snapshot directory.")
        output.parent.mkdir(parents=True, exist_ok=True)
    else:
        check_clean_catalogs(catalogs)

    local_files = {path: (ROOT / path).read_bytes() for path, _ in catalogs}
    reused = 0
    with TemporaryDirectory(dir=output.parent if output else None) as temporary:
        snapshot = Path(temporary) / "snapshot"
        snapshot.mkdir()
        for number, (path, target) in enumerate(catalogs, 1):
            destination = snapshot / path
            destination.parent.mkdir(parents=True, exist_ok=True)
            print(f"Downloading {number}/{len(catalogs)} {target} -> {path.as_posix()}", flush=True)
            transfer(args, target, destination)
            local = local_files[path]
            downloaded = destination.read_bytes()
            normalized = stable_download(local, downloaded, args.project)
            if normalized != downloaded:
                destination.write_bytes(normalized)
                reused += 1
        if output is not None:
            snapshot.rename(output)
            print(f"Downloaded {len(catalogs)} PO files to {output}")
        else:
            check_clean_catalogs(catalogs)
            changed_during_pull = next(
                (path for path, original in local_files.items() if (ROOT / path).read_bytes() != original),
                None,
            )
            if changed_during_pull is not None:
                raise ValueError(f"{changed_during_pull.as_posix()} changed during the download. Retry from the intended checkout.")
            updated = 0
            for path, original in local_files.items():
                downloaded = (snapshot / path).read_bytes()
                if downloaded != original:
                    (ROOT / path).write_bytes(downloaded)
                    updated += 1
            print(f"Updated {updated} of {len(catalogs)} PO files in the working tree")
    if reused:
        print(f"Normalized headers and line-ending-only differences in {reused} catalogs")


def push(args, catalogs, committed):
    origin = f" from commit {args.commit[:12]}" if args.commit else ""
    if not args.apply:
        for path, target in catalogs:
            print(f"{path.as_posix()} -> {target}")
        print(f"{len(catalogs)} PO files selected{origin}. Add --apply to upload.")
        return
    uploaded = 0
    with TemporaryDirectory() if committed else nullcontext(ROOT) as directory:
        upload_root = Path(directory)
        for path, target in catalogs:
            print(f"Uploading {path.as_posix()} -> {target}", flush=True)
            try:
                source = upload_root / path
                if committed:
                    source.parent.mkdir(parents=True, exist_ok=True)
                    source.write_bytes(committed[path])
                transfer(args, target, source)
            except (OSError, ValueError, subprocess.CalledProcessError):
                print(f"Stopped at {path.as_posix()} after {uploaded} successful uploads.", file=sys.stderr)
                raise
            uploaded += 1
    print(f"Uploaded {uploaded} PO files{origin}")


def initial_pull(args):
    from requests.exceptions import Timeout
    from wlc import Weblate, WeblateException
    from wlc.config import WeblateConfig, WLCConfigurationError

    destination = (args.output or ROOT).resolve() / "translation"
    if destination.exists() and (not destination.is_dir() or any(destination.iterdir())):
        raise ValueError(f"{destination} must be empty for the first download")
    if not all(re.fullmatch(r"[A-Za-z0-9_-]+", value) for value in (args.project, args.language)):
        raise ValueError("Invalid project or language code")
    try:
        config = WeblateConfig()
        config.load()
        config.cli_url = args.url
        client = Weblate(config=config)
        print(f"Listing components in {args.project}...", flush=True)
        components = [
            item for item in client.list_components(f"projects/{args.project}/components/")
            if not item.get("is_glossary") and item.get("filemask", "").endswith(".po")
        ]
        destination.parent.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(dir=destination.parent) as temporary:
            staging = Path(temporary) / "translation"
            count = 0
            for number, component in enumerate(components, 1):
                # Weblate supplies the category-encoded component URL.
                slug = urlsplit(component["url"]).path.rstrip("/").split("/")[-1]
                endpoint = f"translations/{args.project}/{slug}/{args.language}/"
                print(f"Downloading {number}/{len(components)} {component['slug']}...", flush=True)
                try:
                    translation = get_translation(client, endpoint, args.language)
                    filename = translation.filename
                    content = translation.download(convert="po" if args.convert_po else None)
                except WeblateException as error:
                    response = getattr(error.__cause__, "response", None)
                    if response is None or response.status_code != 404:
                        raise
                    print(f"Skipping {component['slug']}: {args.language} translation unavailable", file=sys.stderr)
                    continue
                parts = filename.split("/")
                if args.language not in parts or not filename.endswith(".po"):
                    raise ValueError(f"Unexpected Weblate filename: {filename}")
                relative = parts[parts.index(args.language) + 1:]
                if not relative or any(part in ("", ".", "..") or "\\" in part or ":" in part for part in relative):
                    raise ValueError(f"Invalid catalog path: {filename}")
                path = staging.joinpath(*relative)
                header = PO_HEADER.search(content)
                if not header or f'"Language: {args.language}\\n"'.encode() not in header[1]:
                    raise ValueError(f"Unexpected PO language in {filename}")
                path.parent.mkdir(parents=True, exist_ok=True)
                with path.open("xb") as output:
                    output.write(strip_export_headers(content, args.project))
                count += 1
            if not count:
                raise ValueError(f"No {args.language} PO files found in {args.project}")
            if destination.is_dir():
                destination.rmdir()
            staging.rename(destination)
        print(f"Downloaded {count} catalogs to {destination}")
    except Timeout:
        raise ValueError("Weblate timed out during download.") from None
    except (WeblateException, WLCConfigurationError) as error:
        raise ValueError(str(error)) from None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default="https://translations.documentfoundation.org/api/")
    default_project = "libo_help-master" if ROOT.name == "libreoffice-help-kk" else "libo_ui-master"
    parser.add_argument("--project", default=default_project)
    parser.add_argument("--language", default="kk")
    commands = parser.add_subparsers(dest="command", required=True)
    download = commands.add_parser("pull", help="download PO files to a review directory or update the working tree")
    destination = download.add_mutually_exclusive_group(required=True)
    destination.add_argument("--output", type=Path, help="download to a new review directory")
    destination.add_argument("--apply", action="store_true", help="update the selected tracked PO files in place")
    download.add_argument("--file", type=Path, action="append", help="repository-relative PO path; repeat as needed")
    download.add_argument("--convert-po", action="store_true", help="request Weblate-generated PO files in a review directory")
    upload = commands.add_parser("push", help="preview or upload selected PO files")
    selection = upload.add_mutually_exclusive_group(required=True)
    selection.add_argument("--base", help="select PO files changed since this Git ref")
    selection.add_argument("--commit", metavar="REV", help="upload the PO versions added or modified by this commit")
    selection.add_argument("--file", type=Path, action="append", help="repository-relative PO path; repeat as needed")
    selection.add_argument("--all", action="store_true", help="select all current PO files under translation/")
    upload.add_argument("--from", dest="start_at", type=Path, help="resume at this repository-relative PO path, inclusive")
    upload.add_argument("--apply", action="store_true", help="upload the selected files")
    args = parser.parse_args()
    try:
        if args.command == "pull" and not args.file and (
            not any(TRANSLATIONS.rglob("*.po")) or (args.output and args.project != default_project)
        ):
            initial_pull(args)
            return 0
        if args.command == "pull" and args.convert_po and args.output is None:
            raise ValueError("--convert-po requires --output. Review the generated PO before copying it into the tree.")
        commit = None
        if args.command == "push" and args.commit:
            args.commit = commit = resolve_commit(args.commit)
        paths = selected_files(args)
        if args.command == "push" and args.start_at is not None:
            if args.start_at not in paths:
                raise ValueError(f"{args.start_at}: --from must name a PO file in the selected batch")
            paths = paths[paths.index(args.start_at):]
        committed = {
            path: subprocess.check_output(
                ["git", "cat-file", "blob", f"{commit}:{path.as_posix()}"], cwd=ROOT,
            )
            for path in paths
        } if commit else {}
        catalogs = [(path, target_for(path, args, committed.get(path))) for path in paths]
        targets = [target for _, target in catalogs]
        if len(targets) != len(set(targets)):
            raise ValueError("More than one selected PO file points to the same Weblate translation")
        if args.command == "pull":
            pull(args, catalogs)
        else:
            push(args, catalogs, committed)
    except ImportError:
        print("Install wlc in the Python environment running this script", file=sys.stderr)
        return 1
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("Interrupted.", file=sys.stderr)
        return 130
    return 0


if __name__ == "__main__":
    sys.exit(main())
