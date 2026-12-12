# SPDX-License-Identifier: GPL-3.0-or-later
#
# Copyright (C) 2025 The Project Authors
# See pyproject.toml for authors/maintainers.
# See LICENSE for license details.
"""
Terminal figure manager for a single project.

Accepts a project folder path and presents the figure home page for that
project directly. Project and branch navigation is handled by the
higher-level :mod:`losalamos.tools.manage_vault` tool.

A figure is an SVG file with a JSON sidecar of the same stem, both living
under ``inputs/figures`` or any of its subfolders. Adding a figure copies a
drawing template and writes its sidecar; building a figure exports every
output described in the sidecar next to the SVG.

**Shell usage**

.. code-block:: bash

    python -m losalamos.tools.manage_figures path/to/project/folder

**Navigation**

- Project page: a number opens that figure / ``A`` add / ``B`` build all /
  ``P`` back / ``Q`` quit.
- Figure page: ``B`` build / ``E`` edit SVG / ``V`` view outputs folder /
  ``P`` back / ``Q`` quit.

**Sources config keys**

By default new figures start from the built-in ``chennai`` template and
the built-in drawings library. The optional ``templates.figures`` table of
the project sources config overrides both. It is not shipped in the
sources template, so add it by hand when needed:

- ``default`` (*str*, optional) — template name used when none is picked.
- ``folder`` (*str*, optional) — user library of ``_{name}.svg`` templates
  (each optionally paired with a ``_{name}.json`` sidecar seed). Shadows
  built-in templates of the same name.

.. tab-set::

    .. tab-item:: TOML

        .. code-block:: toml

            [templates.figures]
            default = "wien"
            folder  = "C:/vault/drawings"

    .. tab-item:: YAML

        .. code-block:: yaml

            templates:
              figures:
                default: wien
                folder:  C:/vault/drawings

    .. tab-item:: JSON

        .. code-block:: json

            {
              "templates": {
                "figures": {
                  "default": "wien",
                  "folder":  "C:/vault/drawings"
                }
              }
            }

"""

# IMPORTS
# ***********************************************************************

# Native imports
# =======================================================================
import json
import argparse
import subprocess
from pathlib import Path

# Project-level imports
# =======================================================================
import losalamos
from losalamos.figures import FigureSVG
from losalamos.tools.core import *
from losalamos.tools.manage_documents import _read_project_title, _open_in_explorer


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
        description="Terminal figure manager for a single project.",
    )
    parser.add_argument(
        "source",
        help="Path to the project folder.",
    )
    return parser.parse_args()


def _print_figures(figures_df) -> None:
    """Print the numbered figure list."""
    if figures_df.empty:
        print(get_message("No figures found — use [A] to add one."))
        print()
        return
    for i, row in enumerate(figures_df.itertuples()):
        n = row.outputs
        outputs = f"{n} output{'s' if n != 1 else ''}"
        print(
            f"  [{i + 1:2d}]  {row.name:<28}  {str(row.template):<12}  "
            f"{row.crop_id:<10}  {outputs}"
        )
    print()


def _pick_template(pj) -> str | None:
    """
    Interactive drawing template picker.

    :returns: Template name, or ``None`` when cancelled.
    :raises _Quit: When the user enters ``q``.
    """
    templates = sorted(pj.get_figure_templates())
    default = pj.get_figure_template_default()

    heading_subsection("Templates")
    for i, name in enumerate(templates):
        mark = "  (default)" if name == default else ""
        print(f"  [{i + 1:2d}]  {name}{mark}")
    print()

    while True:
        choice = input(
            f"  Select template  [1-{len(templates)} / ENTER=default / c=cancel / q=quit]: "
        ).strip()
        if choice.lower() == "q":
            raise _Quit()
        if choice.lower() == "c":
            return None
        if not choice:
            return default
        try:
            idx = int(choice) - 1
            if 0 <= idx < len(templates):
                return templates[idx]
            print(f"  Out of range (1–{len(templates)}). Try again.\n")
        except ValueError:
            print("  Enter a number, ENTER, c, or q.\n")


def _pick_frame(frames: list[str]) -> str | None:
    """
    Interactive frame (crop area) picker.

    :param frames: Rectangle ids from the template's ``frames`` layer.
    :returns: Selected frame id, or ``None`` for the full page.
    :raises _Quit: When the user enters ``q``.
    """
    if not frames:
        print(get_message("Template has no frames — the full page is exported."))
        return None

    heading_subsection("Frames")
    print("  " + "    ".join(frames))
    print()

    while True:
        choice = input("  Select frame  [id / ENTER=full page / q=quit]: ").strip()
        if choice.lower() == "q":
            raise _Quit()
        if not choice:
            return None
        if choice in frames:
            return choice
        print(f"  Unknown frame '{choice}'. Try again.\n")


def _ask_name() -> str | None:
    """
    Ask for the new figure name; a subfolder prefix is allowed.

    :returns: Figure name, or ``None`` when cancelled.
    :raises _Quit: When the user enters ``q``.
    """
    name = input(
        "  Figure name (e.g. fig_site_map or maps/fig_site_map)  [ENTER=cancel / q=quit]: "
    ).strip()
    if name.lower() == "q":
        raise _Quit()
    return name or None


def _action_add(pj) -> None:
    """Interactive add-figure flow: template, frame, then name."""
    try:
        template = _pick_template(pj=pj)
        if template is None:
            return

        # frames are read from the template itself
        fig_template = FigureSVG(name=template)
        fig_template.load_data(file_data=pj.get_figure_templates()[template])
        frame = _pick_frame(frames=fig_template.get_frames())

        name = _ask_name()
        if name is None:
            return

        fig = pj.add_figure(name=name, template=template, frame=frame)
    except (ValueError, FileExistsError, NotADirectoryError) as exc:
        print()
        print(get_warning(str(exc)))
        return

    print(get_message(f"Figure  : {fig.file_data}"))
    print(get_message(f"Sidecar : {fig.get_params_file()}"))


def _expected_outputs(row: dict) -> list[Path]:
    """List the output files a build of *row* would produce, from its sidecar."""
    file_svg = Path(row["file"])
    try:
        with open(file_svg.with_suffix(".json"), "r", encoding="utf-8") as f:
            params = json.load(f)
        variants = FigureSVG.resolve_variants(params=params)
    except (OSError, ValueError, KeyError):
        return []
    return [
        FigureSVG.get_output_file(file_svg=file_svg, variant=v) for v in variants
    ]


def _print_figure_info(row: dict) -> None:
    """
    Print the figure source, template, frame, and output status.

    An output is flagged ``stale`` when the SVG or its sidecar was modified
    after it was exported.
    """
    file_svg = Path(row["file"])
    file_params = file_svg.with_suffix(".json")
    source_mtime = max(file_svg.stat().st_mtime, file_params.stat().st_mtime)

    print(f"  {'SVG':<12}: {file_svg}")
    print(f"  {'Template':<12}: {row['template']}")
    print(f"  {'Frame':<12}: {row['crop_id']}")
    print(f"  {'Outputs':<12}:")
    for out in _expected_outputs(row=row):
        if not out.is_file():
            state = "missing"
        elif out.stat().st_mtime < source_mtime:
            state = "stale"
        else:
            state = "ok"
        print(f"    {out.name:<40}  {state}")
    print()


def _build_figures(pj, names: list[str]) -> None:
    """Build each figure in *names*; one failing figure does not stop the batch."""
    for name in names:
        print(get_message(f"Building : {name}"))
        try:
            outputs = pj.build_figure(name=name)
        except (
            ValueError,
            FileNotFoundError,
            subprocess.CalledProcessError,
        ) as exc:
            print(get_warning(str(exc)))
            continue
        for file_output in outputs:
            print(get_message(f"  -> {Path(file_output).name}"))


def _action_build_all(pj, figures_df) -> None:
    """Interactive build-all flow, after a confirmation."""
    if figures_df.empty:
        print(get_message("No figures to build."))
        return

    n = len(figures_df)
    answer = (
        input(f"  Build all {n} figures?  [ENTER=confirm / c=cancel / q=quit]: ")
        .strip()
        .lower()
    )
    if answer == "q":
        raise _Quit()
    if answer not in ("", "y"):
        print(get_message("Cancelled."))
        return
    _build_figures(pj=pj, names=list(figures_df["name"]))


def _action_edit(row: dict) -> None:
    """Open the figure SVG in the system default application."""
    print(get_message(f"Opening : {row['file']}"))
    _open_in_explorer(path=Path(row["file"]))


def _action_view(row: dict) -> None:
    """Open the folder holding the figure SVG and its outputs."""
    folder = Path(row["file"]).parent
    print(get_message(f"Opening : {folder}"))
    _open_in_explorer(path=folder)


def _figure_home(pj, row: dict) -> str:
    """
    Figure page loop: figure-level actions on a single figure.

    :param pj: Loaded project.
    :param row: Figure row dict from :meth:`~losalamos.Project.get_figures`.
    :returns: ``"quit"`` to exit the tool or ``"back"`` to return to the
        project page.
    """
    while True:
        heading_subsection(f"Figure — {row['name']}")
        _print_figure_info(row=row)

        print("  [B] Build    [E] Edit SVG    [V] View outputs    [P] Back    [Q] Quit")
        print()

        choice = input("  Select: ").strip().lower()
        print()

        if choice == "q":
            return "quit"
        if choice == "p":
            return "back"
        if choice == "b":
            _build_figures(pj=pj, names=[row["name"]])
        elif choice == "e":
            _action_edit(row=row)
        elif choice == "v":
            _action_view(row=row)
        else:
            print("  Enter B, E, V, P, or Q.\n")


def _home(pj, project_info: dict) -> str:
    """
    Project page loop: lists figures and handles project-level actions.

    Entering a figure number opens its figure page. Rescans the figures
    folder on each iteration so the list is always current after an add.

    :returns: ``"quit"`` to exit the tool or ``"projects"`` to return to the
        caller (the vault manager's manager picker, or the project list).
    """
    while True:
        figures_df = pj.get_figures()

        heading_subsection(
            f"Figures — {project_info['name']}  —  {project_info['title']}"
        )
        _print_figures(figures_df=figures_df)

        n = len(figures_df)
        range_hint = f"1-{n} / " if n else ""
        print("  [A] Add figure    [B] Build all    [P] Back    [Q] Quit")
        print()

        choice = input(f"  Select  [{range_hint}A / B / P / Q]: ").strip().lower()
        print()

        if choice == "q":
            return "quit"
        if choice == "p":
            return "projects"
        if choice == "a":
            _action_add(pj=pj)
            continue
        if choice == "b":
            _action_build_all(pj=pj, figures_df=figures_df)
            continue

        # Numeric choice -> figure page
        # --------------------------------------------------
        try:
            idx = int(choice) - 1
        except ValueError:
            print("  Enter a number, A, B, P, or Q.\n")
            continue
        if not 0 <= idx < n:
            print(f"  Out of range (1–{n}). Try again.\n")
            continue
        result = _figure_home(pj=pj, row=figures_df.iloc[idx].to_dict())
        if result == "quit":
            return "quit"


def run(project_folder: str, vault: str = None) -> None:
    """
    Open the figure manager home page for a single project.

    Can be called directly (e.g. from :mod:`losalamos.tools.manage_vault`)
    or via :func:`main` when invoked from the command line.

    :param project_folder: Path to the project root folder.
    :type project_folder: str
    :param vault: Optional path to the vault root, passed to
        :func:`losalamos.load_project` for branch detection.
    :type vault: str or None
    """
    heading_section("FIGURE MANAGER")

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
