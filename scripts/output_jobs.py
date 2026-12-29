"""Durable background exports. A failed export never undoes an application save."""
import json
import os
import shutil
import threading
import uuid
import map_versions as versions
from app_database import database,stamp
import property_config

CONFIG=property_config.load()


def alive(pid):
    if not pid:return False
    try:os.kill(pid,0);return True
    except ProcessLookupError:return False
    except PermissionError:return True


def enqueue(revision):
    db=database(versions.ROOT)
    with db.transaction() as con:
        con.execute("INSERT INTO output_jobs(revision,status,updated_at) VALUES(?,'pending',?) ON CONFLICT(revision) DO UPDATE SET status=CASE WHEN status='running' THEN status ELSE 'pending' END,error=NULL,updated_at=excluded.updated_at",(revision,stamp()))


def status():
    revision=versions.current()['revision']
    db=database(versions.ROOT)
    with db.connection() as con:
        row=con.execute('SELECT revision,status,updated_at,result,error FROM output_jobs WHERE revision=?',(revision,)).fetchone()
    if row:
        result=dict(row);result['result']=json.loads(result['result']) if result['result'] else None
        # Internal tracebacks remain in the database, not the product copy.
        result['error']='Exports could not finish. Your map is saved; retry exports.' if result['error'] else None
        return result
    checks=[('reports/pdf-map-export.json','revision'),('reports/gis-validation.json','map_revision')]
    ready=all((versions.ROOT/p).exists() and versions.read(versions.ROOT/p).get(field)==revision for p,field in checks)
    ready=ready and (versions.ROOT/CONFIG.paths.pdf_dir/f'{CONFIG.property.slug}-trail-map.pdf').exists()
    return {'revision':revision,'status':'ready' if ready else 'pending','result':None,'error':None}


def ensure_selected():
    s=status()
    if s['status']=='pending':enqueue(s['revision'])


def _restore(row):
    from import_publication import _replace_file
    db=database(versions.ROOT)
    result=json.loads(row['result']) if row['result'] else {}
    recovery=result.get('recovery')
    if recovery:
        directory=versions.ROOT/recovery['directory']
        for entry in recovery['files']:
            target=versions.ROOT/entry['path']
            if entry['existed']:_replace_file(directory/'backup'/entry['path'],target)
            else:target.unlink(missing_ok=True)
            target.with_name('.'+target.name+'.install').unlink(missing_ok=True)
    with db.transaction() as con:
        con.execute("UPDATE output_jobs SET status='pending',owner_pid=NULL,result=NULL,updated_at=? WHERE revision=?",(stamp(),row['revision']))


def recover_installations():
    # Called while the project's publication lock is held, before any writer.
    db=database(versions.ROOT)
    with db.connection() as con:
        rows=con.execute("SELECT * FROM output_jobs WHERE status='running'").fetchall()
    for row in rows:
        if not alive(row['owner_pid']):_restore(row)


def process_next(builder=None,illustration=True):
    from import_publication import prepare_outputs,_replace_file,run
    db=database(versions.ROOT)
    with versions.project_lock():
        recover_installations()
        with db.transaction() as con:
            row=con.execute("SELECT * FROM output_jobs WHERE status='pending' ORDER BY updated_at LIMIT 1").fetchone()
            if row is None:return False
            revision=row['revision']
            con.execute("UPDATE output_jobs SET status='running',owner_pid=?,attempts=attempts+1,updated_at=?,result=NULL,error=NULL WHERE revision=?",(os.getpid(),stamp(),revision))
        if versions.current()['revision']!=revision:
            with db.transaction() as con:con.execute("UPDATE output_jobs SET status='superseded',owner_pid=NULL WHERE revision=?",(revision,))
            return True
    root=versions.ROOT
    directory=root/'data/.import-recovery'/('outputs-'+uuid.uuid4().hex)
    stage=directory/'stage';stage.mkdir(parents=True)
    result={'outputs':{'map':revision,'pdf':revision,'gis':revision,
                       'ios_bundle':revision if (root/'ios/HomeMap').exists() else None,
                       'illustration':'Previous illustrated edition retained; candidate needs review.',
                       'installed_phone':'Install an updated app build to get this map.'}}
    installing=False
    try:
        files=(builder or prepare_outputs)(stage,revision,'Generate exports for saved '+revision)
        files=sorted(set(files)-{'data/map-current.json','data/map-publications.json'})
        # A newer revision was selected while these were made, so its own job makes them again and these would be dropped
        # below: skip the illustration's 14 s too (code audit pass 6, December 1, 2026). The finally clears the stage.
        if versions.current()['revision']!=revision:
            with db.transaction() as con:con.execute("UPDATE output_jobs SET status='superseded',owner_pid=NULL,updated_at=? WHERE revision=?",(stamp(),revision))
            return True
        if illustration and (root/'styles/illustrated.json').exists():
            try:
                run(root,'build_illustrated_map.py','--revision',revision)
                candidates=list((root/'artwork/illustrated-builds').glob(revision+'-*/review.html'))
                if candidates:result['illustration_candidate']=str(candidates[0].relative_to(root))
            except Exception as error:
                result['outputs']['illustration']='Illustrated candidate needs retry; previous edition retained.'
                result['illustration_error']=str(error)
        with versions.project_lock():
            if versions.current()['revision']!=revision:
                with db.transaction() as con:con.execute("UPDATE output_jobs SET status='superseded',owner_pid=NULL,updated_at=? WHERE revision=?",(stamp(),revision))
                return True
            entries=[]
            for name in files:
                target=root/name;existed=target.exists()
                if existed:
                    backup=directory/'backup'/name;backup.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(target,backup)
                entries.append({'path':name,'existed':existed})
            recovery={'directory':str(directory.relative_to(root)),'files':entries}
            with db.transaction() as con:
                con.execute('UPDATE output_jobs SET result=? WHERE revision=?',(json.dumps({'recovery':recovery}),revision))
            installing=True
            for name in files:_replace_file(stage/name,root/name)
            with db.transaction() as con:
                con.execute("UPDATE output_jobs SET status='ready',owner_pid=NULL,result=?,updated_at=?,error=NULL WHERE revision=?",(json.dumps(result),stamp(),revision))
                for job in db.jobs():
                    if job.get('revision')==revision and job.get('phase')=='committed':
                        job['result'].update(result);db.put_job(job,con)
                        if job.get('draft_id'):
                            draft=db.draft(job['draft_id']);draft['result']=job['result'];db.put_draft(draft,con)
            installing=False
    except Exception as error:
        with versions.project_lock():
            if installing:
                with db.connection() as con:r=con.execute('SELECT * FROM output_jobs WHERE revision=?',(revision,)).fetchone()
                _restore(r)
            with db.transaction() as con:
                con.execute("UPDATE output_jobs SET status='failed',owner_pid=NULL,error=?,result=NULL,updated_at=? WHERE revision=?",(str(error),stamp(),revision))
    finally:
        if not installing:shutil.rmtree(directory,ignore_errors=True)
    return True


class OutputWorker:
    def __init__(self):
        self.stop_event=threading.Event();self.wake=threading.Event()
        self.thread=threading.Thread(target=self.run,name='Map exports',daemon=True)
        self.thread.start()
    def run(self):
        try:
            while not self.stop_event.is_set():
                try:
                    if process_next():continue
                    ensure_selected()
                except Exception:
                    # A database problem must not reset records. A later wake retries.
                    pass
                self.wake.wait(1);self.wake.clear()
        finally:
            if getattr(self,'release_lease',None):self.release_lease.close()
    def close(self,lease=None):
        self.release_lease=lease
        self.stop_event.set();self.wake.set()
        self.thread.join(timeout=1)


if __name__=='__main__':
    while process_next():pass
    print(json.dumps(status(),indent=2))
