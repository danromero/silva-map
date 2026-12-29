"""Rebuild Silva Dev's gray icon and the browser icons from the Icon Composer document, on a Mac.

The master is ios/Silva/AppIcon.icon: icon.json holds the fill, Assets/Mark.svg the three firs. Xcode compiles it
into the app as it is, so only the copies are made here."""
import json
import re
import shutil
from pathlib import Path
from subprocess import run
from tempfile import TemporaryDirectory

from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
MASTER = ROOT / 'ios/Silva/AppIcon.icon'
DEV = ROOT / 'ios/Silva/AppIconDev.icon'
WEB_TARGETS = (ROOT / 'review-map', ROOT / 'cloud/public')
HEX = re.compile(r'#([0-9A-Fa-f]{6})\b')
SRGB = re.compile(r'extended-srgb:([\d.]+),([\d.]+),([\d.]+),([\d.]+)')


def gray(red, green, blue):
    """The weights Pillow's 'L' mode uses, so the dev icon matches a grayscale photo of the real one."""
    return round(0.299 * red + 0.587 * green + 0.114 * blue)


def gray_hex(match):
    value = match.group(1)
    level = gray(*(int(value[i:i + 2], 16) for i in (0, 2, 4)))
    return '#' + f'{level:02X}' * 3


def gray_srgb(match):
    level = gray(*(float(match.group(i)) * 255 for i in (1, 2, 3))) / 255
    return f'extended-srgb:{level:.5f},{level:.5f},{level:.5f},{match.group(4)}'


def write_dev_icon():
    """The same picture in grayscale, for the Debug app, so it's obvious on the home screen."""
    if DEV.exists():
        shutil.rmtree(DEV)
    (DEV / 'Assets').mkdir(parents=True)
    (DEV / 'icon.json').write_text(SRGB.sub(gray_srgb, (MASTER / 'icon.json').read_text()))
    (DEV / 'Assets/Mark.svg').write_text(HEX.sub(gray_hex, (MASTER / 'Assets/Mark.svg').read_text()))


def flat_svg():
    """The mark on its light-mode fill as one square SVG, which is what a browser tab wants."""
    document = json.loads((MASTER / 'icon.json').read_text())
    red, green, blue = (round(float(part) * 255) for part in SRGB.search(document['fill-specializations'][0]['value']['solid']).groups()[:3])
    mark = (MASTER / 'Assets/Mark.svg').read_text()
    return mark.replace('</title>\n', f'</title>\n  <rect width="1024" height="1024" fill="#{red:02X}{green:02X}{blue:02X}"/>\n', 1)


def build():
    write_dev_icon()
    source = flat_svg()
    if source.count('<rect') != 1:
        raise ValueError('Mark.svg needs a <title> line for the fill to go after.')
    with TemporaryDirectory(prefix='silva-icon-') as folder:
        svg = Path(folder) / 'favicon.svg'
        svg.write_text(source)
        run(['qlmanage', '-t', '-s', '1024', '-o', folder, str(svg)], check=True)
        with Image.open(Path(folder) / 'favicon.svg.png') as rendered:
            rgba = rendered.convert('RGBA')
            if rgba.size != (1024, 1024) or rgba.getchannel('A').getextrema() != (255, 255):
                raise ValueError('Expected an opaque 1024 × 1024 render.')
            icon = rgba.convert('RGB')
    touch_icon = icon.resize((180, 180), Image.Resampling.LANCZOS)
    for target in WEB_TARGETS:
        target.mkdir(parents=True, exist_ok=True)
        (target / 'favicon.svg').write_text(source)
        icon.save(target / 'favicon.ico', sizes=[(16, 16), (32, 32), (48, 48)])
        touch_icon.save(target / 'apple-touch-icon.png')


if __name__ == '__main__':
    build()
