# -*- coding: utf-8 -*-
"""远控 Linux 主机时替对方启动 RustDesk、下发密码的那两段脚本，用假的 pgrep / sudo / systemctl 实际跑一遍。"""
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "py"))

from majing.core import sshdesk  # noqa: E402

STUBS = {
    "pgrep": '[ -f running ]',
    "systemctl": 'echo "systemctl $*" >>calls; [ -f canstart ] || exit 1; : >running',
    "sudo": 'echo "sudo $*" >>calls; [ "$1" = -n ] && shift; "$@"',
    "rustdesk": 'echo "$*" >>got; echo "Done!"',
}


def _bash():
    if os.name != "nt":
        return shutil.which("sh")
    d = shutil.which("git")                       # 别用 System32 里的 bash（那是 WSL）
    for _ in range(3):                            # git 可能在 cmd\ 或 mingw64\bin\ 下面
        d = d and os.path.dirname(d)
        p = d and os.path.join(d, "bin", "bash.exe")
        if p and os.path.isfile(p):
            return p
    return None


@unittest.skipUnless(_bash(), "没有可用的 sh")
class LinuxRustdesk(unittest.TestCase):
    def run_sh(self, script, *flags):
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, True)
        for name, body in STUBS.items():
            p = os.path.join(d, name)
            with open(p, "w", encoding="utf-8", newline="\n") as f:
                f.write("#!/bin/sh\n" + body + "\n")
            os.chmod(p, 0o755)
        for name in flags:
            open(os.path.join(d, name), "w").close()
        out = subprocess.run([_bash(), "-c", 'PATH="$PWD:$PATH"; ' + script + "echo END PWOK=$PWOK"], cwd=d,
                             capture_output=True, text=True, encoding="utf-8", timeout=60).stdout

        def read(name):
            p = os.path.join(d, name)
            if not os.path.exists(p):
                return ""
            with open(p, encoding="utf-8") as f:
                return f.read()
        return out, read("calls"), read("got")

    def test_running_is_left_alone(self):
        out, calls, _ = self.run_sh(sshdesk._linux_rd_up(), "running")
        self.assertIn("END", out)
        self.assertNotIn("systemctl", calls)

    def test_stopped_is_started_not_enabled(self):
        out, calls, _ = self.run_sh(sshdesk._linux_rd_up(), "canstart")
        self.assertIn("END", out)
        self.assertIn("systemctl --no-ask-password start rustdesk", calls)
        self.assertNotIn("enable", calls)

    def test_cannot_start_says_so(self):
        out, _, _ = self.run_sh(sshdesk._linux_rd_up())
        self.assertIn("RD_STOPPED", out)
        self.assertNotIn("END", out)

    def test_password_never_follows_sudo(self):
        out, calls, got = self.run_sh(sshdesk._linux_set_pw("Secret123abc"))
        self.assertIn("PWOK=1", out)
        self.assertEqual(got.strip(), "--password Secret123abc")      # 密码确实交到了 rustdesk
        self.assertIn("sudo -n sh -c", calls)
        self.assertNotIn("Secret123abc", calls)                       # sudo 记日志记的就是这些参数


if __name__ == "__main__":
    unittest.main()
