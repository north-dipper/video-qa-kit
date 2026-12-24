"""Label contact sheets below the picture without a font or a drawtext dependency."""
import math
from hashlib import sha256
import struct
from pathlib import Path
from tempfile import TemporaryDirectory, TemporaryFile
import zlib

import numpy as np

from .frames import select_filter
from .media import source

# Each row is a five-bit mask. Keep the label out of the source pixels.
_DIGITS = {
    "0": (14, 17, 19, 21, 25, 17, 14), "1": (4, 12, 4, 4, 4, 4, 14),
    "2": (14, 17, 1, 2, 4, 8, 31), "3": (30, 1, 1, 14, 1, 1, 30),
    "4": (2, 6, 10, 18, 31, 2, 2), "5": (31, 16, 30, 1, 1, 17, 14),
    "6": (6, 8, 16, 30, 17, 17, 14), "7": (31, 1, 2, 4, 8, 8, 8),
    "8": (14, 17, 17, 14, 17, 17, 14), "9": (14, 17, 17, 15, 1, 2, 12),
    "#": (10, 10, 31, 10, 31, 10, 10), ":": (0, 0, 4, 0, 4, 0, 0),
    ".": (0, 0, 0, 0, 0, 6, 6), "-": (0, 0, 0, 31, 0, 0, 0),
}
_MASKS = {k: (np.array(rows)[:, None] & (1 << np.arange(4, -1, -1))) != 0
          for k, rows in _DIGITS.items()}


def stamp(canvas, frame, seconds):
    canvas[:] = (18, 39, 53)
    minutes, ms = divmod(round(abs(seconds) * 1000), 60000)
    sign = "-" if seconds < 0 else ""
    left, right = f"#{frame}", f"{sign}{minutes:02d}:{ms//1000:02d}.{ms%1000:03d}"
    size = min(3 if canvas.shape[1] >= 440 else 2, (canvas.shape[1]-24)//(6*(len(left)+len(right))))
    top = (len(canvas)-7*size)//2
    for label, x, color in ((left, 8, (132, 232, 212)),
                            (right, canvas.shape[1]-len(right)*6*size-8, (238, 245, 247))):
        for digit in label:
            mask = _MASKS[digit].repeat(size, 0).repeat(size, 1)
            canvas[top:top+7*size, x:x+5*size][mask] = color
            x += 6*size


def png(path, picture):
    """Encode an 8-bit RGB contact sheet. All image processing happens in FFmpeg."""
    def chunk(kind, data):
        return (struct.pack(">I", len(data)) + kind + data
                + struct.pack(">I", zlib.crc32(kind+data)))
    h, w, _ = picture.shape
    header = struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)
    rows = b"".join(b"\0"+line.tobytes() for line in picture)
    path.write_bytes(b"\x89PNG\r\n\x1a\n"+chunk(b"IHDR", header)
                     + chunk(b"IDAT", zlib.compress(rows, 3))+chunk(b"IEND", b""))


def read_tiles(ff, video, indices, crop, w, h, raw):
    """Cache only scaled tiles. Overlapping requests share their decode."""
    x, y, cw, ch = crop
    filters = (f"crop={cw}:{ch}:{x}:{y}:exact=1,"
               f"scale={w}:{h}:flags=lanczos,format=rgb24")
    for begin in range(0, len(indices), 800):
        batch = indices[begin:begin+800]
        vf = select_filter(batch) + "," + filters
        with ff.pipe(*source(video), "-map", "0:V:0", "-vf", vf, "-frames:v", len(batch),
                     "-fps_mode", "passthrough", "-threads", 1, "-f", "rawvideo", "-") as (proc, log):
            for _ in batch:
                block = proc.stdout.read(w*h*3)
                if len(block) != w*h*3:
                    ff.finish(proc, log)
                    raise ValueError("Incomplete source image while preparing contact sheets")
                raw.write(block)


def dimensions(crop, detail):
    _, _, cw, ch = crop
    wide = cw >= ch
    width, height = ((528, 386) if wide else (360, 620)) if detail else ((344, 250) if wide else (265, 454))
    factor = min(width/cw, height/ch)
    return max(1, round(cw*factor)), max(1, round(ch*factor))


def export(ff, video, timeline, groups, out, *, detail=False, columns=None, compact=False):
    """Read the source once for up to eight simultaneous crop requests."""
    jobs = []
    def use_detail(crop):
        return detail and not (compact and tuple(crop) == (0, 0, timeline.width, timeline.height))

    for crop, requests in groups.items():
        numbers = sorted({n for _, group, _ in requests for n in group})
        if numbers:
            # Keep true detail for cropped regions even on a quick pass.
            jobs.append((list(crop), numbers, requests, *dimensions(crop, use_detail(crop))))
    for start in range(0, len(jobs), 8):
        batch = jobs[start:start+8]
        # Limit the length of ffmpeg filter expressions, including on Windows.
        if len(batch) == 1 or sum(len(job[1]) for job in batch) > 800:
            for crop, numbers, requests, w, h in batch:
                with TemporaryFile(dir=out) as raw:
                    read_tiles(ff, video, numbers, crop, w, h, raw)
                    layout(raw, timeline, crop, numbers, requests, w, h, out, use_detail(crop), columns)
            continue
        with TemporaryDirectory(dir=out) as tmp:
            paths = [Path(tmp)/f"{i}.rgb" for i in range(len(batch))]
            graph = [f"[0:V:0]split={len(batch)}" + "".join(f"[s{i}]" for i in range(len(batch)))]
            outputs = []
            for i, ((x, y, cw, ch), numbers, _, w, h) in enumerate(batch):
                graph.append(f"[s{i}]{select_filter(numbers)},crop={cw}:{ch}:{x}:{y}:exact=1,"
                             f"scale={w}:{h}:flags=lanczos,format=rgb24[out{i}]")
                outputs.extend(["-map", f"[out{i}]", "-frames:v", len(numbers), "-threads", 1,
                                "-fps_mode", "passthrough", "-f", "rawvideo", paths[i]])
            ff.run(*source(video), "-filter_complex", ";".join(graph), *outputs)
            for path, (crop, numbers, requests, w, h) in zip(paths, batch):
                if path.stat().st_size != w*h*3*len(numbers):
                    raise ValueError("Incomplete frame selection during crop export")
                with path.open("rb") as raw:
                    layout(raw, timeline, crop, numbers, requests, w, h, out, use_detail(crop), columns)


def layout(raw, timeline, crop, numbers, requests, w, h, out, detail, columns):
    if columns is None:
        wide = w >= h
        columns, rows = ((3, 3) if wide else (4, 2)) if detail else ((4, 4) if wide else (5, 2))
    else:
        rows = 6
    stride = max(260, w)
    bar = 36 if detail else 28
    gutter = 4
    step = columns * rows
    offsets = {n: i*w*h*3 for i, n in enumerate(numbers)}
    for prefix, group, pages in requests:
        for start in range(0, len(group), step):
            ns = group[start:start+step]
            cols = min(columns, len(ns))
            height = (h+bar+gutter)*math.ceil(len(ns)/cols)-gutter
            page = np.full((height, (stride+gutter)*cols-gutter, 3), 9, np.uint8)
            tiles = []
            for i, n in enumerate(ns):
                raw.seek(offsets[n])
                data = np.frombuffer(raw.read(w*h*3), np.uint8).reshape(h, w, 3)
                # Hash the rendered pixels before the unique frame/time label.
                tiles.append(sha256(data).hexdigest())
                x, y = (i % cols)*(stride+gutter), (i // cols)*(h+bar+gutter)
                pad = (stride-w)//2
                page[y:y+h, x+pad:x+pad+w] = data
                stamp(page[y+h:y+h+bar, x:x+stride], n, timeline.times[n])
            name = f"{prefix}-{start//step+1:03d}.png"
            png(out / name, page)
            pages.append(dict(file=name, columns=cols, frames=ns, crop=crop, tiles=tiles))
