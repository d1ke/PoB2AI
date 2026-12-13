"""Tests for the GUI bridge and Compare-tab suggestions.

The bridge runs inside a headless PoB (tests/bridge_harness.lua) with the same "gui" mode
restrictions it has inside the real window.
"""

import json
import socket
import subprocess
import tempfile
import unittest
from pathlib import Path

from pob2ai import PobEngine, PobEngineError, propose_to_gui
from pob2ai import paths
from pob2ai.paths import PobPathError, find_luajit

try:
    LUAJIT = find_luajit()
except PobPathError:
    LUAJIT = None

TESTS_DIR = Path(__file__).resolve().parent
FIXTURE = TESTS_DIR / "fixtures" / "druid_lvl26_2026-12-13.xml"
RING = """Rarity: Rare
Test Band
Ruby Ring
+60 to maximum Life
+30% to Fire Resistance"""


class HarnessTestCase(unittest.TestCase):
    """Starts tests/bridge_harness.lua (the bridge inside a headless PoB) once per test class."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.info_file = Path(cls.tmp.name) / "bridge.json"
        cls.proc = subprocess.Popen(
            [str(LUAJIT), str(TESTS_DIR / "bridge_harness.lua"),
             str(paths.SERVER_LUA.parent) + "/", str(cls.info_file), str(FIXTURE)],
            cwd=paths.src_dir(), env=paths.engine_env(),
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        )
        line = cls.proc.stdout.readline().decode()
        if not line.startswith("READY"):
            cls.proc.kill()
            raise RuntimeError(f"bridge harness did not start: {line!r}")
        cls.gui = PobEngine.connect_gui(cls.info_file)

    @classmethod
    def tearDownClass(cls):
        cls.gui.close()
        cls.proc.kill()
        cls.proc.wait()
        cls.proc.stdout.close()
        cls.tmp.cleanup()


@unittest.skipUnless(LUAJIT, "no PoB-compatible LuaJIT; run `python -m pob2ai setup`")
class GuiBridgeTest(HarnessTestCase):
    def tearDown(self):
        self.gui.compare_clear()

    def test_info_file_and_hello(self):
        bridge = json.loads(self.info_file.read_text())
        self.assertEqual(bridge["host"], "127.0.0.1")
        self.assertEqual(len(bridge["token"]), 32)
        self.assertEqual(self.gui.info["mode"], "gui")
        self.assertTrue(self.gui.info["buildOpen"])

    def test_wrong_token_is_rejected(self):
        bridge = json.loads(self.info_file.read_text())
        with socket.create_connection((bridge["host"], bridge["port"]), timeout=10) as sock:
            stream = sock.makefile("rwb")
            stream.write(b'{"id": 1, "method": "summary", "params": {}}\n')
            stream.flush()
            reply = json.loads(stream.readline())
            self.assertIn("authentication required", reply["error"]["message"])
            self.assertEqual(stream.readline(), b"")  # connection closed by the bridge

    def test_reads_the_open_build(self):
        summary = self.gui.summary()
        self.assertEqual(summary["class"], "Druid")
        self.assertEqual(summary["level"], 26)
        self.assertGreater(self.gui.stats(["CombinedDPS"])["CombinedDPS"], 0)
        self.assertIn("PathOfBuilding2", self.gui.export_xml())

    def test_open_build_cannot_be_edited(self):
        for method, params in [
            ("equip_item", {"raw": RING}),
            ("allocate_nodes", {"nodes": [1]}),
            ("load_build", {"xml": "<x/>"}),
            ("new_build", {}),
        ]:
            with self.subTest(method=method), self.assertRaises(PobEngineError) as ctx:
                self.gui.call(method, **params)
            self.assertIn("not allowed in the GUI", str(ctx.exception))

    def test_propose_adds_ai_comparison(self):
        before = self.gui.stats(["Life", "FireResist"])
        result = propose_to_gui(self.gui, "ring with life and fire res", [{"item": {"raw": RING, "slot": "Ring 1"}}],
                                fields=["Life", "FireResist"])
        self.assertEqual(result["label"], "AI: ring with life and fire res")
        self.assertEqual(result["base"], before)
        self.assertGreater(result["delta"]["FireResist"], 0)
        # The open build itself is untouched
        self.assertEqual(self.gui.stats(["Life", "FireResist"]), before)
        labels = [(e["label"], e["ai"]) for e in self.gui.compare_list()]
        self.assertIn(("My own comparison", False), labels)
        self.assertIn(("AI: ring with life and fire res", True), labels)

    def test_standard_label(self):
        import re

        result = propose_to_gui(self.gui, comment="life and fire res ring", price=0.05,
                                changes=[{"item": {"raw": RING, "slot": "Ring 1"}}],
                                exalted_per_divine=100.0, fields=["CombinedDPS", "TotalEHP"])
        match = re.fullmatch(r"AI \[ +5 ex\] +([+-]\d+)% DPS; +([+-]\d+)% EHP; life and fire res ring", result["label"])
        self.assertIsNotNone(match, result["label"])
        # The DPS/EHP in the label agree with PoB's own delta for the comparison
        dps = 100 * result["delta"].get("CombinedDPS", 0) / result["base"]["CombinedDPS"]
        self.assertEqual(int(match.group(1)), round(dps))
        # Standard labels count as agent labels
        self.assertTrue(next(e for e in self.gui.compare_list() if e["label"] == result["label"])["ai"])
        self.assertNotIn(result["label"], [e["label"] for e in self.gui.compare_clear()])
        with self.assertRaises(ValueError):
            propose_to_gui(self.gui, "label", [], comment="and comment")

    def test_user_comparisons_are_protected(self):
        self.gui.compare_add(self.gui.export_xml(), "copy")
        entries = self.gui.compare_list()
        user = next(e for e in entries if not e["ai"])
        with self.assertRaises(PobEngineError):
            self.gui.compare_remove(index=user["index"])
        remaining = self.gui.compare_clear()
        self.assertEqual([e["label"] for e in remaining], ["My own comparison"])

    def test_compare_show_switches_the_view(self):
        added = self.gui.compare_add(self.gui.export_xml(), "view test")
        for view in ["items", "skills", "config", "calcs", "tree", "summary"]:
            with self.subTest(view=view):
                shown = self.gui.compare_show(view=view, index=added["index"])
                self.assertEqual((shown["view"], shown["index"], shown["label"]), (view, added["index"], added["label"]))
        self.assertEqual(self.gui.compare_show(label="My own comparison")["label"], "My own comparison")
        with self.assertRaises(PobEngineError):
            self.gui.compare_show(view="nowhere")
        with self.assertRaises(PobEngineError):
            self.gui.compare_show(label="no such comparison")

    def test_cli_propose_batch(self):
        import os
        import sys

        batch = [
            {"label": "ring one", "changes": [{"item": {"raw": RING, "slot": "Ring 1"}}]},
            {"label": "ring two", "changes": [{"item": {"raw": RING, "slot": "Ring 2"}}]},
        ]
        batch_file = Path(self.tmp.name) / "batch.json"
        batch_file.write_text(json.dumps(batch), encoding="utf-8")
        proc = subprocess.run(
            [sys.executable, "-m", "pob2ai", "propose-batch", str(batch_file), "--fields", "Life"],
            cwd=TESTS_DIR.parent, capture_output=True, text=True, encoding="utf-8", timeout=300,
            env={**os.environ, "POB2AI_GUI_INFO": str(self.info_file)},
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        results = json.loads(proc.stdout)
        self.assertEqual([r["label"] for r in results], ["AI: ring one", "AI: ring two"])
        self.assertTrue(all(r["delta"]["Life"] > 0 for r in results))
        self.assertEqual(sum(e["ai"] for e in self.gui.compare_list()), 2)
        # --replace swaps the earlier agent proposals for the new ones; the user's comparison stays
        proc = subprocess.run(
            [sys.executable, "-m", "pob2ai", "propose-batch", str(batch_file), "--replace", "--fields", "Life"],
            cwd=TESTS_DIR.parent, capture_output=True, text=True, encoding="utf-8", timeout=300,
            env={**os.environ, "POB2AI_GUI_INFO": str(self.info_file)},
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        entries = self.gui.compare_list()
        self.assertEqual(sum(e["ai"] for e in entries), 2)
        self.assertIn("My own comparison", [e["label"] for e in entries])

    def test_expected_build_guard(self):
        self.assertEqual(self.gui.wait_for_build({"class": "Druid", "level": 26})["class"], "Druid")
        with self.assertRaises(PobEngineError) as ctx:
            self.gui.wait_for_build({"class": "Witch"}, wait=0)
        self.assertIn("does not match", str(ctx.exception))
        # The CLI refuses to propose into a different build and adds nothing
        import os
        import sys

        before = self.gui.compare_list()
        batch_file = Path(self.tmp.name) / "guard.json"
        batch_file.write_text(json.dumps([{"label": "x", "changes": [{"item": {"raw": RING}}]}]), encoding="utf-8")
        proc = subprocess.run(
            [sys.executable, "-m", "pob2ai", "propose-batch", str(batch_file), "--expect-class", "Witch"],
            cwd=TESTS_DIR.parent, capture_output=True, text=True, encoding="utf-8", timeout=300,
            env={**os.environ, "POB2AI_GUI_INFO": str(self.info_file)},
        )
        self.assertEqual(proc.returncode, 1)
        self.assertIn("does not match", proc.stderr)
        self.assertEqual(self.gui.compare_list(), before)

    def test_reconnect_after_close(self):
        second = PobEngine.connect_gui(self.info_file)
        self.assertTrue(second.running)
        second.close()
        self.assertTrue(self.gui.running)
        self.assertIn("class", self.gui.summary())


@unittest.skipUnless(LUAJIT, "no PoB-compatible LuaJIT; run `python -m pob2ai setup`")
class GuiOpenBuildTest(HarnessTestCase):
    """open_build replaces the window's build, so it gets a harness of its own."""

    def test_open_build_in_window(self):
        with PobEngine() as headless:
            headless.new_build("Witch", level=60)
            witch_xml = headless.export_xml()
        # The harness build was imported, which PoB counts as unsaved: not replaced without discard_unsaved
        with self.assertRaises(PobEngineError) as ctx:
            self.gui.open_build(xml=witch_xml, wait=5)
        self.assertIn("unsaved changes", str(ctx.exception))
        self.assertEqual(self.gui.summary()["class"], "Druid")
        summary = self.gui.open_build(xml=witch_xml, name="witch test", discard_unsaved=True, wait=30)
        self.assertEqual((summary["class"], summary["level"]), ("Witch", 60))
        self.assertGreater(self.gui.stats(["Life"])["Life"], 0)
        summary = self.gui.open_build(path=FIXTURE, discard_unsaved=True, wait=30)
        self.assertEqual((summary["class"], summary["level"]), ("Druid", 26))


if __name__ == "__main__":
    unittest.main()
