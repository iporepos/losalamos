# SPDX-License-Identifier: GPL-3.0-or-later
#
# Copyright (C) 2025 The Project Authors
# See pyproject.toml for authors/maintainers.
# See LICENSE for license details.
"""
Terminal document manager for a single project.

Accepts a project folder path and presents the document home page for that
project directly. Project and branch navigation is handled by the higher-level
:mod:`losalamos.tools.manage_vault` tool.

**Shell usage**

.. code-block:: bash

    python -m losalamos.tools.manage_documents path/to/project/folder

**Navigation**

- Project page: a number opens that document / ``A`` add / ``P`` back /
  ``Q`` quit.
- Document page: ``E`` edit / ``B`` build / ``V`` view PDF / ``C`` clean /
  ``R`` reset / ``D`` delete / ``P`` back / ``Q`` quit.
- Confirmation: ``ENTER`` or ``y`` to confirm, ``c`` to cancel, ``q`` to quit.

**Skipping files in the source zip**

Building a document also zips its source folder next to the PDF. Heavy
content kept inside that folder (cached data, raw figure inputs) can be
left out with a ``zipskip`` file at the document folder root, named
``zipskip.toml``, ``.yaml``, ``.yml`` or ``.json`` (first found wins).
TeX templates ship a ``zipskip.toml`` with commented examples, so new
documents start with one that skips nothing:

- ``folders`` (*list*, optional) — folders to drop, with everything beneath.
- ``files`` (*list*, optional) — files to drop.

Entries are glob patterns relative to the document folder; absolute paths
are accepted, but those outside the folder are ignored. A ``folders`` entry
only matches folders and a ``files`` entry only files. The ``zipskip`` file
itself stays in the zip.

.. tab-set::

    .. tab-item:: TOML

        .. code-block:: toml

            folders = ["data/cache", "figures/*/raw"]
            files   = ["**/*.parquet"]

    .. tab-item:: YAML

        .. code-block:: yaml

            folders:
              - data/cache
              - figures/*/raw
            files:
              - "**/*.parquet"

    .. tab-item:: JSON

        .. code-block:: json

            {
              "folders": ["data/cache", "figures/*/raw"],
              "files":   ["**/*.parquet"]
            }

**Extra files in new documents**

Files that are not part of the TeX template, such as agent instructions
(``CLAUDE.md``, ``.claude/``), can be copied into every new document from
folders listed under ``templates.documents.extras`` in the project sources
config. The ``all`` folder is copied first, then the one named after the
document type, on top of the TeX tree; hidden files are included. Resetting
a document copies them again. A ``zipskip.toml`` kept in an extras folder
replaces the shipped one, which sets a default skip list for new documents.

.. tab-set::

    .. tab-item:: TOML

        .. code-block:: toml

            [templates.documents.extras]
            all      = "C:/vault/doc_extras/common"
            preprint = "C:/vault/doc_extras/preprint"

    .. tab-item:: YAML

        .. code-block:: yaml

            templates:
              documents:
                extras:
                  all:      C:/vault/doc_extras/common
                  preprint: C:/vault/doc_extras/preprint

    .. tab-item:: JSON

        .. code-block:: json

            {
              "templates": {
                "documents": {
                  "extras": {
                    "all":      "C:/vault/doc_extras/common",
                    "preprint": "C:/vault/doc_extras/preprint"
                  }
                }
              }
            }

"""

# IMPORTS
# ***********************************************************************

# Native imports
# =======================================================================
import re
import os
import shutil
import argparse
import platform
import subprocess
import webbrowser
from pathlib import Path

# Project-level imports
# =======================================================================
import losalamos
from losalamos.notes import NoteBasic
from losalamos.project import _load_config
from losalamos.documents import LatexCompileError, DOCUMENT_TYPES, DocumentTeX
from losalamos.tools.core import *


# CONSTANTS
# ***********************************************************************

# Document asset types handled by this tool (uppercase)
_ASSET_TYPES = ["INVOICE", "RECEIPT", "PROPOSAL", "REPORT", "PREPRINT"]

# Project-relative subfolder for each asset type (TeX source)
_SUBFOLDER = {
    "INVOICE": "inputs/documents",
    "RECEIPT": "inputs/documents",
    "PROPOSAL": "inputs/documents",
    "REPORT": "inputs/documents",
    "PREPRINT": "inputs/documents",
}

# Project-relative subfolder where each asset type's PDF and sidecar note live
_PDF_SUBFOLDER = {
    "INVOICE": "admin/invoices",
    "RECEIPT": "admin/invoices",
    "PROPOSAL": "admin/proposals",
    "REPORT": "outputs",
    "PREPRINT": "outputs",
}

# Add-method names on Project, keyed by asset type
_ADD_METHOD = {
    "INVOICE": "add_invoice",
    "RECEIPT": "add_receipt",
    "PROPOSAL": "add_proposal",
    "REPORT": "add_report",
    "PREPRINT": "add_preprint",
}

# Build-method names on Project, keyed by asset type
_BUILD_METHOD = {
    "INVOICE": "build_invoice",
    "RECEIPT": "build_receipt",
    "PROPOSAL": "build_proposal",
    "REPORT": "build_report",
    "PREPRINT": "build_preprint",
}

# Source line of a latexmk fdb file: "file" mtime size md5 "rule"
_FDB_SOURCE = re.compile(r'^\s+"([^"]+)"\s+\S+\s+\d+\s+\S+\s+"([^"]*)"\s*$')


# EXCEPTIONS
# ***********************************************************************


class _Quit(Exception):
    """Raised when the user chooses to exit the tool."""

    pass


# FUNCTIONS
# ***********************************************************************


def get_arguments():
    """
    Parse command-line arguments.

    :returns: Parsed argument namespace with a ``source`` attribute.
    """
    parser = argparse.ArgumentParser(
        description="Terminal document manager for a single project.",
    )
    parser.add_argument(
        "source",
        help="Path to the project folder.",
    )
    return parser.parse_args()


def _load_projects(branch_path: Path, branch: str) -> list[dict]:
    """
    Scan *branch_path* and return project info dicts sorted by name.

    :param branch_path: Directory containing sibling project folders.
    :param branch: Branch name prefix, e.g. ``"Research"`` or ``"C"``.
    :returns: List of dicts with keys ``name``, ``path``, ``title``,
        ``alias`` (empty string when the project has none).
    :rtype: list[dict]
    """
    projects = []
    if not branch_path.exists():
        return projects
    for item in sorted(branch_path.iterdir()):
        if not item.is_dir():
            continue
        if not item.name.lower().startswith(branch.lower()):
            continue
        tail = item.name[len(branch) :]
        digits = re.sub(r"^\D*", "", tail)
        if digits:
            fields = _read_project_fields(project_path=item, name=item.name)
            projects.append({"name": item.name, "path": item, **fields})
    return projects


def _read_project_fields(project_path: Path, name: str) -> dict:
    """
    Read title and alias from a project's main note without loading the full project.

    :returns: Dict with ``title`` (``"—"`` when missing) and ``alias``
        (empty string when missing).
    """
    note_file = project_path / f"{name}.md"
    meta = NoteBasic.parse_metadata(note_file=note_file) if note_file.is_file() else {}
    meta = meta or {}
    title = str(meta.get("title") or "").strip("\"'").strip()
    alias = str(meta.get("alias") or "").strip("\"'").strip()
    return {"title": title or "—", "alias": alias}


def _read_project_title(project_path: Path, name: str) -> str:
    """Read the title from a project's main note without loading the full project."""
    return _read_project_fields(project_path=project_path, name=name)["title"]


def _print_projects(projects: list[dict]) -> None:
    """
    Print a numbered project list.

    The alias column is sized to the longest alias (capped at 12) and
    dropped when no project has one; the title takes the rest of an
    80-column line.
    """
    w = min(max((len(p.get("alias", "")) for p in projects), default=0), 12)
    title_max = 60 - (w + 2 if w else 0)
    print()
    for i, p in enumerate(projects):
        idx = f"[{i + 1:2d}]"
        alias = f"{p.get('alias', '')[:w]:<{w}}  " if w else ""
        title = p["title"]
        if len(title) > title_max:
            title = title[: title_max - 3] + "..."
        print(f"  {idx}  {p['name']:<10}  {alias}{title}")
    print()


def _print_documents(doc_df) -> None:
    """Print a numbered document list with name and relative folder path."""
    if doc_df.empty:
        print(get_message("No documents found."))
        print()
        return
    for i, row in doc_df.iterrows():
        idx = f"[{i + 1:2d}]"
        asset_type = str(row["asset_type"]).upper()
        subfolder = _SUBFOLDER.get(asset_type, "?")
        rel_path = f"{subfolder}/{row['name']}"
        print(f"  {idx}  {row['asset_id']:<6}  {row['name']:<32}  {rel_path}")
    print()


def _active_documents(doc_df, folder_root: Path, folder_remote_documents=None):
    """
    Filter *doc_df* to rows whose document folder still exists on disk.

    Tombstone asset notes (folder deleted, note kept for numbering) are
    excluded so they never appear in the UI. Checks both the local project
    root and, when provided, the remote documents folder.

    :param doc_df: DataFrame from :meth:`~losalamos.Project.get_assets`.
    :param folder_root: Project root path.
    :param folder_remote_documents: Optional remote documents root path.
    :returns: Filtered and re-indexed DataFrame.
    """

    def _exists(row):
        subfolder = _SUBFOLDER.get(str(row["asset_type"]).upper(), "")
        name = str(row["name"])
        if (Path(folder_root) / subfolder / name).is_dir():
            return True
        if folder_remote_documents is not None:
            if (Path(folder_remote_documents) / subfolder / name).is_dir():
                return True
        return False

    return doc_df[doc_df.apply(_exists, axis=1)].reset_index(drop=True)


def _print_project_info(pj) -> None:
    """Print a compact metadata summary for the project."""

    def _get(key):
        val = pj.get_attribute(entry_key=key, clean_cref=True)
        return "" if val == f"[{key.upper()}]" else val

    fields = [
        ("Status", _get("status")),
        ("Alias", _get("alias")),
        ("Contractor", _get("contractor")),
        ("Client", _get("client")),
        ("Service", _get("service_id")),
        ("Revenue", _get("revenue_expected")),
        ("Start", _get("date_start")),
        ("End", _get("date_end")),
    ]
    for label, value in fields:
        if value:
            print(f"  {label:<12}: {value}")
    print()


def _list_pdfs(pj, row: dict) -> list[Path]:
    """List compiled PDF versions of a document, sorted so the latest is last."""
    asset_type = str(row["asset_type"]).upper()
    pdf_subfolder = _PDF_SUBFOLDER.get(asset_type, "inputs/documents")
    pdf_dir = Path(pj.folder_root) / pdf_subfolder
    return sorted(pdf_dir.glob(f"{row['name']}_V*.pdf"), key=lambda p: p.name)


def _tracked_sources(doc_folder: Path) -> list[Path] | None:
    """
    List the build inputs latexmk recorded in ``main.fdb_latexmk``.

    Keeps the source lines no rule generated (rule field ``""``), e.g.
    ``.tex`` files, figures and ``.bib`` files, that live inside
    *doc_folder*; TeX system files are left out.

    :returns: Existing input files, or ``None`` when there is no record
        (never built, or cleaned).
    """
    fdb = doc_folder / "main.fdb_latexmk"
    if not fdb.is_file():
        return None
    root = doc_folder.resolve()
    sources = set()
    for line in fdb.read_text(encoding="utf-8", errors="replace").splitlines():
        m = _FDB_SOURCE.match(line)
        if m is None or m.group(2):
            continue
        path = (doc_folder / m.group(1)).resolve()
        if path.is_file() and path.is_relative_to(root):
            sources.add(path)
    return sorted(sources)


def _source_is_newer(doc_folder: Path, pdf: Path) -> bool:
    """
    Check if any source file was modified after *pdf* was compiled.

    The compiled PDF keeps its compile-time mtime (copied with
    :func:`shutil.copy2`), so it is comparable to the source files.
    Only the inputs latexmk tracks count (see :func:`_tracked_sources`),
    so notes and other files LaTeX never reads do not trigger it. Without
    a record, every file counts except the build state
    (:attr:`~losalamos.documents.DocumentTeX.BUILD_SUFFIXES`) and the
    in-folder ``main.pdf``.
    """
    pdf_mtime = pdf.stat().st_mtime
    tracked = _tracked_sources(doc_folder=doc_folder)
    candidates = tracked if tracked is not None else doc_folder.rglob("*")
    for f in candidates:
        if not f.is_file() or f.name.lower().endswith(DocumentTeX.BUILD_SUFFIXES):
            continue
        if f.parent == doc_folder and f.name == "main.pdf":
            continue
        if f.stat().st_mtime > pdf_mtime:
            return True
    return False


def _print_document_info(pj, row: dict) -> None:
    """Print source folder and latest PDF status for a document."""
    try:
        doc_folder = pj._locate_document_source(name=row["name"])
    except FileNotFoundError:
        doc_folder = None
    pdfs = _list_pdfs(pj=pj, row=row)

    source = str(doc_folder) if doc_folder is not None else "not found"
    print(f"  {'Source':<12}: {source}")
    if pdfs:
        print(f"  {'PDF':<12}: {pdfs[-1].name}  (latest of {len(pdfs)})")
        if doc_folder is not None and _source_is_newer(
            doc_folder=doc_folder, pdf=pdfs[-1]
        ):
            print(get_warning("Source modified after latest PDF — rebuild?"))
    else:
        print(f"  {'PDF':<12}: none — build first")
    print()


def _confirm(prompt: str = "Confirm?") -> bool:
    """
    Ask for a yes/cancel/quit confirmation.

    :returns: ``True`` when confirmed, ``False`` when cancelled.
    :raises _Quit: When the user enters ``q``.
    """
    answer = input(f"  {prompt}  [ENTER=confirm / c=cancel / q=quit]: ").strip().lower()
    if answer == "q":
        raise _Quit()
    return answer in ("", "y")


def _open_in_explorer(path: Path) -> None:
    """Open *path* in the OS file explorer."""
    system = platform.system()
    if system == "Windows":
        os.startfile(str(path))
    elif system == "Darwin":
        subprocess.run(["open", str(path)], check=False)
    else:
        subprocess.run(["xdg-open", str(path)], check=False)


def _action_add(pj) -> None:
    """
    Interactive add-document flow.

    Invoice and receipt are deliberately not offered here — they are only
    ever created as a pair, triggered by an inflow transfer in the budget
    manager (see :mod:`losalamos.tools.manage_budget`).
    """
    heading_subsection("Add document")
    print("  [P] Proposal   [T] Report   [X] Preprint")
    print()
    choice = input("  Select type  [P/T/X / ENTER=cancel / q=quit]: ").strip().lower()

    if choice == "q":
        raise _Quit()
    if choice == "":
        return

    type_map = {
        "p": "PROPOSAL",
        "t": "REPORT",
        "x": "PREPRINT",
    }
    if choice not in type_map:
        print(get_warning("Invalid choice."))
        return

    asset_type = type_map[choice]

    print()
    print(get_message(f"Action  : add {asset_type}"))
    print()

    if not _confirm():
        print(get_message("Cancelled."))
        return

    method = getattr(pj, _ADD_METHOD[asset_type])
    method()
    print(get_message(f"{asset_type} created."))


def _action_edit(pj, row: dict) -> None:
    """Interactive edit-document flow: open the TeX folder in the file explorer."""
    heading_subsection("Edit document")
    name = row["name"]
    try:
        doc_folder = pj._locate_document_source(name=name)
    except FileNotFoundError:
        print(get_warning(f"Folder not found for '{name}'"))
        return

    print()
    print(get_message(f"Opening : {doc_folder}"))
    _open_in_explorer(path=doc_folder)
    input("\n  Press ENTER when done editing... ")


def _pick_pdf_version(candidates: list) -> "Path | None":
    """
    Prompt the user to select a PDF version from *candidates*.

    *candidates* must be sorted alphabetically (ascending) so the last entry
    is the latest version. ENTER selects the latest.

    :param candidates: Sorted list of PDF :class:`~pathlib.Path` objects.
    :returns: Selected path, or ``None`` to cancel.
    :raises _Quit: When the user enters ``q``.
    """
    print()
    for i, p in enumerate(candidates):
        tag = "  ← latest" if i == len(candidates) - 1 else ""
        print(f"  [{i + 1:2d}]  {p.name}{tag}")
    print()

    while True:
        choice = input(
            f"  Select version  [1-{len(candidates)} / ENTER=latest / q=quit]: "
        ).strip()
        if choice.lower() == "q":
            raise _Quit()
        if choice == "":
            return candidates[-1]
        try:
            idx = int(choice) - 1
            if 0 <= idx < len(candidates):
                return candidates[idx]
            print(f"  Out of range (1–{len(candidates)}). Try again.\n")
        except ValueError:
            print("  Enter a number.\n")


def _action_view(pj, row: dict) -> None:
    """Interactive view-PDF flow: list all compiled versions and open the selected one."""
    heading_subsection("View PDF")
    name = row["name"]
    candidates = _list_pdfs(pj=pj, row=row)

    if not candidates:
        print()
        print(get_warning(f"No PDF found for '{name}'. Build it first."))
        print()
        return

    pdf = _pick_pdf_version(candidates=candidates)
    if pdf is None:
        return
    print()
    print(get_message(f"Opening : {pdf.name}"))
    webbrowser.open(pdf.as_uri())


def _action_build(pj, row: dict) -> None:
    """Interactive build-document flow: compile to PDF."""
    heading_subsection("Build document")
    asset_type = str(row["asset_type"]).upper()
    file_id = row["asset_id"]

    print()
    print(get_message(f"Action  : build {asset_type}  {file_id}"))
    print()

    if not _confirm():
        print(get_message("Cancelled."))
        return

    method = getattr(pj, _BUILD_METHOD[asset_type])
    try:
        pdf, zip_path = method(file_id=file_id)
    except LatexCompileError as exc:
        print()
        print(get_warning(f"Compile failed (exit {exc.returncode}): {exc}"))
        if exc.log_path and exc.log_path.exists():
            print(get_message(f"Log     : {exc.log_path}"))
        print()
        return
    print(get_message(f"PDF     : {pdf}"))
    print(get_message(f"Source  : {zip_path}"))


def _action_delete(pj, row: dict) -> bool:
    """
    Interactive delete-document flow.

    Removes the document TeX folder and any compiled PDFs. The sidecar
    asset note is kept as a tombstone so the asset ID is never reused.

    :returns: ``True`` when the document was deleted.
    """
    heading_subsection("Delete document")
    name = row["name"]
    try:
        doc_folder = pj._locate_document_source(name=name)
    except FileNotFoundError:
        print(get_warning(f"Folder not found for '{name}'"))
        return False

    pdfs = _list_pdfs(pj=pj, row=row)

    print()
    print(get_message(f"Delete  : {doc_folder}"))
    for pdf in pdfs:
        print(get_message(f"Delete  : {pdf.name}"))
    print(get_message("Keep    : sidecar note (legacy for ID numbering)"))
    print()

    if not _confirm(prompt="Confirm delete? This cannot be undone."):
        print(get_message("Cancelled."))
        return False

    try:
        shutil.rmtree(str(doc_folder))
    except OSError as exc:
        print()
        print(get_warning(f"Could not delete folder: {exc.strerror}"))
        print(
            get_warning(
                "Close any file explorer windows or PDF viewers inside that folder and try again."
            )
        )
        return False
    for pdf in pdfs:
        pdf.unlink()

    print(get_message(f"Deleted : {name}"))
    return True


def _action_reset(pj, row: dict) -> None:
    """
    Interactive reset-document flow: erase the TeX folder and recreate from template.

    Applies the same standard overlays and extra folders used at creation
    time. All manual edits inside the document folder are permanently lost,
    extras included.
    """
    heading_subsection("Reset document")
    name = row["name"]
    asset_type = str(row["asset_type"]).upper()

    try:
        doc_folder = pj._locate_document_source(name=name)
    except FileNotFoundError:
        print(get_warning(f"Folder not found for '{name}'"))
        return

    print()
    print(
        get_warning(
            f"ALL EDITS in '{name}' will be permanently erased and recreated from template."
        )
    )
    print()

    if not _confirm(prompt="First confirmation — reset document?"):
        print(get_message("Cancelled."))
        return

    if not _confirm(prompt="Second confirmation — all edits will be lost. Proceed?"):
        print(get_message("Cancelled."))
        return

    subfolder = doc_folder.parent
    # sources.toml ships "" rather than an absent key for each
    # templates.documents.* entry -- normalize to None (Document.new() also
    # guards against "", but it should never reach it as "configured" here).
    template_overlay = (
        pj.sources.get("templates", {})
        .get("documents", {})
        .get(asset_type.lower(), None)
        or None
    )

    try:
        shutil.rmtree(str(doc_folder))
    except OSError as exc:
        print()
        print(get_warning(f"Could not delete folder: {exc.strerror}"))
        print(
            get_warning(
                "Close any file explorer windows or PDF viewers inside that folder and try again."
            )
        )
        return

    pj.add_document(
        document_type=asset_type.lower(),
        name=name,
        template_overlay=template_overlay,
        files_overlay=pj._standard_files_overlay(),
        subfolder=str(subfolder),
        condensed=False,
        compile_pdf=False,
    )
    pj._patch_project_tex(
        doc_folder=doc_folder,
        file_id=row["asset_id"],
        asset_type=asset_type,
    )
    if asset_type in ("INVOICE", "RECEIPT", "PROPOSAL", "PREPRINT"):
        pj._patch_metadata_tex(
            doc_folder=doc_folder,
            file_id=row["asset_id"],
            asset_type=asset_type,
        )
    pj._apply_document_extras(doc_folder=doc_folder, asset_type=asset_type)
    print(get_message(f"Reset   : {name}"))


def _action_clean(pj, row: dict) -> None:
    """
    Interactive clean-document flow: remove latexmk auxiliary files.

    Builds keep this state to stay incremental, so cleaning forces the
    next build to run from scratch.
    """
    heading_subsection("Clean document")
    name = row["name"]
    asset_type = str(row["asset_type"]).upper()

    try:
        doc_folder = pj._locate_document_source(name=name)
    except FileNotFoundError:
        print(get_warning(f"Folder not found for '{name}'"))
        return

    main_tex = doc_folder / "main.tex"
    if not main_tex.is_file():
        print(get_warning(f"main.tex not found in '{doc_folder}'"))
        return

    print()
    print(get_message(f"Action  : clean {asset_type}  {name}"))
    print()

    if not _confirm():
        print(get_message("Cancelled."))
        return

    klass = DOCUMENT_TYPES.get(asset_type.lower())
    if klass is None:
        print(get_warning(f"Unknown document type: '{asset_type}'"))
        return

    doc = klass(name=name)
    doc.load_data(file_data=main_tex)
    doc.clean()
    pdf = main_tex.with_suffix(".pdf")
    if pdf.exists():
        pdf.unlink()
    print(get_message("Auxiliary files removed."))


def _document_home(pj, row: dict) -> str:
    """
    Document page loop: document-level actions on a single document.

    :param pj: Loaded project.
    :param row: Document row dict from :meth:`~losalamos.Project.get_assets`.
    :returns: ``"quit"`` to exit the tool or ``"back"`` to return to the
        project page (also returned after a successful delete).
    """
    asset_type = str(row["asset_type"]).upper()
    while True:
        heading_subsection(f"{row['asset_id']}  —  {row['name']}  ({asset_type})")
        _print_document_info(pj=pj, row=row)

        print("  [E] Edit    [B] Build    [V] View PDF    [C] Clean")
        print("  [R] Reset   [D] Delete   [P] Back        [Q] Quit")
        print()

        choice = input("  Select: ").strip().lower()
        print()

        if choice == "q":
            return "quit"
        if choice == "p":
            return "back"
        if choice == "e":
            _action_edit(pj=pj, row=row)
        elif choice == "b":
            _action_build(pj=pj, row=row)
        elif choice == "v":
            _action_view(pj=pj, row=row)
        elif choice == "c":
            _action_clean(pj=pj, row=row)
        elif choice == "r":
            _action_reset(pj=pj, row=row)
        elif choice == "d":
            if _action_delete(pj=pj, row=row):
                return "back"
        else:
            print("  Enter E, B, V, C, R, D, P, or Q.\n")


def _home(pj, project_info: dict) -> str:
    """
    Project page loop: lists documents and handles project-level actions.

    Entering a document number opens its document page. Reloads the project
    on each iteration so the document list is always current after an add,
    build, or delete.

    :returns: ``"quit"`` to exit the tool or ``"projects"`` to return to the list.
    """
    while True:
        pj.update()
        all_df = pj.get_assets()
        doc_df = _active_documents(
            doc_df=all_df[
                all_df["asset_type"].str.upper().isin(_ASSET_TYPES)
            ].reset_index(drop=True),
            folder_root=pj.folder_root,
            folder_remote_documents=pj.folder_remote_documents,
        )

        heading_subsection(f"{project_info['name']}  —  {project_info['title']}")
        _print_project_info(pj=pj)
        _print_documents(doc_df)

        n = len(doc_df)
        range_hint = f"1-{n} / " if n else ""
        print("  [A] Add document    [P] Back    [Q] Quit")
        print()

        choice = input(f"  Select  [{range_hint}A / P / Q]: ").strip().lower()
        print()

        if choice == "q":
            return "quit"
        if choice == "p":
            return "projects"
        if choice == "a":
            _action_add(pj=pj)
            continue

        # Numeric choice -> document page
        # --------------------------------------------------
        try:
            idx = int(choice) - 1
        except ValueError:
            print("  Enter a number, A, P, or Q.\n")
            continue
        if not 0 <= idx < n:
            print(f"  Out of range (1–{n}). Try again.\n")
            continue
        result = _document_home(pj=pj, row=doc_df.iloc[idx].to_dict())
        if result == "quit":
            return "quit"


def run(project_folder: str, vault: str = None) -> None:
    """
    Open the document manager home page for a single project.

    Can be called directly (e.g. from :mod:`losalamos.tools.manage_vault`)
    or via :func:`main` when invoked from the command line.

    :param project_folder: Path to the project root folder.
    :type project_folder: str
    :param vault: Optional path to the vault root, passed to
        :func:`losalamos.load_project` for branch detection.
    :type vault: str or None
    """
    heading_section("DOCUMENT MANAGER")

    project_path = Path(project_folder)
    pj = losalamos.load_project(
        project_folder=str(project_path),
        vault=vault,
    )
    project_info = {
        "name": project_path.name,
        "title": _read_project_title(project_path=project_path, name=project_path.name),
    }

    try:
        _home(pj=pj, project_info=project_info)
    except _Quit:
        pass

    print("\n  Goodbye.\n")


def main() -> None:
    args = get_arguments()
    run(project_folder=args.source)


# SCRIPT
# ***********************************************************************
if __name__ == "__main__":
    main()
