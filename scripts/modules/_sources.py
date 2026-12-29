"""What the modules fed by one [sources] key share. A `file:` source is already in the pack and "none" is off; a national
fetcher's name ("nwi", "tiger", "gnis", "microsoft") is fetched by scripts/fetchers.py by the pack's [area] bbox into
`sources/<key>/<YYYY-MM-DD>.geojson`, which the module then reads. A fetched file already there is kept: delete it to fetch
again. The fetchers write into the pack's own folder only, so they run for a pack anywhere."""
import modules


def fetch(ctx, *keys):
    """Fetches each key's source that names a fetcher and has nothing fetched yet. Skips, with each key's reason, when none
    needed fetching; otherwise returns what each key did."""
    notes, fetched = [], False
    for key in keys:
        value = getattr(ctx.cfg.sources, key)
        if value.startswith('file:'):
            notes.append(f'file: source ({value[len("file:"):]})')
            continue
        if value == 'none':
            notes.append(f'[sources] {key} is "none"')
            continue
        have = ctx.cfg.source_file(key)
        if have:
            notes.append(f'have {have.relative_to(ctx.cfg.pack_root)}; delete it to fetch {value} again')
            continue
        import fetchers
        done = fetchers.fetch(value, ctx.cfg.area.bbox, ctx.cfg.source_folder(key), log=ctx.log)
        notes.append(f'{done.count} features from {value} into {done.path.relative_to(ctx.cfg.pack_root)}')
        fetched = True
    if not fetched:
        raise modules.Skip('; '.join(notes))
    return '; '.join(notes)
