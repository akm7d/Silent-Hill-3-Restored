"""Build 16:9 SH3 PC movies: HD Collection picture, original PC audio, original PC frame timing.

For every PC frame the matching HD frame is found (Viterbi over small frame offsets, comparing normalised
thumbnails of the shared 4:3 centre), so inserted or dropped HD frames are absorbed and the PC audio,
copied untouched, stays in sync. Video is MPEG-1 1280x720 in a 2048-byte-packet program stream, wrapped
with the original file's header (see sh3movie.py).

Audio: "pc" (default) copies the PC movie's MPEG audio untouched (the same mix as the PS2 disc); "ps2" takes the
uncompressed PCM from the user's PS2 disc (ps2movie.py), lines it up with the PC audio and encodes it as MPEG
layer II at 384 kbit/s.

usage: build_movies.py <PS3 disc: ISO or folder> <PC game dir> <out dir> [--audio pc|ps2 --ps2-iso ISO] [names...]
"""
import os, re, subprocess, sys, tempfile
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import sh3movie  # noqa: E402
from ffmpegpath import FFMPEG  # noqa: E402
import ps2movie  # noqa: E402
sys.path.insert(0, os.path.join(HERE, '..', '..'))
from discsrc import Ps3Disc  # noqa: E402

NAMES = ['op', 'ed_n', 'ed_b', 'ed_u', 'henshin', 'huxx', 'muxx']
W, H = 1280, 720
MAXOFF = 15        # largest HD-vs-PC frame offset searched
SWITCH = 6.0       # cost of changing the offset (keeps the mapping steady through static shots)
# Movies kept frame-for-frame: ed_n's credits text was redone for the HD release, so matching against the
# PC frames follows text positions; its HD soundtrack lines up with the PC one at zero offset.
IDENTITY = {'ed_n'}


def thumbs(path, crop):
    raw = subprocess.run([FFMPEG, '-v', 'error', '-i', path, '-vf', f'{crop},scale=32:32,format=gray',
                          '-f', 'rawvideo', '-'], capture_output=True, check=True).stdout
    t = np.frombuffer(raw, np.uint8).reshape(-1, 1024).astype(np.float32)
    t -= t.mean(1, keepdims=True)
    t /= t.std(1, keepdims=True) + 8.0
    return t


def video_frames(path):
    """Number of video frames in a file (ffmpeg only; release builds ship no ffprobe)."""
    log = subprocess.run([FFMPEG, '-nostats', '-i', path, '-map', '0:v:0', '-c', 'copy', '-f', 'null', '-'],
                         capture_output=True, text=True).stderr
    return int(re.findall(r'frame=\s*(\d+)', log)[-1])


def align(pc, hd):
    """Return hd index for every pc frame."""
    offs = np.arange(-MAXOFF, MAXOFF + 1)
    n = len(pc)
    cost = np.full((n, len(offs)), 1e9, np.float32)
    for j, k in enumerate(offs):
        lo, hi = max(0, -k), min(n, len(hd) - k)
        if hi > lo:
            cost[lo:hi, j] = np.abs(pc[lo:hi] - hd[lo + k:hi + k]).mean(1)
    # Viterbi: offsets may change at a price
    acc = cost[0].copy()
    back = np.zeros((n, len(offs)), np.int16)
    # [to, from]: keep the offset, raise it (skip HD frames) or lower it by one (repeat an HD frame);
    # never jump back, which would replay footage
    d = offs[:, None] - offs[None, :]
    jump = np.where(d == 0, 0.0, np.where((d > 0) | (d == -1), SWITCH, 1e9)).astype(np.float32)
    for i in range(1, n):
        tot = acc[None, :] + jump            # [to, from]
        back[i] = tot.argmin(1)
        acc = tot.min(1) + cost[i]
    path = np.empty(n, np.int64)
    j = int(acc.argmin())
    for i in range(n - 1, -1, -1):
        path[i] = j
        j = back[i, j]
    idx = np.arange(n) + offs[path]
    return np.clip(idx, 0, len(hd) - 1)


def build(name, disc, game, out_dir, ps2_iso=None):
    original = os.path.join(game, 'data', 'movie', name + '.000')
    with tempfile.TemporaryDirectory(dir=out_dir) as t:
        hd = disc.extract(disc.movie(name), os.path.join(t, 'hd.bik'))
        pc = os.path.join(t, 'pc.mpg')
        sh3movie.decode(original, pc)
        audio = os.path.join(t, 'a.mp2')
        subprocess.run([FFMPEG, '-v', 'error', '-i', pc, '-map', '0:a:0', '-c', 'copy', audio], check=True)
        if ps2_iso:
            ref = subprocess.run([FFMPEG, '-v', 'error', '-i', audio, '-f', 's16le', '-ac', '2', '-ar', '48000', '-'],
                                 capture_output=True, check=True).stdout
            src, rate = ps2movie.pcm(ps2movie.pss(ps2_iso, name))
            assert rate == 48000 and src.shape[1] == 2
            pcm, lag = ps2movie.align(src, np.frombuffer(ref, '<i2').reshape(-1, 2))
            print(f'{name}: PS2 disc audio, offset {lag} samples', flush=True)
            audio = os.path.join(t, 'ps2.mp2')
            subprocess.run([FFMPEG, '-v', 'error', '-f', 's16le', '-ar', '48000', '-ac', '2', '-i', '-',
                            '-c:a', 'mp2', '-b:a', '384k', audio], input=pcm.tobytes(), check=True)
        a = thumbs(pc, 'crop=iw*0.8:ih*0.8')
        b = thumbs(hd, 'crop=ih*4/3*0.8:ih*0.8')      # the HD frame's centre 4:3 matches the PC picture
        idx = np.minimum(np.arange(len(a)), len(b) - 1) if name in IDENTITY else align(a, b)
        steps = np.diff(idx)
        assert (steps >= 0).all()
        changes = [f'{i}:{int(idx[i + 1] - i - 1):+d}' for i in np.nonzero(steps != 1)[0][:12]]
        print(f'{name}: pc {len(a)} hd {len(b)} frames, offset {idx[0]:+d}..{idx[-1] - len(a) + 1:+d}, '
              f'repeats {(steps == 0).sum()}, skips {(steps > 1).sum()}, changes {" ".join(changes)}', flush=True)
        video = os.path.join(t, 'v.m1v')
        dec = subprocess.Popen([FFMPEG, '-v', 'error', '-i', hd, '-map', '0:v:0', '-vf', f'scale={W}:{H}',
                                '-pix_fmt', 'yuv420p', '-f', 'rawvideo', '-'], stdout=subprocess.PIPE,
                               stderr=subprocess.DEVNULL)
        enc = subprocess.Popen([FFMPEG, '-v', 'error', '-f', 'rawvideo', '-pix_fmt', 'yuv420p', '-s', f'{W}x{H}',
                                '-r', '30000/1001', '-i', '-', '-c:v', 'mpeg1video', '-q:v', '3', '-maxrate', '20M',
                                '-bufsize', '3M', '-g', '15', '-bf', '2', '-f', 'mpeg1video', video], stdin=subprocess.PIPE)
        size = W * H * 3 // 2
        cur, frame, want = -1, None, iter(idx)
        target = next(want)
        while target is not None:
            while cur < target:
                data = dec.stdout.read(size)
                if len(data) < size:
                    break
                frame, cur = data, cur + 1
            enc.stdin.write(frame)
            target = next(want, None)
        enc.stdin.close(); enc.wait(); dec.kill(); dec.stdout.close(); dec.wait()
        assert enc.returncode == 0
        mpg = os.path.join(t, 'm.mpg')
        subprocess.run([FFMPEG, '-v', 'error', '-i', video, '-i', audio, '-map', '0:v', '-map', '1:a', '-c', 'copy',
                        '-f', 'mpeg', '-packetsize', '2048', mpg], check=True)
        n = video_frames(mpg)
        assert n == len(a), (name, n, len(a))
        sh3movie.encode(original, mpg, os.path.join(out_dir, name + '.000'))
    print(f'{name}: wrote {os.path.getsize(os.path.join(out_dir, name + ".000")) / 1e6:.0f} MB', flush=True)


def main(argv=None):
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument('ps3'); ap.add_argument('game'); ap.add_argument('out')
    ap.add_argument('names', nargs='*')
    ap.add_argument('--audio', choices=['pc', 'ps2'], default='pc')
    ap.add_argument('--ps2-iso')
    a = ap.parse_args(argv)
    if a.audio == 'ps2' and not a.ps2_iso:
        ap.error('--audio ps2 needs --ps2-iso')
    os.makedirs(a.out, exist_ok=True)
    disc = Ps3Disc(a.ps3)
    for name in a.names or NAMES:
        build(name, disc, a.game, a.out, a.ps2_iso if a.audio == 'ps2' else None)


if __name__ == '__main__':
    main()
