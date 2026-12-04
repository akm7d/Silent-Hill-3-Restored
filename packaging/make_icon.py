"""Draw the installer icon (our own artwork: no game assets)."""
from PIL import Image, ImageDraw, ImageFont
im = Image.new('RGBA', (256, 256), (0, 0, 0, 0))
d = ImageDraw.Draw(im)
d.rounded_rectangle((8, 8, 248, 248), 40, fill=(40, 8, 8, 255), outline=(150, 20, 20, 255), width=8)
try:
    f = ImageFont.truetype('DejaVuSans-Bold.ttf', 96)
    s = ImageFont.truetype('DejaVuSans-Bold.ttf', 36)
except OSError:
    f = s = ImageFont.load_default()
d.text((128, 112), 'SH3', font=f, fill=(230, 220, 210, 255), anchor='mm')
d.text((128, 192), 'RESTORED', font=s, fill=(200, 40, 40, 255), anchor='mm')
im.save('packaging/icon.png')
