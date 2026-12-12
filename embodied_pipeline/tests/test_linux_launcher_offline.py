"""Offline checks for the native Linux launcher and its --check (no network, no WSL)."""
import ast
import io
from pathlib import Path
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from unittest import mock

from embodied_pipeline.ui import linux_check, ui_fonts

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "start_619_linux.sh"
FAKE_DRIVER = """import sys, pathlib
args = sys.argv[1:]
plan = pathlib.Path(args[args.index('--plan-file') + 1])
mode = pathlib.Path(__file__).with_name('mode').read_text()
if mode == 'ok':
    plan.write_text('(go a b)\\n; cost = 1\\n')
elif mode == 'glibc':
    sys.stderr.write("downward: /lib/x86_64-linux-gnu/libc.so.6: version `GLIBC_2.38' not found\\n")
    sys.exit(1)
else:
    print('search failed'); sys.exit(12)
"""


def run(function, *args):
    report = linux_check.Report()
    with redirect_stdout(io.StringIO()):
        function(report, *args)
    return report.rows


class LauncherScriptTests(unittest.TestCase):
    def test_script_is_lf_bash_and_has_no_local_windows_paths(self):
        data = SCRIPT.read_bytes()
        self.assertNotIn(b"\r", data)
        text = data.decode("utf-8")
        self.assertTrue(text.startswith("#!/usr/bin/env bash\n"))
        for forbidden in ("C:/", "C:\\", "/home/", "/mnt/"):
            self.assertNotIn(forbidden, text)
        code = [line for line in text.splitlines() if not line.lstrip().startswith("#")]
        for line in code:  # FIELD_WSL_PYTHON is only an env name; nothing calls WSL
            words = line.replace('"', " ").split()
            self.assertFalse({"wsl", "wsl.exe"} & set(words), line)
        self.assertIn('readlink -f "${BASH_SOURCE[0]}"', text)
        for dep in ("deps/ha_v5_hypothesis_619", "deps/HUME-upstream",
                    "deps/fast-downward/fast-downward.py"):
            self.assertIn(dep, text)
        self.assertIn('field-console --g1-619 "$@"', text)
        self.assertIn("embodied_pipeline.ui.linux_check", text)
        self.assertIn("build.py release -j2", text)
        # --build-planner is only reached from its own case branch.
        self.assertEqual(text.count("build.py release"), 1)
        self.assertLess(text.index("--build-planner)"), text.index("build.py release"))

    def test_only_current_client_launchers(self):
        self.assertFalse((ROOT / "启动D3619现场窗口.cmd").exists())
        self.assertFalse((ROOT / "启动619HUME现场测试.cmd").exists())
        self.assertTrue((ROOT / "启动619G1联调客户端.cmd").is_file())
        self.assertTrue((ROOT / "tools" / "start_619_console.cmd").is_file())
        self.assertTrue(SCRIPT.is_file())
        self.assertIn("field-console --g1-619", (ROOT / "tools" / "start_619_console.cmd").read_text("ascii"))

    def test_new_modules_parse_as_python_310(self):
        for rel in ("embodied_pipeline/ui/linux_check.py", "embodied_pipeline/ui/ui_fonts.py",
                    "embodied_pipeline/ui/page_tabs.py", "embodied_pipeline/ui/field_console.py"):
            source = (ROOT / rel).read_text(encoding="utf-8")
            ast.parse(source, filename=rel, feature_version=(3, 10))


class FontTests(unittest.TestCase):
    def test_noxft_tk_is_reported_even_if_fc_list_has_fonts(self):
        with mock.patch.object(ui_fonts.tkfont, "families", return_value=("fixed",)):
            message = ui_fonts.problem(object())
        self.assertIn("fixed", message)
        self.assertIn("/usr/bin/python3", message)
        self.assertIn("fonts-noto-cjk", message)

    def test_missing_cjk_family_and_linux_pick(self):
        with mock.patch.object(ui_fonts.tkfont, "families",
                               return_value=("DejaVu Sans", "fixed")):
            self.assertIn("fonts-noto-cjk", ui_fonts.problem(object()))
        families = ("DejaVu Sans", "Noto Sans CJK SC", "WenQuanYi Micro Hei")
        self.assertEqual(ui_fonts.pick(families), "Noto Sans CJK SC")
        with mock.patch.object(ui_fonts.tkfont, "families", return_value=families):
            self.assertIsNone(ui_fonts.problem(object()))
        self.assertEqual(ui_fonts.pick(("Microsoft YaHei UI", "Noto Sans CJK SC")),
                         "Microsoft YaHei UI")


class PlannerCheckTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.driver = self.dir / "fast-downward.py"
        self.driver.write_text(FAKE_DRIVER)

    def tearDown(self):
        self.tmp.cleanup()

    def binary(self):
        path = self.dir / "builds" / "release" / "bin" / "downward"
        path.parent.mkdir(parents=True)
        path.write_text("")

    def check(self, mode):
        (self.dir / "mode").write_text(mode)
        rows = run(linux_check.check_planner, str(self.driver))
        self.assertEqual(len(rows), 1)
        return rows[0]

    def test_driver_without_binary_is_not_usable(self):
        level, _, detail = self.check("ok")
        self.assertEqual(level, linux_check.FAIL)
        self.assertIn("未编译", detail)
        self.assertIn("--build-planner", detail)

    def test_solves_tiny_task(self):
        self.binary()
        level, _, detail = self.check("ok")
        self.assertEqual(level, linux_check.OK, detail)

    def test_glibc_mismatch_gets_rebuild_hint(self):
        self.binary()
        level, _, detail = self.check("glibc")
        self.assertEqual(level, linux_check.FAIL)
        self.assertIn("GLIBC_2.38", detail)
        self.assertIn("--build-planner", detail)

    def test_other_failure_and_missing_driver(self):
        self.binary()
        level, _, detail = self.check("fail")
        self.assertEqual(level, linux_check.FAIL)
        self.assertIn("12", detail)
        level, _, _ = run(linux_check.check_planner, str(self.dir / "nope.py"))[0]
        self.assertEqual(level, linux_check.FAIL)

    def test_unconfigured_planner_is_only_a_hint(self):
        with mock.patch.dict("os.environ", {"V5_FAST_DOWNWARD": ""}):
            level, _, _ = run(linux_check.check_planner)[0]
        self.assertEqual(level, linux_check.HINT)


class OptionalDependencyTests(unittest.TestCase):
    def test_missing_camera_modules_are_hints_with_apt_names(self):
        def fake(name):
            raise ImportError(name)
        with mock.patch.object(linux_check.importlib, "import_module", side_effect=fake):
            rows = run(linux_check.check_optional)
        self.assertEqual({row[0] for row in rows}, {linux_check.HINT})
        joined = " ".join(row[2] for row in rows)
        for package in ("python3-pil.imagetk", "python3-zmq"):
            self.assertIn(package, joined)

    def test_python_version_gate(self):
        rows = run(linux_check.check_python)
        self.assertEqual(rows[0][0], linux_check.OK if sys.version_info >= (3, 10)
                         else linux_check.FAIL)

    def test_core_and_camera_apt_commands_are_separate(self):
        self.assertEqual(linux_check.APT, "sudo apt install python3-tk fonts-noto-cjk")
        self.assertIn("universe", linux_check.APT_CAMERA)
        self.assertNotIn("zmq", linux_check.APT)


class SceneCheckTests(unittest.TestCase):
    def test_project_scene_grid_and_skills_pass(self):
        rows = run(linux_check.check_scene)
        self.assertEqual([row[1] for row in rows], ["默认场景", "导航栅格 npz", "技能目录"])
        from embodied_pipeline.ui import field_backend, navigation_plot
        optional = field_backend.DEFAULT_SCENE == field_backend.SAMPLE_SCENE and not navigation_plot.DEFAULT_GRID.is_file()
        self.assertEqual([row[0] for row in rows], [linux_check.OK,
                         linux_check.HINT if optional else linux_check.OK, linux_check.OK], rows)

    def test_missing_edges_file_is_reported(self):
        from embodied_pipeline.ui import field_backend
        with tempfile.TemporaryDirectory() as tmp:
            for name in ("scene_graph.json", "scene_metadata.json"):
                Path(tmp, name).write_text("{}")
            with mock.patch.object(field_backend, "DEFAULT_SCENE", Path(tmp)):
                level, _, detail = run(linux_check.check_scene)[0]
        self.assertEqual(level, linux_check.FAIL)
        self.assertIn("scene_graph_edges.json", detail)


class PaidLabelTests(unittest.TestCase):
    def test_linux_label_does_not_claim_wsl_and_windows_is_unchanged(self):
        from embodied_pipeline.ui import api_planner
        if sys.platform.startswith("linux"):
            self.assertNotIn("WSL", api_planner.PAID_PLANNER + api_planner.PLANNER_HOST)
        else:
            self.assertEqual(api_planner.PAID_PLANNER, "WSL Qwen (paid)")
            self.assertEqual(api_planner.PLANNER_HOST, "WSL")
        self.assertNotEqual(api_planner.PAID_PLANNER, "local")


if __name__ == "__main__":
    unittest.main()
