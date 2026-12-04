"""Which ffmpeg to run: $SH3_FFMPEG, else ffmpeg on PATH, else the static build bundled in release installers
(imageio-ffmpeg)."""
import os
import shutil


def find():
    if os.environ.get('SH3_FFMPEG'):
        return os.environ['SH3_FFMPEG']
    try:
        import imageio_ffmpeg                    # bundled in the release installers
        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        return shutil.which('ffmpeg') or 'ffmpeg'


FFMPEG = find()
