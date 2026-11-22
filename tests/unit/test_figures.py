"""
Unit tests for FigureSVG: temp working copy and JSON sidecar logic.

Export methods (to_image, to_pdf, to_svg, and the export part of build)
are not tested here because they require Inkscape available in PATH,
which the CI machine lacks — covered by benchmarks instead.
"""

import shutil
import tempfile
import unittest
from pathlib import Path

from losalamos.figures import FIGURE_PARAMS, FigureSVG

_MINIMAL_SVG = """\
<?xml version="1.0" encoding="utf-8"?>
<svg xmlns="http://www.w3.org/2000/svg"
     xmlns:inkscape="http://www.inkscape.org/namespaces/inkscape"
     width="100" height="100">
</svg>
"""

# Template-like drawing: a content layer plus a frames layer with two crop rects
_FRAMES_SVG = """\
<?xml version="1.0" encoding="utf-8"?>
<svg xmlns="http://www.w3.org/2000/svg"
     xmlns:inkscape="http://www.inkscape.org/namespaces/inkscape"
     width="100mm" height="100mm" viewBox="0 0 100 100">
  <g id="layer_main" inkscape:groupmode="layer" inkscape:label="main">
    <circle id="c1" cx="50" cy="50" r="10"/>
  </g>
  <g id="layer_frames" inkscape:groupmode="layer" inkscape:label="frames">
    <rect id="S" inkscape:label="S" x="0" y="0" width="40" height="40"/>
    <rect id="M" inkscape:label="M" x="0" y="0" width="80" height="80"/>
  </g>
</svg>
"""


def _make_svg_fig(tmp_root, name="test"):
    """Write a minimal SVG file and return a loaded FigureSVG."""
    svg_path = tmp_root / f"{name}.svg"
    svg_path.write_text(_MINIMAL_SVG, encoding="utf-8")
    fig = FigureSVG(name=name, alias="F")
    fig.load_data(file_data=svg_path)
    return fig


class TestTempWorkingCopy(unittest.TestCase):
    """FigureSVG._temp_working_copy guarantees copy, swap, restore, and cleanup."""

    @classmethod
    def setUpClass(cls):
        cls._tmp = Path(tempfile.mkdtemp(prefix="figsvg_test_"))
        cls._fig = _make_svg_fig(cls._tmp)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls._tmp, ignore_errors=True)

    def test_file_data_swapped_inside_context(self):
        original = self._fig.file_data
        with self._fig._temp_working_copy() as dst:
            self.assertNotEqual(self._fig.file_data, original)
            self.assertEqual(self._fig.file_data, dst)

    def test_copy_is_in_a_different_directory(self):
        original = self._fig.file_data
        with self._fig._temp_working_copy() as dst:
            self.assertNotEqual(dst.parent, original.parent)

    def test_copy_has_same_suffix(self):
        original = self._fig.file_data
        with self._fig._temp_working_copy() as dst:
            self.assertEqual(dst.suffix, original.suffix)

    def test_copy_file_exists_inside_context(self):
        with self._fig._temp_working_copy() as dst:
            self.assertTrue(dst.is_file())

    def test_file_data_restored_after_context(self):
        original = self._fig.file_data
        with self._fig._temp_working_copy():
            pass
        self.assertEqual(self._fig.file_data, original)

    def test_temp_dir_deleted_after_context(self):
        captured_dir = []
        with self._fig._temp_working_copy() as dst:
            captured_dir.append(dst.parent)
        self.assertFalse(captured_dir[0].exists())

    def test_file_data_restored_on_exception(self):
        original = self._fig.file_data
        try:
            with self._fig._temp_working_copy():
                raise RuntimeError("simulated failure")
        except RuntimeError:
            pass
        self.assertEqual(self._fig.file_data, original)

    def test_temp_dir_deleted_on_exception(self):
        captured_dir = []
        try:
            with self._fig._temp_working_copy() as dst:
                captured_dir.append(dst.parent)
                raise RuntimeError("simulated failure")
        except RuntimeError:
            pass
        self.assertFalse(captured_dir[0].exists())

    def test_custom_suffix_applied(self):
        with self._fig._temp_working_copy(suffix=".tmp") as dst:
            self.assertEqual(dst.suffix, ".tmp")


class TestFigureSidecar(unittest.TestCase):
    """FigureSVG sidecar logic: frames, variant resolution, validation, naming."""

    @classmethod
    def setUpClass(cls):
        cls._tmp = Path(tempfile.mkdtemp(prefix="figsvg_sidecar_"))
        svg_path = cls._tmp / "fig.svg"
        svg_path.write_text(_FRAMES_SVG, encoding="utf-8")
        cls._fig = FigureSVG(name="fig", alias="F")
        cls._fig.load_data(file_data=svg_path)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls._tmp, ignore_errors=True)

    def _variant(self, **kwargs):
        return {**FIGURE_PARAMS, **kwargs}

    # frames
    # -------------------------------------------------------------------

    def test_get_frames_in_document_order(self):
        self.assertEqual(self._fig.get_frames(), ["S", "M"])

    def test_get_frames_missing_layer_is_empty(self):
        self.assertEqual(self._fig.get_frames(label="nope"), [])

    # resolve_variants
    # -------------------------------------------------------------------

    def test_resolve_precedence(self):
        params = {
            "defaults": {"dpi": 150, "crop_id": "M"},
            "variants": [{"suffix": "en", "crop_id": "S"}],
        }
        (v,) = FigureSVG.resolve_variants(params=params)
        self.assertEqual(v["figure_format"], FIGURE_PARAMS["figure_format"])
        self.assertEqual(v["dpi"], 150)
        self.assertEqual(v["crop_id"], "S")
        self.assertEqual(v["suffix"], "en")

    def test_resolve_format_list_expands(self):
        params = {
            "defaults": {"figure_format": ["png", "pdf"]},
            "variants": [{"suffix": "en"}, {"suffix": "pt"}],
        }
        resolved = FigureSVG.resolve_variants(params=params)
        pairs = [(v["suffix"], v["figure_format"]) for v in resolved]
        self.assertEqual(
            pairs, [("en", "png"), ("en", "pdf"), ("pt", "png"), ("pt", "pdf")]
        )

    def test_resolve_flat_params(self):
        # build_figures param file format: no defaults, no variants
        params = {"figure_format": "pdf", "crop_id": "M", "unknown": 1}
        (v,) = FigureSVG.resolve_variants(params=params)
        self.assertEqual(v["figure_format"], "pdf")
        self.assertEqual(v["crop_id"], "M")
        self.assertNotIn("unknown", v)

    # output naming
    # -------------------------------------------------------------------

    def test_output_file_naming(self):
        v = self._variant(figure_format="jpeg", suffix="en")
        out = FigureSVG.get_output_file(file_svg=self._fig.file_data, variant=v)
        self.assertEqual(out, self._fig.file_data.parent / "fig_en.jpeg")

        v = self._variant(figure_format="pdf")
        out = FigureSVG.get_output_file(
            file_svg=self._fig.file_data, variant=v, folder=self._tmp / "out"
        )
        self.assertEqual(out, self._tmp / "out" / "fig.pdf")

    # validation
    # -------------------------------------------------------------------

    def test_validate_accepts_valid_variant(self):
        v = self._variant(crop_id="M", hide_layers=["frames"], show_layers=["main"])
        self.assertIsNone(self._fig.validate_variant(variant=v))

    def test_validate_reports_all_problems(self):
        v = self._variant(
            figure_format="svg", crop_id="ZZ", hide_layers=["ghost"], suffix=None
        )
        with self.assertRaises(ValueError) as ctx:
            self._fig.validate_variant(variant=v)
        msg = str(ctx.exception)
        self.assertIn("ghost", msg)
        self.assertIn("ZZ", msg)
        self.assertIn("suffix", msg)

    def test_validate_unknown_format(self):
        with self.assertRaises(ValueError):
            self._fig.validate_variant(variant=self._variant(figure_format="gif"))

    def test_build_fails_before_export(self):
        # validation runs before any Inkscape call, so this needs no Inkscape
        params = {"defaults": {"crop_id": "ZZ"}}
        with self.assertRaises(ValueError):
            self._fig.build(params=params)

    # sidecar file
    # -------------------------------------------------------------------

    def test_params_round_trip(self):
        params = {"template": "x", "defaults": {"figure_format": ["png", "pdf"]}}
        file_params = self._fig.write_params(params=params)
        self.assertEqual(file_params, self._tmp / "fig.json")
        self.assertEqual(self._fig.read_params(), params)


if __name__ == "__main__":
    unittest.main()
