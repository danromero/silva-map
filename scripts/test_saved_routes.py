import json
from pathlib import Path
import tempfile
import threading
import unittest
from urllib.request import Request, urlopen
from urllib.error import HTTPError
from unittest.mock import patch

import sample_pack
import map_versions as versions
from saved_routes import read_store, update_store, build_route, RouteConflict, route_database
from serve_map import MapServer


class SavedRouteTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name)/'routes.json'
        self.revision = versions.current()['revision']
        self.core = versions.read(versions.revision_dir(self.revision)/'core.geojson')
        self.trail = next(f for f in self.core['features'] if f['properties']['category']=='existing')
        self.body = dict(name='Test walk', base_revision=self.revision, store_version=0,
                         segments=[dict(feature_id=self.trail['id'],traversals=1)])

    def tearDown(self):
        self.temp.cleanup()

    def test_save_update_delete_survive_reopening_and_keep_history(self):
        result = update_store(self.body, self.path)
        route = read_store(self.path)['routes'][0]
        self.assertEqual(route['segments'][0]['geometry'], self.trail['geometry'])
        self.assertEqual(result, read_store(self.path))
        body = {**self.body, 'store_version':1, 'id':route['id'], 'name':'Renamed',
                'segments':[dict(feature_id=self.trail['id'],traversals=2)]}
        updated = update_store(body, self.path)
        self.assertEqual(len(updated['routes']),1)
        self.assertAlmostEqual(updated['routes'][0]['total_m'], route['total_m']*2)
        self.assertEqual(updated['routes'][0]['created_at'],route['created_at'])
        deleted = update_store(dict(action='delete',id=route['id'],store_version=2), self.path)
        self.assertEqual(deleted['routes'],[])
        with route_database(self.path).connection() as con:
            rows=con.execute('SELECT payload FROM route_history ORDER BY version').fetchall()
        self.assertEqual(len(rows),3)
        self.assertEqual(json.loads(rows[0]['payload'])['routes'][0],route)
        self.assertFalse(self.path.exists())

    def test_stale_tab_cannot_overwrite_routes(self):
        update_store(self.body,self.path)
        before=read_store(self.path)
        with self.assertRaises(RouteConflict):update_store(self.body,self.path)
        self.assertEqual(before,read_store(self.path))

    def test_two_independent_writers_cannot_lose_a_saved_route(self):
        barrier=threading.Barrier(2)
        outcomes=[]
        def writer():
            barrier.wait()
            try:
                update_store(self.body,self.path)
                outcomes.append('saved')
            except RouteConflict:
                outcomes.append('conflict')
        threads=[threading.Thread(target=writer) for _ in range(2)]
        for thread in threads:thread.start()
        for thread in threads:thread.join()
        self.assertEqual(sorted(outcomes),['conflict','saved'])
        self.assertEqual(len(read_store(self.path)['routes']),1)

    def test_changed_map_requires_reload(self):
        with patch('saved_routes.versions.current',return_value={'revision':'v9999'}):
            with self.assertRaises(RouteConflict):update_store(self.body,self.path)
        self.assertFalse(self.path.exists())

    def test_invalid_or_duplicate_ids_and_counts_are_rejected(self):
        for segments in ([{'feature_id':'missing'}], self.body['segments']*2,
                         [dict(feature_id=self.trail['id'],traversals=True)],
                         [dict(feature_id=self.trail['id'],traversals=100)], []):
            with self.subTest(segments=segments):
                with self.assertRaises(ValueError):build_route({**self.body,'segments':segments},self.core,self.revision)

    def test_trail_ending_mid_line_connects(self):
        # A spur off the middle of the trail, on one of its own points.
        line=self.trail['geometry']['coordinates'];x,y=line[len(line)//2][:2]
        spur={'type':'Feature','id':'spur','properties':{**self.trail['properties'],'name':'Spur'},'geometry':{'type':'LineString','coordinates':[[x,y],[x+.001,y+.001]]}}
        core={**self.core,'features':[*self.core['features'],spur]}
        route=build_route({**self.body,'segments':[dict(feature_id=self.trail['id']),dict(feature_id='spur')]},core,self.revision)
        self.assertEqual(route['connected_components'],1)

    def test_disconnected_selection_is_retained_but_flagged(self):
        selected={s['feature_id'] for s in self.body['segments']}
        trails=[f for f in self.core['features'] if f['properties'].get('category')=='existing' and f['geometry']['type']=='LineString']
        key=lambda c:tuple(round(v,8) for v in c[:2])
        points=lambda f:{key(c) for c in f['geometry']['coordinates']}
        chosen=set().union(*(points(f) for f in trails if f['id'] in selected))
        detached=next(f for f in trails if f['id'] not in selected and not points(f)&chosen)
        route=build_route({**self.body,'segments':self.body['segments']+[dict(feature_id=detached['id'])]},self.core,self.revision)
        self.assertEqual(route['connected_components'],2)
        self.assertEqual(route['connection_status'],'2 separate sections')

    def test_failed_transaction_leaves_previous_store_intact(self):
        update_store(self.body,self.path)
        before=read_store(self.path)
        db=route_database(self.path)
        real=db.save_routes
        def fail(store,con,**kwargs):
            real(store,con,**kwargs)
            raise OSError('disk failure before commit')
        with patch.object(db,'save_routes',side_effect=fail):
            with self.assertRaises(OSError):update_store({**self.body,'store_version':1},self.path)
        self.assertEqual(before,read_store(self.path))

    def test_http_authentication_validation_and_server_restart(self):
        served=patch('serve_map.ROOT',sample_pack.ROOT);served.start();self.addCleanup(served.stop)
        def start():
            server=MapServer(('127.0.0.1',0),self.path)
            thread=threading.Thread(target=server.serve_forever,kwargs={'poll_interval':0.02},daemon=True);thread.start()
            return server,thread
        server,thread=start()
        try:
            origin=f'http://127.0.0.1:{server.server_port}'
            def post(body, request_origin=origin):
                return urlopen(Request(origin+'/api/routes',data=json.dumps(body).encode(),
                    headers={'Content-Type':'application/json','Origin':request_origin}),timeout=3)
            for body,request_origin,code in [(self.body,origin,403),
                    ({**self.body,'layout_token':server.layout_token},'https://example.com',403),
                    ([],origin,400)]:
                with self.assertRaises(HTTPError) as caught:post(body,request_origin)
                self.assertEqual(caught.exception.code,code)
            with post({**self.body,'layout_token':server.layout_token}) as response:
                self.assertEqual(response.status,200)
            server.shutdown();server.server_close();thread.join()
            server,thread=start();origin=f'http://127.0.0.1:{server.server_port}'
            with urlopen(origin+'/api/routes',timeout=3) as response:
                store=json.load(response)
            self.assertEqual(store['routes'][0]['name'],'Test walk')
            self.assertIn(self.trail['id'],store['trail_lengths_m'])
        finally:
            server.shutdown();server.server_close();thread.join()


if __name__=='__main__':unittest.main()
