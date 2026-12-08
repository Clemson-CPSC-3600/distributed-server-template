"""A test file that fails to import must be reported, never silently dropped.

get_test_markers() imports every tests/test_*.py to read its bundle markers.
Graded test files import the student's code, so a single syntax error in
src/ used to make the scan swallow every graded file: each bundle printed
"No tests found", pytest never ran, and the student never saw the error
(found 2026-12-08 on a P3 student repo: IndentationError in ChatServer.py).

These tests pin the replacement behavior:
- the failure is recorded with the originating file:line in the student's
  code, not just the test file;
- graded vs. infrastructure files are told apart from the source text;
- a bundle with an unloadable graded file can't be complete, so a partial
  load can never award a bundle whose tests didn't run;
- the student-facing output and the Gradescope results name the error.
"""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest


PROJECT_ROOT = Path(__file__).resolve().parent.parent

# A package name that can't collide with the real project's src/ package,
# which may already be in sys.modules when this suite runs.
PKG = "loaderr_student_pkg"


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def runner_module():
    return _load("run_tests_under_test_loaderr", PROJECT_ROOT / "run_tests.py")


@pytest.fixture
def project(tmp_path, runner_module, monkeypatch):
    """A fake project: tmp_path/tests plus an importable student package."""
    tests_dir = tmp_path / "tests"
    tests_dir.mkdir()
    (tests_dir / "__init__.py").write_text("")
    pkg_dir = tmp_path / PKG
    pkg_dir.mkdir()
    (pkg_dir / "__init__.py").write_text("")

    monkeypatch.syspath_prepend(str(tmp_path))
    for mod in [m for m in sys.modules if m == PKG or m.startswith(PKG + ".")]:
        monkeypatch.delitem(sys.modules, mod)

    runner = runner_module.BundleTestRunner.__new__(runner_module.BundleTestRunner)
    runner.root_dir = tmp_path
    runner._cached_test_markers = None
    runner._unmarked_count = 0
    runner.verbose = False
    runner.bundle = None
    runner.show_all = False
    runner._component_groups = {}

    def scan():
        runner._cached_test_markers = None
        return runner.get_test_markers()

    return tests_dir, pkg_dir, runner, scan


def _graded_test_importing_student(bundle=1):
    return (
        "import pytest\n"
        f"from {PKG}.server import Server\n"
        f"@pytest.mark.bundle({bundle})\n"
        "def test_server():\n"
        "    assert Server\n"
    )


def _broken_server_source():
    # Mirrors the real bug: after the docstring sets the body's indent, a
    # line indented too far ("unexpected indent" on line 5).
    return (
        "class Server:\n"
        "    def send(self, data):\n"
        '        """Send data."""\n'
        "        # raise NotImplementedError\n"
        "                if data is not None:\n"
        "            return data\n"
    )


def test_student_syntax_error_is_recorded_with_its_location(project):
    tests_dir, pkg_dir, runner, scan = project
    (pkg_dir / "server.py").write_text(_broken_server_source())
    (tests_dir / "test_core.py").write_text(_graded_test_importing_student())

    markers = scan()

    assert markers == {}
    assert len(runner._load_errors) == 1
    err = runner._load_errors[0]
    assert err["file"] == "tests/test_core.py"
    assert err["graded"] is True
    assert err["bundles"] == [1]
    assert err["error"].startswith("IndentationError")
    assert err["location"] == f"{PKG}/server.py:5"
    assert err["source_line"] == "if data is not None:"


def test_runtime_import_error_points_at_the_student_line(project):
    tests_dir, pkg_dir, runner, scan = project
    (pkg_dir / "server.py").write_text(
        "import os\n"
        "TIMEOUT = undefined_name\n"
        "class Server:\n"
        "    pass\n"
    )
    (tests_dir / "test_core.py").write_text(_graded_test_importing_student(2))

    scan()

    err = runner._load_errors[0]
    assert err["error"] == "NameError: name 'undefined_name' is not defined"
    assert err["location"] == f"{PKG}/server.py:2"
    assert err["source_line"] == "TIMEOUT = undefined_name"
    assert err["bundles"] == [2]


def test_unmarked_file_failure_is_recorded_as_ungraded(project):
    tests_dir, _pkg_dir, runner, scan = project
    (tests_dir / "test_infra.py").write_text(
        "import a_module_that_does_not_exist\n"
        "def test_x():\n"
        "    pass\n"
    )

    scan()

    err = runner._load_errors[0]
    assert err["graded"] is False
    assert err["bundles"] == []
    assert err["error"].startswith("ModuleNotFoundError")


def test_nonliteral_bundle_marker_blocks_every_bundle(project):
    tests_dir, _pkg_dir, runner, scan = project
    (tests_dir / "test_core.py").write_text(
        "import pytest\n"
        "B = 2\n"
        "raise RuntimeError('boom')\n"
        "@pytest.mark.bundle(B)\n"
        "def test_x():\n"
        "    pass\n"
    )

    scan()

    assert runner._load_errors[0]["bundles"] == [1, 2, 3]


def test_mixed_literal_and_nonliteral_markers_block_every_bundle(project):
    tests_dir, _pkg_dir, runner, scan = project
    (tests_dir / "test_core.py").write_text(
        "import pytest\n"
        "B = 3\n"
        "raise RuntimeError('boom')\n"
        "@pytest.mark.bundle(1)\n"
        "def test_x():\n"
        "    pass\n"
        "@pytest.mark.bundle(B)\n"
        "def test_y():\n"
        "    pass\n"
    )

    scan()

    assert runner._load_errors[0]["bundles"] == [1, 2, 3]


def test_marker_mentioned_only_in_docstring_is_not_graded(project):
    """Regression: infrastructure tests mention @pytest.mark.bundle in prose
    and string fixtures. In the Gradescope zip (no tools/) such a file fails
    to import; misreading it as graded blocked every bundle, scoring the
    reference solution 0/3."""
    tests_dir, _pkg_dir, runner, scan = project
    (tests_dir / "test_hooks.py").write_text(
        '"""run_tests.py collects only @pytest.mark.bundle tests."""\n'
        "from tools_absent_in_zip import verify_integrity\n"
        "FIXTURE = '@pytest.mark.bundle(1)\\ndef test_x(): pass'\n"
        "def test_x():\n"
        "    pass\n"
    )
    (tests_dir / "test_ok.py").write_text(
        "import pytest\n"
        "@pytest.mark.bundle(1)\n"
        "def test_fine():\n"
        "    assert True\n"
    )
    scan()

    assert runner._load_errors[0]["graded"] is False
    passing = {"file": "test_ok.py", "class": None, "name": "test_fine",
               "nodeid": "tests/test_ok.py::test_fine", "passed": True,
               "points": 0, "longrepr": ""}
    status = runner.compute_bundle_status({1: [passing], 2: [], 3: []})
    assert status["bundles"][1]["complete"] is True
    assert status["grade"] == "C"


def test_unparseable_test_file_reads_markers_from_code_lines(project):
    tests_dir, _pkg_dir, runner, scan = project
    (tests_dir / "test_core.py").write_text(
        '"""Mentions mark.bundle(3) in prose only."""\n'
        "import pytest\n"
        "@pytest.mark.bundle(2)\n"
        "def test_x(:\n"
        "    pass\n"
    )
    scan()

    err = runner._load_errors[0]
    assert err["graded"] is True
    assert err["bundles"] == [2]
    assert err["location"] == "tests/test_core.py:4"


def test_class_pytestmark_bundle_is_read_from_source(project):
    tests_dir, _pkg_dir, runner, scan = project
    (tests_dir / "test_core.py").write_text(
        "import pytest\n"
        "raise ImportError('boom')\n"
        "class TestThing:\n"
        "    pytestmark = [pytest.mark.bundle(3)]\n"
        "    def test_a(self):\n"
        "        pass\n"
    )
    scan()

    assert runner._load_errors[0]["bundles"] == [3]


def test_successful_scan_records_no_errors(project):
    tests_dir, pkg_dir, runner, scan = project
    (pkg_dir / "server.py").write_text("class Server:\n    pass\n")
    (tests_dir / "test_core.py").write_text(_graded_test_importing_student())

    markers = scan()

    assert "test_core.py::test_server" in markers
    assert runner._load_errors == []


def test_partial_load_failure_keeps_bundle_incomplete(project):
    """Bundle 1's loadable tests all pass, but another Bundle 1 file failed
    to import. Awarding the C here would grade tests that never ran."""
    tests_dir, pkg_dir, runner, scan = project
    (pkg_dir / "server.py").write_text(_broken_server_source())
    (tests_dir / "test_core.py").write_text(_graded_test_importing_student(1))
    (tests_dir / "test_ok.py").write_text(
        "import pytest\n"
        "@pytest.mark.bundle(1)\n"
        "def test_fine():\n"
        "    assert True\n"
    )
    scan()

    passing = {"file": "test_ok.py", "class": None, "name": "test_fine",
               "nodeid": "tests/test_ok.py::test_fine", "passed": True,
               "points": 0, "longrepr": ""}
    status = runner.compute_bundle_status({1: [passing], 2: [], 3: []})

    assert status["bundles"][1]["passed"] == status["bundles"][1]["total"] == 1
    assert status["bundles"][1]["load_failed"] is True
    assert status["bundles"][1]["complete"] is False
    assert status["bundles"][2]["load_failed"] is False
    assert status["grade"] == "Not Passing"
    assert status["load_errors"][0]["file"] == "tests/test_core.py"


def test_ungraded_failure_does_not_block_a_bundle(project):
    tests_dir, _pkg_dir, runner, scan = project
    (tests_dir / "test_infra.py").write_text("import nope_not_here\n")
    (tests_dir / "test_ok.py").write_text(
        "import pytest\n"
        "@pytest.mark.bundle(1)\n"
        "def test_fine():\n"
        "    assert True\n"
    )
    scan()

    passing = {"file": "test_ok.py", "class": None, "name": "test_fine",
               "nodeid": "tests/test_ok.py::test_fine", "passed": True,
               "points": 0, "longrepr": ""}
    status = runner.compute_bundle_status({1: [passing], 2: [], 3: []})

    assert status["bundles"][1]["complete"] is True
    assert status["load_errors"] == []


def test_results_output_names_the_error_not_no_tests_found(project, capsys):
    tests_dir, pkg_dir, runner, scan = project
    (pkg_dir / "server.py").write_text(_broken_server_source())
    for n in (1, 2, 3):
        (tests_dir / f"test_bundle{n}.py").write_text(
            _graded_test_importing_student(n)
        )
    scan()

    runner.print_bundle_results({1: [], 2: [], 3: []})
    out = capsys.readouterr().out

    assert "No tests found" not in out
    assert "3 graded test files could not be loaded" in out
    # One shared cause is printed once, not once per test file.
    assert out.count("IndentationError") == 1
    assert f"at {PKG}/server.py:5" in out
    assert "if data is not None:" in out
    assert "a test file failed to load" in out
    assert "Fix the error shown above" in out


def test_focused_bundle_run_shows_the_error(project, capsys):
    tests_dir, pkg_dir, runner, scan = project
    (pkg_dir / "server.py").write_text(_broken_server_source())
    (tests_dir / "test_core.py").write_text(_graded_test_importing_student(1))
    scan()
    runner.bundle = 1

    runner.print_bundle_results({1: [], 2: [], 3: []})
    out = capsys.readouterr().out

    assert "IndentationError" in out
    assert "[FAIL]" in out


def test_gradescope_output_includes_load_errors(project):
    tests_dir, pkg_dir, runner, scan = project
    (pkg_dir / "server.py").write_text(_broken_server_source())
    (tests_dir / "test_core.py").write_text(_graded_test_importing_student(1))
    scan()
    status = runner.compute_bundle_status({1: [], 2: [], 3: []})

    grader_path = PROJECT_ROOT / "gradescope" / "gradescope_grader.py"
    if not grader_path.exists():
        pytest.skip("this project has no Gradescope grader")
    grader = _load("gradescope_grader_under_test_loaderr", grader_path)
    results = grader.build_results(status)

    assert results["score"] == 0
    assert "TESTS THAT COULD NOT RUN" in results["output"]
    assert f"at {PKG}/server.py:5" in results["output"]
    assert "could not load" in results["tests"][0]["output"]
