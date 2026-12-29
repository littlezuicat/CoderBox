# -*- coding: utf-8 -*-
"""只为让运行时 id 不变，从不执行，别 import。

“PDF 修复”下架后这些模块没人用了，但打包按“代码里出现过哪些 import”算运行时 id（tools/build_payload.py），
删掉会让所有人重下整包。哪天别的改动本来就要换 id，顺手把这个文件删了（连同 requirements 和 spec 里的 fonttools）。
"""
if False:
    import gc
    import traceback
    from fontTools.agl import UV2AGL, toUnicode
    from fontTools.cffLib import CFFFontSet
    from fontTools.encodings.MacRoman import MacRoman
    from fontTools.encodings.StandardEncoding import StandardEncoding
    from fontTools.fontBuilder import FontBuilder
    from fontTools.pens.basePen import BasePen
    from fontTools.pens.ttGlyphPen import TTGlyphPen
    from fontTools.t1Lib import T1Font
    from fontTools.ttLib import TTFont
    from fontTools.ttLib.tables._c_m_a_p import cmap_format_0, cmap_format_4
