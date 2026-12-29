"""The module registry: each feature of a property map is a module a pack turns on or off in `property.toml`.

    import modules, property_config
    registry = modules.load(property_config.load())
    registry.on('fall_line')         # True when it's enabled, what it needs is on, and its inputs are in the pack
    registry.status('canopy')        # (on, reason): the reason says why it's off, or what it reads when it's on
    registry.switches()              # layout.json's `switches`, from the modules that are on, in Layers' order
    modules.build(cfg, only=None)    # runs each module's build, in order; modules.fetch likewise

The engine's modules are the files in this folder, one per module. A pack's private modules are `<pack>/modules/*.py`, loaded
the same way and never exported; a pack without that folder has none. That folder also holds the scripts its modules wrap
(each module's WRAPS), which are run, not loaded. The contract each module meets, and the table of
modules, are in docs/engine/modules.md.

A module is never an error for being off: one not in `[modules] enabled`, one whose REQUIRES aren't on, or one whose INPUTS
aren't in the pack is skipped with a one-line reason. An unknown name in `[modules] enabled`, or a `[modules.<name>]` table
for a module that doesn't exist, is an error naming it.

The wrapped scripts read and write the pack's own folders (each script's ROOT is the pack root it is run for, through
SILVA_PROPERTY), and the engine's files (scripts/, styles/, the desktop map's code) from this repository, so `fetch` and `build`
work for a pack anywhere and write nothing into the repository unless the pack is the repository's own.
"""
from __future__ import annotations

from contextlib import nullcontext
from dataclasses import dataclass, field
import ast
import importlib
import importlib.util
import os
from pathlib import Path
import subprocess
import sys

import property_config
from property_config import ConfigError

SCRIPTS = Path(__file__).resolve().parents[1]
REPO_ROOT = SCRIPTS.parent
ENGINE_DIR = Path(__file__).resolve().parent
#: The folder in a pack that holds its private modules.
PRIVATE_DIR = 'modules'
#: Keys a module's switch may carry besides the ones layout.json lists: `order` places it in Layers.
SWITCH_ORDER_KEY = 'order'


class Skip(Exception):
    """Raised by a module's fetch or build: this step didn't run, and the message says why. Never an error."""


@dataclass
class Context:
    """What a module's fetch and build are given: the pack's settings, the module's own [modules.<name>] table, and the
    registry, to ask which other modules are on."""
    cfg: property_config.Config
    name: str
    settings: dict
    registry: 'Registry'
    log: object = print

    @property
    def in_repo(self):
        """Whether the pack is this repository's own, Dan's."""
        return self.cfg.pack_root == REPO_ROOT

    def path(self, relative):
        return self.cfg.path(relative)

    def on(self, name):
        return self.registry.on(name)

    def script_path(self, name):
        """Where a wrapped script is: beside a private module in the pack's modules/ folder, else scripts/<name>."""
        module = self.registry.modules.get(self.name)
        if module is not None and module.private and (module.source.parent / name).is_file():
            return module.source.parent / name
        return SCRIPTS / name

    def script(self, name, *args):
        """Runs a wrapped script (script_path) with this Python, for this pack (SILVA_PROPERTY), from the pack's root."""
        # Shapely's deprecation notes would bury the lines an owner needs. PYTHONWARNINGS, when set, still decides.
        env = {'PYTHONWARNINGS': 'ignore::DeprecationWarning', **os.environ, property_config.ENV: str(self.cfg.pack_root)}
        subprocess.run([sys.executable, str(self.script_path(name)), *args], cwd=self.cfg.pack_root, env=env, check=True)


@dataclass
class Module:
    """One module as the registry holds it: its file's declarations, with defaults filled."""
    name: str
    source: Path
    private: bool
    code: object
    summary: str = ''
    requires: tuple = ()
    after: tuple = ()
    inputs: tuple = ()
    wraps: tuple = ()
    package_files: tuple = ()
    on_request: object = False
    note: str = ''

    @classmethod
    def of(cls, code, source, private):
        name = getattr(code, 'NAME', None)
        if not isinstance(name, str) or not name:
            raise ConfigError(f'{source}: a module declares NAME, its name as [modules] enabled lists it.')
        return cls(name=name, source=source, private=private, code=code, summary=getattr(code, 'SUMMARY', ''),
                   requires=tuple(getattr(code, 'REQUIRES', ())), after=tuple(getattr(code, 'AFTER', ())),
                   inputs=_listed(getattr(code, 'INPUTS', ())), wraps=tuple(getattr(code, 'WRAPS', ())),
                   package_files=tuple(getattr(code, 'PACKAGE_FILES', ())), on_request=getattr(code, 'ON_REQUEST', False),
                   note=getattr(code, 'NOTE', ''))

    def value(self, attribute, ctx, default=()):
        """A declaration that is either a value or a function of the context, such as SWITCHES."""
        value = getattr(self.code, attribute, default)
        return value(ctx) if callable(value) else value


def _listed(value):
    """A declaration that is a list, or a function of the context returning one (module.value calls it)."""
    return value if callable(value) else tuple(value)


def engine_modules():
    """The engine's modules, in the module table's order (property_config.ENGINE_MODULES)."""
    found = {path.stem for path in ENGINE_DIR.glob('*.py') if not path.name.startswith('_')}
    missing = [name for name in property_config.ENGINE_MODULES if name not in found]
    extra = sorted(found - set(property_config.ENGINE_MODULES))
    if missing or extra:
        raise ConfigError(f'scripts/modules/ and property_config.ENGINE_MODULES differ: missing {missing}, unlisted {extra}.')
    return [Module.of(importlib.import_module(f'{__name__}.{name}'), ENGINE_DIR / f'{name}.py', False)
            for name in property_config.ENGINE_MODULES]


def declares_name(path):
    """Whether a file assigns NAME at its top level, as a module does; read without running it."""
    tree = ast.parse(path.read_text(), str(path))
    return any(isinstance(node, (ast.Assign, ast.AnnAssign))
               and any(isinstance(target, ast.Name) and target.id == 'NAME'
                       for target in (node.targets if isinstance(node, ast.Assign) else [node.target]))
               for node in tree.body)


def private_modules(pack_root):
    """A pack's own modules, from <pack>/modules/*.py, by file name. None when the pack has no such folder.

    A file there that declares no NAME is a script one of those modules wraps, run by its build and never loaded; one that
    no module's WRAPS lists is an error naming it."""
    folder = Path(pack_root) / PRIVATE_DIR
    if not folder.is_dir():
        return []
    found, scripts = [], []
    for path in sorted(folder.glob('*.py')):
        if path.name.startswith('_'):
            continue
        if not declares_name(path):
            scripts.append(path)
            continue
        spec = importlib.util.spec_from_file_location(f'silva_pack_modules.{path.stem}', path)
        code = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(code)
        found.append(Module.of(code, path, True))
    wrapped = {name for module in found for name in module.wraps}
    stray = [path.name for path in scripts if path.name not in wrapped]
    if stray:
        raise ConfigError(f'{folder}: {", ".join(stray)} declares no NAME, so it isn\'t a module, and no module there lists it '
                          'in WRAPS.')
    return found


class Registry:
    """Every module a pack can use, and which are on, with the reason for each."""

    def __init__(self, cfg, modules):
        self.cfg = cfg
        names = [m.name for m in modules]
        doubled = sorted({n for n in names if names.count(n) > 1})
        if doubled:
            raise ConfigError(f'{cfg.file}: more than one module is named {", ".join(doubled)}; a private module can\'t reuse '
                              'an engine module\'s name.')
        self.modules = {m.name: m for m in modules}
        unknown = [name for name in cfg.modules.enabled if name not in self.modules]
        if unknown:
            raise ConfigError(f'{cfg.file}: [modules] enabled names {", ".join(repr(n) for n in unknown)}, which '
                              f'{"isn't a module" if len(unknown) == 1 else "aren't modules"}. Modules: {", ".join(self.modules)}.')
        stray = [name for name in cfg.modules.settings if name not in self.modules]
        if stray:
            raise ConfigError(f'{cfg.file}: [modules.{stray[0]}] is for a module that doesn\'t exist. Modules: {", ".join(self.modules)}.')
        for name, settings in cfg.modules.settings.items():
            check = getattr(self.modules[name].code, 'check_settings', None)
            if check:
                check(settings)
        self.order = self._build_order()
        self._status = {}
        #: Modules off because the place lacks what they need (their `available`), and those needing them.
        self._unavailable = set()
        for name in self.order:
            self._status[name] = self._decide(self.modules[name])

    # --- Which modules are on -------------------------------------------------------------------------------------------

    def context(self, name, log=print):
        return Context(self.cfg, name, dict(self.cfg.modules.settings.get(name, {})), self, log)

    def _decide(self, module):
        if module.name not in self.cfg.modules.enabled:
            return False, 'not in [modules] enabled'
        ctx = self.context(module.name)
        available = getattr(module.code, 'available', None)
        reason = available(ctx) if available else None
        if reason:
            self._unavailable.add(module.name)
            return False, reason
        off = [name for name in module.requires if not self._status.get(name, (False,))[0]]
        missing = [name for name in off if name in self._unavailable]
        if missing:
            # What the place lacks is the reason for everything that needs it, as "no 1 m lidar here" is for trees_3d.
            self._unavailable.add(module.name)
            return False, self._status[missing[0]][1]
        if off:
            return False, f'needs {", ".join(off)}, which {"is" if len(off) == 1 else "are"} off'
        found = []
        for entry in module.value('INPUTS', ctx):
            path, missing = resolve_input(ctx, entry)
            if missing:
                return False, missing
            found.append(path)
        ready = getattr(module.code, 'ready', None)
        reason = ready(ctx) if ready else None
        if reason:
            return False, reason
        describe = getattr(module.code, 'describe', None)
        if describe:
            return True, describe(ctx)
        return True, f'reads {", ".join(found)}' if found else 'on'

    def on(self, name):
        return self._status.get(name, (False,))[0]

    def status(self, name):
        return self._status[name]

    @property
    def active(self):
        """The modules that are on, in the module table's order and then the pack's own: layout.json's `site.modules`."""
        return [name for name in self.modules if self.on(name)]

    # --- What the map package lists -------------------------------------------------------------------------------------

    def switches(self):
        """layout.json's `switches`: each module's that is on, in Layers' order (each switch's `order`), without `order`."""
        listed = []
        for name in self.active:
            listed += self.modules[name].value('SWITCHES', self.context(name))
        listed.sort(key=lambda switch: switch[SWITCH_ORDER_KEY])
        return [{k: v for k, v in switch.items() if k != SWITCH_ORDER_KEY} for switch in listed]

    def phone_switches(self):
        """Switches only phones show, each placed `after` another: the modules' that are on, in module order."""
        return [switch for name in self.active for switch in self.modules[name].value('PHONE_SWITCHES', self.context(name))]

    def credits(self):
        """Credits the modules that are on add to `[credits] lines`, each module's CREDITS: the ODbL credit Microsoft's
        building footprints need, when the buildings module reads them."""
        return [line for name in self.active for line in self.modules[name].value('CREDITS', self.context(name))]

    def package_files(self, name):
        return self.modules[name].package_files

    # --- Order -----------------------------------------------------------------------------------------------------------

    def _build_order(self):
        """Every module, each after those it REQUIRES and those it builds AFTER, otherwise in the table's order."""
        placed, order = set(), []

        def place(name, trail=()):
            if name in placed:
                return
            if name in trail:
                raise ConfigError(f'Modules wait on each other in a circle: {" -> ".join((*trail, name))}.')
            module = self.modules[name]
            for before in (*module.requires, *module.after):
                if before not in self.modules:
                    if before in module.requires:
                        raise ConfigError(f'{module.source}: REQUIRES {before!r}, which isn\'t a module.')
                    continue
                place(before, (*trail, name))
            placed.add(name)
            order.append(name)

        for name in self.modules:
            place(name)
        return order


def resolve_input(ctx, entry):
    """An INPUTS entry, as (what it is, None) when it's in the pack, or (None, the reason it's missing).

    `"[table] key"` is a property.toml key naming a pack file; `"[sources] key"` a source, a `file:` or the newest file its
    fetcher wrote (property_config.Config.source_file);
    `"[modules.<name>] key"` a module setting naming a pack file; anything else is a pack-relative path."""
    cfg = ctx.cfg
    if entry.startswith('['):
        table, key = entry[1:].split('] ')
        if table == 'sources':
            value = getattr(cfg.sources, key)
            if value == 'none':
                return None, f'[sources] {key} is "none"'
            if value.startswith('file:'):
                return value[len('file:'):], None
            fetched = cfg.source_file(key)
            if not fetched:
                return None, f'[sources] {key} is "{value}", and nothing is fetched yet: build_property.py fetch'
            return str(fetched.relative_to(cfg.pack_root)), None
        if table.startswith('modules.'):
            value = cfg.modules.settings.get(table[len('modules.'):], {}).get(key)
        else:
            value = getattr(getattr(cfg, table), key)
        if not value:
            return None, f'{entry} is not set'
        if not cfg.path(value).exists():
            return None, f'missing {value} ({entry})'
        return value, None
    if not cfg.path(entry).exists():
        return None, f'missing {entry}'
    return entry, None


def load(cfg=None):
    """The registry for a pack: its engine and private modules, and which are on."""
    cfg = cfg or property_config.load()
    return Registry(cfg, engine_modules() + private_modules(cfg.pack_root))


# --- Running ---------------------------------------------------------------------------------------------------------------

def _selected(registry, only):
    if not only:
        return list(registry.order)
    unknown = [name for name in only if name not in registry.modules]
    if unknown:
        raise ConfigError(f'--only names {", ".join(repr(n) for n in unknown)}, not a module. Modules: {", ".join(registry.modules)}.')
    return [name for name in registry.order if name in only]


def _lock(cfg):
    """The map's publication lock, which rebuild_map.py has always held while it builds, in the pack's data/. map_versions
    reads its pack from SILVA_PROPERTY when it's first imported; for a pack other than that one, no lock (see same_pack)."""
    import map_versions
    if map_versions.ROOT != cfg.pack_root:
        return nullcontext()
    return map_versions.project_lock()


def same_pack(cfg, script):
    """For a module that runs an engine script in this process: refuses a pack other than the one the script loaded, since
    the script read its pack (SILVA_PROPERTY) once, when it was imported. build_property.py and rebuild_map.py set it first."""
    loaded = sys.modules[script].ROOT
    if loaded != cfg.pack_root:
        raise ConfigError(f'{script} was loaded for the pack at {loaded}, not {cfg.pack_root}: set {property_config.ENV} to the '
                          'pack before building, as build_property.py does.')


def build(cfg=None, only=None, log=print, registry=None):
    """Each selected module's build, in build order. Returns [(name, 'built' | 'skipped' | 'off', note)].

    A module that is off is reported, not built. A module built ON_REQUEST (a study, or a slow build that needs files outside
    Git) builds only when `only` names it. A module with no build of its own reports its NOTE."""
    registry = registry or load(cfg)
    results = []
    with _lock(registry.cfg):
        for name in _selected(registry, only):
            module, (on, reason) = registry.modules[name], registry.status(name)
            if not on:
                results.append((name, 'off', reason))
            elif name not in (only or ()) and module.value('ON_REQUEST', registry.context(name), False):
                results.append((name, 'skipped', f'builds on request only: build --only {name}'))
            elif not hasattr(module.code, 'build'):
                results.append((name, 'skipped', module.note or 'nothing of its own to build'))
            else:
                try:
                    note = module.code.build(registry.context(name, log))
                    results.append((name, 'built', note or ''))
                except Skip as skipped:
                    results.append((name, 'skipped', str(skipped)))
            log(f'{results[-1][1]:>7}  {name}' + (f': {results[-1][2]}' if results[-1][2] else ''))
    return results


def fetch(cfg=None, only=None, log=print, registry=None):
    """Each enabled module's fetcher, in build order, whether or not its inputs are here yet: that's what fetching is for.
    A fetcher that finds its files already in the pack fetches nothing. Returns [(name, 'fetched' | 'skipped' | 'off', note)]."""
    registry = registry or load(cfg)
    results = []
    for name in _selected(registry, only):
        module = registry.modules[name]
        if name not in registry.cfg.modules.enabled:
            results.append((name, 'off', 'not in [modules] enabled'))
        elif not hasattr(module.code, 'fetch'):
            results.append((name, 'skipped', getattr(module.code, 'FETCH_NOTE', '') or 'nothing to fetch'))
        else:
            try:
                note = module.code.fetch(registry.context(name, log))
                results.append((name, 'fetched', note or ''))
            except Skip as skipped:
                results.append((name, 'skipped', str(skipped)))
        log(f'{results[-1][1]:>7}  {name}' + (f': {results[-1][2]}' if results[-1][2] else ''))
    return results


def have(ctx, relative, fetcher):
    """For a fetcher: Skip, naming the file, when it's already in the pack; it is fetched again only once it's deleted."""
    if ctx.path(relative).exists():
        raise Skip(f'have {relative}; delete it to fetch again with {fetcher}')
