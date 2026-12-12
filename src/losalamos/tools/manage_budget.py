# SPDX-License-Identifier: GPL-3.0-or-later
#
# Copyright (C) 2025 The Project Authors
# See pyproject.toml for authors/maintainers.
# See LICENSE for license details.
"""
Terminal budget manager for a single project.

Accepts a project folder path and presents the transfer home page for that
project directly. Project and branch navigation is handled by the
higher-level :mod:`losalamos.tools.manage_vault` tool.

Transfers are the single entry point for billing: adding an inflow transfer
here always creates its invoice and receipt pair as a side effect (via
:meth:`losalamos.project.Project.add_inflow_transfer`). Those two documents
then show up in the document manager (:mod:`losalamos.tools.manage_documents`)
for editing, building, and viewing, but cannot be created from there directly.

**Shell usage**

.. code-block:: bash

    python -m losalamos.tools.manage_budget path/to/project/folder

**Navigation**

- Project page: a number opens that transfer / ``I`` add inflow /
  ``O`` add outflow / ``P`` back / ``Q`` quit.
- Transfer page: ``S`` change status and date / ``E`` open the note /
  ``L`` open the linked invoice or receipt in the document manager /
  ``P`` back / ``Q`` quit.
- Confirmation: ``ENTER`` or ``y`` to confirm, ``c`` to cancel, ``q`` to quit.

"""

# IMPORTS
# ***********************************************************************

# Native imports
# =======================================================================
import argparse
import calendar
import datetime
from pathlib import Path

# Project-level imports
# =======================================================================
import losalamos
from losalamos.notes import NoteBasic
from losalamos.tools.core import *
from losalamos.tools.new_project import (
    _collect_names,
    _pick_item,
    _Quit as _PartyQuit,
)
from losalamos.tools.manage_documents import (
    _read_project_title,
    _open_in_explorer,
    _document_home,
    _Quit as _DocQuit,
)


# CONSTANTS
# ***********************************************************************

# Status values offered by the status picker (see Project.add_transfer)
_STATUSES = ["expected", "issued", "executed", "canceled", "prospected"]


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
        description="Terminal budget manager for a single project.",
    )
    parser.add_argument(
        "source",
        help="Path to the project folder.",
    )
    return parser.parse_args()


def _print_transfers(transfer_df) -> None:
    """Print a numbered transfer list with direction, status, and value."""
    if transfer_df.empty:
        print(get_message("No transfers found."))
        print()
        return
    for i, row in transfer_df.iterrows():
        idx = f"[{i + 1:2d}]"
        direction = str(row["direction"] or "").upper()
        status = str(row["status"] or "")
        value = row["value"]
        date = row["date"] or ""
        print(
            f"  {idx}  {row['name']:<28}  {direction:<8}  {status:<10}  "
            f"{value!s:<10}  {date}"
        )
    print()


def _clean_link(value) -> str | None:
    """
    Strip YAML quotes and Obsidian ``[[...]]`` brackets from a stored link value.

    Fields read back from disk (e.g. via :meth:`~losalamos.project.Project.get_latest_transfer`)
    carry the raw wiki-link form (e.g. ``'[[Acme Corp]]'``). This recovers the
    plain name for display and for reuse as a fresh *payer*/*receiver* input.

    :param value: Raw stored field value, or ``None``/empty.
    :returns: Plain name, or ``None`` when *value* is falsy.
    """
    if not value:
        return None
    v = str(value).strip().strip("\"'")
    v = NoteBasic.clean_cref(entry_key=v)
    return v or None


def _ask_value(previous: float | None = None) -> float:
    """
    Prompt for the mandatory transfer value.

    :param previous: Value from the previous transfer of the same direction,
        offered as a one-key copy shortcut. ``None`` when there is none.
    :type previous: float or None
    :returns: Entered value as a float.
    :raises _Quit: When the user enters ``q``.
    """
    print()
    if previous is not None:
        print(f"  [P] Copy from previous ({previous})")
    options = "number" + (" / p=copy previous" if previous is not None else "")
    while True:
        raw = input(f"  Value (mandatory)  [{options} / q=quit]: ").strip()
        if raw.lower() == "q":
            raise _Quit()
        if previous is not None and raw.lower() == "p":
            return float(previous)
        try:
            return float(raw)
        except ValueError:
            print("  Enter a numeric value.\n")


def _ask_transfer_date(previous: str | None = None) -> str | None:
    """
    Prompt for the transfer date, with ``today``/``next month`` shortcuts.

    :param previous: Date from the previous transfer of the same direction,
        offered as a one-key copy shortcut (copied verbatim, not advanced to
        a next occurrence). ``None`` when there is none.
    :type previous: str or None
    :returns: Date string in ``YYYY-MM-DD`` format, or ``None`` to skip.
    :raises _Quit: When the user enters ``q``.
    """
    today = datetime.date.today()
    print()
    shortcuts = "  [T] Today   [N] Next month"
    if previous:
        shortcuts += f"   [P] Copy from previous ({previous})"
    print(shortcuts + "   or type a date as YYYY-MM-DD")
    options = "T/N" + ("/P" if previous else "") + "/YYYY-MM-DD"
    while True:
        raw = input(f"  Date  [{options} / ENTER=skip / q=quit]: ").strip()
        if raw.lower() == "q":
            raise _Quit()
        if raw == "":
            return None
        if raw.lower() == "t":
            return today.isoformat()
        if raw.lower() == "n":
            year, month = today.year, today.month + 1
            if month > 12:
                year, month = year + 1, 1
            day = min(today.day, calendar.monthrange(year, month)[1])
            return datetime.date(year, month, day).isoformat()
        if previous and raw.lower() == "p":
            return previous
        try:
            datetime.datetime.strptime(raw, "%Y-%m-%d")
            return raw
        except ValueError:
            extra = ", P" if previous else ""
            print(f"  Enter T, N{extra}, a date as YYYY-MM-DD, or ENTER to skip.\n")


def _load_party_names(pj) -> tuple[list[str], list[str]]:
    """Collect organization and person names from the project's configured sources."""
    search = pj.sources.get("folders", {}).get("search", {})
    org_names = _collect_names(directories=search.get("organizations", []))
    person_names = _collect_names(
        directories=(search.get("persons") or []) + (search.get("sapiens") or [])
    )
    return org_names, person_names


def _pick_party(
    org_names: list[str],
    person_names: list[str],
    label: str,
    previous: str | None = None,
) -> str | None:
    """
    Interactive picker for a transfer party (payer or receiver).

    Asks whether the party is an organization or a person, then picks from
    the matching list — the same lookup used for contractor/client in
    :func:`losalamos.tools.new_project._pick_party`, without its
    contact-person sub-flow (not applicable to transfer parties).

    :param org_names: Sorted list of organization names.
    :param person_names: Sorted list of person names.
    :param label: Field label shown in prompts.
    :param previous: Plain name from the previous transfer of the same
        direction, offered as a one-key copy shortcut. ``None`` when there
        is none.
    :type previous: str or None
    :returns: Selected name, or ``None`` to skip.
    :raises _Quit: When the user enters ``q``.
    """
    print()
    print(f"  {label}")
    options = "  [O] Organization   [H] Person   [0] Skip"
    if previous:
        options += f"   [P] Copy from previous ({previous})"
    print(options)
    print()
    while True:
        extra = "/P" if previous else ""
        kind = input(f"  Type  [O/H{extra} / 0=skip / q=quit]: ").strip().lower()
        if kind == "q":
            raise _Quit()
        if kind == "0":
            return None
        if previous and kind == "p":
            return previous
        if kind == "o":
            return _pick_item(names=org_names, label=f"{label} (organization)")
        if kind == "h":
            return _pick_item(names=person_names, label=f"{label} (person)")
        extra_msg = ", P" if previous else ""
        print(f"  Enter O, H{extra_msg}, or 0.\n")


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


def _gather_transfer_inputs(pj, label: str, direction: str) -> dict | None:
    """
    Run the shared value/date/payer/receiver prompt sequence.

    When a previous transfer of the same *direction* already exists in the
    project, each field prompt offers a ``[P] Copy from previous`` shortcut
    sourced from it — common for transfers that are installments of the same
    recurring service.

    :param pj: Loaded :class:`~losalamos.project.Project`.
    :param label: Heading label for this flow, e.g. ``"Add inflow transfer"``.
    :param direction: ``"inflow"`` or ``"outflow"`` — scopes the "previous
        transfer" lookup, since payer/receiver roles flip between directions.
    :type direction: str
    :returns: Dict with keys ``value``, ``date``, ``payer``, ``receiver``,
        or ``None`` when the user cancels at the final confirmation.
    :raises _Quit: When the user enters ``q``.
    """
    heading_subsection(label)

    previous = pj.get_latest_transfer(direction=direction)
    prev_value_raw = previous.get("value")
    prev_value = float(prev_value_raw) if prev_value_raw not in (None, "") else None

    value = _ask_value(previous=prev_value)
    date = _ask_transfer_date(previous=previous.get("date") or None)

    org_names, person_names = _load_party_names(pj)
    payer = _pick_party(
        org_names=org_names,
        person_names=person_names,
        label="Payer",
        previous=_clean_link(previous.get("payer")),
    )
    receiver = _pick_party(
        org_names=org_names,
        person_names=person_names,
        label="Receiver",
        previous=_clean_link(previous.get("receiver")),
    )

    print()
    print(get_message(f"Value    : {value}"))
    print(get_message(f"Date     : {date or '—'}"))
    print(get_message(f"Payer    : {payer or '—'}"))
    print(get_message(f"Receiver : {receiver or '—'}"))
    print(get_message("Status   : expected"))
    print()

    if not _confirm():
        print(get_message("Cancelled."))
        return None

    return {"value": value, "date": date, "payer": payer, "receiver": receiver}


def _ask_copy_invoice_from(pj) -> str | None:
    """
    Offer to seed the new invoice (and, transitively, its receipt) from the
    latest invoice in the project.

    Only one combined question is asked -- the receipt is always derived
    from this transfer's own new invoice via *invoice_id*, so it inherits
    any copied content automatically; there is no separate receipt prompt.

    :param pj: Loaded :class:`~losalamos.project.Project`.
    :returns: Asset file ID of the latest invoice to copy from, or ``None``
        when there is no previous invoice or the user declines.
    :raises _Quit: When the user enters ``q``.
    """
    assets = pj.get_assets()
    invoices = assets[assets["asset_type"] == "invoice"]
    if invoices.empty:
        return None

    latest = invoices.iloc[-1]
    print()
    print(get_message(f"Previous invoice found: {latest['name']}"))
    if _confirm(
        prompt="Copy its content (services, party info) into the new invoice/receipt?"
    ):
        return latest["asset_id"]
    return None


def _action_add_inflow(pj) -> None:
    """Interactive add-inflow-transfer flow. Creates the transfer, invoice, and receipt."""
    inputs = _gather_transfer_inputs(
        pj=pj, label="Add inflow transfer", direction="inflow"
    )
    if inputs is None:
        return

    copy_invoice_from = _ask_copy_invoice_from(pj=pj)

    transfer, invoice, receipt = pj.add_inflow_transfer(
        copy_invoice_from=copy_invoice_from, **inputs
    )
    print(get_message(f"Transfer : {transfer.metadata['name']}"))
    print(get_message(f"Invoice  : {invoice.name}"))
    print(get_message(f"Receipt  : {receipt.name}"))


def _action_add_outflow(pj) -> None:
    """Interactive add-outflow-transfer flow."""
    inputs = _gather_transfer_inputs(
        pj=pj, label="Add outflow transfer", direction="outflow"
    )
    if inputs is None:
        return

    transfer = pj.add_transfer(
        direction="outflow", status="expected", account=None, **inputs
    )
    print(get_message(f"Transfer : {transfer.metadata['name']}"))


def _print_transfer_info(row: dict) -> None:
    """Print the main fields of a transfer, with wiki links cleaned."""
    value = f"{row['value']} {row['currency'] or ''}".strip()
    fields = [
        ("Direction", str(row["direction"] or "").upper()),
        ("Status", row["status"]),
        ("Value", value),
        ("Date", row["date"]),
        ("Payer", _clean_link(row["payer"])),
        ("Receiver", _clean_link(row["receiver"])),
        ("Invoice", _clean_link(row["file_invoice"])),
        ("Receipt", _clean_link(row["file_receipt"])),
    ]
    for label, field in fields:
        print(f"  {label:<12}: {field or '—'}")
    print()


def _pick_status(current: str | None) -> str | None:
    """
    Interactive transfer status picker.

    :param current: Current status, marked in the list.
    :returns: Selected status, or ``None`` when cancelled.
    :raises _Quit: When the user enters ``q``.
    """
    print()
    for i, status in enumerate(_STATUSES):
        mark = "  (current)" if status == current else ""
        print(f"  [{i + 1}]  {status}{mark}")
    print()
    n = len(_STATUSES)
    while True:
        choice = input(f"  Status  [1-{n} / ENTER=cancel / q=quit]: ").strip()
        if choice.lower() == "q":
            raise _Quit()
        if choice == "":
            return None
        try:
            idx = int(choice) - 1
            if 0 <= idx < n:
                return _STATUSES[idx]
            print(f"  Out of range (1–{n}). Try again.\n")
        except ValueError:
            print("  Enter a number.\n")


def _action_status(pj, row: dict) -> None:
    """Interactive change-status flow; the date is optional (ENTER keeps it)."""
    heading_subsection("Change status")
    status = _pick_status(current=row["status"])
    if status is None:
        return
    date = _ask_transfer_date(previous=row["date"] or None)

    print()
    print(get_message(f"Status   : {row['status'] or '—'} -> {status}"))
    print(get_message(f"Date     : {date or row['date'] or '—'}"))
    print()

    if not _confirm():
        print(get_message("Cancelled."))
        return
    pj.update_transfer(name=row["name"], status=status, date=date)
    print(get_message("Transfer updated."))


def _action_edit(pj, row: dict) -> None:
    """Open the transfer note in the system default application."""
    try:
        note_file = pj._locate_transfer_note(name=row["name"])
    except FileNotFoundError as exc:
        print(get_warning(str(exc)))
        return
    print(get_message(f"Opening : {note_file}"))
    _open_in_explorer(path=note_file)


def _action_linked(pj, row: dict) -> str | None:
    """
    Open the linked invoice or receipt on its document manager page.

    :returns: ``"quit"`` when the user quits from the document page,
        otherwise ``None``.
    :raises _Quit: When the user enters ``q`` at the picker.
    """
    links = {
        "i": _clean_link(row["file_invoice"]),
        "r": _clean_link(row["file_receipt"]),
    }
    links = {k: v for k, v in links.items() if v}
    if not links:
        print(get_message("No linked invoice or receipt."))
        return None

    if len(links) == 1:
        name = next(iter(links.values()))
    else:
        print(f"  [I] Invoice ({links['i']})    [R] Receipt ({links['r']})")
        choice = input("  Open  [I/R / ENTER=cancel / q=quit]: ").strip().lower()
        if choice == "q":
            raise _Quit()
        if choice not in links:
            return None
        name = links[choice]

    assets = pj.get_assets()
    match = assets[assets["name"] == name]
    if match.empty:
        print(get_warning(f"Document not found: '{name}'"))
        return None
    if _document_home(pj=pj, row=match.iloc[0].to_dict()) == "quit":
        return "quit"
    return None


def _transfer_home(pj, name: str) -> str:
    """
    Transfer page loop: transfer-level actions on a single transfer.

    Re-reads the transfer on each iteration so a status change shows up
    immediately.

    :param pj: Loaded project.
    :param name: Transfer name, e.g. ``"INFLOW_C001_T003"``.
    :returns: ``"quit"`` to exit the tool or ``"back"`` to return to the
        project page.
    """
    while True:
        df = pj.get_transfers()
        match = df[df["name"] == name]
        if match.empty:
            print(get_warning(f"Transfer not found: '{name}'"))
            return "back"
        row = match.iloc[0].to_dict()

        heading_subsection(f"Transfer — {name}")
        _print_transfer_info(row=row)

        print("  [S] Change status    [E] Edit note    [L] Linked document")
        print("  [P] Back             [Q] Quit")
        print()

        choice = input("  Select: ").strip().lower()
        print()

        if choice == "q":
            return "quit"
        if choice == "p":
            return "back"
        if choice == "s":
            _action_status(pj=pj, row=row)
        elif choice == "e":
            _action_edit(pj=pj, row=row)
        elif choice == "l":
            if _action_linked(pj=pj, row=row) == "quit":
                return "quit"
        else:
            print("  Enter S, E, L, P, or Q.\n")


def _home(pj, project_info: dict) -> str:
    """
    Project page loop: lists transfers and handles project-level actions.

    Entering a transfer number opens its transfer page. Reloads the project
    on each iteration so the transfer list is always current after an add
    or a status change.

    :returns: ``"quit"`` to exit the tool or ``"projects"`` to return to the
        caller (the vault manager's manager picker, or the project list).
    """
    while True:
        pj.update()
        transfer_df = pj.get_transfers()

        heading_subsection(f"{project_info['name']}  —  {project_info['title']}")
        _print_transfers(transfer_df)

        n = len(transfer_df)
        range_hint = f"1-{n} / " if n else ""
        print("  [I] Add inflow    [O] Add outflow    [P] Back    [Q] Quit")
        print()

        choice = input(f"  Select  [{range_hint}I / O / P / Q]: ").strip().lower()
        print()

        if choice == "q":
            return "quit"
        if choice == "p":
            return "projects"
        if choice == "i":
            _action_add_inflow(pj=pj)
            continue
        if choice == "o":
            _action_add_outflow(pj=pj)
            continue

        # Numeric choice -> transfer page
        # --------------------------------------------------
        try:
            idx = int(choice) - 1
        except ValueError:
            print("  Enter a number, I, O, P, or Q.\n")
            continue
        if not 0 <= idx < n:
            print(f"  Out of range (1–{n}). Try again.\n")
            continue
        result = _transfer_home(pj=pj, name=transfer_df["name"].iloc[idx])
        if result == "quit":
            return "quit"


def run(project_folder: str, vault: str = None) -> None:
    """
    Open the budget manager home page for a single project.

    Can be called directly (e.g. from :mod:`losalamos.tools.manage_vault`)
    or via :func:`main` when invoked from the command line.

    :param project_folder: Path to the project root folder.
    :type project_folder: str
    :param vault: Optional path to the vault root, passed to
        :func:`losalamos.load_project` for branch detection.
    :type vault: str or None
    """
    heading_section("BUDGET MANAGER")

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
    except (_Quit, _PartyQuit, _DocQuit):
        pass

    print("\n  Goodbye.\n")


def main() -> None:
    args = get_arguments()
    run(project_folder=args.source)


# SCRIPT
# ***********************************************************************
if __name__ == "__main__":
    main()
