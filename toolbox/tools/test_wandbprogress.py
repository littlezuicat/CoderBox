"""Regression tests for the W&B datastore reader."""
import io
import sys
import unittest
import zlib
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "py"))
from majing.core import expmon, wandbprogress as wandb  # noqa: E402


def fragment(kind, data):
    crc = zlib.crc32(data, zlib.crc32(bytes([kind])))
    return wandb._RECORD.pack(crc, len(data), kind) + data


class FrameTests(unittest.TestCase):
    def test_empty_first_fragment_at_block_boundary(self):
        # The header for FIRST exactly fills the remaining space in the block.
        offset = wandb._BLOCK - wandb._RECORD.size
        first = fragment(2, b"")
        last = fragment(4, b"epoch")
        following = fragment(1, b"history")
        tail = first + last + following
        self.assertEqual(list(wandb._frames(io.BytesIO(first), offset, offset)), [])
        self.assertEqual(
            list(wandb._frames(io.BytesIO(tail), offset, offset)),
            [(offset + len(first + last), b"epoch"), (offset + len(tail), b"history")],
        )
        with self.assertRaises(ValueError):
            list(wandb._frames(io.BytesIO(last), wandb._BLOCK, wandb._BLOCK))


class DiscoveryTests(unittest.TestCase):
    def test_untracked_job_sharing_gpu_with_tracked_job(self):
        groups = [
            {"pid": pid, "pids": [pid], "start": 100, "cmd": "python train.py", "gpus": [0]}
            for pid in (101, 102)
        ]
        path = "/job/wandb/offline-run-20261211_120000-run1"

        def run_command(client, cmd, timeout):
            output = f"101\t{path}\n" if "wandb-scan" in cmd else "200\n"
            return 0, output, ""

        with patch.object(expmon, "parse_round1", return_value={"procs": []}), patch.object(expmon, "build_groups", return_value=groups):
            paths, untracked = wandb.Monitor()._scan(None, [{"index": 0, "mem_used": 4096}], run_command)
        self.assertEqual(paths, {path: {0}})
        self.assertEqual(untracked, {0})

    def test_wandb_helper_is_not_training(self):
        def proc(pid, cmd, cvd):
            return {"pid": pid, "user": "u", "ppid": 1, "etimes": 50, "cwd": "/job", "out1": "", "out2": "", "cvd": cvd, "pcmd": "", "cmd": cmd}
        info = {"gpus": [{"index": i, "uuid": "GPU-%d" % i, "mem_used": 9000} for i in (0, 1)], "apps": {}, "procs": [
            proc(1, "/env/bin/python train.py", ""),
            proc(2, "/env/lib/python3.11/site-packages/wandb/bin/gpu_stats --portfile /tmp/x --ppid 9", "1"),
            proc(3, "/env/lib/python3.11/site-packages/wandb/bin/wandb-core", "1")]}
        groups = expmon.build_groups(info, 1000)
        self.assertEqual([(g["pid"], g["gpus"]) for g in groups], [(1, [1])])

    def test_eta_survives_slow_flush(self):
        samples = [(i * 3.0, i) for i in range(1, 101)]
        self.assertAlmostEqual(wandb._estimate(samples, 420, 200), 600, delta=2)
        self.assertIsNone(wandb._estimate(samples, 700, 1000))


if __name__ == "__main__":
    unittest.main()
