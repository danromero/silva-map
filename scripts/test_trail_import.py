"""Import behavior and failure recovery. All geographic writes are isolated."""
from pathlib import Path
import base64
import copy
import gzip
import hashlib
import json
import shutil
import subprocess
import tempfile
import time
import unittest
from unittest.mock import patch
from shapely.geometry import LineString, shape
from shapely.ops import transform
import sample_pack
from trail_fixtures import PROJECT, feature, gpx
import map_versions as versions
import smooth_trails
import off_trail
import trail_import as imports
import synced_hikes as hikes
import cloud_backup as backup
from trail_import import ImportConflict
import import_publication as publication
from app_database import database


class FakeHikes:
    """Cloudflare as the hike list and track files read it."""
    def __init__(self):
        self.rows, self.files = [], {}

    def add(self, uid, owner, sections):
        track = gzip.compress(json.dumps({'format': 1, 'segments': [[{'coordinate': {'latitude': lat, 'longitude': lon}, 'timestamp': 1762500000 + i * 5, 'accuracy': 5}
                                                                     for i, (lon, lat) in enumerate(section)] for section in sections]}).encode())
        digest = hashlib.sha256(track).hexdigest()
        self.rows.append({'id': uid, 'owner': owner, 'name': f'Hike {uid}', 'activity': 'hike', 'distance_m': 400.0, 'track_hash': digest})
        self.files[backup.file_key(owner, digest)] = track

    def batch(self, statements):
        return [self.rows]

    def read(self, key):
        return self.files[key]


class ImportTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup);self.root=Path(self.temp.name)
        for name in ('data','scripts','sources/focused','review-map','reports'):(self.root/name).mkdir(parents=True,exist_ok=True)
        (self.root/'scripts/smooth_trails.py').write_text('test algorithm')
        (self.root/'sources/focused/test.kml').write_text('retained source')
        for module in (versions,smooth_trails):
            p=patch.object(module,'ROOT',self.root);p.start();self.addCleanup(p.stop)
        self.main=feature('main',[[-92.13,36.78],[-92.129,36.78]])
        self.place={'type':'Feature','id':'place','properties':{'name':'Owner place','source_id':'place','category':'points','disposition':'keep','label_position_coordinates':[-92.1298,36.7803],'label_pinned':True,'label_anchor_coordinates':[-92.1297,36.7802],'label_center_coordinates':[-92.1297,36.7802],'marker_style':'diamond','render_on_map':False},'geometry':{'type':'Point','coordinates':[-92.1297,36.7802]}}
        self.raw=imports.fc([self.main,self.place]);versions.write(self.root/sample_pack.SEED,self.raw)
        versions.write(self.root/'data/hydro-reference.geojson',imports.fc([]))
        self.base=versions.save_revision(self.raw,'Baseline');versions.publish(self.base,'Reviewed')
        self.coords=[[-92.1295,36.78004],[-92.1295,36.7802],[-92.1293,36.7804]]

    def create(self, data=None):
        data=data or gpx(self.coords)
        return imports.create_draft({'filename':'onx.gpx','data':base64.b64encode(data).decode(),'base_revision':versions.current()['revision']})

    def hike(self,api,uid):
        return hikes.create_hike_draft({'id':uid,'base_revision':versions.current()['revision']},api)

    def hike_cloud(self):
        p=patch.object(hikes,'OWNER',hikes.owner_key('dan@example.com'));p.start();self.addCleanup(p.stop)
        return FakeHikes()

    path=[[-92.1295,36.78+i*.00005] for i in range(60)]

    def test_a_synced_hike_becomes_a_review_and_stops_being_offered(self):
        api=self.hike_cloud();api.add('mine','dan@example.com',[self.path]);api.add('hers','robin@example.com',[self.path])
        listed=hikes.list_hikes(api)
        self.assertEqual([h['id'] for h in listed],['mine'])
        self.assertNotIn('owner',listed[0])
        d=self.hike(api,'mine')
        self.assertEqual(len(d['parts']),1);self.assertEqual(d['filename'],'Hike mine.gpx')
        self.assertEqual(hikes.list_hikes(api),[],'A hike under review is under Resume instead')
        self.edit(d,'discard')
        self.assertEqual([h['id'] for h in hikes.list_hikes(api)],['mine'],'A discarded review offers the hike again')

    def test_someone_elses_hike_cannot_be_reviewed(self):
        api=self.hike_cloud();api.add('hers','robin@example.com',[self.path])
        with self.assertRaisesRegex(ValueError,'no longer available'):self.hike(api,'hers')

    def test_a_stretch_skipped_on_one_hike_stays_skipped_on_the_next(self):
        api=self.hike_cloud();api.add('first','dan@example.com',[self.path])
        d=self.hike(api,'first');self.edit(d,'decide',feature_id=d['parts'][0]['id'],decision='skip')
        api.add('second','dan@example.com',[[[lon+.00005,lat] for lon,lat in self.path]])
        with self.assertRaisesRegex(ValueError,'Nothing new on this hike'):self.hike(api,'second')
        self.assertEqual(hikes.list_hikes(api),[],'A hike with nothing new stops being offered')
        api.add('third','dan@example.com',[[[-92.1285,36.78+i*.00005] for i in range(60)]])
        self.assertEqual(len(self.hike(api,'third')['parts']),1,'A stretch somewhere else still gets a card')

    def test_an_uploaded_file_still_gets_every_card(self):
        api=self.hike_cloud();api.add('first','dan@example.com',[self.path])
        d=self.hike(api,'first');self.edit(d,'decide',feature_id=d['parts'][0]['id'],decision='skip')
        data=gpx(self.path)
        self.assertEqual(len(self.create(data)['parts']),1,'Skips are remembered for synced hikes only')

    def edit(self,d,action,**extra):
        return imports.edit_draft({'id':d['id'],'version':d['version'],'action':action,**extra})

    def simple_builder(self,stage,revision,reason):
        pointer={'revision':revision,'manifest_sha256':versions.digest(versions.revision_dir(revision)/'manifest.json'),'reason':reason,'published_at':'test'}
        versions.write(stage/'data/map-current.json',pointer)
        # Like the real build's publish in the stage, which records the selection that rollback and publish's stale check read.
        history=self.root/'data/map-publications.json'
        versions.write(stage/'data/map-publications.json',(versions.read(history) if history.exists() else [])+[{**pointer,'previous_revision':versions.current()['revision']}])
        (stage/'review-map').mkdir();(stage/'review-map/data.js').write_text(revision)
        return ['data/map-current.json','data/map-publications.json','review-map/data.js']

    def ready(self,d,decision='cleared'):
        for part in d['parts']:
            if not part['duplicate']:d=self.edit(d,'decide',feature_id=part['id'],decision=decision)
        return d

    def publish(self,d,builder=None):
        return publication.publish_draft({'id':d['id'],'version':d['version'],'review_hash':d['review_hash']},builder or self.simple_builder,illustration=False)

    def core(self,revision=None):
        return {f['id']:f for f in versions.read(versions.revision_dir(revision or versions.current()['revision'])/'core.geojson')['features']}

    def test_preview_isolated_and_a_new_trail_leaves_the_old_one_whole(self):
        d=self.create()
        self.assertEqual(versions.current()['revision'],self.base)
        self.assertTrue(d['proposals'][0]['chosen'])
        _,core,_=imports.build_geometry(imports.load_draft(d['id']))
        by_id={f['id']:f for f in core['features']}
        self.assertEqual(by_id['place'],self.place)
        junction=by_id[d['parts'][0]['id']]['geometry']['coordinates'][0]
        main=by_id['main']
        self.assertEqual(len(core['features']),3)
        self.assertEqual(main['properties'],self.main['properties'])
        self.assertIn(junction,main['geometry']['coordinates'])
        before,after=[transform(smooth_trails.to_m,shape(g)) for g in (self.main['geometry'],main['geometry'])]
        self.assertLess(after.hausdorff_distance(before),.01)
        self.assertEqual(database(self.root).source(imports.load_draft(d['id'])['source_sha256']),gpx(self.coords))

    def test_segments_metadata_invalid_xml_and_missing_ids(self):
        data=gpx(self.coords,segments=[self.coords,self.coords[::-1]],metadata='id=onx-123')
        parsed=imports.parse_file(data,'export.gpx')
        self.assertEqual(len(parsed['features']),2)
        self.assertTrue(all(f['properties']['recording_break'] for f in parsed['features']))
        self.assertEqual(parsed['features'][0]['properties']['onx_source_id'],'onx-123')
        self.assertEqual(parsed['features'][0]['properties']['samples'][0]['elevation'],'125')
        d=self.create(data)
        self.assertFalse(any(p['chosen'] for p in d['proposals']))
        self.assertEqual(len(d['parts']),1,'an exact repeat is not a second card')
        for bad in (b'<bad>',b'<!DOCTYPE a [<!ENTITY x SYSTEM "file:///etc/passwd">]><gpx/>',gpx([[float('nan'),36.78],[-92.13,36.78]]),b'<gpx><wpt lat="36.78" lon="-92.13"/></gpx>'):
            with self.assertRaises(ValueError):imports.parse_file(bad,'bad.gpx')
        self.assertIsNone(imports.parse_file(gpx(self.coords),'no-id.gpx')['features'][0]['properties']['onx_source_id'])

    def test_nothing_new_and_parallel_ambiguous_candidates(self):
        with self.assertRaisesRegex(ValueError,'Nothing new'):self.create(gpx(self.main['geometry']['coordinates'][::-1]))
        # Running along a trail a few metres off is that trail, not a new one.
        with self.assertRaisesRegex(ValueError,'Nothing new'):self.create(gpx([[-92.1299,36.78004],[-92.1296,36.78004]]))
        raw=copy.deepcopy(self.raw);raw['features'].append(feature('parallel',[[-92.13,36.78008],[-92.129,36.78008]]))
        rev=versions.save_revision(raw,'Parallel',raw);versions.publish(rev,'Reviewed')
        d=self.create()
        self.assertTrue(d['proposals'][0]['ambiguous']);self.assertIsNone(d['proposals'][0]['chosen'])

    def test_answers_name_joins_and_trim_back_out(self):
        d=self.create();uid=d['parts'][0]['id'];length=d['parts'][0]['length_m']
        d=self.edit(d,'connection',proposal_id=d['proposals'][0]['id'],target_id='none')
        self.assertFalse(d['proposals'][0]['chosen'])
        d=self.edit(d,'connection',proposal_id=d['proposals'][0]['id'],target_id='main')
        self.assertTrue(d['proposals'][0]['chosen'])
        d=self.edit(d,'rename',feature_id=uid,name='New spur')
        self.assertEqual(d['parts'][0]['name'],'New spur')
        d=self.edit(d,'trim',feature_id=uid,endpoint=0,coordinate=self.coords[1])
        self.assertLess(d['parts'][0]['length_m'],length/1.2)
        self.assertEqual(len(d['parts'][0]['full']),3,'the whole card stays available')
        d=self.edit(d,'trim',feature_id=uid,endpoint=0,coordinate=self.coords[0])
        self.assertAlmostEqual(d['parts'][0]['length_m'],length,delta=5)
        with self.assertRaisesRegex(ValueError,'at least 5 m'):self.edit(d,'trim',feature_id=uid,endpoint=-1,coordinate=self.coords[0])
        with self.assertRaises(ValueError):self.edit(d,'decide',feature_id=uid,decision='maybe')
        self.assertEqual(d['undecided'],1);self.assertFalse(d['core']['features'])
        d=self.edit(d,'decide',feature_id=uid,decision='potential',name='Bushwhack')
        self.assertEqual(d['undecided'],0);self.assertEqual(d['core']['features'][0]['properties']['name'],'Bushwhack')

    def test_stale_payload_version_hash_undecided_and_draft_recovery(self):
        d=self.create();restored=imports.preview(imports.load_draft(d['id']))
        self.assertEqual(restored['review_hash'],d['review_hash']);self.assertTrue(imports.list_drafts())
        with self.assertRaises(ImportConflict):imports.edit_draft({'id':d['id'],'version':0,'action':'rename'})
        with self.assertRaisesRegex(ValueError,'every stretch'):self.publish(d)
        d=self.ready(d)
        with self.assertRaises(ImportConflict):publication.publish_draft({'id':d['id'],'version':d['version'],'review_hash':'wrong'},self.simple_builder,False)
        rev=versions.save_revision(self.raw,'Another tab');versions.publish(rev,'Reviewed')
        with self.assertRaises(ImportConflict):self.publish(d)
        d=self.edit(d,'rebase');self.assertFalse(d['stale']);self.assertEqual(d['parts'][0]['decision'],'cleared')
        far=self.create(gpx([[-92.43,36.88],[-92.429,36.88]]));self.assertTrue(far['parts'][0]['outside'])
        self.assertNotEqual(self.publish(self.ready(far))['revision'],rev)

    def test_cleared_potential_and_skip_mean_what_they_say(self):
        other=[[-92.1285,36.78004],[-92.1285,36.7802],[-92.1283,36.7804]];third=[[-92.1292,36.78004],[-92.1292,36.7803]]
        data=b''.join([gpx(self.coords,'Cut').split(b'</gpx>')[0],gpx(other,'Bushwhack').split(b'>',1)[1].split(b'</gpx>')[0],gpx(third,'Deer path').split(b'>',1)[1]])
        d=self.create(data);self.assertEqual([p['name'] for p in d['parts']],['Cut','Bushwhack','Deer path'])
        for part,answer in zip(d['parts'],('cleared','potential','skip')):d=self.edit(d,'decide',feature_id=part['id'],decision=answer)
        self.assertEqual(len(d['core']['features']),2)
        result=self.publish(d);core=self.core(result['revision'])
        self.assertEqual(result['affected_route_segments'],[])
        cut=next(f for f in core.values() if f['properties']['name']=='Cut')['properties']
        self.assertEqual((cut['category'],cut['feature_type'],cut['vehicle_access']),('existing','trail','drivable (owner reported)'))
        self.assertEqual(cut['surface_status'],'Existing cleared/graded trail (owner reported)')
        self.assertIn('distance_label_text',cut)
        bushwhack=next(f for f in core.values() if f['properties']['name']=='Bushwhack')
        self.assertEqual((bushwhack['properties']['category'],bushwhack['properties']['feature_type'],bushwhack['properties']['vehicle_access']),('potential','potential','no'))
        self.assertNotIn('distance_label_text',bushwhack['properties'])
        self.assertFalse(any(f['properties']['name']=='Deer path' for f in core.values()))
        display={f['id']:f for f in versions.read(versions.revision_dir(result['revision'])/'display.geojson')['features']}
        self.assertEqual(display[bushwhack['id']]['properties']['category'],'potential')
        self.assertEqual(display[bushwhack['id']]['properties']['smoothing_max_shift_m']>=0,True,'potential lines are smoothed like trails')

    def test_a_potential_trail_can_be_marked_cleared_and_undone(self):
        d=self.ready(self.create(),'potential');published=self.publish(d)
        uid=d['parts'][0]['id']
        with self.assertRaises(ImportConflict):publication.mark_cleared({'base_revision':self.base,'feature_id':uid})
        with self.assertRaisesRegex(ValueError,'potential'):publication.mark_cleared({'base_revision':published['revision'],'feature_id':'main'})
        result=publication.mark_cleared({'base_revision':published['revision'],'feature_id':uid})
        p=self.core(result['revision'])[uid]['properties']
        self.assertEqual((p['category'],p['feature_type']),('existing','trail'));self.assertIn('segment_length_m',p)
        latest=publication.last_import();self.assertEqual(latest['kind'],'status');self.assertTrue(latest['can_undo'])
        publication.undo_import({'job_id':latest['id'],'base_revision':result['revision']},background=True)
        self.assertEqual(versions.current()['revision'],published['revision'])

    def test_a_neighbor_parcel_can_be_named_and_undone(self):
        parcel=lambda uid,role:{'type':'Feature','id':uid,'properties':{'name':uid,'source_id':uid,'category':'boundary','disposition':'keep','parcel_role':role,
                                'parcel_id':uid[-3:],'owner_of_record':'GREEN GATE TRUST' if role=='neighbor' else None,'neighbor_name':'Green Gate Trust' if role=='neighbor' else None},
                                'geometry':{'type':'Polygon','coordinates':[[[-92.14,36.77],[-92.135,36.77],[-92.135,36.775],[-92.14,36.77]]]}}
        raw=copy.deepcopy(self.raw);raw['features']+=[parcel('parcel-fairview-01-022-01','neighbor'),parcel('parcel-ours','owner')]
        rev=versions.save_revision(raw,'Parcels',raw);versions.publish(rev,'Reviewed')
        name=lambda uid,text,base=None:publication.name_parcel({'base_revision':base or versions.current()['revision'],'feature_id':uid,'name':text})
        with self.assertRaises(ImportConflict):name('parcel-fairview-01-022-01','Tansley',base=self.base)
        with self.assertRaisesRegex(ValueError,'neighbor'):name('parcel-ours','Owner')
        with self.assertRaisesRegex(ValueError,'neighbor'):name('main','Tansley')
        with self.assertRaisesRegex(ValueError,'60'):name('parcel-fairview-01-022-01','x'*61)
        self.assertEqual(versions.current()['revision'],rev,'A refused name changes nothing')
        result=name('parcel-fairview-01-022-01','  Tansley   family ')
        p=self.core(result['revision'])['parcel-fairview-01-022-01']['properties']
        self.assertEqual((p['neighbor_name'],p['neighbor_name_basis'],p['owner_of_record']),('Tansley family','edited on the map','GREEN GATE TRUST'))
        self.assertEqual(self.core(result['revision'])['main'],self.core(rev)['main'],'Nothing else changes')
        # An empty name shows none.
        cleared=name('parcel-fairview-01-022-01','')
        self.assertEqual(self.core(cleared['revision'])['parcel-fairview-01-022-01']['properties']['neighbor_name'],'')
        latest=publication.last_import();self.assertEqual(latest['kind'],'parcel_name');self.assertTrue(latest['can_undo'])
        publication.undo_import({'job_id':latest['id'],'base_revision':cleared['revision']},background=True)
        self.assertEqual(versions.current()['revision'],result['revision'])

    def test_combining_trails_that_meet_end_to_end(self):
        raw=copy.deepcopy(self.raw)
        middle=feature('middle',[[-92.129,36.78],[-92.128,36.78]]);last=feature('last',[[-92.127,36.78],[-92.128,36.78]]);apart=feature('apart',[[-92.12,36.79],[-92.119,36.79]])
        branch=feature('branch',[[-92.128,36.78],[-92.128,36.781]])
        raw['features']+= [middle,last,apart,branch]
        rev=versions.save_revision(raw,'Chain',raw);versions.publish(rev,'Reviewed')
        combine=lambda *ids,base=None:publication.combine_trails({'base_revision':base or versions.current()['revision'],'feature_ids':list(ids)})
        with self.assertRaisesRegex(ValueError,'end to end'):combine('main','apart')
        with self.assertRaisesRegex(ValueError,'end to end'):combine('main','middle','last','branch')
        with self.assertRaisesRegex(ValueError,'at least two'):combine('main')
        with self.assertRaises(ImportConflict):combine('main','middle',base=self.base)
        self.assertEqual(versions.current()['revision'],rev)
        # Given out of order and with one piece reversed, the line still runs end to end without moving a vertex.
        result=combine('last','main','middle');core=self.core(result['revision'])
        survivors=[uid for uid in ('main','middle','last') if uid in core];self.assertEqual(len(survivors),1)
        kept=core[survivors[0]]
        self.assertEqual(sorted(kept['geometry']['coordinates']),sorted([[-92.13,36.78],[-92.129,36.78],[-92.128,36.78],[-92.127,36.78]]))
        self.assertEqual(set(kept['properties']['merged_old_names']),{'main','middle','last'}-set(survivors))
        self.assertEqual(kept['properties']['source_ids'],['last','main','middle'])
        self.assertEqual(core['place'],self.place)
        latest=publication.last_import();self.assertEqual(latest['kind'],'combine')
        publication.undo_import({'job_id':latest['id'],'base_revision':result['revision']},background=True)
        self.assertEqual(versions.current()['revision'],rev)

    def test_ends_that_differ_only_in_the_last_digits_combine(self):
        # A shared end one step of a double apart: equal to the eye, not to the last digit.
        near,other=[-92.142418,36.754301],[-92.142418,36.754301000000005]
        west,east=feature('west',[[-92.142,36.75],near]),feature('east',[[-92.141,36.751],other])
        far=feature('far',[[-92.142,36.75],[-92.1425,36.7500001]])
        self.assertEqual([f['id'] for f in publication.chain([west,east])],['west','east'])
        core={'type':'FeatureCollection','features':copy.deepcopy([west,east,far])}
        names,removed=publication._combine(core,['east','west'])
        kept=next(f for f in core['features'] if f['id'] not in removed and f['id']!='far')
        line=kept['geometry']['coordinates'];self.assertEqual(len(line),3,'the shared end appears once')
        self.assertEqual([part['reversed'] for part in kept['properties']['parts']],[False,True],'the parts read the right way along the line')
        # A millimeter apart is still apart.
        apart=feature('apart',[[near[0],near[1]+1e-8],[-92.1405,36.752]])
        with self.assertRaisesRegex(ValueError,'end to end'):publication.chain([west,apart])

    def chain_of_three(self):
        """West to east, with `east` drawn backward and a side trail ending on the junction. `middle` carries an owner's label."""
        raw=copy.deepcopy(self.raw)
        middle=feature('middle',[[-92.129,36.78],[-92.1285,36.7802],[-92.128,36.78]]);east=feature('east',[[-92.127,36.78],[-92.1275,36.7801],[-92.128,36.78]])
        middle['properties'].update(label_position_coordinates=[-92.1285,36.7809],label_pinned=True,label_anchor_coordinates=[-92.1285,36.7802],label_center_coordinates=[-92.1285,36.7804],marker_style='diamond',render_on_map=True)
        east['properties'].update(show_label=False,previous_name='Old east')
        raw['features']+=[middle,east,feature('side',[[-92.128,36.78],[-92.128,36.781]])]
        rev=versions.save_revision(raw,'Chain',raw);versions.publish(rev,'Reviewed')
        return rev

    def combine(self,*ids,**extra):
        return publication.combine_trails({'base_revision':versions.current()['revision'],'feature_ids':list(ids),**extra})

    def test_a_combined_trail_remembers_its_parts_in_order(self):
        rev=self.chain_of_three();before=self.core(rev)
        result=self.combine('east','main','middle');kept=self.core(result['revision'])
        self.assertNotIn('main',kept);self.assertNotIn('east',kept)
        self.assertEqual(kept['side'],before['side'],'a trail ending on the junction is untouched')
        line=kept['middle']['geometry']['coordinates']
        self.assertEqual(line,[[-92.127,36.78],[-92.1275,36.7801],[-92.128,36.78],[-92.1285,36.7802],[-92.129,36.78],[-92.13,36.78]])
        p=kept['middle']['properties'];parts=p['parts']
        self.assertEqual([part['id'] for part in parts],['east','middle','main'])
        self.assertEqual([part['name'] for part in parts],['east','middle','main'])
        self.assertEqual([part['end'] for part in parts],[[-92.128,36.78],[-92.129,36.78],[-92.13,36.78]],'breaks are coordinates')
        self.assertEqual(parts[0]['start'],[-92.127,36.78])
        self.assertEqual([part['reversed'] for part in parts],[False,True,True])
        self.assertEqual(parts[1]['properties'],before['middle']['properties'],'the label data is what it was')
        self.assertEqual(parts[0]['properties'],before['east']['properties'])
        self.assertEqual(p['label_position_coordinates'],[-92.1285,36.7809],'a pinned piece keeps its owner label')
        self.assertTrue(p['label_pinned']);self.assertEqual(p['marker_style'],'diamond');self.assertIs(p['render_on_map'],True)
        self.assertEqual(p['source_ids'],['east','main','middle'])
        self.assertNotIn('parts',parts[1]['properties'],'parts never nest')
        self.assertEqual(kept['place'],self.place)

    def test_combining_a_combined_trail_keeps_one_flat_list(self):
        self.chain_of_three();first=self.combine('main','middle')
        kept=self.core(first['revision'])['middle']['properties']
        self.assertEqual([part['id'] for part in kept['parts']],['main','middle'])
        again=self.combine('east','middle');core=self.core(again['revision'])
        parts=core['middle']['properties']['parts']
        self.assertEqual([part['id'] for part in parts],['east','middle','main'],'the earlier combine runs backward on the new line, so its parts flip')
        self.assertEqual([part['end'] for part in parts],[[-92.128,36.78],[-92.129,36.78],[-92.13,36.78]])
        self.assertEqual([part['reversed'] for part in parts],[False,True,True])
        self.assertTrue(all('parts' not in part['properties'] for part in parts))

    def test_several_earlier_combines_flatten_in_order(self):
        raw=copy.deepcopy(self.raw);raw['features']+=[feature('b',[[-92.129,36.78],[-92.1275,36.78]]),feature('c',[[-92.1275,36.78],[-92.127,36.78]]),feature('z',[[-92.1255,36.78],[-92.127,36.78]])]
        rev=versions.save_revision(raw,'Line',raw);versions.publish(rev,'Reviewed')
        self.combine('b','c');self.combine('main','b')
        result=self.combine('z','b');kept=self.core(result['revision'])['b']
        line,parts=kept['geometry']['coordinates'],kept['properties']['parts']
        self.assertEqual([part['id'] for part in parts],['z','c','b','main'])
        self.assertEqual(parts[-1]['end'],line[-1]);self.assertEqual(parts[0]['start'],line[0])

    def test_a_name_can_be_given_and_is_checked_like_a_rename(self):
        self.chain_of_three()
        for bad in ('','   ','x'*101,7):
            with self.assertRaisesRegex(ValueError,'1–100'):self.combine('main','middle',name=bad)
        result=self.combine('main','middle',name=' The Long Way ');p=self.core(result['revision'])['middle']['properties']
        self.assertEqual(p['name'],'The Long Way')
        self.assertEqual(set(p['merged_old_names']),{'main','middle'},'the old names stay findable')
        self.assertEqual(result['summary'][0],'The Long Way')

    def split(self,uid):
        return publication.split_trail({'base_revision':versions.current()['revision'],'feature_id':uid})

    def test_combine_then_break_gives_back_exactly_what_was_there(self):
        rev=self.chain_of_three();before=self.core(rev)
        combined=self.combine('east','main','middle')
        result=self.split('middle');after=self.core(result['revision'])
        self.assertEqual(set(after),set(before))
        for uid,f in before.items():self.assertEqual(after[uid],f,uid)
        self.assertEqual(after['middle']['geometry']['coordinates'][-1],after['east']['geometry']['coordinates'][-1],'the shared junction vertex is back on both')
        self.assertEqual(after['middle']['properties']['label_position_coordinates'],[-92.1285,36.7809])
        self.assertEqual(result['previous_revision'],combined['revision'])
        latest=publication.last_import();self.assertEqual(latest['kind'],'split');self.assertTrue(latest['can_undo'])
        publication.undo_import({'job_id':latest['id'],'base_revision':result['revision']},background=True)
        self.assertEqual(versions.current()['revision'],combined['revision'],'undo returns to the combined trail')

    def test_breaking_a_trail_combined_twice_restores_every_original_piece(self):
        rev=self.chain_of_three();before=self.core(rev)
        self.combine('main','middle');self.combine('east','middle')
        after=self.core(self.split('middle')['revision'])
        for uid,f in before.items():self.assertEqual(after[uid],f,uid)

    def test_a_vertex_added_later_keeps_the_break_and_the_new_vertex(self):
        rev=self.chain_of_three();before=self.core(rev)
        combined=self.combine('main','middle','east')
        core=versions.read(versions.revision_dir(combined['revision'])/'core.geojson')
        kept=next(f for f in core['features'] if f['id']=='middle')
        kept['geometry']['coordinates'].insert(1,[-92.1295,36.78])
        edited=versions.save_revision(core,'A trail joined here');versions.publish(edited,'Reviewed')
        after=self.core(self.split('middle')['revision'])
        self.assertEqual(after['main']['geometry']['coordinates'],[[-92.13,36.78],[-92.1295,36.78],[-92.129,36.78]])
        self.assertEqual(after['middle']['geometry'],before['middle']['geometry'])
        self.assertEqual(after['east'],before['east'],'pieces the vertex missed are exactly as they were')
        self.assertIn('segment_length_m',after['main']['properties'],'the changed piece is measured again')

    def test_a_break_that_cannot_be_found_refuses_and_changes_nothing(self):
        self.chain_of_three();combined=self.combine('main','middle','east')
        core=versions.read(versions.revision_dir(combined['revision'])/'core.geojson')
        kept=next(f for f in core['features'] if f['id']=='middle')
        kept['geometry']['coordinates'][1]=[-92.1291,36.7801]
        edited=versions.save_revision(core,'Hand edit');versions.publish(edited,'Reviewed')
        count=len(list((self.root/'data/map-versions').glob('v*')))
        with self.assertRaisesRegex(ValueError,"parts can't be found"):self.split('middle')
        self.assertEqual(versions.current()['revision'],edited)
        self.assertEqual(len(list((self.root/'data/map-versions').glob('v*'))),count)

    def test_a_shortened_line_refuses_too(self):
        self.chain_of_three();combined=self.combine('main','middle','east')
        core=versions.read(versions.revision_dir(combined['revision'])/'core.geojson')
        next(f for f in core['features'] if f['id']=='middle')['geometry']['coordinates'].pop(0)
        edited=versions.save_revision(core,'Trimmed');versions.publish(edited,'Reviewed')
        with self.assertRaisesRegex(ValueError,"parts can't be found"):self.split('middle')

    def test_a_trail_merged_before_parts_existed_says_so(self):
        raw=copy.deepcopy(self.raw);old=feature('old',[[-92.12,36.78],[-92.119,36.78]]);old['properties'].update(merged_from_ids=['gone'],merged_old_names=['Gone']);raw['features'].append(old)
        rev=versions.save_revision(raw,'Legacy',raw);versions.publish(rev,'Reviewed')
        with self.assertRaisesRegex(ValueError,'before parts were remembered'):self.split('old')
        with self.assertRaisesRegex(ValueError,'not a combined trail'):self.split('main')
        with self.assertRaisesRegex(ValueError,'on the current map'):self.split('place')
        with self.assertRaisesRegex(ValueError,'on the current map'):self.split('missing')
        with self.assertRaises(ImportConflict):publication.split_trail({'base_revision':self.base,'feature_id':'main'})
        self.assertEqual(versions.current()['revision'],rev)

    def test_a_part_whose_id_was_reused_refuses(self):
        self.chain_of_three();combined=self.combine('main','middle','east')
        core=versions.read(versions.revision_dir(combined['revision'])/'core.geojson')
        core['features'].append(feature('main',[[-92.12,36.78],[-92.119,36.78]]))
        edited=versions.save_revision(core,'New trail took the ID');versions.publish(edited,'Reviewed')
        with self.assertRaisesRegex(ValueError,'same ID'):self.split('middle')

    def test_a_loop_and_a_line_that_touches_itself_still_break_in_the_right_place(self):
        # Three pieces forming a closed loop, and a piece that passes back through its own far end.
        raw=copy.deepcopy(self.raw)
        loop=[feature('l1',[[-92.12,36.78],[-92.119,36.78]]),feature('l2',[[-92.119,36.78],[-92.119,36.781]]),feature('l3',[[-92.119,36.781],[-92.12,36.78]])]
        hook=[feature('h1',[[-92.11,36.78],[-92.109,36.78],[-92.109,36.781],[-92.11,36.781],[-92.109,36.78]]),feature('h2',[[-92.109,36.78],[-92.108,36.78]])]
        raw['features']+=loop+hook
        rev=versions.save_revision(raw,'Shapes',raw);versions.publish(rev,'Reviewed');before=self.core(rev)
        self.combine('l1','l2','l3');kept=next(f for f in self.core().values() if f['properties'].get('parts'))
        self.assertEqual(kept['geometry']['coordinates'][0],kept['geometry']['coordinates'][-1])
        after=self.core(self.split(kept['id'])['revision'])
        for uid in ('l1','l2','l3'):self.assertEqual(after[uid],before[uid])
        self.combine('h1','h2');kept=next(f for f in self.core().values() if f['properties'].get('parts'))
        self.assertEqual(kept['properties']['parts'][0]['end_repeat'],1,'the break is the second pass over that point')
        after=self.core(self.split(kept['id'])['revision'])
        for uid in ('h1','h2'):self.assertEqual(after[uid],before[uid])

    def test_every_combined_trail_breaks_in_one_revision(self):
        raw=copy.deepcopy(self.raw);raw['features']+=[feature('b',[[-92.129,36.78],[-92.128,36.78]]),feature('p',[[-92.12,36.78],[-92.119,36.78]]),feature('q',[[-92.119,36.78],[-92.1175,36.78]])]
        rev=versions.save_revision(raw,'Two pairs',raw);versions.publish(rev,'Reviewed');before=self.core(rev)
        self.combine('main','b');combined=self.combine('p','q')
        body={'base_revision':combined['revision']}
        result=publication.split_all_trails(body);after=self.core(result['revision'])
        for uid,f in before.items():self.assertEqual(after[uid],f,uid)
        self.assertEqual(publication.last_import()['kind'],'split')
        with self.assertRaisesRegex(ValueError,'No trail'):publication.split_all_trails({'base_revision':result['revision']})

    def test_one_broken_trail_stops_a_break_all(self):
        raw=copy.deepcopy(self.raw);raw['features']+=[feature('b',[[-92.129,36.78],[-92.128,36.78]]),feature('p',[[-92.12,36.78],[-92.119,36.78]]),feature('q',[[-92.119,36.78],[-92.1175,36.78]])]
        rev=versions.save_revision(raw,'Two pairs',raw);versions.publish(rev,'Reviewed')
        self.combine('main','b');combined=self.combine('p','q')
        core=versions.read(versions.revision_dir(combined['revision'])/'core.geojson')
        next(f for f in core['features'] if f['id']=='q')['geometry']['coordinates'].pop(0)
        edited=versions.save_revision(core,'Trimmed');versions.publish(edited,'Reviewed')
        with self.assertRaisesRegex(ValueError,"parts can't be found"):publication.split_all_trails({'base_revision':edited})
        self.assertEqual(versions.current()['revision'],edited)

    def cut(self,uid,cuts,**extra):
        return publication.cut_trail({'base_revision':versions.current()['revision'],'feature_id':uid,'cuts':cuts,**extra})

    def test_a_trail_splits_where_a_point_is_put_and_the_longer_piece_keeps_its_name(self):
        before=self.core(self.base)
        result=self.cut('main',[[-92.1297,36.78001]]);core=self.core(result['revision'])
        new=[uid for uid in core if uid.startswith('split-')];self.assertEqual(len(new),1)
        kept,piece=core['main'],core[new[0]]
        self.assertEqual(kept['geometry']['coordinates'][-1],[-92.129,36.78],'the longer, east piece keeps the ID')
        self.assertEqual(piece['geometry']['coordinates'][0],[-92.13,36.78])
        self.assertEqual(piece['geometry']['coordinates'][-1],kept['geometry']['coordinates'][0],'the pieces meet exactly')
        self.assertAlmostEqual(piece['geometry']['coordinates'][-1][1],36.78,7);self.assertAlmostEqual(piece['geometry']['coordinates'][-1][0],-92.1297,6)
        self.assertEqual((kept['properties']['name'],piece['properties']['name']),('main','main 2'))
        self.assertEqual((piece['properties']['split_from_id'],piece['properties']['split_from_name']),('main','main'))
        self.assertEqual(piece['properties']['source_id'],'main','its source still says where the line came from')
        self.assertLess(piece['properties']['segment_length_m'],kept['properties']['segment_length_m'])
        whole=before['main']['properties']['segment_length_m'] if 'segment_length_m' in before['main']['properties'] else None
        self.assertAlmostEqual(piece['properties']['segment_length_m']+kept['properties']['segment_length_m'],whole or 89.2,0)
        self.assertEqual(core['place'],self.place,'owner labels elsewhere are untouched')
        self.assertEqual(result['summary'],['main','main 2'])
        latest=publication.last_import();self.assertEqual(latest['kind'],'cut');self.assertTrue(latest['can_undo'])
        publication.undo_import({'job_id':latest['id'],'base_revision':result['revision']},background=True)
        self.assertEqual(versions.current()['revision'],self.base)

    def junctions(self):
        """A line west to east with one side trail ending on a vertex and another ending part way along a segment."""
        raw=copy.deepcopy(self.raw)
        long=feature('long',[[-92.13,36.781],[-92.129,36.781],[-92.127,36.781]])
        raw['features']+=[long,feature('side',[[-92.129,36.781],[-92.129,36.782]]),feature('spur',[[-92.128,36.782],[-92.128,36.781]])]
        rev=versions.save_revision(raw,'Junctions',raw);versions.publish(rev,'Reviewed')
        return rev

    def test_a_point_near_where_a_trail_meets_goes_exactly_there(self):
        self.junctions()
        core=self.core(self.cut('long',[[-92.12903,36.78102],[-92.12803,36.78098]])['revision'])
        lines=sorted((f['geometry']['coordinates'] for uid,f in core.items() if uid=='long' or uid.startswith('split-')),key=lambda c:c[0][0])
        self.assertEqual([line[0] for line in lines],[[-92.13,36.781],[-92.129,36.781],[-92.128,36.781]],'one lands on the vertex, one adds the spur end')
        self.assertEqual(lines[1],[[-92.129,36.781],[-92.128,36.781]])
        self.assertEqual(core['side']['geometry']['coordinates'][0],lines[1][0])
        self.assertEqual(core['spur']['geometry']['coordinates'][-1],lines[2][0])

    def test_the_kept_piece_and_names_can_be_chosen_and_a_moved_label_stays_where_it_is(self):
        rev=self.junctions();raw=versions.read(versions.revision_dir(rev)/'core.geojson')
        long=next(f for f in raw['features'] if f['id']=='long')
        long['properties'].update(label_pinned=True,label_position_coordinates=[-92.1275,36.7812],label_anchor_coordinates=[-92.1275,36.781])
        rev=versions.save_revision(raw,'Moved label');versions.publish(rev,'Reviewed')
        result=self.cut('long',[[-92.129,36.781],[-92.128,36.781]],keep=0,names=['long',' Middle bit ','East end'])
        core=self.core(result['revision'])
        by_name={f['properties']['name']:f for f in core.values()}
        self.assertEqual(by_name['long']['id'],'long');self.assertEqual(by_name['long']['geometry']['coordinates'][0],[-92.13,36.781])
        self.assertIn('Middle bit',by_name);east=by_name['East end']
        self.assertEqual(east['properties']['label_position_coordinates'],[-92.1275,36.7812],'the moved label goes with the piece under it')
        self.assertTrue(east['properties']['label_pinned'])
        for name in ('long','Middle bit'):self.assertNotIn('label_pinned',by_name[name]['properties'])
        self.assertEqual(result['summary'],['long','Middle bit','East end'])

    def test_a_split_that_cannot_be_made_refuses_and_changes_nothing(self):
        rev=self.junctions();count=len(list((self.root/'data/map-versions').glob('v*')))
        for cuts,extra,message in [([[-92.1285,36.7814]],{},'more than 15 m'),([[-92.12997,36.781]],{},'at least 5 m'),([[-92.1285,36.781],[-92.12848,36.781]],{},'at least 5 m'),
                                   ([],{},'where to split'),([[1,2,3]],{},'where to split'),([[-92.1285,36.781]],{'keep':2},'keeps the name'),([[-92.1285,36.781]],{'keep':True},'keeps the name'),
                                   ([[-92.1285,36.781]],{'names':['a']},'Give each piece'),([[-92.1285,36.781]],{'names':['a','a']},'its own name'),([[-92.1285,36.781]],{'names':['a','']},'1–100')]:
            with self.subTest(message=message,cuts=cuts):
                with self.assertRaisesRegex(ValueError,message):self.cut('long',cuts,**extra)
        with self.assertRaisesRegex(ValueError,'on the current map'):self.cut('place',[[-92.1297,36.7802]])
        with self.assertRaises(ImportConflict):publication.cut_trail({'base_revision':self.base,'feature_id':'long','cuts':[[-92.1285,36.781]]})
        self.assertEqual(versions.current()['revision'],rev)
        self.assertEqual(len(list((self.root/'data/map-versions').glob('v*'))),count)

    def test_a_combined_trail_forgets_its_parts_when_split(self):
        self.chain_of_three();combined=self.combine('main','middle')
        core=self.core(self.cut('middle',[[-92.1293,36.78001]])['revision'])
        pieces=[f for uid,f in core.items() if uid=='middle' or uid.startswith('split-')]
        self.assertEqual(len(pieces),2)
        for f in pieces:self.assertNotIn('parts',f['properties'])
        latest=publication.last_import()
        publication.undo_import({'job_id':latest['id'],'base_revision':versions.current()['revision']},background=True)
        self.assertEqual(self.core()['middle']['properties']['parts'],self.core(combined['revision'])['middle']['properties']['parts'],'undo brings them back')

    def test_new_pieces_take_the_next_free_numbers(self):
        self.assertEqual(publication.numbered_names('Fox Path',2,set()),['Fox Path 2','Fox Path 3'])
        self.assertEqual(publication.numbered_names('Fox Path 2',1,{'Fox Path 3'}),['Fox Path 4'])
        self.assertEqual(publication.numbered_names('Trail segment 17 · 01',1,set()),['Trail segment 17 · 01 2'],'a zero-padded number is part of the name')

    def test_potential_trails_combine_only_with_their_own_kind(self):
        def potential(uid,coords):
            f=feature(uid,coords);f['properties'].update(imports.STATUS['potential']);return f
        raw=copy.deepcopy(self.raw);raw['features']+=[potential('west',[[-92.129,36.78],[-92.128,36.78]]),potential('east',[[-92.127,36.78],[-92.128,36.78]])]
        rev=versions.save_revision(raw,'Potential pair',raw);versions.publish(rev,'Reviewed')
        combine=lambda *ids:publication.combine_trails({'base_revision':versions.current()['revision'],'feature_ids':list(ids)})
        with self.assertRaisesRegex(ValueError,'same kind'):combine('main','west')
        self.assertEqual(versions.current()['revision'],rev)
        result=combine('west','east');core=self.core(result['revision'])
        survivors=[uid for uid in ('west','east') if uid in core];self.assertEqual(len(survivors),1)
        p=core[survivors[0]]['properties']
        self.assertEqual((p['category'],p['feature_type']),('potential','potential'))
        self.assertEqual(len(core[survivors[0]]['geometry']['coordinates']),3)
        self.assertNotIn('distance_label_text',p,'still out of the mileage');self.assertNotIn('segment_length_m',p)
        self.assertEqual(self.core(result['revision'])['main'],self.core(rev)['main'],'the cleared trail it meets is untouched')
        latest=publication.last_import();self.assertEqual(latest['kind'],'combine');self.assertTrue(latest['can_undo'])
        publication.undo_import({'job_id':latest['id'],'base_revision':result['revision']},background=True)
        self.assertEqual(versions.current()['revision'],rev)

    def test_draft_from_the_old_section_list_reopens_as_cards(self):
        d=self.create();stored=database(self.root).draft(d['id'])
        stored['schema_version']=1;stored['undo']=[1];stored['redo']=[];stored['initial']={}
        stored['state']={'parts':[{'feature':stored['raw']['features'][0],'include':True,'duplicate':False}],'connections':{},'smoothing':True,'allow_outside':False}
        database(self.root).put_draft(stored)
        reopened=imports.preview(imports.load_draft(d['id']))
        self.assertEqual(len(reopened['parts']),1);self.assertIsNone(reopened['parts'][0]['decision']);self.assertEqual(reopened['undecided'],1)

    def test_success_idempotency_sources_and_undo(self):
        d=self.ready(self.create());identity=versions.browser_source(versions.load_revision(self.base))
        result=self.publish(d)
        self.assertNotEqual(result['revision'],self.base)
        self.assertIn('main',self.core(result['revision']))
        self.assertEqual(self.publish(d),result)
        self.assertEqual(len(list((self.root/'data/map-versions').glob('v*'))),2)
        self.assertEqual(versions.browser_source(versions.load_revision(result['revision'])),identity)
        self.assertTrue(list((self.root/'sources/imports').glob('*/source.gpx')))
        latest=publication.last_import();self.assertTrue(latest['can_undo'])
        publication.undo_import({'job_id':latest['id'],'base_revision':result['revision']},self.simple_builder)
        self.assertEqual(versions.current()['revision'],self.base)
        self.assertFalse(publication.last_import()['can_undo'])
        self.assertTrue(versions.revision_dir(result['revision']).exists())

    def test_build_failure_and_mid_install_failure_retain_previous_map(self):
        d=self.ready(self.create());before=(self.root/'review-map/data.js').read_bytes()
        def fail(stage,revision,reason):raise RuntimeError('injected builder failure')
        with self.assertRaises(RuntimeError):self.publish(d,fail)
        self.assertEqual(versions.current()['revision'],self.base)
        self.assertEqual((self.root/'review-map/data.js').read_bytes(),before)
        prepared=imports.load_draft(d['id'])['prepared_revision']
        real=publication._replace_file;calls=[]
        def break_install(source,target):
            if '/stage/' in str(source):
                calls.append(str(target))
                if len(calls)==2:raise OSError('injected install failure')
            return real(source,target)
        with patch.object(publication,'_replace_file',side_effect=break_install):
            with self.assertRaises(OSError):self.publish(d)
        self.assertEqual(versions.current()['revision'],self.base)
        self.assertEqual((self.root/'review-map/data.js').read_bytes(),before)
        result=self.publish(d)
        self.assertEqual(result['revision'],prepared)

    def test_gpx_only_manifest_and_stale_undo_cannot_discard_newer_work(self):
        (self.root/'sources/focused/test.kml').unlink();(self.root/sample_pack.SEED).unlink()
        # A fresh repository with only GPX input is supported.
        (self.root/'sources/focused/test.gpx').write_bytes(gpx(self.coords))
        (self.root/'data/map-current.json').unlink()
        rev=versions.save_revision(self.raw,'GPX baseline',self.raw);versions.publish(rev,'Reviewed')
        self.assertEqual(versions.browser_source(versions.load_revision(rev))['file'],'test.gpx')
        d=self.ready(self.create());result=self.publish(d);latest=publication.last_import()
        other=versions.save_revision(versions.read(versions.revision_dir(result['revision'])/'core.geojson'),'Later label revision')
        versions.publish(other,'Reviewed')
        with self.assertRaises(ImportConflict):publication.undo_import({'job_id':latest['id'],'base_revision':other},self.simple_builder)

    def test_lock_serializes_independent_writer_process(self):
        # Real advisory-lock behavior across processes, not just threads.
        (self.root/'scripts/map_versions.py').write_text((PROJECT/'scripts/map_versions.py').read_text())
        env={'PYTHONPATH':str(PROJECT/'scripts')}
        import os
        with versions.project_lock():
            child=subprocess.Popen([str(PROJECT/'.venv/bin/python'),'-c',f"import sys;sys.path.insert(0,{str(PROJECT/'scripts')!r});import map_versions as v;from pathlib import Path;v.ROOT=Path({str(self.root)!r});\nwith v.project_lock(): print('acquired',flush=True)"],stdout=subprocess.PIPE,text=True,env={**os.environ,**env})
            time.sleep(.15);self.assertIsNone(child.poll())
        out,_=child.communicate(timeout=15);self.assertIn('acquired',out)

    def test_crash_journal_recovers_before_next_geographic_writer(self):
        before=(self.root/'review-map/data.js').read_bytes()
        job={'id':'a'*32,'phase':'installing','files':[{'path':'review-map/data.js','existed':True},{'path':'data/new-partial-output.json','existed':False}]}
        backup=self.root/'data/.import-recovery'/job['id']/'backup/review-map/data.js'
        backup.parent.mkdir(parents=True);backup.write_bytes(before)
        (self.root/'review-map/data.js').write_text('interrupted output')
        (self.root/'data/new-partial-output.json').write_text('{}')
        database(self.root).put_job(job)
        versions.save_revision(self.raw,'Next writer must recover first')
        self.assertEqual((self.root/'review-map/data.js').read_bytes(),before)
        self.assertFalse((self.root/'data/new-partial-output.json').exists())
        self.assertEqual(next(j for j in database(self.root).jobs() if j['id']==job['id'])['phase'],'recovered')

    def test_committed_job_survives_missing_draft_checkpoint_and_rebase_deduplicates(self):
        first=self.ready(self.create());other=self.create()
        real=publication.save_draft
        def fail_after_commit(d):
            if d.get('status')=='published':raise OSError('checkpoint interruption')
            return real(d)
        with patch.object(publication,'save_draft',side_effect=fail_after_commit):
            with self.assertRaises(OSError):self.publish(first)
        result=self.publish(first)
        self.assertEqual(versions.current()['revision'],result['revision'])
        other=self.edit(other,'rebase')
        self.assertTrue(other['parts'][0]['duplicate']);self.assertEqual(other['undecided'],0);self.assertFalse(other['core']['features'])

    def test_timestamp_gap_and_unsupported_features_remain_explicit(self):
        data=b'<gpx><trk><trkseg><trkpt lon="-92.1295" lat="36.78004"><time>2026-11-05T12:00:00Z</time></trkpt><trkpt lon="-92.1295" lat="36.7801"><time>2026-11-05T12:00:05Z</time></trkpt><trkpt lon="-92.1295" lat="36.7803"><time>2026-11-05T12:10:00Z</time></trkpt><trkpt lon="-92.1295" lat="36.7804"><time>2026-11-05T12:10:05Z</time></trkpt></trkseg></trk><wpt lon="-92.13" lat="36.78"/></gpx>'
        parsed=imports.parse_file(data,'gap.gpx')
        self.assertEqual(len(parsed['features']),2)
        self.assertTrue(all(f['properties']['recording_break'] for f in parsed['features']))
        self.assertEqual(parsed['unsupported']['waypoints'],1)

    def test_repeated_raw_points_and_kml_elevations_are_retained(self):
        coords=[self.coords[0],self.coords[0],*self.coords[1:]]
        d=self.create(gpx(coords))
        self.assertEqual(len(imports.load_draft(d['id'])['raw']['features'][0]['geometry']['coordinates']),4)
        self.assertEqual(len(d['parts'][0]['geometry']['coordinates']),3)
        kml=b'<kml><Placemark><name>Sketch</name><LineString><coordinates>-92.13,36.78,120 -92.129,36.78,125</coordinates></LineString></Placemark></kml>'
        parsed=imports.parse_file(kml,'sketch.kml')
        self.assertEqual(parsed['features'][0]['properties']['samples'][1]['elevation'],'125')


class StagedOutputsTests(unittest.TestCase):
    def test_the_stage_has_every_module_the_settings_turn_on(self):
        # From December 20 to 21 the stage had property.toml but not modules/, so every export of a published edit stopped at once.
        import modules
        import property_config
        class FirstRun(Exception):pass
        found=[]
        def run(stage,*_):
            found.extend(modules.load(property_config.load(stage)).modules);raise FirstRun
        with tempfile.TemporaryDirectory() as folder:
            # A map kept in the engine's own folders, with a private module.
            root=Path(folder).resolve()/'project'
            shutil.copytree(sample_pack.ROOT,root)
            for name in ('scripts','styles'):(root/name).symlink_to(PROJECT/name,target_is_directory=True)
            (root/'reports/tractor-routes').mkdir(parents=True)
            for name in ('terrain-inventory.json','tractor-routes/web.geojson'):(root/'reports'/name).write_text('{}')
            (root/'modules').mkdir();(root/'modules/lookouts.py').write_text('NAME = "lookouts"\n')
            with patch.object(publication.versions,'ROOT',root), patch.object(publication,'run',run), self.assertRaises(FirstRun):
                publication.prepare_outputs(root.parent/'stage','v0001','Check')
            self.assertIn('lookouts',found)
            self.assertEqual(found,list(modules.load(property_config.load(root)).modules))


    def test_a_pack_without_a_tractor_study_still_exports(self):
        # Until December 28, 2026 the stage always copied the study, which only one map has, so every other map's exports failed.
        class FirstRun(Exception):pass
        def run(*_):raise FirstRun
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder).resolve()/'project'
            shutil.copytree(sample_pack.ROOT,root)
            for name in ('scripts','styles'):(root/name).symlink_to(PROJECT/name,target_is_directory=True)
            (root/'reports').mkdir(exist_ok=True);(root/'reports/terrain-inventory.json').write_text('{}')
            stage=root.parent/'stage'
            with patch.object(publication.versions,'ROOT',root), patch.object(publication,'run',run), self.assertRaises(FirstRun):
                publication.prepare_outputs(stage,'v0001','Check')
            self.assertFalse((stage/'reports/tractor-routes').exists())


class OffTrailTests(unittest.TestCase):
    TRAIL=LineString([(0,0),(1000,0)])

    def cut(self,*lines,recorded=True,trails=None):
        return off_trail.stretches([LineString(l) for l in lines],[self.TRAIL] if trails is None else trails,[recorded]*len(lines))

    def test_only_the_part_off_the_trail_is_kept(self):
        spans=self.cut([(0,2),(300,2),(300,150),(600,150),(600,2),(900,2)])[0]
        self.assertEqual(len(spans),1)
        self.assertAlmostEqual(spans[0][0],300,delta=20);self.assertAlmostEqual(spans[0][1]-spans[0][0],150+300+150,delta=45)

    def test_an_out_and_back_is_one_pass(self):
        spans=self.cut([(0,2),(300,2),(300,200),(303,2),(900,2)])[0]
        self.assertEqual(len(spans),1);self.assertAlmostEqual(spans[0][1]-spans[0][0],200,delta=30)

    def test_a_tight_corner_does_not_split_a_stretch(self):
        hairpin=[(0,2),(300,2),(300,200),(306,200),(306,60),(310,2),(900,2)]
        self.assertEqual(len(self.cut([(0,50),(0,300),(200,300),(200,306),(0,306)],recorded=True,trails=[LineString([(5000,0),(6000,0)])])[0]),1)
        self.assertTrue(self.cut(hairpin)[0])

    def test_a_repeat_pass_is_not_a_second_card(self):
        out=[(0,2),(300,2),(300,200),(600,200),(600,2),(900,2)]
        again=[(0,2),(303,2),(303,203),(603,203),(603,2),(900,2)]
        spans=self.cut(out,again)
        self.assertEqual(len(spans[0]),1);self.assertEqual(spans[1],[])

    def test_noise_is_dropped_but_a_drawn_line_is_kept(self):
        wander=[(0,2),(300,2),(306,18),(312,18),(318,2),(900,2)]
        self.assertEqual(self.cut(wander)[0],[])
        near=[(0,2),(300,2),(300,8),(380,8),(380,2),(900,2)]
        self.assertEqual(self.cut(near)[0],[],'never far from the trail')
        short=[(500,30),(500,60)]
        self.assertEqual(self.cut(short)[0],[],'a brief recording')
        self.assertEqual(self.cut(short,recorded=False)[0],[(0.0,30.0)],'drawn on purpose')

    def test_no_trails_means_all_new(self):
        self.assertEqual(self.cut([(0,0),(100,0)],trails=[])[0],[(0.0,100.0)])


if __name__=='__main__':unittest.main()
