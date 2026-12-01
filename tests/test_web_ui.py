"""Static consistency checks between the Web UI assets and the Python protocol catalog."""

from __future__ import annotations

import pathlib
import re
import unittest

from d10_configurator.protocol import STANDARD_BUTTON_SPECS

WEB_UI = pathlib.Path(__file__).resolve().parents[1] / "d10_configurator" / "web_ui"


def _js_object(name: str) -> dict[str, str]:
    src = (WEB_UI / "app.js").read_text(encoding="utf-8")
    m = re.search(rf"const {name} = \{{(.*?)\}};", src, re.S)
    assert m, f"{name} not found in app.js"
    return dict(re.findall(r'(\w+):\s*"([^"]+)"', m.group(1)))


def _preview_to_std_key() -> dict[str, str]:
    return _js_object("PREVIEW_TO_STD_KEY")


class WebUiConsistencyTests(unittest.TestCase):
    def test_every_diagram_control_maps_to_a_real_catalog_button(self) -> None:
        mapping = _preview_to_std_key()
        catalog_keys = {b.key for b in STANDARD_BUTTON_SPECS}

        bad_values = {k: v for k, v in mapping.items() if v not in catalog_keys}
        self.assertEqual(bad_values, {}, "PREVIEW_TO_STD_KEY values must be catalog keys")

        svg_src = (WEB_UI / "controller_svg.js").read_text(encoding="utf-8")
        svg_ctrls = set(re.findall(r'class="ctrl-hit" data-ctrl="([^"]+)"', svg_src))
        self.assertTrue(svg_ctrls, "No clickable controls found in controller_svg.js")
        handled = {"M1", "M2"} | set(_js_object("NON_REMAPPABLE_CTRLS"))
        unmapped = sorted(c for c in svg_ctrls - handled if c not in mapping)
        self.assertEqual(unmapped, [], "Clickable SVG controls without a catalog mapping")

    def test_mapping_is_one_to_one(self) -> None:
        mapping = _preview_to_std_key()
        self.assertEqual(len(set(mapping.values())), len(mapping))


if __name__ == "__main__":
    unittest.main()
