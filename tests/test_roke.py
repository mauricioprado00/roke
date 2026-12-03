"""Tests for roke's non-interactive parts. Run: python3 -m unittest discover tests"""

import hashlib
import importlib.util
import os
import shutil
import subprocess
import tempfile
import unittest
from importlib.machinery import SourceFileLoader
from pathlib import Path
from unittest import mock

ROKE = Path(__file__).resolve().parent.parent / "roke"
loader = SourceFileLoader("roke", str(ROKE))
spec = importlib.util.spec_from_loader("roke", loader)
roke = importlib.util.module_from_spec(spec)
loader.exec_module(roke)

EXPORT = b"""<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<KeePassFile>
  <Meta><RecycleBinUUID>YmluYmluYmluYmluYmluYg==</RecycleBinUUID></Meta>
  <Root><Group>
    <UUID>cm9vdHJvb3Ryb290cm9vdA==</UUID><Name>Passwords</Name>
    <Entry>
      <UUID>dG9wdG9wdG9wdG9wdG9wdA==</UUID>
      <String><Key>Title</Key><Value>Bank</Value></String>
      <String><Key>Password</Key><Value ProtectInMemory="True">new</Value></String>
      <History><Entry>
        <UUID>dG9wdG9wdG9wdG9wdG9wdA==</UUID>
        <String><Key>Title</Key><Value>Bank</Value></String>
        <String><Key>Password</Key><Value>old</Value></String>
      </Entry></History>
    </Entry>
    <Group>
      <UUID>d29ya3dvcmt3b3Jrd29yaw==</UUID><Name>Work</Name>
      <Group>
        <UUID>bWFpbG1haWxtYWlsbWFpbA==</UUID><Name>Mail</Name>
        <Entry>
          <UUID>Z21haWxnbWFpbGdtYWlsZw==</UUID>
          <String><Key>Title</Key><Value>Gmail</Value></String>
          <String><Key>UserName</Key><Value>alice</Value></String>
          <String><Key>URL</Key><Value>https://mail.example.com</Value></String>
          <String><Key>Password</Key><Value>secret</Value></String>
          <String><Key>Notes</Key><Value>line one
line two</Value></String>
        </Entry>
      </Group>
    </Group>
    <Group>
      <UUID>YmluYmluYmluYmluYmluYg==</UUID><Name>Recycle Bin</Name>
      <Entry>
        <UUID>ZGVsZGVsZGVsZGVsZGVsZA==</UUID>
        <String><Key>Title</Key><Value>Deleted</Value></String>
      </Entry>
    </Group>
  </Group></Root>
</KeePassFile>
"""


class TempHome(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)
        env = {"HOME": str(self.tmp), "XDG_CONFIG_HOME": str(self.tmp / ".config")}
        patcher = mock.patch.dict(os.environ, env)
        patcher.start()
        self.addCleanup(patcher.stop)


class ParseExportTest(unittest.TestCase):
    def test_entries(self):
        root = roke.parse_export(EXPORT)
        self.assertEqual([g.names for g in root.groups], [("Work",)])  # no recycle bin
        self.assertEqual([g.names for g in root.groups[0].groups], [("Work", "Mail")])
        self.assertEqual([e.title for e in root.entries], ["Bank"])
        entries = {e.title: e for e in root.walk()}
        self.assertEqual(set(entries), {"Bank", "Gmail"})  # no history
        self.assertEqual((entries["Bank"].path, entries["Bank"].label), ("Bank", "Bank"))
        self.assertEqual(entries["Bank"].password, "new")
        gmail = entries["Gmail"]
        self.assertEqual(gmail.path, "Work > Mail > Gmail")
        self.assertEqual(gmail.label, "Gmail  ·  Work > Mail")
        self.assertEqual((gmail.username, gmail.url), ("alice", "https://mail.example.com"))
        self.assertEqual(gmail.notes, "line one\nline two")


@unittest.skipUnless(shutil.which("keepassxc-cli"), "keepassxc-cli not installed")
class OpenDatabaseTest(TempHome):
    def test_open(self):
        db = self.tmp / "test.kdbx"
        run = lambda *args, stdin: subprocess.run(
            ["keepassxc-cli", *args], input=stdin, text=True, capture_output=True, check=True
        )
        run("db-create", "-p", str(db), stdin="pw\npw\n")
        run("add", "-q", "-u", "bob", "-p", str(db), "Bank", stdin="pw\nsecret\n")

        root, error = roke.open_database(db, "pw")
        self.assertIsNone(error)
        self.assertEqual([(e.path, e.password) for e in root.walk()], [("Bank", "secret")])

        root, error = roke.open_database(db, "wrong")
        self.assertIsNone(root)
        self.assertIn("Invalid credentials", error)


class UsageLogTest(TempHome):
    def setUp(self):
        super().setUp()
        self.db = self.tmp / "test.kdbx"
        self.entry = next(roke.parse_export(EXPORT).walk())

    def test_round_trip_is_encrypted(self):
        roke.UsageLog(self.db, "pw").touch(self.entry)
        files = list((self.tmp / ".config/roke/cache").iterdir())
        self.assertEqual(len(files), 1)
        self.assertNotIn(self.entry.uuid.encode(), files[0].read_bytes())
        self.assertEqual(files[0].stat().st_mode & 0o777, 0o600)
        self.assertGreater(roke.UsageLog(self.db, "pw").last_used(self.entry), 0)

    def test_password_change_discards(self):
        roke.UsageLog(self.db, "pw").touch(self.entry)
        log = roke.UsageLog(self.db, "changed")
        self.assertEqual(log.times, {})
        self.assertEqual(list((self.tmp / ".config/roke/cache").iterdir()), [])
        log.touch(self.entry)
        self.assertGreater(roke.UsageLog(self.db, "changed").last_used(self.entry), 0)


class ExclusionsTest(TempHome):
    def test_toggle_persists_as_salted_hashes(self):
        db = self.tmp / "test.kdbx"
        roke.Exclusions(db).toggle(("Work",))
        exclusions = roke.Exclusions(db)
        self.assertTrue(exclusions.excludes(("Work",)))
        self.assertFalse(exclusions.excludes(("Work", "Mail")))
        self.assertTrue(exclusions.hides(("Work", "Mail")))
        self.assertFalse(exclusions.hides(()))
        self.assertFalse(roke.Exclusions(self.tmp / "other.kdbx").hides(("Work",)))

        config = self.tmp / ".config/roke"
        stored = (config / "excluded-groups").read_text()
        self.assertNotIn("Work", stored)
        self.assertEqual(len(stored.split()), 1)
        self.assertEqual(len(bytes.fromhex((config / "salt").read_text())), 32)

        exclusions.toggle(("Work",))
        self.assertFalse(roke.Exclusions(db).hides(("Work", "Mail")))


class MenuTest(TempHome):
    def setUp(self):
        super().setUp()
        self.db = self.tmp / "test.kdbx"
        self.root = roke.parse_export(EXPORT)
        self.usage = roke.UsageLog(self.db, "pw")
        self.exclusions = roke.Exclusions(self.db)

    def entry_rows(self):
        with mock.patch.object(roke.ui, "choose", return_value=None) as choose:
            roke.pick_entry(self.db, self.root, self.usage, self.exclusions)
        return [roke.plain(row) for row in choose.call_args.args[1]]

    def test_entry_list(self):
        self.assertEqual(self.entry_rows(), ["Navigate groups", "Bank", "Gmail  ·  Work > Mail"])
        gmail = self.root.groups[0].groups[0].entries[0]
        self.usage.touch(gmail)
        self.assertEqual(self.entry_rows(), ["Gmail  ·  Work > Mail", "Navigate groups", "Bank"])
        self.exclusions.toggle(("Work",))
        self.assertEqual(self.entry_rows(), ["Navigate groups", "Bank"])

    def test_navigate(self):
        # root -> Work -> Exclude -> Mail -> Escape -> .. -> Escape
        answers = iter([1, 1, 2, None, 0, None])
        with mock.patch.object(roke.ui, "choose", side_effect=lambda *a, **k: next(answers)) as choose:
            self.assertFalse(roke.navigate(self.root, self.usage, self.exclusions))
        menus = [([roke.plain(r) for r in c.args[1]], c.kwargs["mesg"]) for c in choose.call_args_list]
        self.assertEqual(menus, [
            (["..", "Work >", "Bank"], "Root"),
            (["..", "Exclude group", "Mail >"], "Work"),
            (["..", "Include group", "Mail >"], "Work (excluded from the entry list)"),
            (["..", "Exclude group", "Gmail"], "Work > Mail (excluded from the entry list)"),
            (["..", "Include group", "Mail >"], "Work (excluded from the entry list)"),
            (["..", "Work >", "Bank"], "Root"),
        ])
        self.assertTrue(self.exclusions.hides(("Work", "Mail")))


    def test_copy_a_line_of_the_notes(self):
        gmail = self.root.groups[0].groups[0].entries[0]
        # View notes -> line two -> Escape -> line two -> Copy line
        answers = iter([2, 1, None, 1, 1])
        with mock.patch.object(roke.ui, "choose", side_effect=lambda *a, **k: next(answers)) as choose, \
                mock.patch.object(roke, "copy_to_clipboard") as copy:
            self.assertTrue(roke.run_actions(gmail, self.usage))
        copy.assert_called_once_with("line two")
        self.assertEqual([c.args[0] for c in choose.call_args_list], ["Action", "Notes", "Line", "Notes", "Line"])
        self.assertEqual(choose.call_args.kwargs["mesg"], "line two")
        self.assertTrue(self.usage.last_used(gmail))

    def test_notes_without_a_line_used(self):
        gmail = self.root.groups[0].groups[0].entries[0]
        # View notes -> Escape -> Escape
        answers = iter([2, None, None])
        with mock.patch.object(roke.ui, "choose", side_effect=lambda *a, **k: next(answers)):
            self.assertFalse(roke.run_actions(gmail, self.usage))


class TerminalUITest(unittest.TestCase):
    def test_clean_strips_control_characters(self):
        self.assertEqual(roke.TerminalUI.clean("a\tb\nc\x1b[31md\x00"), "a b c[31md")

    def test_choose(self):
        terminal = roke.TerminalUI()
        terminal.color = True
        result = subprocess.CompletedProcess([], 0, stdout="1\tignored\n")
        with mock.patch.object(roke.subprocess, "run", return_value=result) as run:
            index = terminal.choose(
                "Pick", ["plain", [("Ti\x1btle", "title"), (" g", "group")]],
                mesg="head", meta=["", "alice"], sort=True,
            )
        self.assertEqual(index, 1)
        cmd, lines = run.call_args.args[0], run.call_args.kwargs["input"].split("\n")
        self.assertEqual(lines, ["0\tplain\t", "1\t\033[1mTitle\033[0m\033[36m g\033[0m\t\033[2malice\033[0m"])
        self.assertIn("--header", cmd)
        self.assertEqual(cmd[cmd.index("--tiebreak") + 1], "begin,index")

        result.returncode = 130
        with mock.patch.object(roke.subprocess, "run", return_value=result):
            self.assertIsNone(terminal.choose("Pick", ["a"]))


class PickUITest(TempHome):
    def pick(self, argv, program="roke", tty=True):
        with mock.patch.object(roke.sys.stdin, "isatty", return_value=tty):
            return type(roke.pick_ui(roke.parse_args(argv), program)).__name__

    def test_pick_ui(self):
        self.assertEqual(self.pick([]), "RofiUI")
        self.assertEqual(self.pick([], program="fuzke", tty=False), "TerminalUI")
        self.assertEqual(self.pick(["--cli"], tty=False), "TerminalUI")

        with mock.patch("builtins.print"):
            self.assertEqual(roke.main(["--default", "cli"]), 0)
        self.assertEqual((self.tmp / ".config/roke/config").read_text(), "default=cli\n")
        self.assertEqual(self.pick([]), "TerminalUI")
        self.assertEqual(self.pick([], tty=False), "RofiUI")
        self.assertEqual(self.pick(["--rofi"]), "RofiUI")

        with mock.patch("builtins.print"):
            roke.main(["--default", "rofi"])
        self.assertEqual(self.pick([]), "RofiUI")


class DatabaseArgumentTest(TempHome):
    def run_main(self, argv):
        with mock.patch.object(roke, "require"), \
                mock.patch.object(roke, "unlock", return_value=None) as unlock, \
                mock.patch.object(roke, "choose_database", return_value=None), \
                mock.patch.object(roke.RofiUI, "error") as error:
            code = roke.main(["--rofi", *argv])
        return code, unlock, error

    def test_opens_and_records_the_database(self):
        db = self.tmp / "demo.kdbx"
        db.touch()
        roke.push_recent("recent-databases", "/other.kdbx")
        os.chdir(self.tmp)
        self.addCleanup(os.chdir, ROKE.parent)
        code, unlock, _ = self.run_main(["demo.kdbx"])
        self.assertEqual(code, 0)
        unlock.assert_called_once_with(db, use_saved=True)
        self.assertEqual(roke.read_recent("recent-databases"), [str(db), "/other.kdbx"])

    def test_missing_database(self):
        code, unlock, error = self.run_main([str(self.tmp / "missing.kdbx")])
        self.assertEqual(code, 1)
        unlock.assert_not_called()
        self.assertIn("does not exist", error.call_args.args[0])
        self.assertEqual(roke.read_recent("recent-databases"), [])


class StateTest(TempHome):
    def test_push_recent(self):
        for item in ("a", "b", "a", "c"):
            roke.push_recent("list", item)
        self.assertEqual(roke.read_recent("list"), ["c", "a", "b"])

    def test_common_places(self):
        for name in ("Documents", "Downloads", "Stuff"):
            (self.tmp / name).mkdir()
        (self.tmp / ".config").mkdir()
        (self.tmp / ".config/user-dirs.dirs").write_text(
            'XDG_DOCUMENTS_DIR="$HOME/Stuff"\nXDG_MUSIC_DIR="$HOME/"\n'
        )
        self.assertEqual(
            roke.common_places(),
            [self.tmp, self.tmp / "Stuff", self.tmp / "Downloads", Path("/")],
        )

    def test_list_directory(self):
        for name in ("b.kdbx", "A.KDBX", "notes.txt", ".hidden.kdbx"):
            (self.tmp / name).touch()
        for name in ("sub", ".git"):
            (self.tmp / name).mkdir()
        databases, subdirs = roke.list_directory(self.tmp)
        self.assertEqual([p.name for p in databases], ["A.KDBX", "b.kdbx"])
        self.assertEqual([p.name for p in subdirs], ["sub"])


class RememberedTest(TempHome):
    """Remembered database passwords (specs.md §2.3.1)."""

    def setUp(self):
        super().setUp()
        self.db = self.tmp / "test.kdbx"
        self.keys = {}
        fake = {
            "add": lambda desc, data, timeout: self.keys.__setitem__(desc, data),
            "read": lambda desc: self.keys.get(desc),
            "delete": lambda desc: self.keys.pop(desc, None),
            "lib": lambda: object(),
        }
        for name, func in fake.items():
            patcher = mock.patch.object(roke.Keyring, name, side_effect=func)
            patcher.start()
            self.addCleanup(patcher.stop)
        # A fast key derivation, except in test_seal.
        self.derive = mock.patch.object(
            roke.Remembered, "derive", side_effect=lambda pw, salt: hashlib.sha256(pw.encode() + salt).digest()
        )
        self.derive.start()
        self.addCleanup(self.derive.stop)
        self.root = roke.parse_export(EXPORT)

    def unlock(self, passwords, opens=("db-pw",), login_ok=True, use_saved=True):
        """Run unlock() with these prompt answers; the database opens with
        any password in opens. Returns (result, prompts' messages)."""
        answers = iter(passwords)
        with mock.patch.object(roke.ui, "password", side_effect=lambda *a, **k: next(answers)) as prompt, \
                mock.patch.object(roke, "open_database",
                                  side_effect=lambda db, pw: (self.root, None) if pw in opens else (None, "bad")), \
                mock.patch.object(roke, "check_login_password", return_value=login_ok), \
                mock.patch.object(roke.ui, "notice"):
            result = roke.unlock(self.db, use_saved=use_saved)
        self.assertEqual(next(answers, "unused"), "unused")
        return result, [(c.args[0], c.kwargs["mesg"]) for c in prompt.call_args_list]

    def test_seal(self):
        self.derive.stop()
        blob = roke.Remembered.seal(self.db, "db-pw", "login", 120)
        self.assertNotIn(b"db-pw", blob)
        saved = roke.Remembered(self.db, roke.json.loads(blob))
        self.assertEqual(saved.unseal("login"), "db-pw")
        self.assertAlmostEqual(saved.seconds_left(), 7200, delta=5)
        with self.assertRaises(roke.InvalidTag):
            saved.unseal("wrong")
        with self.assertRaises(roke.InvalidTag):
            roke.Remembered(self.tmp / "other.kdbx", roke.json.loads(blob)).unseal("login")
        self.derive.start()

    def test_remember_then_reopen(self):
        result, prompts = self.unlock(["db-pw", "login"])
        self.assertEqual(result, (self.root, "db-pw"))
        self.assertEqual([t for t, _ in prompts], ["Password", "Login password"])
        self.assertIn("Remember test.kdbx for 2 h?", prompts[1][1])
        self.assertEqual(len(self.keys), 1)

        result, prompts = self.unlock(["login"])
        self.assertEqual(result, (self.root, "db-pw"))
        self.assertEqual([t for t, _ in prompts], ["Login password"])
        self.assertIn("remembered for 2 h more", prompts[0][1])

    def test_escape_skips_remembering(self):
        self.unlock(["db-pw", None])
        self.assertEqual(self.keys, {})

    def test_not_the_login_password(self):
        result, prompts = self.unlock(["db-pw", "a", "b", "c"], login_ok=False)
        self.assertEqual(result, (self.root, "db-pw"))
        self.assertIn("That is not your login password.", prompts[-1][1])
        self.assertEqual(self.keys, {})

    def test_three_wrong_tries_forget(self):
        self.unlock(["db-pw", "login"])
        result, prompts = self.unlock(["x", "y", "z", "db-pw", None])
        self.assertEqual(result, (self.root, "db-pw"))
        self.assertIn("Wrong password, 1 try left.", prompts[2][1])
        self.assertEqual(prompts[3][0], "Password")
        self.assertEqual(self.keys, {})

    def test_escape_falls_back_and_forgets(self):
        self.unlock(["db-pw", "login"])
        result, prompts = self.unlock([None, "db-pw", None])
        self.assertEqual(result, (self.root, "db-pw"))
        self.assertEqual([t for t, _ in prompts], ["Login password", "Password", "Login password"])
        self.assertEqual(self.keys, {})

    def test_changed_database_password_forgets(self):
        self.unlock(["db-pw", "login"])
        result, prompts = self.unlock(["login", "new-pw", None], opens=("new-pw",))
        self.assertEqual(result, (self.root, "new-pw"))
        self.assertEqual(self.keys, {})

    def test_skip_saved(self):
        self.unlock(["db-pw", "login"])
        result, prompts = self.unlock(["db-pw"], use_saved=False)
        self.assertEqual([t for t, _ in prompts], ["Password"])
        self.assertEqual(len(self.keys), 1)

    def test_turned_off(self):
        self.unlock(["db-pw", "login"])
        with mock.patch("builtins.print"):
            roke.main(["--remember-minutes", "0"])
        result, prompts = self.unlock(["db-pw"])
        self.assertEqual([t for t, _ in prompts], ["Password"])

    def test_forget(self):
        self.unlock(["db-pw", "login"])
        with mock.patch("builtins.print"):
            roke.main(["--forget", str(self.db)])
        self.assertEqual(self.keys, {})

    def test_remember_minutes_setting(self):
        with mock.patch("builtins.print"):
            roke.main(["--remember-minutes", "45"])
        self.assertEqual(roke.read_config()["remember-minutes"], "45")
        _, prompts = self.unlock(["db-pw", "login"])
        self.assertIn("for 45 min?", prompts[1][1])

    def test_password_not_on_the_command_line(self):
        result = subprocess.CompletedProcess([], 1, stdout=b"", stderr=b"")
        with mock.patch.object(roke.subprocess, "run", return_value=result) as run:
            roke.open_database(self.db, "s3cret")
        self.assertNotIn("s3cret", " ".join(run.call_args.args[0]))
        self.assertIn("s3cret", run.call_args.kwargs["input"].decode())


class KeyringTest(unittest.TestCase):
    """Against the real kernel keyring, under a prefix of its own."""

    def setUp(self):
        if roke.Keyring.lib() is None:
            self.skipTest("libkeyutils is not installed")
        self.prefix = f"roke-test-{os.getpid()}:"
        self.addCleanup(roke.Keyring.delete_prefix, self.prefix)

    def test_store_read_delete(self):
        try:
            roke.Keyring.add(self.prefix + "a", b"one", 60)
        except OSError:
            self.skipTest("the kernel keyring is not available here")
        roke.Keyring.add(self.prefix + "b", b"two", 60)
        self.assertEqual(roke.Keyring.read(self.prefix + "a"), b"one")
        roke.Keyring.delete(self.prefix + "a")
        self.assertIsNone(roke.Keyring.read(self.prefix + "a"))
        self.assertEqual(roke.Keyring.delete_prefix(self.prefix), 1)
        self.assertIsNone(roke.Keyring.read(self.prefix + "b"))

    def test_expiry(self):
        try:
            roke.Keyring.add(self.prefix + "c", b"three", 1)
        except OSError:
            self.skipTest("the kernel keyring is not available here")
        roke.time.sleep(1.5)
        self.assertIsNone(roke.Keyring.read(self.prefix + "c"))

    def test_wrong_pam_password(self):
        self.assertFalse(roke.check_login_password("certainly not the login password"))


if __name__ == "__main__":
    unittest.main()
