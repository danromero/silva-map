"""SQLite application storage. Original sources and immutable map archives survive.

Connections are short lived, WAL-aware backups use SQLite's backup API, and
record changes use transactions. This module never imports the map renderer.
"""
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
import argparse
import hashlib
import json
import os
import sqlite3
import tempfile
import threading

import property_config

SCHEMA_VERSION = 1
#: The database's path within the project, from [paths] database: the one place its name is set.
DATABASE = property_config.load().paths.database
_CACHE = {}
_CACHE_LOCK = threading.RLock()
ROLES = ('raw.geojson', 'core.geojson', 'display.geojson', 'smoothing.json')


def stamp():
    return datetime.now(timezone.utc).isoformat()


def encode(value):
    return json.dumps(value, ensure_ascii=False, separators=(',', ':'), allow_nan=False)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def write_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix='.' + path.name, dir=path.parent)
    try:
        with os.fdopen(fd, 'w') as stream:
            json.dump(value, stream, ensure_ascii=False, indent=2, allow_nan=False)
            stream.write('\n');stream.flush();os.fsync(stream.fileno())
        os.replace(name, path)
    finally:
        Path(name).unlink(missing_ok=True)


SCHEMA = '''
CREATE TABLE IF NOT EXISTS metadata(key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS revisions(
 revision TEXT PRIMARY KEY, parent TEXT, manifest TEXT NOT NULL, manifest_sha256 TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS revision_snapshots(
 revision TEXT NOT NULL REFERENCES revisions(revision), role TEXT NOT NULL,
 data TEXT NOT NULL, sha256 TEXT NOT NULL, PRIMARY KEY(revision,role));
CREATE TABLE IF NOT EXISTS features(
 revision TEXT NOT NULL REFERENCES revisions(revision), role TEXT NOT NULL,
 feature_id TEXT NOT NULL, ordinal INTEGER NOT NULL,
 properties TEXT NOT NULL, geometry TEXT NOT NULL,
 PRIMARY KEY(revision,role,feature_id));
CREATE INDEX IF NOT EXISTS feature_lookup ON features(feature_id,revision);
CREATE TABLE IF NOT EXISTS sources(
 sha256 TEXT PRIMARY KEY, filename TEXT NOT NULL, format TEXT NOT NULL,
 content BLOB NOT NULL, metadata TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS drafts(
 id TEXT PRIMARY KEY, version INTEGER NOT NULL, status TEXT NOT NULL,
 base_revision TEXT NOT NULL, updated_at TEXT NOT NULL, payload TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS draft_listing ON drafts(status,updated_at);
CREATE TABLE IF NOT EXISTS import_jobs(id TEXT PRIMARY KEY, phase TEXT NOT NULL, payload TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS route_collections(namespace TEXT PRIMARY KEY, version INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS routes(namespace TEXT NOT NULL, id TEXT NOT NULL, ordinal INTEGER NOT NULL,
 payload TEXT NOT NULL, PRIMARY KEY(namespace,id));
CREATE TABLE IF NOT EXISTS route_history(namespace TEXT NOT NULL, version INTEGER NOT NULL,
 payload TEXT NOT NULL, PRIMARY KEY(namespace,version));
CREATE TABLE IF NOT EXISTS notes(feature_id TEXT PRIMARY KEY, version INTEGER NOT NULL,
 payload TEXT NOT NULL, updated_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS publications(sequence INTEGER PRIMARY KEY AUTOINCREMENT,
 fingerprint TEXT NOT NULL UNIQUE, payload TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS output_jobs(
 revision TEXT PRIMARY KEY REFERENCES revisions(revision), status TEXT NOT NULL,
 owner_pid INTEGER, updated_at TEXT NOT NULL, attempts INTEGER NOT NULL DEFAULT 0,
 result TEXT, error TEXT);
'''


class Database:
    def __init__(self, root, path=None, migrate=True):
        self.root = Path(root)
        self.path = Path(path or self.root / DATABASE)
        self.local = threading.local()
        existed = self.path.exists()
        if existed and self.path.stat().st_size == 0:
            raise RuntimeError('The application database is empty or damaged. It was retained; restore a backup before saving.')
        if not existed and (self.path.parent / 'backups/before-first-save.sqlite3').exists():
            raise RuntimeError('The application database is missing. Its backup is retained; restore it before saving.')
        self.path.parent.mkdir(parents=True, exist_ok=True)
        try:
            with self.connection() as con:
                version = con.execute('PRAGMA user_version').fetchone()[0]
                if version not in (0, SCHEMA_VERSION):
                    raise RuntimeError('This database needs a different application version; no data was changed.')
                con.execute('PRAGMA journal_mode=WAL')
                con.executescript(SCHEMA)
                for table in ('revisions','revision_snapshots','features'):
                    for action in ('UPDATE','DELETE'):
                        con.execute(f"CREATE TRIGGER IF NOT EXISTS immutable_{table}_{action.lower()} BEFORE {action} ON {table} BEGIN SELECT RAISE(ABORT,'Published geographic records are immutable'); END")
                con.execute(f'PRAGMA user_version={SCHEMA_VERSION}')
                if con.execute('PRAGMA quick_check').fetchone()[0] != 'ok':
                    raise RuntimeError('The database did not pass its integrity check. Existing data was retained.')
            if migrate:
                self.migrate()
        except sqlite3.DatabaseError as error:
            raise RuntimeError('The application database could not be opened safely. Existing data was retained.') from error

    @contextmanager
    def connection(self):
        con = sqlite3.connect(self.path, timeout=15, isolation_level=None)
        con.row_factory = sqlite3.Row
        con.execute('PRAGMA foreign_keys=ON')
        con.execute('PRAGMA synchronous=FULL')
        con.execute('PRAGMA busy_timeout=15000')
        try:
            yield con
        finally:
            con.close()

    @contextmanager
    def transaction(self):
        existing = getattr(self.local, 'con', None)
        if existing is not None:
            number=getattr(self.local,'savepoint',0)+1
            self.local.savepoint=number
            name='application_save_'+str(number)
            existing.execute('SAVEPOINT '+name)
            try:
                yield existing
                existing.execute('RELEASE SAVEPOINT '+name)
            except BaseException:
                existing.execute('ROLLBACK TO SAVEPOINT '+name)
                existing.execute('RELEASE SAVEPOINT '+name)
                raise
            return
        with self.connection() as con:
            con.execute('BEGIN IMMEDIATE')
            self.local.con = con
            try:
                yield con
                con.execute('COMMIT')
            except BaseException:
                if con.in_transaction:
                    con.execute('ROLLBACK')
                raise
            finally:
                self.local.con = None

    def get_meta(self, key, default=None, con=None):
        if con is None:
            with self.connection() as c:
                return self.get_meta(key, default, c)
        row = con.execute('SELECT value FROM metadata WHERE key=?', (key,)).fetchone()
        return json.loads(row['value']) if row else default

    def put_meta(self, key, value, con):
        con.execute('INSERT INTO metadata VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value', (key, encode(value)))

    def register_revision(self, revision, con=None):
        if con is None:
            with self.transaction() as c:
                return self.register_revision(revision, c)
        folder = self.root / 'data/map-versions' / revision
        raw_manifest = (folder / 'manifest.json').read_bytes()
        manifest = json.loads(raw_manifest)
        if manifest.get('revision') != revision or set(manifest.get('files', {})) != set(ROLES):
            raise ValueError('Invalid geographic revision manifest: ' + revision)
        existing = con.execute('SELECT manifest_sha256 FROM revisions WHERE revision=?',(revision,)).fetchone()
        if existing:
            if existing['manifest_sha256'] != sha(raw_manifest):
                raise ValueError('Geographic archive changed after registration: ' + revision)
            return
        con.execute('INSERT INTO revisions VALUES(?,?,?,?)',(revision,manifest.get('parent'),raw_manifest.decode(),sha(raw_manifest)))
        for role in ROLES:
            content = (folder / role).read_bytes()
            if sha(content) != manifest['files'][role]:
                raise ValueError(f'{revision}/{role}: snapshot checksum mismatch')
            data = json.loads(content)
            con.execute('INSERT INTO revision_snapshots VALUES(?,?,?,?)',(revision,role,content.decode(),sha(content)))
            if role.endswith('.geojson'):
                for i, feature in enumerate(data['features']):
                    con.execute('INSERT INTO features VALUES(?,?,?,?,?,?)',(revision,role,feature['id'],i,encode(feature['properties']),encode(feature['geometry'])))
        for name,expected in manifest.get('source_files',{}).items():
            if con.execute('SELECT 1 FROM sources WHERE sha256=?',(expected,)).fetchone():continue
            path=self.root/name
            if Path(name).is_absolute() or '..' in Path(name).parts:
                raise ValueError('A source path leaves the project archive.')
            if path.is_file():
                self.put_source({'source_sha256':expected,'filename':path.name,'format':path.suffix.removeprefix('.').split('-')[0],'archive_path':name},path.read_bytes(),con)
        return manifest

    def revision_data(self, revision, role):
        with self.connection() as con:
            if role == 'manifest.json':
                row = con.execute('SELECT manifest AS data FROM revisions WHERE revision=?',(revision,)).fetchone()
            else:
                row = con.execute('SELECT data FROM revision_snapshots WHERE revision=? AND role=?',(revision,role)).fetchone()
            if row is None:
                raise ValueError('The geographic revision is not registered in the application: ' + revision)
            return json.loads(row['data'])

    def has_revision(self, revision):
        with self.connection() as con:
            return con.execute('SELECT 1 FROM revisions WHERE revision=?',(revision,)).fetchone() is not None

    def feature_collection(self, revision, role='core.geojson'):
        # Read indexed application records rather than generated current files.
        with self.connection() as con:
            rows = con.execute('SELECT feature_id,properties,geometry FROM features WHERE revision=? AND role=? ORDER BY ordinal',(revision,role)).fetchall()
        if not rows:
            return self.revision_data(revision, role)
        data = self.revision_data(revision, role)
        data['features'] = [{'type':'Feature','id':r['feature_id'],'properties':json.loads(r['properties']),'geometry':json.loads(r['geometry'])} for r in rows]
        return data

    def select(self, pointer, history=None, con=None):
        if con is None:
            with self.transaction() as c:
                return self.select(pointer, history, c)
        row = con.execute('SELECT manifest_sha256 FROM revisions WHERE revision=?',(pointer['revision'],)).fetchone()
        if not row or row['manifest_sha256'] != pointer['manifest_sha256']:
            raise ValueError('The selected revision does not match the registered geographic archive.')
        self.put_meta('selected_map',pointer,con)
        for event in history or [pointer]:
            con.execute('INSERT OR IGNORE INTO publications(fingerprint,payload) VALUES(?,?)',(sha(encode(event).encode()),encode(event)))

    def migrate(self):
        previous=self.get_meta('migration')
        if previous:
            if not self.get_meta('archived_sources_migrated'):
                with self.transaction() as con:self.import_archived_sources(con)
            backup=self.path.parent/'backups/before-first-save.sqlite3'
            if previous.get('selected_revision') and not backup.exists():
                self.backup(backup)
            return
        with self.transaction() as con:
            if self.get_meta('migration',con=con):
                return
            folders = sorted((self.root/'data/map-versions').glob('v*/manifest.json'))
            hashes = {}
            for manifest in folders:
                self.register_revision(manifest.parent.name,con)
                hashes[str(manifest.relative_to(self.root))] = sha(manifest.read_bytes())
            pointer_path = self.root/'data/map-current.json'
            selected = json.loads(pointer_path.read_text()) if pointer_path.exists() else None
            history_path = self.root/'data/map-publications.json'
            history = json.loads(history_path.read_text()) if history_path.exists() else []
            if selected:
                self.select(selected,history,con)
            routes_path = self.root/'data/saved-routes.json'
            store = json.loads(routes_path.read_text()) if routes_path.exists() else {'schema_version':1,'store_version':0,'routes':[]}
            self.save_routes(store,con)
            for p in sorted((self.root/'data/saved-routes-history').glob('*.json')):
                h = json.loads(p.read_text())
                con.execute('INSERT OR IGNORE INTO route_history VALUES(?,?,?)',('main',h['store_version'],encode(h)))
            drafts = []
            for p in sorted((self.root/'data/import-drafts').glob('*/draft.json')):
                d = json.loads(p.read_text());content=(p.parent/'source').read_bytes()
                if sha(content) != d['source_sha256']:
                    raise ValueError('An import draft source checksum does not match. Legacy files were retained.')
                self.put_source(d,content,con);self.put_draft(d,con);drafts.append(d['id'])
            for p in sorted((self.root/'sources/imports').glob('*/source.json')):
                metadata = json.loads(p.read_text());source=p.parent/('source.'+metadata['format'])
                # A JSON original keeps its own name, since source.json is this description. The revision manifests archive it.
                if source.exists() and source != p:
                    self.put_source(metadata,source.read_bytes(),con)
            for p in sorted((self.root/'data/import-history').glob('*.json')):
                self.put_job(json.loads(p.read_text()),con)
            self.import_archived_sources(con)
            report = {'schema_version':SCHEMA_VERSION,'migrated_at':stamp(),'selected_revision':selected['revision'] if selected else None,
                      'revision_count':len(folders),'routes':len(store['routes']),'drafts':len(drafts),'archive_manifest_sha256':hashes,
                      'legacy_files_preserved':True,'database':DATABASE}
            self.put_meta('migration',report,con)
        if selected:
            self.backup(self.path.parent/'backups/before-first-save.sqlite3')
        # The tracked record of the first move out of files. A fresh checkout or a test builds this database again and leaves it alone.
        record=self.root/'reports/sqlite-migration.json'
        if record.parent.exists() and not record.exists():
            write_json(record,report)

    def import_archived_sources(self,con):
        missing=[]
        for row in con.execute('SELECT manifest FROM revisions').fetchall():
            for name,expected in json.loads(row['manifest']).get('source_files',{}).items():
                path=self.root/name
                if Path(name).is_absolute() or '..' in Path(name).parts:
                    raise ValueError('A source path leaves the project archive.')
                if not path.is_file():missing.append(name);continue
                content=path.read_bytes()
                if sha(content)!=expected:
                    raise ValueError('An archived source failed its checksum: '+name)
                self.put_source({'source_sha256':expected,'filename':path.name,'format':path.suffix.removeprefix('.').split('-')[0],'archive_path':name},content,con)
        self.put_meta('archived_sources_migrated',{'at':stamp(),'missing':sorted(set(missing))},con)

    def put_source(self, metadata, content, con=None):
        if sha(content) != metadata['source_sha256']:
            raise ValueError('The original source bytes do not match their checksum.')
        if con is None:
            with self.transaction() as c:
                return self.put_source(metadata,content,c)
        con.execute('INSERT OR IGNORE INTO sources VALUES(?,?,?,?,?)',(metadata['source_sha256'],metadata['filename'],metadata['format'],content,encode(metadata)))

    def source(self, source_hash):
        with self.connection() as con:
            row=con.execute('SELECT content FROM sources WHERE sha256=?',(source_hash,)).fetchone()
        if row is None or sha(row['content'])!=source_hash:
            raise ValueError('The original import source was not found or failed its checksum.')
        return bytes(row['content'])

    def put_draft(self, draft, con=None):
        if con is None:
            with self.transaction() as c:
                return self.put_draft(draft,c)
        con.execute('INSERT INTO drafts VALUES(?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET version=excluded.version,status=excluded.status,base_revision=excluded.base_revision,updated_at=excluded.updated_at,payload=excluded.payload',
                    (draft['id'],draft['version'],draft['status'],draft['base_revision'],draft['updated_at'],encode(draft)))

    def draft(self, uid):
        with self.connection() as con:
            row=con.execute('SELECT payload FROM drafts WHERE id=?',(uid,)).fetchone()
        if row is None:
            raise ValueError('Import draft was not found.')
        return json.loads(row['payload'])

    def reviews(self):
        """Every review that wasn't thrown away, finished or not."""
        with self.connection() as con:
            return [json.loads(r['payload']) for r in con.execute("SELECT payload FROM drafts WHERE status!='discarded'")]

    def list_drafts(self):
        with self.connection() as con:
            return [dict(r) for r in con.execute("SELECT id,version,base_revision,updated_at,json_extract(payload,'$.filename') AS filename FROM drafts WHERE status='draft' ORDER BY updated_at DESC")]

    def put_job(self, job, con=None):
        if con is None:
            with self.transaction() as c:
                return self.put_job(job,c)
        con.execute('INSERT INTO import_jobs VALUES(?,?,?) ON CONFLICT(id) DO UPDATE SET phase=excluded.phase,payload=excluded.payload',(job['id'],job['phase'],encode(job)))

    def jobs(self):
        with self.connection() as con:
            return [json.loads(r['payload']) for r in con.execute('SELECT payload FROM import_jobs ORDER BY rowid')]

    def routes(self, con=None, namespace='main'):
        if con is None:
            with self.connection() as c:
                return self.routes(c,namespace)
        row=con.execute('SELECT version FROM route_collections WHERE namespace=?',(namespace,)).fetchone()
        return {'schema_version':1,'store_version':row['version'] if row else 0,'routes':[json.loads(r['payload']) for r in con.execute('SELECT payload FROM routes WHERE namespace=? ORDER BY ordinal',(namespace,))]}

    def save_routes(self, store, con, namespace='main', retain_history=False):
        if store.get('schema_version')!=1 or not isinstance(store.get('routes'),list):
            raise ValueError('Invalid saved routes; existing records were retained.')
        con.execute('INSERT INTO route_collections VALUES(?,?) ON CONFLICT(namespace) DO UPDATE SET version=excluded.version',(namespace,store['store_version']))
        con.execute('DELETE FROM routes WHERE namespace=?',(namespace,))
        for i,r in enumerate(store['routes']):
            con.execute('INSERT INTO routes VALUES(?,?,?,?)',(namespace,r['id'],i,encode(r)))
        if retain_history:
            con.execute('INSERT INTO route_history VALUES(?,?,?)',(namespace,store['store_version'],encode(store)))

    def notes(self):
        with self.connection() as con:
            return {r['feature_id']:{'version':r['version'],**json.loads(r['payload'])} for r in con.execute('SELECT * FROM notes')}

    def backup(self, target):
        target=Path(target)
        if target.resolve()==self.path.resolve():
            raise ValueError('Choose a separate backup destination.')
        target.parent.mkdir(parents=True,exist_ok=True)
        fd,name=tempfile.mkstemp(prefix='.backup-',dir=target.parent);os.close(fd)
        try:
            with self.connection() as source:
                destination=sqlite3.connect(name)
                try:
                    source.backup(destination)
                    if destination.execute('PRAGMA integrity_check').fetchone()[0]!='ok':
                        raise RuntimeError('The database backup did not pass validation.')
                finally:
                    destination.close()
            os.replace(name,target)
        finally:
            Path(name).unlink(missing_ok=True)
        return target

    def summary(self):
        with self.connection() as con:
            counts={table:con.execute('SELECT count(*) FROM '+table).fetchone()[0] for table in ('revisions','features','routes','drafts','notes','sources')}
            return {'schema_version':SCHEMA_VERSION,'integrity':con.execute('PRAGMA quick_check').fetchone()[0],'counts':counts,'selected_map':self.get_meta('selected_map',con=con)}


def database(root, path=None, migrate=True):
    root=Path(root);target=Path(path or root/DATABASE)
    key=str(target.absolute())
    with _CACHE_LOCK:
        if key not in _CACHE or not target.exists():
            _CACHE[key]=Database(root,target,migrate)
        return _CACHE[key]


def restore_database(root, source):
    """Offline restore, preserving the replaced database and all later archives."""
    import fcntl
    import re
    import shutil
    import map_versions as versions
    root=Path(root);source=Path(source).resolve();target=root/DATABASE
    if root.resolve()!=versions.ROOT.resolve():raise ValueError('Restore must run in the intended application project.')
    if not source.is_file() or source==target.resolve():raise ValueError('Choose a separate existing application backup.')
    # Validate the backup before changing the live database or its archives.
    with sqlite3.connect(source.as_uri()+'?mode=ro',uri=True) as con:
        con.row_factory=sqlite3.Row
        if con.execute('PRAGMA integrity_check').fetchone()[0]!='ok' or con.execute('PRAGMA user_version').fetchone()[0]!=SCHEMA_VERSION or con.execute('PRAGMA foreign_key_check').fetchone():
            raise ValueError('The backup did not pass database validation.')
        pointer_row=con.execute("SELECT value FROM metadata WHERE key='selected_map'").fetchone()
        if not pointer_row:raise ValueError('This backup does not contain a selected map.')
        pointer=json.loads(pointer_row['value']);archives={};sources={}
        blobs={r['sha256']:bytes(r['content']) for r in con.execute('SELECT sha256,content FROM sources')}
        for digest,content in blobs.items():
            if sha(content)!=digest:raise ValueError('A backup source checksum does not match.')
        for row in con.execute('SELECT * FROM revisions'):
            revision=row['revision'];manifest=json.loads(row['manifest'])
            if not re.fullmatch(r'v\d{4,}',revision) or sha(row['manifest'].encode())!=row['manifest_sha256'] or set(manifest['files'])!=set(ROLES):raise ValueError('Invalid geographic backup manifest.')
            files={'manifest.json':row['manifest'].encode()}
            for snapshot in con.execute('SELECT * FROM revision_snapshots WHERE revision=?',(revision,)):
                role=snapshot['role'];content=snapshot['data'].encode()
                if role not in ROLES or sha(content)!=snapshot['sha256'] or sha(content)!=manifest['files'][role]:raise ValueError('A backup snapshot checksum does not match.')
                files[role]=content
                if role.endswith('.geojson'):
                    rows=con.execute('SELECT * FROM features WHERE revision=? AND role=? ORDER BY ordinal',(revision,role)).fetchall()
                    indexed=[{'type':'Feature','id':r['feature_id'],'properties':json.loads(r['properties']),'geometry':json.loads(r['geometry'])} for r in rows]
                    if indexed!=json.loads(content)['features']:raise ValueError('Backup geographic records disagree with their snapshot.')
            if set(files)!={'manifest.json',*ROLES}:raise ValueError('The backup is missing a geographic snapshot.')
            archives[revision]=files
            for name,digest in manifest.get('source_files',{}).items():
                if not name.startswith('sources/') or '..' in Path(name).parts:raise ValueError('A backup source leaves the source archive.')
                if digest in blobs:sources[name]=blobs[digest]
        if pointer['revision'] not in archives or sha(archives[pointer['revision']]['manifest.json'])!=pointer['manifest_sha256']:raise ValueError('The backup selection does not match its geographic records.')
    target.parent.mkdir(parents=True,exist_ok=True)
    with (target.parent/'.servers.lock').open('a') as lease:
        try:fcntl.flock(lease,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:raise RuntimeError('Stop all local map previews before restoring application data.') from None
        # The project lock serializes other geographic CLI writers too.
        with (root/'data/.map-publication.lock').open('a') as lock:
            fcntl.flock(lock,fcntl.LOCK_EX)
            for revision,files in archives.items():
                folder=root/'data/map-versions'/revision
                if folder.exists():
                    if any(not (folder/name).exists() or (folder/name).read_bytes()!=content for name,content in files.items()):raise ValueError('An existing immutable archive differs; it was retained: '+revision)
            for name,content in sources.items():
                path=root/name
                if path.exists() and path.read_bytes()!=content:raise ValueError('An original source differs; it was retained: '+name)
            retained=target.parent/'backups'/('before-restore-'+stamp().replace(':','-'))
            retained.mkdir(parents=True)
            for suffix in ('','-wal','-shm'):
                original=Path(str(target)+suffix)
                if original.exists():shutil.copy2(original,retained/original.name)
            for revision,files in archives.items():
                folder=root/'data/map-versions'/revision
                if not folder.exists():
                    temporary=Path(tempfile.mkdtemp(prefix='.restore-',dir=folder.parent))
                    for name,content in files.items():(temporary/name).write_bytes(content)
                    temporary.rename(folder)
            for name,content in sources.items():
                path=root/name
                if not path.exists():path.parent.mkdir(parents=True,exist_ok=True);path.write_bytes(content)
            fd,name=tempfile.mkstemp(prefix='.restore-',dir=target.parent);os.close(fd)
            try:
                with sqlite3.connect(source.as_uri()+'?mode=ro',uri=True) as src:
                    dest=sqlite3.connect(name)
                    try:
                        src.backup(dest)
                        if dest.execute('PRAGMA integrity_check').fetchone()[0]!='ok' or json.loads(dest.execute("SELECT value FROM metadata WHERE key='selected_map'").fetchone()[0])!=pointer:
                            raise ValueError('The backup changed during restore; application data was retained.')
                    finally:dest.close()
                for suffix in ('-wal','-shm'):Path(str(target)+suffix).unlink(missing_ok=True)
                os.replace(name,target)
            finally:Path(name).unlink(missing_ok=True)
            _CACHE.pop(str(target.absolute()),None)
        # Select the backup's already-reviewed map through the normal rollback path.
        versions.publish(pointer['revision'],'Restore reviewed map from application backup',materialize_outputs=False,queue=True)
    return {'revision':pointer['revision'],'previous_database_retained':str(retained)}


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command',choices=('status','backup','restore'))
    parser.add_argument('--output',type=Path)
    parser.add_argument('--input',type=Path)
    args=parser.parse_args()
    root=Path(__file__).resolve().parents[1]
    if args.command=='restore':
        if not args.input:parser.error('restore requires --input')
        print(json.dumps(restore_database(root,args.input),indent=2));raise SystemExit(0)
    db=database(root)
    if args.command=='backup':
        if not args.output:parser.error('backup requires --output')
        print(db.backup(args.output))
    else:print(json.dumps(db.summary(),indent=2))
