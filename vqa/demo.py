"""Offline demo: an original coastal scene, a white frame and optional lost sound."""
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

import numpy as np

from . import diff, workspace


def polygon(img, points, color):
    """Fill a convex shape, clipping at the frame edges."""
    points = np.array(points, dtype=float)
    left = max(0, int(points[:, 0].min()))
    right = min(img.shape[1], int(points[:, 0].max())+1)
    top = max(0, int(points[:, 1].min()))
    bottom = min(img.shape[0], int(points[:, 1].max())+1)
    if top >= bottom or left >= right:
        return
    y, x = np.ogrid[top:bottom, left:right]
    inside = np.ones((bottom-top, right-left), bool)
    cx, cy = points.mean(axis=0)
    for (u, v), (s, t) in zip(points, np.roll(points, 1, axis=0)):
        side = (cx-u)*(t-v) - (cy-v)*(s-u)
        inside &= ((x-u)*(t-v) - (y-v)*(s-u))*side >= 0
    img[top:bottom, left:right][inside] = color


def landscape():
    y, x = np.ogrid[:360, :640]
    stops = [0, 98, 180, 196, 197, 250, 360]
    colors = [(31, 80, 103), (136, 163, 170), (250, 160, 109), (255, 189, 118),
              (96, 139, 149), (30, 93, 113), (11, 39, 64)]
    scene = np.array([np.interp(np.arange(360), stops, c) for c in zip(*colors)]).T
    scene = scene[:, None, :] + np.zeros((1, 640, 1))
    r = np.hypot(x-197, y-142)
    sky = scene[:197]
    glow = np.exp(-r[:197, :, None]/107)
    sky += (np.array([255, 167, 89]) - sky)*glow
    scene[r <= 39] = [255, 235, 166]
    for index, tint in enumerate([(121, 119, 132), (64, 90, 110), (24, 56, 79)]):
        ridge = 189 + index*6 + 18*np.cos(x/77-2.6) + 8*np.sin(x/19+index)
        ridge -= (np.abs(x-248)/50)**2 * (1.4+index*.18)
        ridge += 1.7*np.sin(x/4)+1.2*np.cos(x/2)
        scene[(y >= ridge) & (y < 197)] = tint
    # Headland, light tower and its glazed lantern room.
    navy, lit, shade = (15, 47, 65), (255, 222, 166), (161, 120, 110)
    polygon(scene, [(453, 196), (495, 155), (575, 149), (640, 179), (640, 198)], navy)
    polygon(scene, [(477, 162), (534, 153), (573, 199), (414, 198)], navy)
    polygon(scene, [(497, 155), (505, 88), (521, 88), (529, 155)], shade)
    polygon(scene, [(497, 155), (505, 88), (514, 88), (513, 155)], lit)
    for y0 in (100, 128):
        off = (y0-88)/8
        polygon(scene, [(505-off, y0), (521+off, y0), (523+off, y0+13),
                        (503-off, y0+13)], (180, 66, 52))
    scene[82:90, 499:528] = navy
    scene[68:82, 504:523] = navy
    scene[69:81, 506:514] = [255, 239, 176]
    scene[69:81, 516:521] = [255, 183, 100]
    scene[49:69, 512:514] = navy
    polygon(scene, [(500, 68), (513, 56), (527, 68)], navy)
    scene[142:157, 509:516] = navy
    scene[154:164, 488:541] = navy
    return scene


def frames():
    scene = landscape()
    y, x = np.ogrid[:163, :640]
    depths = 1 + y/44
    for i in range(96):
        img = scene.copy()
        t = i/24
        ripples = np.sin(y*1.71 + 2.4*t + 1.7*np.sin(x/17-t)) + .62*np.cos(y*3.39+x/19+3*t)
        water = img[197:]
        water += ripples[:, :, None] * (5, 10, 12)
        gold = np.exp(-((x-197)/(44+0.35*y))**2) * np.clip(.46+.43*ripples, 0, 1)
        water += (np.array([255, 195, 116])-water)*gold[:, :, None]
        # The boat moves smoothly through the reflection. No text or audio is needed.
        bx = 88 + 68*t
        by = 263 + 1.6*np.sin(4*t)
        xx = x - bx + ripples*depths
        yy = y + 197 - by
        water[(yy > 0) & (yy < 53) & (np.abs(xx) < (51-yy*.7)) & (ripples > 0)] *= .64
        water[(yy > 0) & (yy < 58) & (np.abs(xx) < (28-yy*.4)) & (ripples < -.28)] += (37, 23, 11)
        def boat(points, color):
            polygon(img, [(bx+u, by+v) for u, v in points], color)
        boat([(-64, -12), (56, -12), (37, 0), (-44, 0)], (10, 34, 49))
        boat([(-60, -13), (58, -13), (53, -10), (-57, -10)], (232, 123, 70))
        boat([(-8, -119), (-6, -119), (-6, -11), (-8, -11)], (22, 50, 71))
        boat([(-11, -106), (-11, -22), (-57, -18)], (228, 95, 54))
        boat([(-3, -116), (46, -24), (-3, -18)], (255, 227, 171))
        boat([(-2, -96), (6, -32), (36, -30)], (249, 186, 118))
        boat([(-8, -119), (-29, -115+2*np.sin(t*9)), (-8, -110)], (179, 52, 39))
        yield np.clip(img, 0, 255).astype("uint8")


def run(ff, args, out):
    old, new = out/"before.mp4", out/"after.mp4"
    with TemporaryDirectory(dir=out) as tmp:
        raw = Path(tmp)/"coast.rgb"
        with raw.open("wb") as stream:
            for frame in frames():
                stream.write(frame.tobytes())
        for dest, vf in [(old, "drawbox=color=white:t=fill:enable='eq(n,48)'"), (new, "null")]:
            # Use a separate input for both cuts so that video frame numbering stays identical.
            sound = ["-an"]
            if not args.silent:
                af = "aresample=48000,atrim=end=4,asetnsamples=n=480"
                if dest == old:
                    af += ",volume=0:enable='gte(t,2.6)*lt(t,3.4)'"
                sound = ["-i", Path(__file__).with_name("water.flac"),
                         "-af", af, "-c:a", "alac", "-sample_fmt", "s16p"]
            ff.run("-f", "rawvideo", "-pixel_format", "rgb24", "-video_size", "640x360",
                   "-framerate", 24, "-i", raw, *sound, "-vf", vf, "-c:v", "libx264",
                   "-g", 1, "-threads", 2, "-pix_fmt", "yuv420p", "-crf", 15, dest)
    workspace.review(ff, SimpleNamespace(video=old, budget=24, visual_only=True,
                                         timeline=None, reference=None, lang=args.lang), out)
    comparison = out/"comparison"
    comparison.mkdir()
    diff.run(ff, SimpleNamespace(video=old, new=new, mixes=None,
                                 issues=out/"report.json", lang=args.lang), comparison)
    print("Open report.html or brief.txt, then comparison/brief.txt or comparison/report.md.")
