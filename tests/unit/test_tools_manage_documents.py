# SPDX-License-Identifier: GPL-3.0-or-later
#
# Copyright (C) 2025 The Project Authors
# See pyproject.toml for authors/maintainers.
# See LICENSE for license details.
"""
Unit tests for ``losalamos.tools.manage_documents``

Covers the project/document page split: PDF version listing, the
"source newer than PDF" check, and page navigation. Uses a fake project
object and scripted ``input`` so no LaTeX or real vault is needed.

Examples
--------
From the terminal, run:

.. code-block:: bash

    python -m unittest tests.unit.test_tools_manage_documents

"""

# ***********************************************************************
# IMPORTS
# ***********************************************************************

# Native imports
# =======================================================================
import os
import time
import shutil
import tempfile
import unittest
import contextlib
import io
from pathlib import Path
from unittest import mock

# External imports
# =======================================================================
import pandas as pd

# Project-level imports
# =======================================================================
import losalamos.tools.manage_documents as md

# ***********************************************************************
# CLASSES
# ***********************************************************************

_NAME = "REPORT_C001_R001"


class _FakeProject:
    """Minimal stand-in for :class:`losalamos.Project` used by the tool."""

    def __init__(self, root: Path):
        self.folder_root = root
        self.folder_remote_documents = None

    def update(self):
        pass

    def get_attribute(self, entry_key, clean_cref):
        return ""

    def get_assets(self):
        return pd.DataFrame(
            [{"asset_type": "report", "asset_id": "R001", "name": _NAME}]
        )

    def _locate_document_source(self, name):
        return self.folder_root / "inputs/documents" / name


class TestManageDocuments(unittest.TestCase):
    # -------------------------------------------------------------------
    # Setup / teardown
    # -------------------------------------------------------------------

    @classmethod
    def setUpClass(cls):
        """One project tree shared by all tests: a source folder and two PDFs."""
        cls._tmp_root = Path(tempfile.mkdtemp(prefix="losalamos_test_manage_docs_"))
        cls.src = cls._tmp_root / "inputs/documents" / _NAME
        cls.src.mkdir(parents=True)
        cls.main_tex = cls.src / "main.tex"
        cls.main_tex.write_text("x")
        out = cls._tmp_root / "outputs"
        out.mkdir()
        for v in ("V02", "V01"):
            (out / f"{_NAME}_{v}.pdf").write_text("p")
        cls.pj = _FakeProject(root=cls._tmp_root)
        cls.row = cls.pj.get_assets().iloc[0].to_dict()

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls._tmp_root, ignore_errors=True)

    def setUp(self):
        """Silence menu output so CI logs stay readable."""
        quiet = contextlib.redirect_stdout(io.StringIO())
        quiet.__enter__()
        self.addCleanup(quiet.__exit__, None, None, None)

    def _set_mtime(self, path: Path, offset: float):
        t = time.time() + offset
        os.utime(path, (t, t))

    # -------------------------------------------------------------------
    # Helpers
    # -------------------------------------------------------------------

    def test_list_pdfs_latest_last(self):
        pdfs = md._list_pdfs(pj=self.pj, row=self.row)
        self.assertEqual(
            [p.name for p in pdfs], [f"{_NAME}_V01.pdf", f"{_NAME}_V02.pdf"]
        )

    def test_source_is_newer(self):
        pdf = md._list_pdfs(pj=self.pj, row=self.row)[-1]
        self._set_mtime(path=pdf, offset=0)

        self._set_mtime(path=self.main_tex, offset=-100)
        self.assertFalse(md._source_is_newer(doc_folder=self.src, pdf=pdf))

        self._set_mtime(path=self.main_tex, offset=100)
        self.assertTrue(md._source_is_newer(doc_folder=self.src, pdf=pdf))

    def test_source_is_newer_ignores_aux(self):
        pdf = md._list_pdfs(pj=self.pj, row=self.row)[-1]
        self._set_mtime(path=pdf, offset=0)
        self._set_mtime(path=self.main_tex, offset=-100)
        aux = self.src / "main.aux"
        aux.write_text("a")
        self._set_mtime(path=aux, offset=100)
        try:
            self.assertFalse(md._source_is_newer(doc_folder=self.src, pdf=pdf))
        finally:
            aux.unlink()

    def test_source_is_newer_uses_latexmk_record(self):
        """With main.fdb_latexmk, only tracked inputs count; notes do not."""
        pdf = md._list_pdfs(pj=self.pj, row=self.row)[-1]
        self._set_mtime(path=pdf, offset=0)
        self._set_mtime(path=self.main_tex, offset=-100)
        fdb = self.src / "main.fdb_latexmk"
        fdb.write_text(
            '# Fdb version 4\n["pdflatex"] 1 "main.tex" "main.pdf" "main" 1 0\n'
            '  "main.tex" 1 10 abc ""\n'
            '  "main.aux" 1 10 abc "pdflatex"\n'
        )
        notes = self.src / "NOTES.md"
        notes.write_text("n")
        self._set_mtime(path=notes, offset=100)
        try:
            self.assertFalse(md._source_is_newer(doc_folder=self.src, pdf=pdf))
            self._set_mtime(path=self.main_tex, offset=100)
            self.assertTrue(md._source_is_newer(doc_folder=self.src, pdf=pdf))
        finally:
            fdb.unlink()
            notes.unlink()

    # -------------------------------------------------------------------
    # Navigation
    # -------------------------------------------------------------------

    def test_document_page_stays_until_back(self):
        """Several actions run on the same document without re-picking it."""
        with (
            mock.patch.object(md, "_action_build") as build,
            mock.patch.object(md, "_action_view") as view,
            mock.patch("builtins.input", side_effect=["b", "v", "b", "p"]),
        ):
            result = md._document_home(pj=self.pj, row=self.row)
        self.assertEqual(result, "back")
        self.assertEqual(build.call_count, 2)
        self.assertEqual(view.call_count, 1)

    def test_document_page_back_after_delete(self):
        with (
            mock.patch.object(md, "_action_delete", return_value=True),
            mock.patch("builtins.input", side_effect=["d"]),
        ):
            result = md._document_home(pj=self.pj, row=self.row)
        self.assertEqual(result, "back")

    def test_project_page_opens_document(self):
        """A number opens the document page; P there returns to the project page."""
        with (
            mock.patch.object(md, "_action_build") as build,
            mock.patch("builtins.input", side_effect=["1", "b", "p", "p"]),
        ):
            result = md._home(pj=self.pj, project_info={"name": "C001", "title": "T"})
        self.assertEqual(result, "projects")
        self.assertEqual(build.call_args.kwargs["row"]["name"], _NAME)

    def test_quit_propagates_from_document_page(self):
        with mock.patch("builtins.input", side_effect=["1", "q"]):
            result = md._home(pj=self.pj, project_info={"name": "C001", "title": "T"})
        self.assertEqual(result, "quit")


# ***********************************************************************
# SCRIPT
# ***********************************************************************

if __name__ == "__main__":
    unittest.main()
