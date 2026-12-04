"""Build 16:9 Silent Hill 3 PC pictures from the PS3 HD Collection's pictures (no third-party code).

The dsound.dll plugin draws every picture in its list (SH3Restored.ini [WidePictures]) 4/3 wider around the screen centre, so each
replacement texture holds the HD picture region matching the PC picture widened by 4/3. Where the PC picture sits
inside the 1152x720 HD frame is found by correlation (fit); pictures that do not match well use the standard box.

    widepics.py <PS3 disc: ISO or extracted folder> <PC game folder> <out folder> [--names a.tex ...] [--fits fits.csv]

Output: <out>/<name>.tex (for SH3FixData/ReplacementFiles/Arc/pic.arc) and <out>/SH3WidePics.txt (the list the installer puts into SH3Restored.ini).
"""
import argparse
import csv
import os
import sys

import numpy as np
from PIL import Image

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, '..'))
import sh3tex  # noqa: E402
from discsrc import Ps3Disc  # noqa: E402

WIDEN = 4 / 3
SIDE = 716                       # PC picture edge in HD pixels
STD = (218, 2)                   # usual top-left of the PC picture inside the HD frame
MIN_R = 0.85
# HD pictures with real extra image at the sides (checked by eye, hd-fmv-research); the plugin widens these.
WIDE = """am11_phh br21_el2 br21_ele br32_dr2 br32_drw brf3_omt brf3_ura bu22_mob bu3e_gly budf_elb bue2_phr buef_moa
bufe_moc cr11_a00 cr11_b00 cr11_c00 cr11_d00 cr11_e00 cr11_f00 cu13_shp cu13_tar cu1e_hdi cu21_dsk cu22_mst cudf_gat
cudf_mem cudf_sk2 cudf_sk3 cudf_skt cuee_agr cuf2_bdc cuf2_dia hp14_dle hp41_dlf hp44_dlh hpc3_alm hpc3_dld hpc3_trk
hpcc_ad2 hpcc_adh hpcc_dlb hpd1_dlc hpd1_pnl hpdd_dla hpdf_elb hpe2_arm hped_dlg hu1f_cyl hu1f_ovh hu1f_ovn hu2d_elb
hufd_scb item_nth mr21_ke2 mr21_key mrd1_po2 mrd1_pos mrf1_ipt mrf1_moh mrf1_mon mrf1_sha muf1_vi2 muf1_vis sys_over_1
sys_pass sys_save sys_title sys_title_tm sys_warning tp1f_can tp21_pkb tp31_shd tp3f_mem tr1f_nu2 tr1f_nut
tree_ocl trf1_new us3f_hol""".split()
# Fits that matched but are wrong (art differs between versions): use the standard box.
UNRELIABLE = {'item_nth'}
# Letterboxed PC shots whose HD picture is a 1280x720 (16:9) re-framing of the same shot: the whole HD frame is the
# 16:9 picture (bathtub in the office-building Otherworld transition; checked by eye against the PC pictures).
FULL_FRAME = {'brf3_omt', 'brf3_ura'}
# tpe1_blu/tpe1_red are left out: the HD versions draw both panel states the same (PC: lit red vs blue).
# 4:3 pictures replaced by their HD version at the PC size (not widened). The violence warning is widened: the HD
# frame has (dark) picture at the sides, so it fills a 16:9 screen like the other pictures.
PLAIN = []


def gray(img, w, h):
    a = np.asarray(img.convert('L').resize((w, h), Image.BILINEAR), np.float32)
    return a


def fit(pc, hd):
    """Top-left (x, y) of the PC picture inside the HD frame and the correlation r."""
    def search(scale, xs, ys):
        H = gray(hd, 1152 // scale, 720 // scale)
        side = SIDE // scale
        P = gray(pc, side, side)
        P = (P - P.mean()) / (P.std() + 1e-6)
        best = (-2, 0, 0)
        for y in ys:
            for x in xs:
                xx, yy = x // scale, y // scale
                if yy < 0 or xx < 0 or yy + side > H.shape[0] or xx + side > H.shape[1]:
                    continue
                R = H[yy:yy + side, xx:xx + side]
                r = float(((R - R.mean()) / (R.std() + 1e-6) * P).mean())
                best = max(best, (r, x, y))
        return best
    r, x, y = search(4, range(0, 1152 - SIDE + 1, 4), range(0, 720 - SIDE + 1, 4))
    r, x, y = search(1, range(x - 4, x + 5), range(max(0, y - 4), y + 5))
    return x, y, r


def crop(hd, x, y, widen=WIDEN):
    a = np.asarray(hd.convert('RGB'))
    cx, half = x + SIDE / 2, SIDE / 2 * widen
    L, R = int(round(cx - half)), int(round(cx + half))
    pad = max(0, -L, R - a.shape[1], -y, y + SIDE - a.shape[0])
    if pad:
        a = np.pad(a, ((pad, pad), (pad, pad), (0, 0)), mode='edge')
    return Image.fromarray(a[y + pad:y + SIDE + pad, L + pad:R + pad])


def build(pc_data, hd_img, x, y, widen=True, full=False):
    region = hd_img.convert('RGB') if full else crop(hd_img, x, y, WIDEN if widen else 1.0)
    if widen and len(pc_data) >= 1_000_000:          # RGBA32 512x512: 1024x512 8-bit fits its slot
        out = sh3tex.wide(region)
    else:
        out = sh3tex.replace(pc_data, region)
    assert len(out) <= (len(pc_data) + 2047) // 2048 * 2048
    return out


def konami_logo(disc, out_path):
    """1280x720 konami.bmp from the HD Collection's US Konami picture (the PC 512x512 box at 218,2 in the HD frame)."""
    hd = sh3tex.read_dds(disc.read(disc.pictures()['sys_konami_r.tex']))
    card = hd.crop((218, 2, 218 + SIDE, 2 + SIDE)).resize((960, 720), Image.LANCZOS)
    canvas = Image.new('RGB', (1280, 720), card.getpixel((4, 4)))
    canvas.paste(card, (160, 0))
    canvas.save(out_path, 'BMP')


def kcet_logo(pc_bmp, out_path):
    """1280x720 kcet.bmp from the PC bitmap (512x512 shown in a 4:3 box): 960x720 on its own background colour."""
    im = Image.open(pc_bmp).convert('RGB')
    canvas = Image.new('RGB', (1280, 720), im.getpixel((2, 2)))
    canvas.paste(im.resize((960, 720), Image.LANCZOS), (160, 0))
    canvas.save(out_path, 'BMP')


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('ps3')
    ap.add_argument('game')
    ap.add_argument('out')
    ap.add_argument('--names', nargs='*')
    ap.add_argument('--fits', help='write the fit table here (csv)')
    a = ap.parse_args(argv)
    os.makedirs(a.out, exist_ok=True)
    disc, arc = Ps3Disc(a.ps3), sh3tex.PicArc(a.game)
    hd_pics = disc.pictures()
    names = a.names or WIDE + PLAIN
    wide, rows = [], []
    missing = [n + '.tex' for n in names if n + '.tex' not in hd_pics]
    if missing:
        raise SystemExit(f'{a.ps3}: pictures missing from the HD Collection copy ({", ".join(missing[:5])}'
                         f'{" ..." if len(missing) > 5 else ""}); the copy is incomplete or not BLUS-30810')
    for n in names:
        pc = arc.read(n + '.tex')
        hd = sh3tex.read_dds(disc.read(hd_pics[n + '.tex']))
        x, y, r = fit(sh3tex.decode(pc), hd)
        full = n in FULL_FRAME
        use = ('full', 'full') if full else (x, y) if r >= MIN_R and n not in UNRELIABLE else STD
        rows.append((n, x, y, round(r, 3), *use))
        with open(os.path.join(a.out, n + '.tex'), 'wb') as f:
            f.write(build(pc, hd, *(STD if full else use), widen=n not in PLAIN, full=full))
        if n not in PLAIN:
            wide.append(n + '.tex')
        print(f'{n}: fit x{x} y{y} r {r:.3f} -> box {use}', flush=True)
    with open(os.path.join(a.out, 'SH3WidePics.txt'), 'w') as f:
        f.write('# Pictures shown at 16:9 by SH3 Wide Pictures (dsound.dll). One file name per line.\n')
        f.writelines(n + '\n' for n in wide)
    if a.fits:
        with open(a.fits, 'w', newline='') as f:
            csv.writer(f).writerows([('name', 'x', 'y', 'r', 'use_x', 'use_y')] + rows)


if __name__ == '__main__':
    main()
