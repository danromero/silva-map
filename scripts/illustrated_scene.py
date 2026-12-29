"""A saved, ordered drawing composition shared by SVG and PDF exports.

Compilation contains no PDF side effects. Layers can be reordered or hidden
without rerunning placement, and every exporter consumes these same commands.
"""
import base64
import io
import json
from pathlib import Path

from PIL import Image


class Scene:
    def __init__(self, width, height, header, layers, hidden=()):
        self.width, self.height, self.header = width, height, header
        self.layers = {name: [] for name in layers}
        self.hidden = set(hidden)
        self.selected = layers[0]
        self.depth = 0

    def layer(self, name):
        if self.depth:
            raise ValueError('Close drawing groups before changing layers')
        if name not in self.layers:
            raise ValueError('Unknown layer: ' + name)
        self.selected = name

    def add(self, op, *args, **kwargs):
        self.layers[self.selected].append({'op': op, 'args': args, 'kwargs': kwargs})

    def begin(self, attrs=''):
        self.add('begin', attrs)
        self.depth += 1

    def end(self):
        if not self.depth:
            raise ValueError('Unbalanced drawing group')
        self.add('end')
        self.depth -= 1

    def path(self, coords, **kwargs):
        self.add('path', list(coords), **kwargs)

    def polygon(self, rings, **kwargs):
        self.add('polygon', rings, **kwargs)

    def text(self, *args, **kwargs):
        self.add('text', *args, **kwargs)

    def image(self, image, *args):
        buf = io.BytesIO()
        image.save(buf, format='PNG')
        self.add('image', base64.b64encode(buf.getvalue()).decode(), *args)

    def trail_gaps(self, diamonds):
        self.add('trail_gaps', diamonds)
        self.depth += 1

    def as_dict(self):
        if self.depth:
            raise ValueError('Unclosed drawing group')
        return {'schema_version': 1, 'canvas_px': [self.width, self.height],
                'header_px': self.header, 'hidden_layers': sorted(self.hidden),
                'layers': [{'id': name, 'commands': commands}
                           for name, commands in self.layers.items()]}

    def save(self, path):
        Path(path).write_text(json.dumps(self.as_dict(), separators=(',', ':')) + '\n')

    @classmethod
    def load(cls, path):
        data = json.loads(Path(path).read_text())
        if data.get('schema_version') != 1:
            raise ValueError('Unsupported scene schema')
        scene = cls(*data['canvas_px'], data['header_px'],
                    [layer['id'] for layer in data['layers']], data['hidden_layers'])
        scene.layers = {layer['id']: layer['commands'] for layer in data['layers']}
        return scene

    def render(self, writer, svg_path):
        data = self.as_dict()
        for layer in data['layers']:
            name = layer['id']
            if name in self.hidden:
                continue
            writer.begin(f'id="layer-{name}" data-layer="{name}"')
            if name not in ('paper', 'page'):
                writer.clip_map(self.width, self.header, self.height)
            for cmd in layer['commands']:
                args = cmd['args']
                if cmd['op'] == 'image':
                    args = [Image.open(io.BytesIO(base64.b64decode(args[0]))), *args[1:]]
                getattr(writer, cmd['op'])(*args, **cmd['kwargs'])
            writer.end()
        writer.finish(svg_path)
