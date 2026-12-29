"""Loopback map preview with durable routes, versioned labels and PDF downloads."""
from pathlib import Path
from http.server import ThreadingHTTPServer, SimpleHTTPRequestHandler
from functools import partial
from urllib.parse import urlparse,parse_qs
import argparse,json,secrets,subprocess,sys,threading,webbrowser
from urllib.request import urlopen
from label_layout import save_layout,LayoutConflict
from map_versions import current,read
from saved_routes import read_store,update_store,RouteConflict,ROUTES_PATH
from route_sync import RouteSync
from shapely.geometry import shape
from shapely.ops import transform
from smooth_trails import to_m
import map_versions as versions
from trail_import import create_draft,edit_draft,load_draft,list_drafts,preview,ImportConflict
from synced_hikes import create_hike_draft,list_hikes
from import_publication import publish_draft,undo_import,remove_trails,mark_cleared,combine_trails,split_trail,recover_pending,last_import
from app_database import database
from application_notes import update_notes,NoteConflict
import output_jobs
import fcntl
import property_config
ROOT=Path(__file__).resolve().parents[1]
CONFIG=property_config.load()
#: The maintained trail PDF, as export_pdf.py names it, and the name a download gets.
PDF_NAME=f'{CONFIG.property.slug}-trail-map.pdf'

class MapServer(ThreadingHTTPServer):
    # The handler opens a connection per request. Python's default queue of 5 resets a page's burst of them
    # on a busy machine, and the map then fails with scripts missing.
    request_queue_size=128
    def __init__(self,address,routes_path=ROUTES_PATH,background_exports=True):
        self.output_worker=None
        lease=ROOT/'data/.application/.servers.lock';lease.parent.mkdir(parents=True,exist_ok=True)
        self.database_lease=lease.open('a');fcntl.flock(self.database_lease,fcntl.LOCK_SH)
        try:recover_pending()
        except BaseException:self.database_lease.close();raise
        self.routes_path=routes_path
        # Only the project's own route store syncs. The stores tests and QA pass in never do.
        self.route_sync=RouteSync() if routes_path==ROUTES_PATH else None
        self.layout_token=secrets.token_urlsafe(24);self.write_lock=threading.Lock()
        super().__init__(address,partial(MapHandler,directory=str(ROOT/'review-map')))
        if routes_path==ROUTES_PATH and background_exports:
            output_jobs.ensure_selected()
            self.output_worker=output_jobs.OutputWorker()

    def sync_routes(self):
        """Starts a sync and returns at once. Whatever happens to it, the list or save that asked is already done."""
        try:
            if self.route_sync:self.route_sync.kick()
        except Exception as error:print('Route sync could not start:',type(error).__name__,file=sys.stderr)
    def route_sync_status(self):
        return self.route_sync.status() if self.route_sync else {'state':'off','generation':0}

    def server_close(self):
        if self.output_worker:self.output_worker.close(self.database_lease)
        if not self.output_worker or not self.output_worker.thread.is_alive():
            if getattr(self,'database_lease',None):self.database_lease.close()
        super().server_close()

STANDALONE=ROOT/'review-map/standalone/property-map.html'


def standalone_current():
    """Whether the single-file map is newer than everything it bundles: the page's own files and the selected revision."""
    if not STANDALONE.exists():return False
    built=STANDALONE.stat().st_mtime
    inputs=[p for p in (ROOT/'review-map').iterdir() if p.is_file()]+[ROOT/'data/map-current.json',ROOT/'reports/terrain-inventory.json']
    return all(p.stat().st_mtime<=built for p in inputs if p.exists())


class MapHandler(SimpleHTTPRequestHandler):
    def end_headers(self):
        # Without this, browsers reuse a stale page after the map or app changes.
        if not any(line.lower().startswith(b'cache-control') for line in self._headers_buffer):self.send_header('Cache-Control','no-cache')
        super().end_headers()
    def json_response(self,status,value):
        data=json.dumps(value).encode();self.send_response(status);self.send_header('Content-Type','application/json');self.send_header('Cache-Control','no-store');self.send_header('Content-Length',str(len(data)));self.end_headers();self.wfile.write(data)
    def do_GET(self):
        path=urlparse(self.path).path
        if path=='/api/map-data':
            try:
                with versions.project_lock():
                    selected=current();revision=selected['revision'];versions.load_revision(revision)
                    db=database(ROOT);manifest=db.revision_data(revision,'manifest.json');identity=versions.browser_source(manifest)
                    core=db.feature_collection(revision)
                    for f in core['features']:
                        f['properties'].update(map_revision=revision)
                        f['properties'].setdefault('geometry_role','maintained core')
                    result={'core':core,'raw':db.feature_collection(revision,'raw.geojson'),
                            'display':db.feature_collection(revision,'display.geojson'),'notes':db.notes(),
                            'layout_token':self.server.layout_token,
                            'config':{'revision':revision,'revisionMessage':manifest['message'],'sourceSignature':identity['sha256'],'sourceFile':identity['file'],'featureCount':len(core['features']),'mode':'application-database','geometryStages':['raw','cleaned','display']}}
                self.json_response(200,result)
            except Exception as error:
                self.log_error('Map database read failed: %s',error)
                self.json_response(500,{'error':'The saved map could not load. Existing application data is retained.'})
            return
        if path=='/api/output-status':self.json_response(200,output_jobs.status());return
        if path=='/api/notes':self.json_response(200,{'notes':database(ROOT).notes()});return
        if path=='/api/database-status':self.json_response(200,database(ROOT).summary());return
        if path=='/api/database-backup':
            import tempfile
            try:
                # The backup is named after the database file (app_database.py).
                live=database(ROOT);stem=live.path.stem
                with tempfile.TemporaryDirectory(prefix=f'{stem}-backup-') as folder:
                    backup=live.backup(Path(folder)/live.path.name);data=backup.read_bytes()
                self.send_response(200);self.send_header('Content-Type','application/vnd.sqlite3');self.send_header('Content-Disposition',f'attachment; filename="{stem}-backup.sqlite3"');self.send_header('Cache-Control','no-store');self.send_header('Content-Length',str(len(data)));self.end_headers();self.wfile.write(data)
            except Exception:self.json_response(500,{'error':'The backup could not be created. Application data is retained.'})
            return
        if path=='/api/synced-hikes':
            # Outside the project lock, since it waits on the network. An offline Mac, or one without the token, just lists none.
            try:self.json_response(200,{'hikes':list_hikes()})
            except Exception:self.json_response(200,{'hikes':[]})
            return
        if path=='/api/zones':
            # Asked for only when the switch is first turned on, and outside the project lock, since it waits on the network.
            try:
                from zone_layer import map_zones
                self.json_response(200,map_zones())
            except Exception as error:
                self.log_error('Zones could not load: %s',error)
                self.json_response(500,{'error':'Zones could not load.'})
            return
        if path in ('/api/import-state','/api/import-draft'):
            try:
                with versions.project_lock():
                    if path=='/api/import-state':result={'drafts':list_drafts(),'last_import':last_import(),'exports':output_jobs.status()}
                    else:result=preview(load_draft(parse_qs(urlparse(self.path).query).get('id',[''])[0]))
                self.json_response(200,result)
            except (ValueError,OSError) as error:self.json_response(400,{'error':str(error)})
            return
        if path.startswith('/import-illustration/'):
            relative=path.removeprefix('/import-illustration/')
            import re
            if not re.fullmatch(r'v\d{4,}-[a-f0-9]{16}/[\w.-]+\.(html|png|svg|pdf|json)',relative):self.send_error(404);return
            file=ROOT/'artwork/illustrated-builds'/relative
            if not file.is_file():self.send_error(404);return
            import mimetypes
            data=file.read_bytes();self.send_response(200);self.send_header('Content-Type',mimetypes.guess_type(file.name)[0] or 'application/octet-stream');self.send_header('Content-Length',str(len(data)));self.end_headers();self.wfile.write(data);return
        if path=='/api/routes-sync':self.json_response(200,self.server.route_sync_status());return
        if path=='/api/routes':
            try:
                with self.server.write_lock,versions.project_lock():
                    store=read_store(self.server.routes_path)
                    revision=current()['revision']
                    core=read(ROOT/'data/map-versions'/revision/'core.geojson')
                    store['map_revision']=revision
                    store['trail_lengths_m']={f['id']:transform(to_m,shape(f['geometry'])).length for f in core['features'] if f['properties'].get('category')=='existing' and f['geometry']['type']=='LineString'}
                # An open page reads the list again after a sync changes it, and that read shouldn't start another.
                if parse_qs(urlparse(self.path).query).get('sync')!=['0']:self.server.sync_routes()
                store['sync']=self.server.route_sync_status()
                self.json_response(200,store)
            except (ValueError,OSError):self.json_response(500,{'error':'Saved routes could not be loaded. The project file is retained.'})
            return
        if path=='/api/map-state':
            with versions.project_lock():self.json_response(200,{'revision':current()['revision'],'layout_token':self.server.layout_token,'route_storage':1,'trail_import':1,'database_storage':1,'storage_protocol':2})
            return
        if path=='/map.pdf':
            with self.server.write_lock,versions.project_lock():
                report=ROOT/'reports/pdf-map-export.json'
                if not report.exists() or read(report).get('revision')!=current()['revision']:
                    self.json_response(409,{'error':'The current PDF is still building. Your map is saved; try again shortly.'});return
                data=(ROOT/CONFIG.paths.pdf_dir/PDF_NAME).read_bytes()
            self.send_response(200);self.send_header('Content-Type','application/pdf');self.send_header('Content-Disposition',f'attachment; filename="{PDF_NAME}"');self.send_header('Content-Length',str(len(data)));self.end_headers();self.wfile.write(data);return
        if path=='/map-custom.pdf':self.custom_pdf(parse_qs(urlparse(self.path).query).get('hide',[''])[0]);return
        if path=='/property-map.html':self.desktop_map();return
        with versions.project_lock():super().do_GET()
    def desktop_map(self):
        """The single-file map, built when it's missing or older than what it's made from (scripts/build_standalone.py)."""
        try:
            with versions.project_lock():
                if not standalone_current():
                    subprocess.run([sys.executable,'-W','ignore',str(ROOT/'scripts/build_standalone.py')],check=True,capture_output=True,text=True,timeout=180)
                data=STANDALONE.read_bytes()
        except Exception as error:
            self.log_error('Desktop map build failed: %s',error)
            self.json_response(500,{'error':'The map page could not be built. Run scripts/build_standalone.py to see why.'});return
        self.send_response(200);self.send_header('Content-Type','text/html; charset=utf-8');self.send_header('Content-Length',str(len(data)));self.end_headers();self.wfile.write(data)
    def custom_pdf(self,hide):
        """Renders the selected revision without the named layers, in a temporary folder so the maintained PDF stays as it is."""
        import tempfile
        try:
            with tempfile.TemporaryDirectory(prefix=f'{CONFIG.property.slug}-pdf-') as folder:
                output=Path(folder)/'map.pdf'
                done=subprocess.run([sys.executable,'-W','ignore',str(ROOT/'scripts/export_pdf.py'),f'--hide={hide}','--output',str(output),'--report',str(Path(folder)/'report.json')],capture_output=True,text=True,timeout=120)
                if done.returncode==2:self.json_response(400,{'error':'Unknown layer.'});return
                done.check_returncode();data=output.read_bytes()
        except Exception as error:
            self.log_error('Custom PDF failed: %s',error)
            self.json_response(500,{'error':'The PDF could not render.'});return
        self.send_response(200);self.send_header('Content-Type','application/pdf');self.send_header('Cache-Control','no-store');self.send_header('Content-Length',str(len(data)));self.end_headers();self.wfile.write(data)
    def do_POST(self):
        if self.path not in ('/api/label-layout','/api/routes','/api/import','/api/import-hike','/api/import-edit','/api/import-publish','/api/import-undo','/api/trails-remove','/api/trail-cleared','/api/trails-combine','/api/trail-split','/api/notes','/api/outputs-retry'):self.json_response(404,{'error':'Unknown endpoint.'});return
        origin=urlparse(self.headers.get('Origin',''))
        if origin.scheme!='http' or origin.hostname not in ('127.0.0.1','localhost') or origin.port!=self.server.server_address[1]:self.json_response(403,{'error':'Saving is available only from this local map.'});return
        try:
            length=int(self.headers.get('Content-Length','0'))
            maximum=6*1024*1024 if self.path=='/api/import' else 2*1024*1024 if self.path=='/api/notes' else 100000
            if not 0<length<=maximum or self.headers.get_content_type()!='application/json':raise ValueError('Invalid save request.')
            body=json.loads(self.rfile.read(length))
            if not isinstance(body,dict):raise ValueError('Invalid save request.')
            if not secrets.compare_digest(str(body.get('layout_token','')),self.server.layout_token):self.json_response(403,{'error':'Reload the map before saving.'});return
            with self.server.write_lock:
                if self.path=='/api/routes':result=update_store(body,self.server.routes_path)
                elif self.path=='/api/label-layout':result=save_layout(body.get('base_revision'),body.get('positions'),background=True)
                elif self.path=='/api/notes':result=update_notes(body)
                elif self.path=='/api/outputs-retry':
                    output_jobs.enqueue(current()['revision']);result=output_jobs.status()
                else:result={'/api/import':create_draft,'/api/import-hike':create_hike_draft,'/api/import-edit':edit_draft,'/api/import-publish':lambda b:publish_draft(b,background=True),'/api/import-undo':lambda b:undo_import(b,background=True),'/api/trails-remove':remove_trails,'/api/trail-cleared':mark_cleared,'/api/trails-combine':combine_trails,'/api/trail-split':split_trail}[self.path](body)
            if self.server.output_worker:self.server.output_worker.wake.set()
            if self.path=='/api/routes':
                self.server.sync_routes()
                result={**result,'sync':self.server.route_sync_status()}
            self.json_response(200,result)
        except (LayoutConflict,RouteConflict,ImportConflict,NoteConflict) as error:self.json_response(409,{'error':str(error)})
        except (ValueError,TypeError,KeyError) as error:self.json_response(400,{'error':str(error)})
        except Exception as error:
            self.log_error('Save failed: %s',error)
            self.json_response(500,{'error':'Could not complete the save. Your draft is retained; retry or reopen it from Import trail.'})

def main():
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--no-open',action='store_true');parser.add_argument('--port',type=int,default=8765);args=parser.parse_args()
    page='property-map.html'
    url=f'http://127.0.0.1:{args.port}/{page}'
    try:server=MapServer(('127.0.0.1',args.port))
    except OSError as error:
        try:
            with urlopen(f'http://127.0.0.1:{args.port}/api/map-state',timeout=2) as response:state=json.load(response)
            if not state.get('revision') or not state.get('layout_token') or state.get('route_storage')!=1 or state.get('trail_import')!=1 or state.get('database_storage')!=1 or state.get('storage_protocol')!=2:raise ValueError('Restart the earlier preview to enable application storage')
        except Exception:raise SystemExit(f'Could not start the map on port {args.port}. Stop the earlier preview and retry.\n{error}')
        print('Map already running:',url,flush=True)
        if not args.no_open:webbrowser.open(url)
        return
    print('Property map:',url,'\nLeave this window open. Press Ctrl+C to stop the preview.',flush=True)
    if not args.no_open:webbrowser.open(url)
    try:server.serve_forever()
    except KeyboardInterrupt:pass
    finally:server.server_close()

if __name__=='__main__':main()
