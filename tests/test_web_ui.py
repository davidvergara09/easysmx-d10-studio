"""Static consistency checks between the Web UI assets and the Python protocol catalog."""

from __future__ import annotations

import json
import pathlib
import re
import unittest
from html.parser import HTMLParser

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


class RgbCycleTests(unittest.TestCase):
    """Live preview periods must match the firmware 10 ms RGB tick (0x06940 / 0x13a34)."""

    def _cycle_seconds(self) -> dict:
        src = (WEB_UI / "controller_svg.js").read_text(encoding="utf-8")
        body = re.search(r"function rgbCycleSeconds\(mode, speed\) \{(.*?)\n  \}", src, re.S)
        assert body, "rgbCycleSeconds not found"
        formulas = {
            int(m): expr
            for m, expr in re.findall(r"if \(mode === (\d)\) return (.+?);", body.group(1))
        }
        self.assertEqual(sorted(formulas), [1, 2, 3])
        funcs = {}
        for mode, expr in formulas.items():
            self.assertRegex(expr, r"^[\d\s().*+\-spd]+$")  # arithmetic only before eval
            funcs[mode] = eval(f"lambda spd: {expr}")  # noqa: S307 - trusted repo source
        return funcs

    def test_firmware_cycle_periods(self) -> None:
        f = self._cycle_seconds()
        expected = {
            (1, 0): 6.00, (1, 100): 2.00,
            (2, 0): 18.00, (2, 23): 15.24, (2, 100): 6.00,
            (3, 0): 13.20, (3, 100): 1.20,
        }
        for (mode, speed), seconds in expected.items():
            self.assertAlmostEqual(f[mode](speed), seconds, places=6, msg=f"mode {mode} speed {speed}")


# Strings that are identical in both languages (codes, units, brand names, live placeholders).
SAME_IN_BOTH = {
    "EasySMX D10 Studio", "EasySMX D10", "Studio USB · MI_02", "LS", "RS", "LT", "RT", "VID", "PID",
    "MI", "UsagePage", "Usage", "In / Out / Feat", "Path", "#0073FF", "stick_swap_mode",
    "Select + Start 2s", "Arcoíris · 100%", "ZM 10% · Ext 100%", "LT 8–95% · RT 8–95%",
    "Izq. 100% · Der. 100%", "Velocidad: 50%", "Español", "English", "v-",
    "Back / Select (-)", "Start / Menu (+)", "Combo", "Combo: ",
}


def _en_keys() -> set:
    src = (WEB_UI / "i18n.js").read_text(encoding="utf-8")
    body = src[src.index("const EN = {"): src.index("const DICTS")]
    keys = set()
    for m in re.finditer(r'^\s*("(?:[^"\\]|\\.)*"|\'(?:[^\'\\]|\\.)*\')\s*:', body, re.M):
        raw = m.group(1)
        keys.add(json.loads(raw) if raw.startswith('"') else raw[1:-1].replace("\\'", "'"))
    return keys


def _static_html_strings() -> list:
    class Collector(HTMLParser):
        def __init__(self) -> None:
            super().__init__(convert_charrefs=True)
            self.out: list = []
            self.skip = 0

        def handle_starttag(self, tag, attrs):
            if tag in ("script", "style", "svg"):
                self.skip += 1
            for k, v in attrs:
                if k in ("title", "placeholder") and v and re.search(r"[A-Za-zÁÉÍÓÚáéíóúñ]{3,}", v):
                    self.out.append(v.strip())

        def handle_endtag(self, tag):
            if tag in ("script", "style", "svg") and self.skip:
                self.skip -= 1

        def handle_data(self, data):
            text = " ".join(data.split())
            if not self.skip and text and re.search(r"[A-Za-zÁÉÍÓÚáéíóúñ¿]{2,}", text):
                self.out.append(text)

    c = Collector()
    c.feed((WEB_UI / "index.html").read_text(encoding="utf-8"))
    return c.out


class TranslationCoverageTests(unittest.TestCase):
    def setUp(self) -> None:
        self.keys = _en_keys()

    def _missing(self, strings) -> list:
        return sorted({s for s in strings if s not in self.keys and s not in SAME_IN_BOTH})

    def test_static_html_is_translated(self) -> None:
        self.assertEqual(self._missing(_static_html_strings()), [])

    def test_js_literals_passed_to_tx_and_toasts_are_translated(self) -> None:
        src = (WEB_UI / "app.js").read_text(encoding="utf-8")
        lits = re.findall(r'(?:\btx|showToast)\(\s*"((?:[^"\\]|\\.)*)"', src)
        lits += re.findall(r"(?:\btx|showToast)\(\s*'((?:[^'\\]|\\.)*)'", src)
        self.assertGreater(len(lits), 100)
        self.assertEqual(self._missing(lits), [])

    def test_protocol_catalog_labels_are_translated(self) -> None:
        from d10_configurator.protocol import (
            BUTTON_SPECS, MACRO_TRIGGER_MODES, RGB_MODES, RGB_PRESETS, TURBO_MODES,
        )

        labels = [b.label for b in BUTTON_SPECS]
        labels += list(RGB_MODES.values()) + list(MACRO_TRIGGER_MODES.values())
        labels += list(TURBO_MODES.values()) + [name for name, _ in RGB_PRESETS]
        self.assertEqual(self._missing(labels), [])

    def test_placeholders_match_between_languages(self) -> None:
        src = (WEB_UI / "i18n.js").read_text(encoding="utf-8")
        body = src[src.index("const EN = {"): src.index("const DICTS")]
        pairs = re.findall(r'^\s*"((?:[^"\\]|\\.)*)"\s*:\s*\n?\s*"((?:[^"\\]|\\.)*)"', body, re.M)
        self.assertGreater(len(pairs), 200)
        for es, en in pairs:
            self.assertEqual(
                sorted(re.findall(r"\{(\w+)\}", es)), sorted(re.findall(r"\{(\w+)\}", en)), es
            )


if __name__ == "__main__":
    unittest.main()
