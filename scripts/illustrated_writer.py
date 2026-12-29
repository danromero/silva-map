"""SVG and PDF backends consume the exact same saved scene commands."""
import base64
import html
import io
import sys
from pathlib import Path
try:
    from reportlab.pdfgen import canvas
except ImportError:
    sys.path.append(str(Path(sys.base_prefix)/'lib'/f'python{sys.version_info.major}.{sys.version_info.minor}'/'site-packages'))
    from reportlab.pdfgen import canvas
from reportlab.lib.colors import HexColor
from reportlab.lib.utils import ImageReader
from reportlab.pdfbase.pdfmetrics import stringWidth
import property_config
NAME=property_config.load().property.name
FONT='IllustratedSerif'
BOLD='IllustratedSerifBold'

class VectorWriter:
    """Single drawing stream for matching SVG and PDF, in top-down pixels."""
    def __init__(self, width, height, output, palette, font_family='Georgia'):
        self.paper = palette["paper"]
        self.w, self.h = width, height
        self.pdf = canvas.Canvas(str(output), invariant=1, pagesize=(width/2, height/2), pageCompression=1)
        self.pdf.setTitle(f'{NAME} - Illustrated Trails and Meadows')
        self.pdf.setAuthor(NAME)
        self.pdf.scale(.5, .5)
        self.pdf.translate(0, height)
        self.pdf.scale(1, -1)
        self.svg = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}">',
                    '<defs><style>text{font-family:"'+html.escape(font_family)+'",serif}</style></defs>']

    def begin(self, attrs=''):
        self.svg.append('<g '+attrs+'>')
        self.pdf.saveState()

    def end(self):
        self.svg.append('</g>')
        self.pdf.restoreState()

    def path(self, coords, stroke=None, width=1, fill=None, opacity=1, dash=None, closed=False):
        if len(coords) < 2:
            return
        text = 'M'+' L'.join(f'{x:.3f},{y:.3f}' for x,y in coords)+(' Z' if closed else '')
        self.svg.append(f'<path d="{text}" fill="{fill or "none"}" stroke="{stroke or "none"}" stroke-width="{width}" opacity="{opacity}" stroke-linecap="round" stroke-linejoin="round"'+
                        (f' stroke-dasharray="{dash}"' if dash else '')+'/>')
        c=self.pdf
        c.saveState()
        c.setLineCap(1); c.setLineJoin(1); c.setLineWidth(width)
        c.setStrokeAlpha(opacity); c.setFillAlpha(opacity)
        if stroke: c.setStrokeColor(HexColor(stroke))
        if fill: c.setFillColor(HexColor(fill))
        if dash: c.setDash(*[float(v) for v in dash.split()])
        p=c.beginPath(); p.moveTo(*coords[0])
        for xy in coords[1:]: p.lineTo(*xy)
        if closed: p.close()
        c.drawPath(p, stroke=int(bool(stroke)), fill=int(bool(fill)))
        c.restoreState()

    def image(self, image, x, y, width, height):
        buf=io.BytesIO(); image.save(buf,format='PNG')
        self.svg.append(f'<image x="{x}" y="{y}" width="{width}" height="{height}" href="data:image/png;base64,{base64.b64encode(buf.getvalue()).decode()}"/>')
        self.pdf.saveState(); self.pdf.translate(x,y+height); self.pdf.scale(1,-1)
        self.pdf.drawImage(ImageReader(image),0,0,width,height)
        self.pdf.restoreState()

    def polygon(self, rings, fill, stroke=None, width=1, opacity=1):
        # One compound path preserves holes in both vector formats.
        commands = []
        p = self.pdf.beginPath()
        for ring in rings:
            commands.append('M'+' L'.join(f'{x:.3f},{y:.3f}' for x,y in ring)+' Z')
            p.moveTo(*ring[0])
            for point in ring[1:]:p.lineTo(*point)
            p.close()
        self.svg.append(f'<path d="{" ".join(commands)}" fill="{fill}" fill-rule="evenodd" stroke="{stroke or "none"}" stroke-width="{width}" opacity="{opacity}"/>')
        self.pdf.saveState()
        self.pdf.setFillColor(HexColor(fill));self.pdf.setFillAlpha(opacity)
        self.pdf.setLineWidth(width);self.pdf.setStrokeAlpha(opacity)
        if stroke:self.pdf.setStrokeColor(HexColor(stroke))
        self.pdf.drawPath(p,fill=1,stroke=int(bool(stroke)),fillMode=0)
        self.pdf.restoreState()

    def text(self, center, lines, size=20, color="#352e27", bold=False, halo=0, rotate=0):
        if isinstance(lines,str): lines=[lines]
        x,y=center
        font=BOLD if bold else FONT
        self.begin(f'transform="translate({x:.3f},{y:.3f}) rotate({rotate:.3f})"')
        self.pdf.translate(x,y); self.pdf.rotate(rotate)
        # Text remains upright in a top-down drawing coordinate system.
        for i,line in enumerate(lines):
            by=(i-(len(lines)-1)/2)*size*1.13+size*.34
            self.svg.append(f'<text x="0" y="{by:.3f}" text-anchor="middle" font-size="{size}" font-weight="{700 if bold else 400}" fill="{color}"'+
                            (f' stroke="{self.paper}" stroke-opacity=".8" stroke-width="{2*halo}" paint-order="stroke" stroke-linejoin="round"' if halo else '')+'>'+html.escape(line)+'</text>')
            self.pdf.saveState(); self.pdf.translate(0,by); self.pdf.scale(1,-1)
            t=self.pdf.beginText(); t.setFont(font,size)
            origin=-stringWidth(line,font,size)/2
            t.setTextOrigin(origin,0)
            if halo:
                t.setTextRenderMode(1); self.pdf.setStrokeColor(HexColor(self.paper)); self.pdf.setLineWidth(2*halo); self.pdf.setStrokeAlpha(.8)
                t.textOut(line)
                t.setTextOrigin(origin,0)
            t.setTextRenderMode(0)
            self.pdf.setFillColor(HexColor(color)); t.textOut(line); self.pdf.drawText(t)
            self.pdf.restoreState()
        self.end()

    def clip_map(self, width, header, height):
        self.svg.append(f'<defs><clipPath id="clip-map-{len(self.svg)}"><rect x="0" y="{header}" width="{width}" height="{height-header}"/></clipPath></defs>')
        clip_id = len(self.svg)-1
        # Attach SVG clipping to this layer's group; PDF clipping is scoped by it.
        group_index = next(i for i in range(len(self.svg)-2, -1, -1) if self.svg[i].startswith('<g '))
        self.svg[group_index] = self.svg[group_index].replace('>', f' clip-path="url(#clip-map-{clip_id})">', 1)
        p=self.pdf.beginPath();p.rect(0,header,width,height-header);self.pdf.clipPath(p,stroke=0)

    def trail_gaps(self, diamonds):
        self.svg.append(f'<defs><mask id="trail-gaps" maskUnits="userSpaceOnUse" x="0" y="0" width="{self.w}" height="{self.h}"><rect width="{self.w}" height="{self.h}" fill="white"/>'+''.join('<polygon fill="black" points="'+' '.join(f'{x:.3f},{y:.3f}' for x,y in z['cut'])+'"/>' for z in diamonds)+'</mask></defs>')
        self.begin('mask="url(#trail-gaps)"')
        p=self.pdf.beginPath();p.rect(0,0,self.w,self.h)
        for z in diamonds:
            p.moveTo(*z['cut'][0])
            for pt in z['cut'][1:]:p.lineTo(*pt)
            p.close()
        self.pdf.clipPath(p,stroke=0,fillMode=0)

    def finish(self,path):
        self.svg.append('</svg>'); path.write_text('\n'.join(self.svg)+'\n')
        self.pdf.showPage(); self.pdf.save()

