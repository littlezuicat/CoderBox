# -*- coding: utf-8 -*-
"""训练曲线：用自己拼出来的 W&B 记录文件，核对数值、分段读、坏文件和抽稀。"""
import json
import math
import os
import random
import struct
import sys
import unittest
import zlib
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "py"))
from majing.core import wandbcurves as wc  # noqa: E402
from majing.core import wandbprogress as wb  # noqa: E402

PATH = "/job/wandb/offline-run-20261223_081000-a1b2c3/run-a1b2c3.wandb"


def varint(n):
    out = b""
    while n > 127:
        out += bytes([n & 127 | 128])
        n >>= 7
    return out + bytes([n])


def ld(field, data):
    return varint(field << 3 | 2) + varint(len(data)) + data


def item(key, raw, nested=False, field=16):
    names = b"".join(ld(2, k.encode()) for k in key.split("/")) if nested else ld(1, key.encode())
    return ld(1, names + ld(field, raw.encode()))


def history(row, nested=False, step=None):
    body = b"".join(item(k, v if isinstance(v, str) else json.dumps(v), nested) for k, v in row.items())
    if step is not None:
        body += ld(2, varint(1 << 3) + varint(step))
    return ld(2, body)


def datastore(records):
    """按 W&B 的写法分块：每块 32 KB，装不下就拆成首、中、尾几段。"""
    out = bytearray(wb._HEADER)
    for rec in records:
        first = True
        while True:
            left = wb._BLOCK - len(out) % wb._BLOCK
            if left < wb._RECORD.size:
                out += b"\0" * left
                left = wb._BLOCK
            part, rec = rec[:left - wb._RECORD.size], rec[left - wb._RECORD.size:]
            kind = (1 if not rec else 2) if first else (4 if not rec else 3)
            out += wb._RECORD.pack(zlib.crc32(part, zlib.crc32(bytes([kind]))), len(part), kind) + part
            first = False
            if not rec:
                break
    return bytes(out)


RUN = ld(17, ld(8, "实验甲".encode()) + ld(17, varint(1 << 3) + varint(1766448600)))
EXIT = ld(18, b"")


class ParseTests(unittest.TestCase):
    def read(self, records):
        c = wc.Curves()
        c.feed(datastore(records), 0)
        return c

    def test_all_numbers(self):
        c = self.read([RUN] + [history({"train/loss": 1 / (i + 1), "_step": i * 10, "_runtime": i * 2.5, "_timestamp": 1e9 + i, "note": "字", "flag": True}) for i in range(50)] + [EXIT])
        self.assertEqual((c.name, c.start, c.finished, c.broken), ("实验甲", 1766448600, True, ""))
        self.assertEqual(list(c.series), ["train/loss"])                    # 下划线开头的、文字、真假都不画
        v = c.view()[0]
        self.assertEqual((v["n"], v["x"][:3], v["t"][:3], v["y"][0]), (50, [0, 10, 20], [0, 2.5, 5], 1))

    def test_key_forms(self):
        rows = [history({"val/psnr": 30}, nested=True, step=7), history({"m": {"a": 1, "b": {"c": 2.5}}}), history({"img": {"_type": "image-file", "size": 9}})]
        c = self.read(rows)
        self.assertEqual({k: list(s.val) for k, s in c.series.items()}, {"val.psnr": [30], "m.a": [1], "m.b.c": [2.5]})
        self.assertEqual(c.steps[0], 7)

    def test_nan(self):
        c = self.read([history({"loss": v, "_step": i}) for i, v in enumerate(["1.5", "NaN", "Infinity", "2"])])
        v = c.view()[0]
        self.assertEqual((v["y"], v["x"], v["bad"], v["bad_step"]), ([1.5, 2], [0, 3], 2, 1))
        json.dumps(v, allow_nan=False)

    def test_sparse_metric_keeps_own_steps(self):
        c = self.read([history({"train/loss": i, "_step": i, **({"val/psnr": 20 + i} if i % 10 == 0 else {})}) for i in range(31)])
        self.assertEqual({v["key"]: v["x"] for v in c.view()}["val/psnr"], [0, 10, 20, 30])

    def test_incremental_equals_whole(self):
        rng = random.Random(3)
        raw = datastore([RUN] + [history({"loss": rng.random(), "pad": "x" * rng.randrange(3000), "_step": i}) for i in range(200)] + [EXIT])
        whole = wc.Curves()
        whole.feed(raw, 0)
        part = wc.Curves()
        while part.offset < len(raw):
            before = part.offset
            n = rng.randrange(4000, 60000)
            part.feed(raw[before:before + n], before)
        self.assertEqual(part.view(5000), whole.view(5000))
        self.assertTrue(part.finished)
        self.assertGreater(len(raw), wb._BLOCK * 3)

    def test_damaged_keeps_front(self):
        good = datastore([history({"loss": i, "_step": i}) for i in range(20)])
        c = wc.Curves()
        c.feed(good + b"\x99" * 200, 0)
        self.assertEqual(c.series["loss"].val[-1], 19)
        self.assertTrue(c.broken)

    def test_thin_keeps_spikes(self):
        c = self.read([history({"loss": 99 if i == 1234 else -5 if i == 777 else 1 + i % 7 * 0.01, "_step": i}) for i in range(3000)])
        v = c.view(200)[0]
        self.assertLessEqual(len(v["y"]), 202)
        self.assertEqual((max(v["y"]), min(v["y"]), v["x"][0], v["x"][-1], v["n"]), (99, -5, 0, 2999, 3000))
        self.assertEqual(v["x"], sorted(v["x"]))


class ReadTests(unittest.TestCase):
    def setUp(self):
        wc._RUNS.clear()
        self.raw = datastore([RUN] + [history({"loss": i, "_step": i}) for i in range(100)])
        p = mock.patch.object(wc, "_fetch", side_effect=lambda a, p, o, n: (len(self.raw), self.raw[o:o + n]))
        self.fetch = p.start()
        self.addCleanup(p.stop)

    def test_same_then_new(self):
        a = wc.read_run("h", PATH)
        self.assertEqual((a["ok"], a["more"], a["finished"], a["step"]), (True, False, False, 99))
        self.assertTrue(wc.read_run("h", PATH, a["rev"])["same"])
        self.raw = datastore([RUN] + [history({"loss": i, "_step": i}) for i in range(150)] + [EXIT])
        b = wc.read_run("h", PATH, a["rev"])
        self.assertEqual((b["finished"], b["step"], b["series"][0]["n"]), (True, 149, 150))
        self.assertEqual([s["key"] for s in wc.read_run("h", PATH, b["rev"], 3000, "loss")["series"]], ["loss"])

    def test_rewritten_smaller_file_starts_over(self):
        wc.read_run("h", PATH)
        self.raw = datastore([history({"loss": 7, "_step": 0})])
        r = wc.read_run("h", PATH)
        self.assertEqual((r["ok"], r["series"][0]["y"]), (True, [7]))

    def test_small_chunks_resume(self):
        wc._RUNS[("h", PATH)] = c = wc.Curves()
        c.chunk = 300
        with mock.patch.object(wc, "_CHUNK", 300):
            first = wc.read_run("h", PATH, budget=0)
            self.assertTrue(first["more"])
            r, n = first, 0
            while r["more"] and n < 500:
                r, n = wc.read_run("h", PATH, budget=0), n + 1
        self.assertEqual(r["series"][0]["n"], 100)

    def test_refuses_other_files(self):
        for p in ("/etc/passwd", "/job/wandb/x/run-a.wandb", "/job/wandb/offline-run-20261223_081000-a1b2c3/../../../etc/passwd", ""):
            self.assertFalse(wc.read_run("h", p)["ok"], p)
        self.fetch.assert_not_called()

    def test_gone(self):
        self.fetch.side_effect = FileNotFoundError("x")
        self.assertEqual(wc.read_run("h", PATH)["error"], "这条训练记录已经不在了")


class EntryTests(unittest.TestCase):
    def test_name_and_state(self):
        head = datastore([RUN, history({"loss": 1})])
        e = wc._entry(PATH, 10, 1000, 1100, head[:len(head) - 5])
        self.assertEqual((e["name"], e["dir"], e["started"], e["live"]), ("实验甲", "/job", "2026-12-23 08:10", True))
        self.assertEqual(wc._entry(PATH, 10, 1000, 9000, b"")["name"], "job")
        self.assertFalse(wc._entry(PATH, 10, 1000, 9000, b"")["live"])


if __name__ == "__main__":
    unittest.main()
