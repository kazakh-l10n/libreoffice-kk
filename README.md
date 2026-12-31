# LibreOffice Kazakh translation sync

Use Python 3.10 or newer, Git, and `wlc` 3.4.1 or newer. Install the client with `python -m pip install "wlc>=3.4.1"` and check that `wlc --version` works. Store your token in your personal wlc configuration, scoped to the LibreOffice API URL. The token needs permission to download translation files and edit translations. [Weblate client configuration](https://docs.weblate.org/en/latest/wlc.html#configuration-files)

Install `wlc` in the same Python environment you use to run the wrapper. For components inside categories such as `dictionaries`, the wrapper uses the Python client to send the category-aware API path. [Weblate API category paths](https://docs.weblate.org/en/latest/api.html#components-and-categories)

```ini
[keys]
https://translations.documentfoundation.org/api/ = YOUR_TOKEN
```

## Download and review

Keep using the Weblate ZIP export and extract it as before, or download the PO files through `wlc` into a new directory with the same repository layout.

```powershell
python weblate_sync.py pull --output ../libreoffice-kk-review
```

Add `--file translation/avmedia/messages.po` to download a single catalog. Repeat `--file` to select several. Existing repositories use their PO headers to find Weblate components.

For the first Help download, run this from `libreoffice-kk` in the terminal with your Weblate token:

```bat
python weblate_sync.py --project libo_help-master pull --output ..\libreoffice-help-kk --convert-po
```

The wrapper lists project components, skips glossaries, and downloads one Kazakh PO file per component. It takes each path from Weblate's translation filename and puts the completed tree under `translation/`. The destination can already contain the wrapper and configuration. From an empty `libreoffice-help-kk` checkout with the wrapper installed, use `python weblate_sync.py pull --apply --convert-po` for the same initial download. For subsequent converted downloads, choose a fresh review directory with `--output`.

To refresh the tracked PO files directly, finish uploading any edits you want to keep in Weblate, then commit any outstanding local PO edits and run:

```powershell
python weblate_sync.py pull --apply
git diff --stat -- translation/
```

This replaces the selected catalogs with the fresh Weblate versions after all downloads succeed and leaves the changes for you to review and commit. It includes newly added messages within existing catalogs. Use `--output` if you want to compare both versions before updating the working tree.

If the original-file download times out, try Weblate's converted PO format in a review directory. Converted exports can differ in comments, flags, and formatting. [Weblate download formats](https://docs.weblate.org/en/latest/user/files.html#downloading-translations)

```powershell
python weblate_sync.py pull --file translation/avmedia/messages.po --output ../avmedia-converted --convert-po
```

Bring the fresh PO files into your translation branch and commit the unedited snapshot before reviewing it. Keep that commit hash as the baseline.

For ZIP exports, choose **Original format**. The wrapper downloads original files by default. On refresh it preserves the local `PO-Revision-Date`. The `libo_help-master` project automatically drops `POT-Creation-Date`, `X-Generator`, and `X-POOTLE-MTIME` on both initial and subsequent downloads. The UI project keeps upstream template dates. [Weblate download formats](https://docs.weblate.org/en/latest/user/files.html#downloading-translations)

The following Git command filters the diff display. The filter also applies when `push --base` selects files.

```powershell
git diff -I '^"PO-Revision-Date:' -I '^"X-Generator:' -I '^"X-POOTLE-MTIME:' -- translation
```

## Preview and upload

For the current reviewed import, `2e36075` is the original snapshot. In later rounds, use the commit hash for the fresh export. The preview includes committed and uncommitted changes to tracked PO files since the baseline.

```powershell
python weblate_sync.py push --base 2e36075
python weblate_sync.py push --file translation/avmedia/messages.po
python weblate_sync.py push --file translation/avmedia/messages.po --apply
```

Once the single-file upload looks right in Weblate, run the batch with `push --base 2e36075 --apply`. The wrapper sends each selected PO file in full, and Weblate imports matching translations. It can overwrite newer Weblate translations in those files, so work from a fresh export and coordinate edits during review. The upload keeps approved translations and processes fuzzy entries as needing edit. A batch stops at the first failed client command, and earlier successful uploads remain applied. [Weblate upload behavior](https://docs.weblate.org/en/latest/user/files.html#uploading-translations)

Use `--commit` to select the PO files added or modified by a single commit. The wrapper reads the Weblate destinations and uploads the file contents from that commit. For a merge commit, selection uses its first parent.

```bat
python weblate_sync.py push --commit HEAD
python weblate_sync.py push --commit HEAD --apply
```

To include every current PO file under `translation/`, use `push --all` to preview, then `push --all --apply` to upload. This includes catalogs with no local edits and any new PO files in the working tree.

To resume an interrupted batch, pass the same selection and add `--from` with the first file to send. The named file is included. If the server returned a gateway error, check whether Weblate saved that file before choosing where to resume.

```powershell
python weblate_sync.py push --all --from translation/sc/messages.po --apply
```
