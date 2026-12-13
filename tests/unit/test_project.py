# SPDX-License-Identifier: GPL-3.0-or-later
#
# Copyright (C) 2025 The Project Authors
# See pyproject.toml for authors/maintainers.
# See LICENSE for license details.
"""
Unit tests for losalamos Project creation and loading utilities.

Features
--------
 - Test project creation via ``new_project`` (dict and file-based config)
 - Test loading existing projects via ``load_project``
 - Validate main note creation and metadata defaults
 - Validate sources config file installation
 - Validate Project internal data initialization and filesystem side effects

From the terminal, run:

.. code-block:: bash

    python ./tests/unit/test_project.py

"""

# ***********************************************************************
# IMPORTS
# ***********************************************************************

# Native imports
# =======================================================================
import os
import shutil
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

# External imports
# =======================================================================
import pandas as pd

# Project-level imports
# =======================================================================
from losalamos.project import (
    new_project,
    load_project,
    Project,
    SUBFOLDERS,
)
from losalamos.notes import (
    NoteProject,
    NoteOrganization,
    NoteSapiens,
    NotePerson,
    NoteBasic,
)

# ***********************************************************************
# CLASSES
# ***********************************************************************


class TestProject(unittest.TestCase):
    """
    Tests for Project creation, loading, and initialization.
    """

    # -------------------------------------------------------------------
    # Setup / teardown
    # -------------------------------------------------------------------

    @classmethod
    def setUpClass(cls):
        """
        Runs once before all tests.
        """
        cls._tmp_root = tempfile.mkdtemp(prefix="losalamos_test_")

    @classmethod
    def tearDownClass(cls):
        """
        Runs once after all tests.
        """
        shutil.rmtree(cls._tmp_root, ignore_errors=True)

    def setUp(self):
        """
        Runs before each test.
        """
        self.base_dir = Path(self._tmp_root)

    # -------------------------------------------------------------------
    # new_project
    # -------------------------------------------------------------------

    def test_new_project_missing_required_key(self):
        """
        new_project should fail if required keys are missing.
        """
        with self.assertRaises(ValueError):
            new_project(config={"name": "TestProject"})

        with self.assertRaises(ValueError):
            new_project(config={"folder_base": str(self.base_dir)})

    def test_new_project_success(self):
        """
        new_project should create a project and initialize folders.
        """
        config = {
            "folder_base": str(self.base_dir),
            "name": "MyProject",
            "alias": "MP",
            "source": "unit-test",
            "description": "test project",
        }

        p = new_project(config)

        # type & attributes
        self.assertIsInstance(p, Project)
        self.assertEqual(p.name, "MyProject")
        self.assertEqual(p.alias, "MP")
        self.assertEqual(p.source, "unit-test")
        self.assertEqual(p.description, "test project")

        # filesystem
        project_root = self.base_dir / "MyProject"
        self.assertTrue(project_root.is_dir())

    def test_new_project_creates_main_note(self):
        """
        new_project should create the main Markdown note file.
        """
        config = {
            "folder_base": str(self.base_dir),
            "name": "NoteProject",
        }
        p = new_project(config)

        note_path = Path(p.folder_root) / "NoteProject.md"
        self.assertTrue(note_path.is_file())
        self.assertIsNotNone(p.main_note)

    def test_new_project_note_metadata_defaults(self):
        """
        new_project should set default status and aliases in the main note.
        """
        config = {
            "folder_base": str(self.base_dir),
            "name": "DefaultsProject",
        }
        p = new_project(config)

        status = p.get_attribute(entry_key="status", clean_cref=False)
        self.assertEqual(status, "on going")

        aliases = p.main_note.metadata.get("aliases")
        self.assertIsInstance(aliases, list)
        self.assertTrue(any("DefaultsProject" in str(a) for a in aliases))

    def test_new_project_note_metadata_from_config(self):
        """
        new_project should write note metadata fields supplied in config.
        """
        config = {
            "folder_base": str(self.base_dir),
            "name": "MetaProject",
            "title": "My Survey",
            "status": "planning",
        }
        p = new_project(config)

        title = p.get_attribute(entry_key="title", clean_cref=False)
        self.assertIn("My Survey", title)

        status = p.get_attribute(entry_key="status", clean_cref=False)
        self.assertEqual(status, "planning")

    def test_new_project_alias_written_to_note(self):
        """alias supplied in config must appear as a field in the project note."""
        p = new_project(
            config={
                "folder_base": str(self.base_dir),
                "name": "AliasProject",
                "alias": "APJ",
            }
        )
        alias_val = p.main_note.metadata.get("alias", "")
        self.assertIn("APJ", str(alias_val))

    def test_new_project_contractor_wiki_link(self):
        """contractor and client fields must be stored as Obsidian wiki-links."""
        p = new_project(
            config={
                "folder_base": str(self.base_dir),
                "name": "LinkProject",
                "contractor": "Acme Corp",
                "client": "Beta Ltd",
                "contractor_person": "John Doe",
                "client_person": "Jane Doe",
            }
        )
        for field, expected in [
            ("contractor", '"[[Acme Corp]]"'),
            ("client", '"[[Beta Ltd]]"'),
            ("contractor_person", '"[[John Doe]]"'),
            ("client_person", '"[[Jane Doe]]"'),
        ]:
            val = str(p.main_note.metadata.get(field, ""))
            self.assertIn(expected, val, f"{field} missing wiki-link")

    def test_new_project_no_budget_documents_folder(self):
        """budget/documents must not be auto-created by new_project."""
        p = new_project(
            config={
                "folder_base": str(self.base_dir),
                "name": "NoBudgetDocs",
            }
        )
        self.assertFalse((Path(p.folder_root) / "budget" / "documents").exists())

    def test_new_project_no_admin_documents_folder(self):
        """admin/documents must not be auto-created by new_project (sunsetted)."""
        p = new_project(
            config={
                "folder_base": str(self.base_dir),
                "name": "NoAdminDocs",
            }
        )
        self.assertFalse((Path(p.folder_root) / "admin" / "documents").exists())

    def test_new_project_admin_invoices_folder_created(self):
        """admin/invoices must be auto-created by new_project -- it's where
        invoice/receipt PDFs and sidecar notes land, replacing inputs/documents."""
        p = new_project(
            config={
                "folder_base": str(self.base_dir),
                "name": "AdminInvoices",
            }
        )
        self.assertTrue((Path(p.folder_root) / "admin" / "invoices").is_dir())

    def test_new_project_with_sources_file(self):
        """
        new_project should copy a sources file into admin/config/ when
        the 'sources' key is provided.
        """
        # write a minimal sources.yaml to a temp location
        import yaml

        sources_content = {"organizations": [], "persons": [], "services": []}
        src_file = Path(self._tmp_root) / "sources_fixture.yaml"
        src_file.write_text(yaml.dump(sources_content), encoding="utf-8")

        config = {
            "folder_base": str(self.base_dir),
            "name": "SourcesProject",
            "sources": str(src_file),
        }
        p = new_project(config)

        dst = Path(p.folder_root) / "admin/config" / f"sources{src_file.suffix}"
        self.assertTrue(dst.is_file())

    def test_new_project_from_yaml_file(self):
        """
        new_project should accept a YAML file path as config.
        """
        import yaml

        cfg = {
            "folder_base": str(self.base_dir),
            "name": "YamlProject",
            "title": "From YAML",
        }
        cfg_file = Path(self._tmp_root) / "project_config.yaml"
        cfg_file.write_text(yaml.dump(cfg), encoding="utf-8")

        p = new_project(config=str(cfg_file))

        self.assertIsInstance(p, Project)
        self.assertEqual(p.name, "YamlProject")
        title = p.get_attribute(entry_key="title", clean_cref=False)
        self.assertIn("From YAML", title)

    def test_new_project_existing_folder_raises(self):
        """
        new_project should raise if project folder already exists.
        """
        project_root = self.base_dir / "ExistingProject"
        project_root.mkdir(parents=True)

        with self.assertRaises(ValueError):
            new_project(
                config={
                    "folder_base": str(self.base_dir),
                    "name": "ExistingProject",
                }
            )

    # -------------------------------------------------------------------
    # load_project
    # -------------------------------------------------------------------

    def test_load_project_success(self):
        """
        load_project should load an existing project folder.
        """
        new_project(
            config={
                "folder_base": str(self.base_dir),
                "name": "LoadableProject",
            }
        )

        project_root = self.base_dir / "LoadableProject"

        p = load_project(project_root)

        self.assertIsInstance(p, Project)
        self.assertEqual(p.name, "LoadableProject")
        self.assertEqual(Path(p.folder_base), self.base_dir)

    def test_load_project_missing_folder(self):
        """
        load_project should fail if folder does not exist.
        """
        missing = self.base_dir / "DoesNotExist"

        with self.assertRaises(ValueError):
            load_project(missing)

    # -------------------------------------------------------------------
    # Project internals
    # -------------------------------------------------------------------

    def test_project_load_data_structure(self):
        """
        Project.load_data should initialize a proper dataframe.
        """
        p = Project(name="X", alias="Y")

        self.assertTrue(hasattr(p, "data"))
        self.assertIsInstance(p.data, pd.DataFrame)

        # expected columns
        self.assertIn("folder", p.data.columns)
        self.assertIn("file", p.data.columns)
        self.assertIn("file_template", p.data.columns)

        # consistency with SUBFOLDERS
        self.assertEqual(
            len(p.data),
            len(SUBFOLDERS["folder"]),
        )

        self.assertListEqual(
            list(p.data["folder"]),
            SUBFOLDERS["folder"],
        )


class TestProjectContractor(unittest.TestCase):
    """
    Tests for Project.get_attribute (quote stripping), _collect_md_files,
    load_contractor, and load_contractor_person.
    """

    # -------------------------------------------------------------------
    # Setup / teardown
    # -------------------------------------------------------------------

    @classmethod
    def setUpClass(cls):
        cls._tmp = Path(tempfile.mkdtemp(prefix="losalamos_test_contractor_"))

        cls.org_dir = cls._tmp / "organizations"
        cls.persons_dir = cls._tmp / "individuals"
        cls.org_dir.mkdir()
        cls.persons_dir.mkdir()

        # organization note fixture
        (cls.org_dir / "AMA Consultoria.md").write_text(
            "---\nnote_type: organization\nname: AMA Consultoria\n---\n# AMA Consultoria\n",
            encoding="utf-8",
        )

        # person note fixture
        (cls.persons_dir / "John Doe.md").write_text(
            "---\nnote_type: person\nname: John Doe\n---\n# John Doe\n",
            encoding="utf-8",
        )

        # project note: plain contractor value
        cls._note_plain = cls._tmp / "project_plain.md"
        cls._note_plain.write_text(
            "---\nnote_type: project\nname: TestProject\ncontractor: AMA Consultoria\n---\n# TestProject\n",
            encoding="utf-8",
        )

        # project note: contractor wrapped in double quotes (YAML artifact)
        cls._note_quoted = cls._tmp / "project_quoted.md"
        cls._note_quoted.write_text(
            '---\nnote_type: project\nname: TestProject\ncontractor: "AMA Consultoria"\n---\n# TestProject\n',
            encoding="utf-8",
        )

        # project note: contractor is a person (not an org)
        cls._note_person_contractor = cls._tmp / "project_person_ctr.md"
        cls._note_person_contractor.write_text(
            "---\nnote_type: project\nname: TestProject\ncontractor: John Doe\n---\n# TestProject\n",
            encoding="utf-8",
        )

        # project note: both contractor (org) and contractor_person fields
        cls._note_with_person = cls._tmp / "project_with_person.md"
        cls._note_with_person.write_text(
            "---\nnote_type: project\nname: TestProject\ncontractor: AMA Consultoria\ncontractor_person: John Doe\n---\n# TestProject\n",
            encoding="utf-8",
        )

        # project note: contractor not present in any source
        cls._note_unknown = cls._tmp / "project_unknown.md"
        cls._note_unknown.write_text(
            "---\nnote_type: project\nname: TestProject\ncontractor: Unknown Corp\n---\n# TestProject\n",
            encoding="utf-8",
        )

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls._tmp, ignore_errors=True)

    def _make_project(self, note_path, org_sources=None, person_sources=None):
        """Instantiate a Project with a preloaded main note and configured sources."""
        p = Project(name="TestProject", alias="TP")
        p.main_note = NoteProject(name="TestProject", alias="TP")
        p.main_note.load(file_note=note_path)
        search = p.sources.setdefault("folders", {}).setdefault("search", {})
        if org_sources is not None:
            search["organizations"] = org_sources
        if person_sources is not None:
            search["persons"] = person_sources
        return p

    # -------------------------------------------------------------------
    # _collect_md_files
    # -------------------------------------------------------------------

    def test_collect_md_files_returns_stem_map(self):
        """
        _collect_md_files should return a dict mapping file stems to paths.
        """
        p = Project()
        result = p._collect_md_files(sources=[self.org_dir])
        self.assertIn("AMA Consultoria", result)
        self.assertIsInstance(result["AMA Consultoria"], Path)

    def test_collect_md_files_none_returns_empty(self):
        """
        _collect_md_files should return an empty dict when sources is None.
        """
        p = Project()
        result = p._collect_md_files(sources=None)
        self.assertEqual(result, {})

    # -------------------------------------------------------------------
    # get_attribute — quote stripping
    # -------------------------------------------------------------------

    def test_get_attribute_strips_surrounding_quotes(self):
        """
        get_attribute should strip YAML-artifact double quotes from values.
        """
        p = self._make_project(self._note_quoted)
        value = p.get_attribute(entry_key="contractor", clean_cref=False)
        self.assertEqual(value, "AMA Consultoria")

    def test_get_attribute_plain_value_unchanged(self):
        """
        get_attribute should leave values that have no surrounding quotes intact.
        """
        p = self._make_project(self._note_plain)
        value = p.get_attribute(entry_key="contractor", clean_cref=False)
        self.assertEqual(value, "AMA Consultoria")

    # -------------------------------------------------------------------
    # load_contractor
    # -------------------------------------------------------------------

    def test_load_contractor_from_organizations(self):
        """
        load_contractor should set self.contractor to a NoteOrganization when
        the contractor name matches a file in sources["organizations"].
        """
        p = self._make_project(self._note_plain, org_sources=[self.org_dir])
        p.load_contractor()
        self.assertIsInstance(p.contractor, NoteOrganization)
        self.assertIsNotNone(p.contractor_path)

    def test_load_contractor_quoted_name_resolves(self):
        """
        A contractor name wrapped in YAML quotes must still match the note file.
        """
        p = self._make_project(self._note_quoted, org_sources=[self.org_dir])
        p.load_contractor()
        self.assertIsInstance(p.contractor, NoteOrganization)

    def test_load_contractor_falls_back_to_person(self):
        """
        load_contractor should set self.contractor to a NotePerson when the
        contractor name is not found in org sources but is found in person sources.
        """
        p = self._make_project(
            self._note_person_contractor,
            person_sources=[self.persons_dir],
        )
        p.load_contractor()
        self.assertIsInstance(p.contractor, NotePerson)

    def test_load_contractor_not_found_raises(self):
        """
        load_contractor should raise FileNotFoundError when the contractor
        name is not present in any source.
        """
        p = self._make_project(
            self._note_unknown,
            org_sources=[self.org_dir],
            person_sources=[self.persons_dir],
        )
        with self.assertRaises(FileNotFoundError):
            p.load_contractor()

    def test_load_contractor_empty_sources_raises(self):
        """
        load_contractor should raise FileNotFoundError when self.sources is empty.
        """
        p = self._make_project(self._note_plain)
        with self.assertRaises(FileNotFoundError):
            p.load_contractor()

    # -------------------------------------------------------------------
    # load_contractor_person
    # -------------------------------------------------------------------

    def test_load_contractor_person_sets_attributes(self):
        """
        load_contractor_person should set self.contractor_person to a
        NotePerson and populate self.contractor_person_path.
        """
        p = self._make_project(
            self._note_with_person,
            org_sources=[self.org_dir],
            person_sources=[self.persons_dir],
        )
        p.load_contractor_person()
        self.assertIsInstance(p.contractor_person, NotePerson)
        self.assertIsNotNone(p.contractor_person_path)

    def test_load_contractor_person_triggers_load_contractor(self):
        """
        load_contractor_person should automatically load the contractor
        when self.contractor has not been set yet.
        """
        p = self._make_project(
            self._note_with_person,
            org_sources=[self.org_dir],
            person_sources=[self.persons_dir],
        )
        self.assertIsNone(p.contractor)
        p.load_contractor_person()
        self.assertIsNotNone(p.contractor)

    def test_load_contractor_person_not_found_raises(self):
        """
        load_contractor_person should raise FileNotFoundError when the
        contractor_person name is not found in person sources.
        """
        p = self._make_project(
            self._note_with_person,
            org_sources=[self.org_dir],
        )
        with self.assertRaises(FileNotFoundError):
            p.load_contractor_person()


class TestRemoteFolders(unittest.TestCase):
    """Tests for Phase 3: remote folder resolution and creation."""

    @classmethod
    def setUpClass(cls):
        cls._tmp = Path(tempfile.mkdtemp(prefix="losalamos_remote_"))
        cls._remote_docs = cls._tmp / "remote_docs"
        cls._remote_data = cls._tmp / "remote_data"
        cls._remote_docs.mkdir()
        cls._remote_data.mkdir()

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls._tmp, ignore_errors=True)

    def _make_project(self, name, branch=None):
        p = Project(name=name, alias=name)
        p.folder_base = str(self._tmp)
        p.branch = branch
        p.update()
        return p

    # --- _resolve_remote_folders ---

    def test_no_remote_falls_back_to_folder_root(self):
        """When sources has no documents/data keys, remote folders equal folder_root."""
        p = self._make_project("FlatProj")
        self.assertEqual(p.folder_remote_documents, p.folder_root)
        self.assertEqual(p.folder_remote_data, p.folder_root)

    def test_documents_remote_mirrors_flat_layout(self):
        """documents key in sources sets folder_remote_documents to remote/name."""
        p = self._make_project("FlatProj2")
        p.sources.setdefault("folders", {}).setdefault("remote", {})["documents"] = str(
            self._remote_docs
        )
        p._resolve_remote_folders()
        expected = self._remote_docs / "FlatProj2"
        self.assertEqual(p.folder_remote_documents, expected)

    def test_documents_remote_mirrors_branch_layout(self):
        """With a branch, remote mirrors vault/branch/name structure."""
        p = self._make_project("C001", branch="Consulting")
        p.sources.setdefault("folders", {}).setdefault("remote", {})["documents"] = str(
            self._remote_docs
        )
        p._resolve_remote_folders()
        expected = self._remote_docs / "Consulting" / "C001"
        self.assertEqual(p.folder_remote_documents, expected)

    def test_data_remote_resolved_independently(self):
        """data key resolves folder_remote_data separately from documents."""
        p = self._make_project("DataProj")
        p.sources.setdefault("folders", {}).setdefault("remote", {})["data"] = str(
            self._remote_data
        )
        p._resolve_remote_folders()
        expected = self._remote_data / "DataProj"
        self.assertEqual(p.folder_remote_data, expected)

    # --- _setup_remote_folders ---

    def test_setup_remote_creates_inputs_documents(self):
        """_setup_remote_folders creates inputs/documents under the remote docs root."""
        p = self._make_project("SetupProj")
        p.sources.setdefault("folders", {}).setdefault("remote", {})["documents"] = str(
            self._remote_docs
        )
        p._resolve_remote_folders()
        p._setup_remote_folders()
        self.assertTrue((p.folder_remote_documents / "inputs" / "documents").is_dir())

    def test_setup_remote_creates_inputs_data(self):
        """_setup_remote_folders creates inputs/data under the remote data root."""
        p = self._make_project("SetupProj2")
        p.sources.setdefault("folders", {}).setdefault("remote", {})["data"] = str(
            self._remote_data
        )
        p._resolve_remote_folders()
        p._setup_remote_folders()
        self.assertTrue((p.folder_remote_data / "inputs" / "data").is_dir())

    def test_setup_remote_no_op_when_no_remote(self):
        """_setup_remote_folders is a no-op when remote equals folder_root."""
        p = self._make_project("NoRemoteProj")
        # should not raise
        try:
            p._setup_remote_folders()
        except Exception as exc:
            self.fail(f"_setup_remote_folders raised unexpectedly: {exc}")

    # --- _locate_document_source remote fallback ---

    def test_locate_finds_source_in_remote_when_local_missing(self):
        """_locate_document_source falls back to remote when local is absent."""
        p = self._make_project("LocProj")
        p.folder_root = Path(self._tmp) / "LocProj"
        p.sources.setdefault("folders", {}).setdefault("remote", {})["documents"] = str(
            self._remote_docs
        )
        p._resolve_remote_folders()

        # plant the source in the remote location
        remote_src = (
            p.folder_remote_documents / "inputs" / "documents" / "INVOICE_LocProj_F001"
        )
        remote_src.mkdir(parents=True)

        result = p._locate_document_source(name="INVOICE_LocProj_F001")
        self.assertEqual(result, remote_src)

    def test_locate_raises_with_both_paths_when_neither_exists(self):
        """FileNotFoundError message includes both local and remote paths."""
        p = self._make_project("LocProj2")
        p.folder_root = Path(self._tmp) / "LocProj2"
        p.sources.setdefault("folders", {}).setdefault("remote", {})["documents"] = str(
            self._remote_docs
        )
        p._resolve_remote_folders()

        with self.assertRaises(FileNotFoundError) as ctx:
            p._locate_document_source(name="RECEIPT_LocProj2_F999")
        msg = str(ctx.exception)
        self.assertIn("RECEIPT_LocProj2_F999", msg)
        self.assertIn("inputs/documents", msg.replace("\\", "/"))


class TestProjectBranch(unittest.TestCase):
    """Tests for the branch tier in folder_root."""

    @classmethod
    def setUpClass(cls):
        cls._tmp = Path(tempfile.mkdtemp(prefix="losalamos_branch_"))

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls._tmp, ignore_errors=True)

    def test_new_project_with_branch_creates_nested_folder(self):
        """new_project with branch should create folder_base/branch/name."""
        p = new_project(
            config={
                "folder_base": str(self._tmp),
                "name": "C001",
                "branch": "Consulting",
            }
        )
        expected = self._tmp / "Consulting" / "C001"
        self.assertTrue(expected.is_dir())
        self.assertEqual(Path(p.folder_root), expected)

    def test_new_project_without_branch_flat_layout_unchanged(self):
        """new_project without branch keeps the flat folder_base/name layout."""
        p = new_project(
            config={
                "folder_base": str(self._tmp),
                "name": "FlatProject",
            }
        )
        expected = self._tmp / "FlatProject"
        self.assertTrue(expected.is_dir())
        self.assertEqual(Path(p.folder_root), expected)

    def test_branch_attribute_set_on_project(self):
        """Project.branch should reflect the value passed in config."""
        p = new_project(
            config={
                "folder_base": str(self._tmp),
                "name": "C002",
                "branch": "Research",
            }
        )
        self.assertEqual(p.branch, "Research")

    def test_branch_none_by_default(self):
        """Project.branch should be None when not supplied."""
        p = Project(name="X", alias="x")
        self.assertIsNone(p.branch)

    def test_main_note_inside_folder_root(self):
        """main_note_path must sit directly inside folder_root regardless of branch."""
        p = new_project(
            config={
                "folder_base": str(self._tmp),
                "name": "C003",
                "branch": "Admin",
            }
        )
        self.assertEqual(p.main_note_path, p.folder_root / "C003.md")

    def test_load_project_branch_folder_works(self):
        """load_project should load a project that lives inside a branch sub-folder."""
        new_project(
            config={
                "folder_base": str(self._tmp),
                "name": "C004",
                "branch": "Consulting",
            }
        )
        project_root = self._tmp / "Consulting" / "C004"
        p = load_project(project_folder=project_root)
        self.assertIsInstance(p, Project)
        self.assertEqual(p.name, "C004")

    def test_load_project_with_vault_sets_branch(self):
        """load_project with vault should set branch so folder_root is vault/branch/name."""
        new_project(
            config={
                "folder_base": str(self._tmp),
                "name": "C007",
                "branch": "Consulting",
            }
        )
        project_root = self._tmp / "Consulting" / "C007"
        p = load_project(project_folder=project_root, vault=str(self._tmp))
        self.assertEqual(p.branch, "Consulting")
        self.assertEqual(Path(p.folder_base), self._tmp)
        self.assertEqual(Path(p.folder_root), project_root)

    def test_branch_not_written_to_note(self):
        """branch must not appear as a metadata field in the project note."""
        p = new_project(
            config={
                "folder_base": str(self._tmp),
                "name": "C005",
                "branch": "Consulting",
            }
        )
        self.assertNotIn("branch", p.main_note.metadata)

    def test_existing_branch_folder_raises(self):
        """new_project should raise if the project folder already exists inside the branch."""
        new_project(
            config={
                "folder_base": str(self._tmp),
                "name": "C006",
                "branch": "Consulting",
            }
        )
        with self.assertRaises(ValueError):
            new_project(
                config={
                    "folder_base": str(self._tmp),
                    "name": "C006",
                    "branch": "Consulting",
                }
            )


@unittest.skipIf(
    sys.platform == "win32" and not os.getenv("CI"),
    "LaTeX template tree I/O is slow under Windows AV; runs in CI",
)
class TestAssetDocumentPaths(unittest.TestCase):
    """
    Tests for asset document path layout: TeX source at inputs/documents/{name}/
    for every asset type; sidecar notes at admin/invoices/{name}.md for
    invoice/receipt, inputs/documents/{name}.md for proposal, and
    outputs/{name}.md for reports/preprints.
    """

    @classmethod
    def setUpClass(cls):
        cls._tmp = Path(tempfile.mkdtemp(prefix="losalamos_assetpaths_"))
        cls._project = new_project(
            config={
                "folder_base": str(cls._tmp),
                "name": "PathProject",
                "alias": "PP",
            }
        )
        cls._invoice = cls._project.add_invoice()
        cls._invoice_name = cls._invoice.name
        cls._receipt = cls._project.add_receipt()
        cls._receipt_name = cls._receipt.name
        cls._report = cls._project.add_report()
        cls._report_name = cls._report.name
        cls._preprint = cls._project.add_preprint()
        cls._preprint_name = cls._preprint.name

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls._tmp, ignore_errors=True)

    def test_add_invoice_source_in_inputs_documents(self):
        """add_invoice should create the working tree under inputs/documents/."""
        source = (
            Path(self._project.folder_root)
            / "inputs"
            / "documents"
            / self._invoice_name
        )
        self.assertTrue(source.is_dir(), f"Source folder missing: {source}")

    def test_add_invoice_note_in_admin_invoices(self):
        """add_invoice should place the sidecar note at admin/invoices/{name}.md."""
        note = (
            Path(self._project.folder_root)
            / "admin"
            / "invoices"
            / f"{self._invoice_name}.md"
        )
        self.assertTrue(note.is_file(), f"Invoice note missing: {note}")

    def test_add_invoice_note_not_in_inputs_documents(self):
        """add_invoice() must not place the note under inputs/documents/ anymore
        -- billing paperwork is means work, not end work, so it moved to admin/."""
        wrong = (
            Path(self._project.folder_root)
            / "inputs"
            / "documents"
            / f"{self._invoice_name}.md"
        )
        self.assertFalse(wrong.exists(), f"Invoice note wrongly placed at: {wrong}")

    def test_budget_documents_folder_not_created(self):
        """budget/documents/ must not be auto-created by new_project or add_invoice."""
        self.assertFalse(
            (Path(self._project.folder_root) / "budget" / "documents").exists()
        )

    def test_add_receipt_note_in_admin_invoices(self):
        """add_receipt() should place its note at admin/invoices/{name}.md."""
        note = (
            Path(self._project.folder_root)
            / "admin"
            / "invoices"
            / f"{self._receipt_name}.md"
        )
        self.assertTrue(note.is_file(), f"Receipt note missing: {note}")

    def test_add_report_note_in_outputs(self):
        """add_report() should place the sidecar note at outputs/{name}.md, not inputs/documents/."""
        note = Path(self._project.folder_root) / "outputs" / f"{self._report_name}.md"
        self.assertTrue(note.is_file(), f"Report note missing: {note}")

    def test_add_report_note_not_in_inputs_documents(self):
        """add_report() must not place the note under inputs/documents/."""
        wrong = (
            Path(self._project.folder_root)
            / "inputs"
            / "documents"
            / f"{self._report_name}.md"
        )
        self.assertFalse(wrong.exists(), f"Report note wrongly placed at: {wrong}")

    def test_add_receipt_with_missing_invoice_raises(self):
        """add_receipt(invoice_id=...) should raise FileNotFoundError when the invoice source is absent."""
        with self.assertRaises(FileNotFoundError):
            self._project.add_receipt(invoice_id="F999")

    def test_add_preprint_source_in_inputs_documents(self):
        """add_preprint should create the working tree under inputs/documents/,
        same as every other asset type -- only the note location differs."""
        source = (
            Path(self._project.folder_root)
            / "inputs"
            / "documents"
            / self._preprint_name
        )
        self.assertTrue(source.is_dir(), f"Source folder missing: {source}")

    def test_add_preprint_note_in_outputs(self):
        """add_preprint() should place the sidecar note at outputs/{name}.md,
        same subfolder as add_report() -- not inputs/documents/."""
        note = Path(self._project.folder_root) / "outputs" / f"{self._preprint_name}.md"
        self.assertTrue(note.is_file(), f"Preprint note missing: {note}")

    def test_add_preprint_note_not_in_inputs_documents(self):
        """add_preprint() must not place the note under inputs/documents/."""
        wrong = (
            Path(self._project.folder_root)
            / "inputs"
            / "documents"
            / f"{self._preprint_name}.md"
        )
        self.assertFalse(wrong.exists(), f"Preprint note wrongly placed at: {wrong}")

    def test_add_preprint_is_condensed_into_three_tex_files(self):
        """PREPRINT is in _ASSET_CONDENSED_TYPES, so add_preprint() should
        default to the flattened preamble/metadata/main trio -- no live
        definitions/ (or any other) subfolder tree left behind."""
        doc_folder = (
            Path(self._project.folder_root)
            / "inputs"
            / "documents"
            / self._preprint_name
        )
        tex_files = sorted(p.name for p in doc_folder.glob("*.tex"))
        self.assertEqual(tex_files, ["main.tex", "metadata.tex", "preamble.tex"])
        self.assertFalse((doc_folder / "definitions").exists())

    def test_add_preprint_restores_build_support_files(self):
        """Condensing drops files the TeX never reads; latexmkrc (glossary and
        nomenclature rules), the shipped zipskip.toml and an empty figures
        folder are put back."""
        doc_folder = (
            Path(self._project.folder_root)
            / "inputs"
            / "documents"
            / self._preprint_name
        )
        self.assertTrue((doc_folder / "latexmkrc").is_file())
        self.assertTrue((doc_folder / "zipskip.toml").is_file())
        self.assertTrue((doc_folder / "figures").is_dir())

    def test_add_preprint_patches_identity_fields_in_metadata_tex(self):
        """PrePrint has no project.tex, so \\DocVersion/\\DocFileID/\\DocType
        must land in metadata.tex instead -- same fields, same naming/
        versioning logic as the Professional branch's project.tex. \\DocTitle
        must NOT be patched: an article's title isn't the project's title."""
        metadata_tex = (
            Path(self._project.folder_root)
            / "inputs"
            / "documents"
            / self._preprint_name
            / "metadata.tex"
        )
        content = metadata_tex.read_text(encoding="utf-8")
        file_id = self._preprint_name.rsplit("_", 1)[-1]
        self.assertIn(f"\\newcommand{{\\DocFileID}}{{{file_id}}}", content)
        self.assertIn("\\newcommand{\\DocVersion}{001}", content)
        self.assertIn("\\newcommand{\\DocType}{Preprint}", content)
        self.assertIn("\\newcommand{\\DocTitle}{[Article Title]}", content)


@unittest.skipIf(
    sys.platform == "win32" and not os.getenv("CI"),
    "LaTeX template tree I/O is slow under Windows AV; runs in CI",
)
class TestAssetInvoiceFolderBackwardCompat(unittest.TestCase):
    """admin/invoices must be created on demand for projects that predate it."""

    @classmethod
    def setUpClass(cls):
        cls._tmp = Path(tempfile.mkdtemp(prefix="losalamos_invoicecompat_"))
        cls._project = new_project(
            config={
                "folder_base": str(cls._tmp),
                "name": "OldProject",
                "alias": "OP",
            }
        )
        # simulate a project created before admin/invoices was a standard folder
        shutil.rmtree(Path(cls._project.folder_root) / "admin" / "invoices")
        cls._invoice = cls._project.add_invoice()

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls._tmp, ignore_errors=True)

    def test_add_invoice_recreates_missing_admin_invoices_folder(self):
        """add_invoice() must not fail when admin/invoices is absent -- it is
        created on demand instead of requiring new_project()/setup() to have
        run since the folder became standard."""
        note = (
            Path(self._project.folder_root)
            / "admin"
            / "invoices"
            / f"{self._invoice.name}.md"
        )
        self.assertTrue(note.is_file(), f"Invoice note missing: {note}")


@unittest.skipIf(
    sys.platform == "win32" and not os.getenv("CI"),
    "LaTeX template tree I/O is slow under Windows AV; runs in CI",
)
class TestAddInvoiceCopyFrom(unittest.TestCase):
    """add_invoice(copy_from=...) -- seeding a new invoice from a previous one."""

    @classmethod
    def setUpClass(cls):
        cls._tmp = Path(tempfile.mkdtemp(prefix="losalamos_invoicecopy_"))
        cls._project = new_project(
            config={
                "folder_base": str(cls._tmp),
                "name": "CopyProject",
                "alias": "CP",
            }
        )
        cls._invoice1 = cls._project.add_invoice()
        cls._file_id_1 = cls._invoice1.name.rsplit("_", 1)[-1]
        cls._folder_1 = cls._project._locate_document_source(name=cls._invoice1.name)

        # mark the source folder with content no standard overlay would add,
        # to prove it was copied rather than freshly templated
        (cls._folder_1 / "CUSTOM_MARKER.txt").write_text(
            "installment-1", encoding="utf-8"
        )

        # simulate invoice1 having been rebuilt (and thus bumped) before
        # invoice2 is created from it -- the copy must not inherit this
        project_tex = cls._folder_1 / "definitions" / "project.tex"
        project_tex.write_text(
            project_tex.read_text(encoding="utf-8").replace(
                "\\newcommand{\\DocVersion}{001}", "\\newcommand{\\DocVersion}{005}"
            ),
            encoding="utf-8",
        )

        cls._invoice2 = cls._project.add_invoice(copy_from=cls._file_id_1)
        cls._folder_2 = cls._project._locate_document_source(name=cls._invoice2.name)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls._tmp, ignore_errors=True)

    def test_marker_file_copied(self):
        """A file with no standard-overlay counterpart must still be copied
        from invoice1's folder into invoice2's -- proof copy_from pulls the
        whole working tree, not just the overlay set."""
        marker = self._folder_2 / "CUSTOM_MARKER.txt"
        self.assertTrue(marker.is_file())
        self.assertEqual(marker.read_text(encoding="utf-8"), "installment-1")

    def test_version_reset_to_default_not_copied(self):
        """Even though the source invoice was at version 005, the copy must
        land on 001 -- _patch_project_tex always overwrites it post-copy."""
        version = self._project._read_doc_version(doc_folder=self._folder_2)
        self.assertEqual(version, "001")

    def test_copy_from_missing_invoice_raises(self):
        with self.assertRaises(FileNotFoundError):
            self._project.add_invoice(copy_from="F999")


@unittest.skipIf(
    sys.platform == "win32" and not os.getenv("CI"),
    "LaTeX template tree I/O is slow under Windows AV; runs in CI",
)
class TestAddInflowTransfer(unittest.TestCase):
    """Project.add_inflow_transfer() creates a transfer note plus its invoice/receipt pair."""

    @classmethod
    def setUpClass(cls):
        cls._tmp = Path(tempfile.mkdtemp(prefix="losalamos_inflow_"))
        cls._project = new_project(
            config={
                "folder_base": str(cls._tmp),
                "name": "InflowProject",
                "alias": "IP",
            }
        )
        cls._transfer, cls._invoice, cls._receipt = cls._project.add_inflow_transfer(
            value=1500.0,
            date="2026-09-02",
            payer="Acme Corp",
            receiver="Jane Doe",
        )

        # A standalone source invoice to copy_invoice_from -- deliberately not
        # cls._invoice itself, since that one already has cls._receipt built
        # from it; marking it after the fact would retroactively break
        # test_receipt_linked_to_invoice's invoice-files-subset-of-receipt-files
        # check (receipt1 was built before the marker existed).
        cls._source_invoice = cls._project.add_invoice()
        cls._source_invoice_folder = cls._project._locate_document_source(
            name=cls._source_invoice.name
        )
        (cls._source_invoice_folder / "CUSTOM_MARKER.txt").write_text(
            "installment-1", encoding="utf-8"
        )
        cls._source_file_id = cls._source_invoice.name.rsplit("_", 1)[-1]

        cls._transfer2, cls._invoice2, cls._receipt2 = cls._project.add_inflow_transfer(
            value=1500.0,
            date="2026-10-02",
            payer="Acme Corp",
            receiver="Jane Doe",
            copy_invoice_from=cls._source_file_id,
        )
        cls._invoice2_folder = cls._project._locate_document_source(
            name=cls._invoice2.name
        )

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls._tmp, ignore_errors=True)

    def test_returns_transfer_invoice_receipt(self):
        self.assertEqual(self._transfer.metadata.get("note_type"), "transfer")
        self.assertTrue(self._invoice.name.startswith("INVOICE_"))
        self.assertTrue(self._receipt.name.startswith("RECEIPT_"))

    def test_transfer_fields_stored(self):
        self.assertEqual(self._transfer.metadata.get("direction"), "inflow")
        self.assertEqual(self._transfer.metadata.get("status"), "expected")
        self.assertEqual(self._transfer.metadata.get("value"), 1500.0)
        self.assertEqual(self._transfer.metadata.get("payer"), '"[[Acme Corp]]"')
        self.assertEqual(self._transfer.metadata.get("receiver"), '"[[Jane Doe]]"')

    def test_transfer_links_invoice_and_receipt(self):
        self.assertEqual(
            self._transfer.metadata.get("file_invoice"),
            f'"[[{self._invoice.name}]]"',
        )
        self.assertEqual(
            self._transfer.metadata.get("file_receipt"),
            f'"[[{self._receipt.name}]]"',
        )

    def test_links_persisted_on_disk(self):
        """The transfer note's updated links must be saved, not just in memory."""
        note_file = (
            Path(self._project.folder_root)
            / "budget"
            / "inflows"
            / f"{self._transfer.metadata['name']}.md"
        )
        content = note_file.read_text(encoding="utf-8")
        self.assertIn(f"[[{self._invoice.name}]]", content)
        self.assertIn(f"[[{self._receipt.name}]]", content)

    def test_receipt_linked_to_invoice(self):
        """add_receipt(invoice_id=...) should inherit the invoice's file overlays."""
        receipt_folder = self._project._locate_document_source(name=self._receipt.name)
        invoice_folder = self._project._locate_document_source(name=self._invoice.name)
        invoice_files = {
            p.relative_to(invoice_folder).as_posix()
            for p in invoice_folder.rglob("*")
            if p.is_file() and p.name != "main.tex"
        }
        receipt_files = {
            p.relative_to(receipt_folder).as_posix()
            for p in receipt_folder.rglob("*")
            if p.is_file() and p.name != "main.tex"
        }
        self.assertTrue(invoice_files.issubset(receipt_files))

    def test_copy_invoice_from_seeds_second_installment(self):
        """add_inflow_transfer(copy_invoice_from=...) must seed invoice2 from
        invoice1's working tree (marker file present), and the paired
        receipt2 inherits it transitively via its own invoice_id -- no
        separate copy step needed for the receipt."""
        marker_in_invoice2 = self._invoice2_folder / "CUSTOM_MARKER.txt"
        self.assertTrue(marker_in_invoice2.is_file())
        self.assertEqual(
            marker_in_invoice2.read_text(encoding="utf-8"), "installment-1"
        )

        receipt2_folder = self._project._locate_document_source(
            name=self._receipt2.name
        )
        self.assertTrue((receipt2_folder / "CUSTOM_MARKER.txt").is_file())

    def test_copy_invoice_from_still_resets_version(self):
        version = self._project._read_doc_version(doc_folder=self._invoice2_folder)
        self.assertEqual(version, "001")


class TestLocateDocumentSource(unittest.TestCase):
    """Tests for Project._locate_document_source."""

    @classmethod
    def setUpClass(cls):
        cls._tmp = Path(tempfile.mkdtemp(prefix="losalamos_locdoc_"))
        cls._inputs_docs = cls._tmp / "MyProject" / "inputs" / "documents"
        cls._inputs_docs.mkdir(parents=True)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls._tmp, ignore_errors=True)

    def _make_project(self):
        p = Project(name="MyProject", alias="MP")
        p.folder_root = str(self._tmp / "MyProject")
        return p

    def test_finds_existing_source_folder(self):
        """_locate_document_source should return the path when the folder exists."""
        (self._inputs_docs / "INVOICE_MyProject_F001").mkdir(exist_ok=True)
        p = self._make_project()
        result = p._locate_document_source(name="INVOICE_MyProject_F001")
        self.assertTrue(result.is_dir())
        self.assertEqual(result.name, "INVOICE_MyProject_F001")

    def test_missing_folder_raises_file_not_found(self):
        """_locate_document_source should raise FileNotFoundError when absent."""
        p = self._make_project()
        with self.assertRaises(FileNotFoundError):
            p._locate_document_source(name="INVOICE_MyProject_F999")

    def test_error_message_contains_name(self):
        """FileNotFoundError message should include the document name."""
        p = self._make_project()
        with self.assertRaises(FileNotFoundError) as ctx:
            p._locate_document_source(name="RECEIPT_MyProject_F042")
        self.assertIn("RECEIPT_MyProject_F042", str(ctx.exception))

    def test_returns_path_object(self):
        """_locate_document_source should return a pathlib.Path."""
        (self._inputs_docs / "PROPOSAL_MyProject_F002").mkdir(exist_ok=True)
        p = self._make_project()
        result = p._locate_document_source(name="PROPOSAL_MyProject_F002")
        self.assertIsInstance(result, Path)


# ***********************************************************************
# SCRIPT
# ***********************************************************************


def _make_bare_project(tmp_root, name="testproj"):
    """Create a minimal project folder with the required subfolder tree."""
    folder_base = tmp_root / "base"
    folder_base.mkdir(parents=True, exist_ok=True)
    pj = Project(name=name, alias="TP")
    pj.folder_base = str(folder_base)
    pj.update()
    pj.setup()
    return pj


class TestAddTransfer(unittest.TestCase):
    """Project.add_transfer() creates a NoteTransfer in the right subfolder."""

    @classmethod
    def setUpClass(cls):
        cls._tmp = Path(tempfile.mkdtemp(prefix="transfer_add_"))
        cls._pj = _make_bare_project(cls._tmp)
        cls._note = cls._pj.add_transfer(
            direction="inflow",
            date="2026-09-02",
            account="main-account",
            value=1500.0,
            status="executed",
            protocol="pix",
            payer="Acme Corp",
            receiver="Jane Doe",
        )
        cls._note_file = (
            Path(cls._pj.folder_root)
            / "budget"
            / "inflows"
            / f"{cls._note.metadata['name']}.md"
        )

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls._tmp, ignore_errors=True)

    def test_note_file_exists_in_inflows(self):
        inflows = Path(self._pj.folder_root) / "budget" / "inflows"
        md_files = list(inflows.glob("*.md"))
        self.assertEqual(len(md_files), 1)

    def test_note_type_is_transfer(self):
        self.assertEqual(self._note.metadata.get("note_type"), "transfer")

    def test_direction_stored(self):
        self.assertEqual(self._note.metadata.get("direction"), "inflow")

    def test_account_stored(self):
        self.assertEqual(self._note.metadata.get("account"), "main-account")

    def test_value_stored(self):
        self.assertEqual(self._note.metadata.get("value"), 1500.0)

    def test_method_defaults_to_manual(self):
        self.assertEqual(self._note.metadata.get("method"), "manual")

    def test_payer_wiki_linked(self):
        self.assertEqual(self._note.metadata.get("payer"), '"[[Acme Corp]]"')

    def test_receiver_wiki_linked(self):
        self.assertEqual(self._note.metadata.get("receiver"), '"[[Jane Doe]]"')

    def test_definitions_section_stripped_on_disk(self):
        """The materialized note must not carry the template's ## Definitions
        field cheat-sheet -- add_transfer() strips it before saving."""
        content = self._note_file.read_text(encoding="utf-8")
        self.assertNotIn("## Definitions", content)

    def test_outflow_goes_to_outflows_folder(self):
        pj = _make_bare_project(self._tmp, name="outproj")
        pj.add_transfer(
            direction="outflow",
            date="2026-09-02",
            account="expenses",
            value=200.0,
        )
        outflows = Path(pj.folder_root) / "budget" / "outflows"
        self.assertTrue(any(outflows.glob("*.md")))

    def test_invalid_direction_raises(self):
        with self.assertRaises(ValueError):
            self._pj.add_transfer(
                direction="sideways",
                date="2026-09-02",
                account="x",
                value=0,
            )

    def test_transfer_id_increments(self):
        pj = _make_bare_project(self._tmp, name="incproj")
        n1 = pj.add_transfer(
            direction="inflow", date="2026-09-02", account="a", value=10
        )
        n2 = pj.add_transfer(
            direction="inflow", date="2026-09-02", account="b", value=20
        )
        id1 = n1.metadata.get("name", "").split("_")[-1]
        id2 = n2.metadata.get("name", "").split("_")[-1]
        self.assertNotEqual(id1, id2)


class TestGetTransfers(unittest.TestCase):
    """Project.get_transfers() returns a DataFrame of all transfer notes."""

    @classmethod
    def setUpClass(cls):
        cls._tmp = Path(tempfile.mkdtemp(prefix="transfer_get_"))
        cls._pj = _make_bare_project(cls._tmp)
        cls._pj.add_transfer(
            direction="inflow", date="2026-09-01", account="a", value=100
        )
        cls._pj.add_transfer(
            direction="outflow", date="2026-09-02", account="b", value=50
        )
        cls._df = cls._pj.get_transfers()

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls._tmp, ignore_errors=True)

    def test_returns_dataframe(self):
        self.assertIsInstance(self._df, pd.DataFrame)

    def test_row_count_matches(self):
        self.assertEqual(len(self._df), 2)

    def test_expected_columns_present(self):
        expected = {
            "name",
            "date",
            "direction",
            "status",
            "account",
            "value",
            "currency",
            "commitment",
            "recurrence",
            "method",
            "protocol",
            "payer",
            "receiver",
            "domain",
            "category",
            "subcategory",
            "related_asset",
            "file_bill",
            "file_invoice",
            "file_receipt",
            "file_proof",
        }
        self.assertTrue(expected.issubset(set(self._df.columns)))

    def test_both_directions_present(self):
        directions = set(self._df["direction"].tolist())
        self.assertIn("inflow", directions)
        self.assertIn("outflow", directions)

    def test_empty_when_no_transfers(self):
        pj = _make_bare_project(self._tmp, name="emptyproj")
        df = pj.get_transfers()
        self.assertEqual(len(df), 0)


class TestUpdateTransfer(unittest.TestCase):
    """Project.update_transfer() changes status/date on disk and keeps the rest."""

    @classmethod
    def setUpClass(cls):
        cls._tmp = Path(tempfile.mkdtemp(prefix="transfer_update_"))
        cls._pj = _make_bare_project(cls._tmp)
        note = cls._pj.add_transfer(
            direction="inflow",
            date="2026-09-01",
            account="a",
            value=100,
            status="expected",
            payer="Acme Corp",
        )
        cls._name = note.metadata["name"]

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls._tmp, ignore_errors=True)

    def _row(self):
        df = self._pj.get_transfers()
        return df[df["name"] == self._name].iloc[0]

    def test_status_and_date_updated_on_disk(self):
        self._pj.update_transfer(name=self._name, status="executed", date="2026-09-05")
        row = self._row()
        self.assertEqual(row["status"], "executed")
        self.assertEqual(str(row["date"]), "2026-09-05")

    def test_none_fields_and_others_kept(self):
        before = self._row()
        self._pj.update_transfer(name=self._name, status="issued")
        after = self._row()
        self.assertEqual(str(after["date"]), str(before["date"]))
        self.assertEqual(after["value"], before["value"])

    def test_wiki_links_stay_quoted(self):
        """Unquoted [[...]] would be parsed back as a nested YAML list."""
        self._pj.update_transfer(name=self._name, status="executed")
        content = self._pj._locate_transfer_note(name=self._name).read_text(
            encoding="utf-8"
        )
        self.assertIn('payer: "[[Acme Corp]]"', content)

    def test_unknown_name_raises(self):
        with self.assertRaises(FileNotFoundError):
            self._pj.update_transfer(name="INFLOW_nope_T999", status="executed")


class TestGetLatestTransfer(unittest.TestCase):
    """Project.get_latest_transfer() -- 'copy from previous' lookup."""

    @classmethod
    def setUpClass(cls):
        cls._tmp = Path(tempfile.mkdtemp(prefix="transfer_latest_"))
        cls._pj = _make_bare_project(cls._tmp)
        cls._pj.add_transfer(
            direction="inflow",
            date="2026-09-01",
            account="a",
            value=100,
            payer="Acme Corp",
            receiver="Jane Doe",
        )
        cls._pj.add_transfer(
            direction="inflow",
            date="2026-10-01",
            account="a",
            value=200,
            payer="Acme Corp",
            receiver="Jane Doe",
        )
        cls._pj.add_transfer(
            direction="outflow", date="2026-09-02", account="b", value=50
        )

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls._tmp, ignore_errors=True)

    def test_returns_most_recently_created_of_direction(self):
        """With two inflows, the second one (higher T-id) must win, not the
        one with the later calendar date -- order is creation order."""
        latest = self._pj.get_latest_transfer(direction="inflow")
        # get_transfers() reads fields back from disk as plain strings --
        # same behavior copy-from-previous callers must account for.
        self.assertEqual(str(latest["value"]), "200")

    def test_direction_filtering(self):
        latest = self._pj.get_latest_transfer(direction="outflow")
        self.assertEqual(str(latest["value"]), "50")

    def test_direction_case_insensitive(self):
        latest = self._pj.get_latest_transfer(direction="INFLOW")
        self.assertEqual(str(latest["value"]), "200")

    def test_empty_dict_when_no_transfer_of_direction(self):
        pj = _make_bare_project(self._tmp, name="nooutflowproj")
        pj.add_transfer(direction="inflow", date="2026-09-01", account="a", value=1)
        self.assertEqual(pj.get_latest_transfer(direction="outflow"), {})

    def test_empty_dict_when_no_transfers_at_all(self):
        pj = _make_bare_project(self._tmp, name="emptylatestproj")
        self.assertEqual(pj.get_latest_transfer(direction="inflow"), {})


class TestFigures(unittest.TestCase):
    """
    Project figure management: add_figure, get_figures, template lookup.

    build_figure is not covered here: it requires Inkscape, which the CI
    machine lacks.
    """

    @classmethod
    def setUpClass(cls):
        cls._tmp_root = tempfile.mkdtemp(prefix="losalamos_fig_")
        cls.pj = new_project(
            config={"name": "FigProject", "folder_base": cls._tmp_root}
        )
        cls.folder = Path(cls.pj.folder_root) / "inputs/figures"
        cls.fig_a = cls.pj.add_figure(name="fig_a", frame="M")
        cls.fig_b = cls.pj.add_figure(name="maps/fig_b", template="story")
        # an svg without sidecar (e.g. a built output) is not a figure
        (cls.folder / "maps/fig_b_en.svg").write_text("<svg/>", encoding="utf-8")

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls._tmp_root, ignore_errors=True)

    def test_default_template_sidecar(self):
        params = self.fig_a.read_params()
        self.assertEqual(params["template"], "chennai")
        self.assertEqual(params["defaults"]["crop_id"], "M")
        self.assertEqual(params["defaults"]["hide_layers"], ["frames"])
        self.assertTrue((self.folder / "fig_a.svg").is_file())

    def test_get_figures_recursive(self):
        df = self.pj.get_figures()
        self.assertEqual(list(df["name"]), ["fig_a", "maps/fig_b"])
        self.assertEqual(list(df["template"]), ["chennai", "story"])

    def test_add_figure_rejects_bad_input(self):
        cases = [
            dict(name="../escape"),
            dict(name=""),
            dict(name="x", frame="ZZ"),
            dict(name="y", template="nope"),
        ]
        for kwargs in cases:
            with self.subTest(**kwargs):
                with self.assertRaises(ValueError):
                    self.pj.add_figure(**kwargs)

    def test_add_figure_existing_raises(self):
        with self.assertRaises(FileExistsError):
            self.pj.add_figure(name="fig_a")

    def test_sources_override(self):
        user_lib = Path(self._tmp_root) / "drawings"
        user_lib.mkdir(exist_ok=True)
        (user_lib / "_chennai.svg").write_text("<svg/>", encoding="utf-8")

        original = self.pj.sources
        self.pj.sources = {
            "templates": {"figures": {"default": "story", "folder": str(user_lib)}}
        }
        try:
            self.assertEqual(self.pj.get_figure_template_default(), "story")
            templates = self.pj.get_figure_templates()
            self.assertEqual(templates["chennai"], user_lib / "_chennai.svg")
            self.assertIn("wien", templates)
        finally:
            self.pj.sources = original

    def test_sources_blank_keys_fall_back(self):
        original = self.pj.sources
        self.pj.sources = {"templates": {"figures": {"default": "", "folder": ""}}}
        try:
            self.assertEqual(self.pj.get_figure_template_default(), "chennai")
            self.assertIn("chennai", self.pj.get_figure_templates())
        finally:
            self.pj.sources = original


class TestZipSkip(unittest.TestCase):
    """The optional zipskip file prunes the document source zip."""

    def setUp(self):
        self._tmp = Path(tempfile.mkdtemp(prefix="losalamos_zipskip_"))
        self._doc = self._tmp / "doc"
        for rel in (
            "main.tex",
            "data/cache/a.bin",
            "data/keep.csv",
            "figs/x/raw/r.png",
            "deep/t.parquet",
            "notes.xlsx",
        ):
            path = self._doc / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("x")

    def tearDown(self):
        shutil.rmtree(self._tmp, ignore_errors=True)

    def _zip_names(self, skip):
        dst = self._tmp / "out.zip"
        Project._zip_with_tqdm(
            Project.__new__(Project), src_root=self._doc, dst_zip=dst, skip=skip
        )
        with zipfile.ZipFile(dst) as zf:
            return sorted(zf.namelist())

    def test_no_zipskip_file_skips_nothing(self):
        self.assertEqual(Project._load_zip_skip(doc_folder=self._doc), set())

    def test_folders_and_glob_files_are_skipped(self):
        outside = (self._tmp / "outside.txt").as_posix()
        absolute = (self._doc / "notes.xlsx").as_posix()
        (self._doc / "zipskip.toml").write_text(
            'folders = ["data/cache", "figs/*/raw"]\n'
            f'files = ["**/*.parquet", "{absolute}", "{outside}"]\n'
        )
        skip = Project._load_zip_skip(doc_folder=self._doc)
        self.assertEqual(
            self._zip_names(skip=skip),
            ["data/keep.csv", "main.tex", "zipskip.toml"],
        )

    def test_kind_mismatch_is_ignored(self):
        """A file listed under ``folders`` is not skipped."""
        (self._doc / "zipskip.json").write_text('{"folders": ["notes.xlsx"]}')
        self.assertEqual(Project._load_zip_skip(doc_folder=self._doc), set())


class TestDocumentExtras(unittest.TestCase):
    """Project._apply_document_extras copies the all/type extras folders."""

    def setUp(self):
        self._tmp = Path(tempfile.mkdtemp(prefix="losalamos_extras_"))
        self._pj = _make_bare_project(self._tmp)
        self._doc = self._tmp / "doc"
        self._doc.mkdir()
        (self._doc / "main.tex").write_text("tex")
        self._all = self._tmp / "extras_all"
        self._type = self._tmp / "extras_preprint"
        (self._all / ".claude").mkdir(parents=True)
        (self._all / ".claude" / "settings.json").write_text("{}")
        (self._all / "CLAUDE.md").write_text("all")
        self._type.mkdir()
        (self._type / "CLAUDE.md").write_text("preprint")

    def tearDown(self):
        shutil.rmtree(self._tmp, ignore_errors=True)

    def _set_extras(self, extras):
        self._pj.sources = {"templates": {"documents": {"extras": extras}}}

    def test_all_then_type_with_hidden_files(self):
        self._set_extras({"all": str(self._all), "preprint": str(self._type)})
        copied = self._pj._apply_document_extras(
            doc_folder=self._doc, asset_type="PREPRINT"
        )
        self.assertEqual(copied, [self._all, self._type])
        self.assertEqual((self._doc / "CLAUDE.md").read_text(), "preprint")
        self.assertTrue((self._doc / ".claude" / "settings.json").is_file())
        self.assertEqual((self._doc / "main.tex").read_text(), "tex")

    def test_other_type_gets_only_all(self):
        self._set_extras({"all": str(self._all), "preprint": str(self._type)})
        self._pj._apply_document_extras(doc_folder=self._doc, asset_type="REPORT")
        self.assertEqual((self._doc / "CLAUDE.md").read_text(), "all")

    def test_empty_or_missing_copies_nothing(self):
        self._set_extras({"all": "", "preprint": ""})
        self.assertEqual(
            self._pj._apply_document_extras(
                doc_folder=self._doc, asset_type="PREPRINT"
            ),
            [],
        )
        self._pj.sources = {}
        self.assertEqual(
            self._pj._apply_document_extras(
                doc_folder=self._doc, asset_type="PREPRINT"
            ),
            [],
        )
        self.assertFalse((self._doc / "CLAUDE.md").exists())

    def test_invalid_folder_raises(self):
        self._set_extras({"all": str(self._tmp / "nope")})
        with self.assertRaises(NotADirectoryError):
            self._pj._apply_document_extras(doc_folder=self._doc, asset_type="PREPRINT")


if __name__ == "__main__":
    unittest.main()
