"""Label contact sheets below the picture without a font or a drawtext dependency."""
import math
import struct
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


def stamp(canvas, frame, seconds, background=(18, 39, 53)):
    canvas[:] = background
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


def pairs(ff, dest, rows, portrait):
    """Each unit is an old/new pair. Labels sit outside the pictures."""
    cols = 2 if len(rows) > 4 else 1
    w, h = (290, 370) if portrait else ((360, 204) if cols == 2 else (512, 288))
    bar, seam, gap = 28, 3, 16
    width = 2*w + seam
    height = h + bar
    page = np.full(((height+gap)*math.ceil(len(rows)/cols)-gap,
                    (width+gap)*cols-gap, 3), 8, np.uint8)
    args, filters = [], []
    for row in rows:
        for path, _, _ in row:
            i = len(filters)
            args.extend(["-threads", 1, "-i", path])
            filters.append(f"[{i}:v]scale={w}:{h}:force_original_aspect_ratio=decrease,"
                           f"pad={w}:{h}:(ow-iw)/2:(oh-ih)/2,setsar=1,format=rgb24[t{i}]")
    count = len(filters)
    filters.append("".join(f"[t{i}]" for i in range(count)) + f"vstack=inputs={count}")
    with ff.pipe(*args, "-filter_complex", ";".join(filters), "-frames:v", 1,
                 "-threads", 1, "-f", "rawvideo", "-") as (proc, log):
        for i, row in enumerate(rows):
            y = i//cols * (height+gap)
            for side, (_, n, time) in enumerate(row):
                x = i%cols * (width+gap) + side*(w+seam)
                block = proc.stdout.read(w*h*3)
                if len(block) != w*h*3:
                    ff.finish(proc, log)
                    raise ValueError("Incomplete revision sheet")
                page[y:y+h, x:x+w] = np.frombuffer(block, np.uint8).reshape(h,w,3)
                stamp(page[y+h:y+height, x:x+w], n, time, (15, 65, 63) if side else (18, 39, 53))
    png(dest, page)


def read_tiles(ff, video, indices, crop, w, h):
    """Decode in order. Cap the filter expression length on Windows."""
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
                yield np.frombuffer(block, np.uint8).reshape(h, w, 3)


def export(ff, video, timeline, crop, indices, out, *, columns=None):
    """Stream a single sorted selection into pages. Keep only one page in memory."""
    cw, ch = crop[2:]
    wide = cw >= ch
    factor = min(344/cw, 250/ch) if wide else min(265/cw, 454/ch)
    w, h = max(1, round(cw*factor)), max(1, round(ch*factor))
    if columns is None:
        columns, rows = (4, 4) if wide else (5, 2)
    else:
        rows = 6
    stride, bar, gutter = max(260, w), 28, 4
    step = columns * rows
    pages = []
    for offset, tile in enumerate(read_tiles(ff, video, indices, crop, w, h)):
        pos = offset % step
        if pos == 0:
            ns = indices[offset:offset+step]
            cols = min(columns, len(ns))
            height = (h+bar+gutter)*math.ceil(len(ns)/cols)-gutter
            page = np.full((height, (stride+gutter)*cols-gutter, 3), 9, np.uint8)
        x, y = (pos % cols)*(stride+gutter), (pos // cols)*(h+bar+gutter)
        pad = (stride-w)//2
        page[y:y+h, x+pad:x+pad+w] = tile
        n = ns[pos]
        stamp(page[y+h:y+h+bar, x:x+stride], n, timeline.times[n])
        if pos + 1 == len(ns):
            name = f"sheet-{len(pages)+1:03d}.png"
            png(out / name, page)
            pages.append(dict(file=name, columns=cols, frames=ns, crop=crop))
    return pages
