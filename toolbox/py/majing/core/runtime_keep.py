# -*- coding: utf-8 -*-
"""已经装出去的运行时里还带着这几个模块，但现在没有代码用它们（原来是主机同步用的）。
运行时 id 按导入清单算，去掉一个就变，所有人要重下 94 MB 整包，所以在这里留个名。下次本来就要换运行时的时候，连这个文件一起删。"""


def _never_called():
    import argparse  # noqa: F401
    import msvcrt  # noqa: F401
    from zoneinfo import ZoneInfo  # noqa: F401
    from cryptography.exceptions import InvalidTag  # noqa: F401
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM  # noqa: F401
    from cryptography.hazmat.primitives.kdf.argon2 import Argon2id  # noqa: F401
