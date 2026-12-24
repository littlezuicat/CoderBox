# -*- coding: utf-8 -*-
"""这台电脑显示给别人看的名字：没改过就是随机的一个，每台固定。只用来显示，不能拿来认人（谁都能填）。"""
import secrets

from majing.core.sharelink import clean_name
from majing.settings import settings

_ADJ = ("happy", "sunny", "lucky", "brave", "clever", "gentle", "jolly", "quick", "quiet", "bright", "cosy", "swift")
_NOUN = ("potato", "panda", "otter", "maple", "tiger", "koala", "mango", "robin", "whale", "cedar", "lemon", "fox")


def get():
    return clean_name(settings.get("nickname")) if settings.get("nickname") else roll()


def roll():
    n = "%s%s%d" % (secrets.choice(_ADJ), secrets.choice(_NOUN), secrets.randbelow(90) + 10)
    settings.set("nickname", n)
    return n


def put(name):
    """改名字；清空就随机换一个。返回现在的名字。"""
    if not str(name or "").strip():
        return roll()
    settings.set("nickname", clean_name(name))
    return get()
