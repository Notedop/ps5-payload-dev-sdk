#!/usr/bin/env python3
"""Verify compiler-wrapper argument handling using a staged host installation."""

import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]


class CompilerWrapperTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.sdk = self.root / "sdk"
        subprocess.run(["make", "-s", "-C", str(ROOT / "host"),
                        "install-tools", "DESTDIR=" + str(self.sdk)],
                       check=True, capture_output=True)
        self.binary = self.sdk / "bin"
        for name in ("clang", "clang++"):
            path = self.binary / name
            path.write_text(
                "#!/usr/bin/env python3\nimport json,sys\n"
                "print(json.dumps(sys.argv[1:]))\n")
            path.chmod(0o755)
        config = self.binary / "prospero-llvm-config"
        config.write_text('#!/bin/sh\nprintf "%s\\n" "${TEST_LLVM_VERSION:-18.1.3}"\n')

    def run_wrapper(self, wrapper, arguments, **environment):
        return subprocess.run(
            [str(self.binary / wrapper), *arguments], cwd=self.root,
            env={**os.environ, **environment}, text=True, capture_output=True)

    def test_link_and_nonlinking_modes_preserve_arguments(self):
        response = self.root / "response with spaces.rsp"
        response.write_text('-c -E "source with spaces.cpp"')
        nested = self.root / "nested.rsp"
        nested.write_text('@"' + str(response) + '"')
        empty = self.root / "empty.rsp"
        empty.write_text("")
        cases = [
            (["source.cpp"], True),
            *[([flag, "source.cpp"], False) for flag in
              ("-c", "-E", "-S", "-M", "-MM", "-fsyntax-only",
               "-shared", "-nostartfiles")],
            (["@" + str(response)], False),
            (["@" + str(nested)], False),
            (["@" + str(empty)], False),
            (["--version"], False),
        ]
        for wrapper in ("prospero-clang", "prospero-clang++"):
            for arguments, expect_crt in cases:
                with self.subTest(wrapper=wrapper, arguments=arguments):
                    result = self.run_wrapper(wrapper, arguments)
                    self.assertEqual(result.returncode, 0, result.stderr)
                    actual = json.loads(result.stdout)
                    self.assertEqual(
                        any(arg.endswith("/crt1.o") for arg in actual), expect_crt)
                    start = actual.index("--end-no-unused-arguments") + 1
                    self.assertEqual(actual[start:start + len(arguments)], arguments)

    def test_response_file_link_options(self):
        response = self.root / "link.rsp"
        for wrapper in ("prospero-clang", "prospero-clang++"):
            for flags, absent in [
                ("", set()),
                ("-nodefaultlibs", {"-lc", "-lc++", "-lSceNet", "-lkernel_web"}),
                ("-lkernel_sys", {"-lkernel_web"}),
            ]:
                with self.subTest(wrapper=wrapper, flags=flags):
                    response.write_text(flags + ' "source with spaces.cpp"')
                    result = self.run_wrapper(wrapper, ["@" + str(response)])
                    self.assertEqual(result.returncode, 0, result.stderr)
                    actual = json.loads(result.stdout)
                    self.assertTrue(any(arg.endswith("/crt1.o") for arg in actual))
                    self.assertTrue(absent.isdisjoint(actual))
                    if not flags:
                        self.assertIn("-lc", actual)
                        self.assertIn("-lkernel_web", actual)

    def test_invalid_response_files_fail_before_invoking_clang(self):
        recursive = self.root / "recursive.rsp"
        recursive.write_text("@" + str(recursive))
        invalid = self.root / "invalid.rsp"
        invalid.write_text('"unterminated')
        for wrapper in ("prospero-clang", "prospero-clang++"):
            for path in (self.root / "missing.rsp", recursive, invalid):
                with self.subTest(wrapper=wrapper, path=path):
                    result = self.run_wrapper(wrapper, ["@" + str(path)])
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn("PS5 compiler wrapper", result.stderr)
                    self.assertEqual(result.stdout, "")

    def test_direct_arguments_do_not_require_python_scanner(self):
        (self.binary / "ps5-wrapper-args.py").unlink()
        for wrapper in ("prospero-clang", "prospero-clang++"):
            result = self.run_wrapper(wrapper, ["-c", "source.cpp"])
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertFalse(any(arg.endswith("/crt1.o")
                                 for arg in json.loads(result.stdout)))

    def test_clang20_owns_startup_selection(self):
        for wrapper in ("prospero-clang", "prospero-clang++"):
            result = self.run_wrapper(
                wrapper, ["source.cpp"], TEST_LLVM_VERSION="20.1.0")
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertFalse(any(arg.endswith("/crt1.o")
                                 for arg in json.loads(result.stdout)))


if __name__ == "__main__":
    unittest.main()
