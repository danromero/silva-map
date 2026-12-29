"""SQLite migration, atomic records, WAL backups and asynchronous publication."""
import copy
import json
from pathlib import Path
import shutil
import sqlite3
import tempfile
import unittest
from unittest.mock import patch
import sample_pack
import test_trail_import as fixture
from trail_fixtures import gpx
import map_versions as versions
from app_database import Database,database,restore_database
from application_notes import update_notes,NoteConflict
import output_jobs
import import_publication as publication
from label_layout import save_layout
from saved_routes import build_route


class DatabaseTests(unittest.TestCase):
    setUp=fixture.ImportTests.setUp
    edit=fixture.ImportTests.edit
    ready=fixture.ImportTests.ready
    simple_builder=fixture.ImportTests.simple_builder

    def create(self,*args):
        return self.ready(fixture.ImportTests.create(self,*args))

    def fast_save(self,d):
        return publication.publish_draft({'id':d['id'],'version':d['version'],'review_hash':d['review_hash']},background=True,illustration=False)

    def note(self,text,version=0,**extra):
        return update_notes({'entries':[{'feature_id':'main','version':version,'value':{'category':'existing','disposition':'keep','note':text}}],**extra})

    def test_legacy_migration_preserves_records_and_only_runs_once(self):
        d=self.create();draft=fixture.imports.load_draft(d['id'])
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder)/'legacy'
            shutil.copytree(self.root,root,ignore=shutil.ignore_patterns('.application'))
            path=root/'data/import-drafts'/d['id'];path.mkdir(parents=True)
            (path/'draft.json').write_text(json.dumps(draft));(path/'source').write_bytes(gpx(self.coords))
            route=build_route({'name':'Legacy walk','segments':[{'feature_id':'main','traversals':1}]},self.raw,self.base)
            route.update(id='legacy-route',created_at='then',updated_at='then')
            legacy={'schema_version':1,'store_version':4,'routes':[route]}
            (root/'data/saved-routes.json').write_text(json.dumps(legacy))
            db=Database(root)
            self.assertEqual(db.routes(),legacy)
            self.assertEqual(db.draft(d['id']),draft)
            self.assertEqual(db.source(draft['source_sha256']),gpx(self.coords))
            self.assertEqual(db.feature_collection(self.base),self.raw)
            self.assertTrue((path/'draft.json').exists())
            (root/'data/saved-routes.json').write_text('{"old":"ignored"}')
            again=Database(root)
            self.assertEqual(again.routes(),legacy)
            self.assertTrue((db.path.parent/'backups/before-first-save.sqlite3').exists())

    def test_rebuilding_the_database_leaves_the_first_migration_record_alone(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder)/'fresh'
            shutil.copytree(self.root,root,ignore=shutil.ignore_patterns('.application'))
            record=root/'reports/sqlite-migration.json';record.parent.mkdir(exist_ok=True);record.unlink(missing_ok=True)
            Database(root)
            self.assertEqual(json.loads(record.read_text())['selected_revision'],self.base)
            shutil.rmtree(root/'data/.application')
            record.write_text('the first move')
            Database(root)
            self.assertEqual(record.read_text(),'the first move')

    def test_database_map_records_and_owner_metadata_are_immutable(self):
        db=database(self.root)
        self.assertEqual(db.feature_collection(self.base),self.raw)
        (self.root/'data/map-cleaned.geojson').write_text('{}')
        self.assertEqual(db.feature_collection(self.base),self.raw)
        for statement in ('UPDATE features SET properties=\'{}\'','DELETE FROM revision_snapshots','DELETE FROM revisions'):
            with self.assertRaises(sqlite3.IntegrityError):
                with db.transaction() as con:con.execute(statement)
        self.assertEqual(db.feature_collection(self.base)['features'][1],self.place)

    def test_notes_cas_atomic_batch_and_non_destructive_browser_import(self):
        first=self.note('Saved note')['notes']['main'];self.assertEqual(first['version'],1)
        self.note('Old browser note',action='merge_legacy')
        self.assertEqual(database(self.root).notes()['main']['note'],'Saved note')
        with self.assertRaises(NoteConflict):self.note('Stale window',version=0)
        with self.assertRaises(NoteConflict):
            update_notes({'entries':[
                {'feature_id':'place','version':0,'value':{'category':'points','disposition':'keep','note':'Must roll back'}},
                {'feature_id':'main','version':0,'value':{'category':'existing','disposition':'keep','note':'Conflict'}}]})
        self.assertNotIn('place',database(self.root).notes())
        # Retrying a committed request after a lost response is idempotent.
        self.note('Saved note',version=0)
        self.assertEqual(database(self.root).notes()['main']['version'],1)

    def test_new_drafts_and_upload_bytes_exist_only_as_database_records(self):
        d=self.create();db=database(self.root)
        self.assertFalse((self.root/'data/import-drafts').exists())
        self.assertEqual(db.source(fixture.imports.load_draft(d['id'])['source_sha256']),gpx(self.coords))
        d=self.edit(d,'rename',feature_id=d['parts'][0]['id'],name='Database trail')
        self.assertEqual(db.draft(d['id'])['state']['parts'][0]['feature']['properties']['name'],'Database trail')

    def test_wal_backup_contains_latest_committed_records_and_geometry(self):
        db=database(self.root)
        with db.connection() as reader:
            reader.execute('BEGIN');reader.execute('SELECT count(*) FROM notes').fetchone()
            self.note('Newest WAL note')
            target=self.root/'backup.sqlite3';db.backup(target)
            with sqlite3.connect(target) as con:
                self.assertEqual(con.execute('PRAGMA integrity_check').fetchone()[0],'ok')
                note=json.loads(con.execute('SELECT payload FROM notes').fetchone()[0])
                self.assertEqual(note['note'],'Newest WAL note')
                self.assertEqual(con.execute('SELECT count(*) FROM features').fetchone()[0],len(self.raw['features'])*3)
                self.assertGreater(con.execute('SELECT count(*) FROM sources').fetchone()[0],0)

    def test_fast_save_survives_failed_exports_and_can_retry(self):
        d=self.create();result=self.fast_save(d);revision=result['revision']
        self.assertEqual(versions.current()['revision'],revision)
        self.assertEqual(database(self.root).draft(d['id'])['status'],'published')
        self.assertEqual(output_jobs.status()['status'],'pending')
        def fail(stage,revision,reason):raise OSError('injected export failure')
        output_jobs.process_next(builder=fail,illustration=False)
        self.assertEqual(output_jobs.status()['status'],'failed')
        self.assertEqual(versions.current()['revision'],revision)
        self.assertEqual(database(self.root).get_meta('selected_map')['revision'],revision)
        output_jobs.enqueue(revision)
        output_jobs.process_next(builder=self.simple_builder,illustration=False)
        self.assertEqual(output_jobs.status()['status'],'ready')
        self.assertEqual(self.fast_save(d)['revision'],revision)

    def test_superseded_background_build_cannot_overwrite_a_newer_map(self):
        result=self.fast_save(self.create());before=(self.root/'review-map/data.js').read_bytes()
        def newer(stage,revision,reason):
            files=self.simple_builder(stage,revision,reason)
            core=versions.read(versions.revision_dir(revision)/'core.geojson')
            other=versions.save_revision(core,'A later map revision')
            versions.publish(other,'Reviewed later map',materialize_outputs=False,queue=True)
            return files
        output_jobs.process_next(builder=newer,illustration=False)
        self.assertNotEqual(versions.current()['revision'],result['revision'])
        self.assertEqual((self.root/'review-map/data.js').read_bytes(),before)
        with database(self.root).connection() as con:
            self.assertEqual(con.execute('SELECT status FROM output_jobs WHERE revision=?',(result['revision'],)).fetchone()[0],'superseded')

    def test_superseded_build_skips_the_illustration(self):
        # Its outputs are dropped anyway, so the illustration's 14 s isn't spent on them (code audit pass 6).
        result=self.fast_save(self.create())
        def newer(stage,revision,reason):
            files=self.simple_builder(stage,revision,reason)
            core=versions.read(versions.revision_dir(revision)/'core.geojson')
            versions.publish(versions.save_revision(core,'A later map revision'),'Reviewed later map',materialize_outputs=False,queue=True)
            return files
        styles=versions.ROOT/'styles/illustrated.json'
        if not styles.exists():styles.parent.mkdir(exist_ok=True);styles.write_text('{}')
        ran=[]
        with patch('import_publication.run',lambda root,script,*args:ran.append(script)):
            output_jobs.process_next(builder=newer,illustration=True)
        self.assertEqual(ran,[])
        with database(self.root).connection() as con:
            self.assertEqual(con.execute('SELECT status FROM output_jobs WHERE revision=?',(result['revision'],)).fetchone()[0],'superseded')

    def test_selection_intent_recovers_after_crash_and_failed_commit_retains_old_map(self):
        d=self.create();db=database(self.root)
        real=publication.save_draft
        def fail(draft):
            if draft['status']=='published':raise OSError('interruption before transaction commit')
            return real(draft)
        with patch.object(publication,'save_draft',side_effect=fail):
            with self.assertRaises(OSError):self.fast_save(d)
        self.assertEqual(versions.current()['revision'],self.base)
        self.assertEqual(db.draft(d['id'])['status'],'draft')
        result=self.fast_save(d)
        job=next(j for j in db.jobs() if j.get('phase')=='committed')
        job['phase']='selecting';db.put_job(job)
        draft=db.draft(d['id']);draft['status']='draft';draft.pop('result',None);db.put_draft(draft)
        with db.transaction() as con:con.execute('DELETE FROM output_jobs')
        publication.recover_pending()
        self.assertEqual(db.draft(d['id'])['status'],'published')
        self.assertEqual(output_jobs.status()['status'],'pending')
        self.assertEqual(self.fast_save(d)['revision'],result['revision'])

    def test_label_save_is_durable_before_exports_run(self):
        shown=copy.deepcopy(self.raw);shown['features'][1]['properties']['render_on_map']=True
        base=versions.save_revision(shown,'Show the test label');versions.publish(base,'Reviewed')
        before=copy.deepcopy(shown['features'][1]['properties'])
        result=save_layout(base,{'place':[-92.1299,36.78025]},background=True)
        f=database(self.root).feature_collection(result['revision'])['features'][1]
        self.assertEqual(f['properties']['label_position_coordinates'],[-92.1299,36.78025])
        self.assertTrue(f['properties']['label_pinned'])
        self.assertEqual(f['geometry'],self.place['geometry'])
        self.assertEqual(output_jobs.status()['status'],'pending')
        old=database(self.root).feature_collection(base)['features'][1]
        self.assertEqual(old['properties'],before)

    def test_corrupt_database_is_retained_instead_of_replaced(self):
        path=self.root/'bad.sqlite3';data=b'not a sqlite database';path.write_bytes(data)
        with self.assertRaises(RuntimeError):Database(self.root,path,migrate=False)
        self.assertEqual(path.read_bytes(),data)

    def test_abandoned_output_install_is_restored_before_another_writer(self):
        d=self.create();revision=self.fast_save(d)['revision'];db=database(self.root)
        target=self.root/'review-map/data.js';before=target.read_bytes()
        directory=self.root/'data/.import-recovery/outputs-crash'
        backup=directory/'backup/review-map/data.js';backup.parent.mkdir(parents=True);backup.write_bytes(before)
        target.write_text('incomplete export')
        recovery={'recovery':{'directory':str(directory.relative_to(self.root)),'files':[{'path':'review-map/data.js','existed':True}]}}
        with db.transaction() as con:
            con.execute("UPDATE output_jobs SET status='running',owner_pid=99999999,result=? WHERE revision=?",(json.dumps(recovery),revision))
        core=versions.read(versions.revision_dir(revision)/'core.geojson')
        versions.save_revision(core,'Next writer must recover exports first')
        self.assertEqual(target.read_bytes(),before)
        self.assertEqual(output_jobs.status()['status'],'pending')
        self.assertEqual(versions.current()['revision'],revision)

    def test_nested_transaction_failure_cannot_commit_a_partial_note_batch(self):
        db=database(self.root);self.note('Original')
        with db.transaction() as con:
            try:
                update_notes({'entries':[
                    {'feature_id':'place','version':0,'value':{'category':'points','disposition':'keep','note':'Rollback nested'}},
                    {'feature_id':'main','version':0,'value':{'category':'existing','disposition':'keep','note':'Conflict'}}]})
            except NoteConflict:pass
            db.put_meta('outer_transaction_completed',True,con)
        self.assertNotIn('place',db.notes())
        self.assertTrue(db.get_meta('outer_transaction_completed'))

    def test_offline_restore_keeps_replaced_database_and_later_archives(self):
        db=database(self.root);self.note('Before backup')
        backup=db.backup(self.root/'application-backup.sqlite3')
        self.note('After backup',version=1)
        later=self.fast_save(self.create())['revision']
        restored=restore_database(self.root,backup)
        self.assertEqual(versions.current()['revision'],self.base)
        self.assertEqual(database(self.root).notes()['main']['note'],'Before backup')
        self.assertTrue(versions.revision_dir(later).exists())
        with sqlite3.connect(Path(restored['previous_database_retained'])/Path(sample_pack.CONFIG.paths.database).name) as con:
            self.assertEqual(json.loads(con.execute('SELECT payload FROM notes').fetchone()[0])['note'],'After backup')

    def test_restore_refuses_an_active_service_lease(self):
        import fcntl
        db=database(self.root);backup=db.backup(self.root/'application-backup.sqlite3')
        with (db.path.parent/'.servers.lock').open('a') as lease:
            fcntl.flock(lease,fcntl.LOCK_SH)
            with self.assertRaisesRegex(RuntimeError,'Stop all local map previews'):
                restore_database(self.root,backup)
        self.assertEqual(versions.current()['revision'],self.base)

if __name__=='__main__':unittest.main()
