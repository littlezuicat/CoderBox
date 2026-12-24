# -*- coding: utf-8 -*-
"""这台电脑显示给别人看的名字：没改过就是随机的一个四字中文名，每台固定。只用来显示，不能拿来认人，也不能拿来连（连只认设备 ID）。"""
import re
import secrets

from majing.core.sharelink import clean_name
from majing.settings import settings

_ADJ = "快乐 机灵 慵懒 勇敢 安静 好奇 淡定 认真 迷糊 热心 害羞 神气 贪睡 灵巧 乐观 温柔 调皮 沉稳 爱笑 发光 蹦跳 吃饱 早起 熬夜 会飞 不困".split()
_NOUN = "土豆 番茄 南瓜 豆包 年糕 汤圆 蘑菇 玉米 柚子 荔枝 芒果 栗子 花卷 布丁 曲奇 松饼 刺猬 水獭 企鹅 海豹 树懒 柯基 橘猫 仓鼠 熊猫 考拉 鲸鱼 河马 狐狸 小鹿".split()
# 2.1.59 以前随机起的是英文（happypotato27，账号服务自动建的也是），只留着用来认出它们、换成中文；自己起的不动
_OLD = re.compile("(?:happy|sunny|lucky|brave|clever|gentle|jolly|quick|quiet|bright|cosy|swift|sleepy|cozy|merry|fluffy|witty|nimble|cheery|mellow)"
                  "(?:potato|panda|otter|maple|tiger|koala|mango|robin|whale|cedar|lemon|fox|kitten|peach|penguin|pumpkin|rabbit|hedgehog|dumpling|walnut|squirrel|cookie)"
                  r"\d{2,3}")


def get():
    n = settings.get("nickname")
    return clean_name(n) if n and not _OLD.fullmatch(str(n)) else roll()


def roll():
    n = secrets.choice(_ADJ) + secrets.choice(_NOUN)
    settings.set("nickname", n)
    return n


def put(name):
    """改名字；清空就随机换一个。返回现在的名字。"""
    if not str(name or "").strip():
        return roll()
    settings.set("nickname", clean_name(name))
    return get()
