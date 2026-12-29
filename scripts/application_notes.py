"""Versioned application notes, with a one-time non-destructive browser import."""
import json
import map_versions as versions
from app_database import database,encode,stamp


class NoteConflict(ValueError):pass


def update_notes(body):
    entries=body.get('entries')
    if not isinstance(entries,list) or not 1<=len(entries)<=500:
        raise ValueError('Choose notes to save (up to 500).')
    merge=body.get('action')=='merge_legacy'
    db=database(versions.ROOT)
    with db.transaction() as con:
        for entry in entries:
            if not isinstance(entry,dict):raise ValueError('Invalid note.')
            uid=entry.get('feature_id');value=entry.get('value')
            if not isinstance(uid,str) or not con.execute('SELECT 1 FROM features WHERE feature_id=? LIMIT 1',(uid,)).fetchone():
                raise ValueError('A note refers to an unknown feature.')
            if not isinstance(value,dict) or value.get('category') not in ('existing','potential','points','boundary') or value.get('disposition') not in ('keep','review','exclude') or not isinstance(value.get('note'),str) or len(value['note'])>10000:
                raise ValueError('Invalid feature note.')
            clean={key:value[key] for key in ('category','disposition','note')}
            old=con.execute('SELECT version,payload FROM notes WHERE feature_id=?',(uid,)).fetchone()
            if merge and old:continue
            if old and json.loads(old['payload'])==clean:continue
            version=old['version'] if old else 0
            if not merge and (type(entry.get('version')) is not int or entry['version']!=version):
                raise NoteConflict('This note changed in another window. Your text is retained; copy it and reload before saving.')
            con.execute('INSERT INTO notes VALUES(?,?,?,?) ON CONFLICT(feature_id) DO UPDATE SET version=excluded.version,payload=excluded.payload,updated_at=excluded.updated_at',(uid,version+1,encode(clean),stamp()))
    return {'notes':db.notes()}
