"""Regression tests for the W&B datastore reader."""
import io
import sys
import unittest
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "py"))
from majing.core import wandbprogress as wandb  # noqa: E402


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


if __name__ == "__main__":
    unittest.main()
