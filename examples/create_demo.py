"""Build an original synthetic two-episode sample, never merge into an existing folder."""

import argparse
from pathlib import Path
from random import Random

from PIL import Image, ImageDraw


def scene(i, output):
    rng = Random(9381 + i)
    sky, water, ink, sun = "#65a4b7", "#226678", "#162c48", "#fada98"
    im = Image.new("RGB", (720, 960), "#fff5d8")
    d = ImageDraw.Draw(im)

    def coast(x, y, w, h, k):
        horizon = y + int(h * 0.67)
        top = [
            (49, 105, 151),
            (188, 100, 105),
            (44, 68, 111),
            (30, 65, 94),
            (198, 97, 86),
        ][k]
        for t in range(horizon - y):
            d.line(
                (x, y + t, x + w, y + t),
                tuple(
                    int(a + (b - a) * t / (horizon - y))
                    for a, b in zip(top, (252, 198, 139))
                ),
            )
        cx = x + int(w * (0.25 + 0.10 * k))
        cy = y + int(h * 0.4)
        r = int(h * 0.18)
        d.ellipse((cx - r, cy - r, cx + r, cy + r), sun)
        d.rectangle((x, horizon, x + w, y + h), water)
        for _ in range(w // 2):
            u = rng.randrange(x, x + w - 30)
            v = rng.randrange(horizon + 1, y + h)
            d.line(
                (u, v, u + 25, v),
                sun if abs(cx - u) < w * 0.08 else rng.choice([ink, sky]),
                2,
            )
        tx = x + int(w * (0.70 if k % 2 else 0.29))
        ty = horizon - int(h * 0.34)
        d.polygon(
            [(tx - 38, horizon), (tx - 19, ty), (tx + 19, ty), (tx + 38, horizon)],
            "#fff3cc",
        )
        d.rectangle((tx - 22, ty - 26, tx + 22, ty), ink)
        d.rectangle((tx - 14, ty - 20, tx + 14, ty - 5), sun)
        d.polygon([(tx - 30, ty - 26), (tx, ty - 58), (tx + 30, ty - 26)], "#b63e33")
        d.polygon(
            [
                (tx - 125, horizon + 38),
                (tx - 36, horizon - 15),
                (tx + 46, horizon - 8),
                (tx + 110, horizon + 38),
            ],
            ink,
        )
        for n in range(5):
            u = x + rng.randrange(25, w - 25)
            v = y + rng.randrange(20, 65)
            d.line((u - 12, v, u, v + 7, u + 12, v - 3), ink, 3)

    if not i:
        coast(0, 0, 719, 959, i)
    else:
        coast(20, 20, 679, 547, i)
        coast(20, 585, 319, 351, 5 - i)
        d.rectangle((357, 585, 699, 936), ink)
        cx, cy = 530, 746
        d.ellipse(
            (cx - 137, cy - 137, cx + 137, cy + 137), [sky, sun, sky, water, sun][i]
        )
        d.rectangle((424, 690, 638, 818), "#fff3cc", outline=ink, width=5)
        d.line((424, 690, 531, 774, 638, 690), ink, 5)
        d.ellipse((515, 755, 547, 787), "#b63e33")
        d.text((475, 890), f"TIDAL POST  /  0{i}", fill=sun)
    im.save(output, quality=91)


def create(root):
    root.mkdir(exist_ok=False)
    work = root / "潮汐邮局"
    novel = work / "novel"
    novel.mkdir(parents=True)
    (work / "meta.toml").write_text(
        'title="潮汐邮局"\nauthor="静阅"\ntags=["海岛","奇幻"]\nsummary="灯塔收到了一封从明天寄来的信。"\n',
        encoding="utf-8",
    )
    (novel / "001-序章.txt").write_text(
        """每年十月，岛的东边都会多出一间邮局。

浮出海面的第一样东西是屋脊，第二样是铜风标，最后才是挂在门上的铃铛。铃声顺着风爬上灯塔，把正在打瞌睡的阿禾叫醒。

“塔上有人吗？这里有你的信！”

阿禾从窗台探出脑袋。一个黄雨衣邮差站在礁石上，正挥着一只蓝信封。她把小铁桶沿着塔壁放下去，系在桶柄上的绳子短了两尺，邮差只好踮脚一抛。

咚。铁桶里多了一小片蓝天。

等她把信拿到手，潮水已经漫过礁石。邮戳印着十月十七日。她抬头看了一眼挂历。今天是十月十六日。

信里只有半张海图，背后写着一行铅笔字。今晚九点，请守住灯光。""",
        encoding="utf-8",
    )
    (novel / "novel.txt").write_text(
        """海图的一角沾着盐，沿着折痕，露出一串小小的脚印。

第一章 借一束光
傍晚送来的木箱本该装着备用电池。阿禾撬开箱盖，十二只玻璃浮球一齐映出了她的脸。

码头的船长在电话里说，送货单被人调换了。今晚风太大，得等天亮才能送来电池。

“那就借我一束光吧。九点整，请把探照灯对准塔顶。”

她把浮球一只一只搬上楼。每经过一扇窗，玻璃就轻轻叮当一声，像是身后跟着一支很小的乐队。

第二章 回信
九点，灯丝轻轻一颤。港口的光穿过透镜，在十二只浮球之间跳来跳去，最后落在摊开的海图上。

屋顶站着一个穿黄雨衣的小人。阿禾把纸转了半圈，光路接上港口，小人顺着那条路走了出来。

“等等，那封信是谁寄的？”

邮差指了指她手里的铅笔。

第二天早上，阿禾裁下剩余的半张海图，写好那句熟悉的话。楼下传来清脆的铃响。这一次，她记得把绳子接长两尺。""",
        encoding="utf-8",
    )
    scene(0, work / "cover.jpg")
    for i in range(1, 5):
        m = work / "manga" / ("第1话 蓝信封" if i < 3 else "第2话 借光")
        m.mkdir(parents=True, exist_ok=True)
        scene(i, m / f"page{1 + (i - 1) % 2}.jpg")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "destination", type=Path, help="新建独立的示例书库，目标必须不存在"
    )
    create(parser.parse_args().destination)
