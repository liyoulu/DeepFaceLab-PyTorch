"""The review list: candidates, identity events, decisions and what blocks export. No models, no video."""
import copy
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from MergeStudio.core import project_document as projects, review_items
from MergeStudio.core.scan_evidence import Evidence

FACE = (1, 1, 0, 0, None)
NONE = (1, 0, 0, 0, None)
LOST = (0, 0, 0, 0, None)


def asset(total=100, **extra):
    return dict(dict(id='a1', path='clip.mp4', name='clip.mp4', totalFrames=total, fps='10', fingerprint='feed',
                     originalRanges=[]), **extra)


def clip(source_in, source_out, mode='inherit', phase=None, asset_id='a1', fps='10'):
    row = dict(id='c%d' % source_in, assetId=asset_id, name='clip', sourceIn=source_in, sourceOut=source_out,
               durationFrames=source_out - source_in, mode=mode, volume=1, muted=False, targetPersonIds=[], config={})
    if phase is not None:
        row['sourcePhase'] = phase
    return row


def document(assets, clips, fps='10'):
    return dict(schemaVersion=3, id='0' * 32, revision=0, name='project', settings=dict(fps=fps, width=64, height=64),
                assets=assets, clips=clips, people=[], config={}, detector='YOLOv8', landmarker='insightface-2d106dt',
                resScale=.5, identityThreshold=.5)


def rows(total, **stretches):
    out = [FACE] * total
    for kind, frames in stretches.items():
        for index in frames:
            out[index] = {'none': NONE, 'lost': LOST, 'checked': (1, 0, 0, 0, 0)}[kind]
    return out


def event(start, end, reason='identity_unmatched', state='pending', name=None):
    return dict(id=name or '%s:%d' % (reason, start), sourceEventId=name or reason, reason=reason, start=start, end=end,
                state=state, assetId='a1', clipId='c0', personIds=[], candidates=[], previewFrames=[start])


class ListTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.patcher = patch.object(review_items, 'path_for', lambda fingerprint, base=None: self.root / (fingerprint + '.sqlite'))
        self.patcher.start()

    def tearDown(self):
        self.patcher.stop()
        self.temp.cleanup()

    def evidence(self, frames, fingerprint='feed'):
        with Evidence(fingerprint, self.root) as store:
            store.add([(index, *frame) for index, frame in enumerate(frames)])

    def listing(self, doc, events=(), notice=None, **options):
        return review_items.items(projects.validate(doc), identity=lambda document, asset: (list(events), notice), **options)

    def test_a_source_range_is_found_at_every_place_it_is_used(self):
        doc = document([asset()], [clip(10, 50), clip(60, 100)])
        self.assertEqual(review_items.occurrences(doc, 'a1', 15, 25), [dict(clipId='c10', start=5, end=15, mode='inherit')])
        self.assertEqual(review_items.occurrences(doc, 'a1', 65, 70), [dict(clipId='c60', start=45, end=50, mode='inherit')])
        self.assertEqual(review_items.occurrences(doc, 'a1', 55, 64), [dict(clipId='c60', start=40, end=44, mode='inherit')])
        self.assertEqual(review_items.occurrences(doc, 'a1', 0, 9), [])

    def test_mixed_rates_and_a_phase_follow_the_editor(self):
        doc = document([asset()], [clip(0, 100)], fps='20')
        doc['clips'][0]['durationFrames'] = 200
        self.assertEqual(review_items.occurrences(doc, 'a1', 15, 25)[0]['start'], 30)
        doc['clips'][0]['sourcePhase'] = '1/2'
        self.assertEqual(review_items.occurrences(doc, 'a1', 15, 25), [dict(clipId='c0', start=29, end=50, mode='inherit')])

    def test_candidates_become_items_and_the_undecidable_tail_does_not(self):
        self.evidence(rows(100, none=[50], lost=[*range(10, 40), *range(90, 100)]))
        found = self.listing(document([asset()], [clip(0, 100)]))
        self.assertEqual([(item['kind'], item['start'], item['end'], item['suggestion'], item['state']) for item in found['items']],
                         [('unknown', 10, 39, 'original', 'pending'), ('noface', 50, 50, 'confirm', 'pending')])
        self.assertEqual(found['summary'], dict(pending=2, deferred=0, queued=0, applied=0, failed=0, stale=0, total=2))
        self.assertEqual(found['scans']['a1']['state'], 'complete')
        self.assertEqual([blocker['code'] for blocker in found['gate']['blockers']], ['undecided'])
        self.assertEqual(len(found['items'][1]['id']), 20)

    def test_motion_blur_distinguishes_old_cache_from_a_completed_empty_check(self):
        self.evidence(rows(100, none=[50]))
        doc = document([asset()], [clip(0, 100)])
        old = self.listing(doc)
        self.assertFalse(old['scans']['a1']['motionBlurChecked'])
        with Evidence('feed', self.root) as store:
            store.note(review_items.MOTION_BLUR_CACHE, '[]')
        empty = self.listing(doc)
        self.assertTrue(empty['scans']['a1']['motionBlurChecked'])
        self.assertEqual(empty['items'][0]['reason'], 'dropout')
        with Evidence('feed', self.root) as store:
            store.note(review_items.MOTION_BLUR_CACHE, '[[50, 50]]')
        checked = self.listing(doc)
        self.assertEqual(checked['items'][0]['reason'], 'motion_blur')
        self.assertEqual(checked['items'][0]['state'], 'applied')
        self.assertTrue(checked['gate']['ok'])

    def test_export_gate_waits_for_long_range_verification_after_all_frames_are_scanned(self):
        self.evidence(rows(100, none=range(20, 50)))
        doc = document([asset()], [clip(0, 100)])
        with Evidence('feed', self.root) as store:
            store.note('long_verified', 'pending')
        pending = self.listing(doc)
        self.assertEqual(pending['scans']['a1']['state'], 'partial')
        self.assertEqual(pending['scans']['a1']['done'], 100)
        self.assertEqual(pending['items'], [])
        self.assertEqual([blocker['code'] for blocker in pending['gate']['blockers']], ['scan_running'])

        with Evidence('feed', self.root) as store:
            store.note('long_verified', 1)
        complete = self.listing(doc)
        self.assertEqual(complete['scans']['a1']['state'], 'complete')
        self.assertEqual([item['suggestion'] for item in complete['items']], ['original'])
        self.assertEqual([blocker['code'] for blocker in complete['gate']['blockers']], ['undecided'])

    def test_partial_motion_blur_keeps_the_rest_reviewable(self):
        self.evidence(rows(100, checked=range(50, 56)))
        with Evidence('feed', self.root) as store:
            store.note(review_items.MOTION_BLUR_CACHE, '[[51, 53]]')
        doc = document([asset()], [clip(0, 100)])
        events = [event(50, 55, 'not_detected')]
        found = self.listing(doc, events)
        self.assertEqual([(i['start'], i['end'], i['state']) for i in found['items']],
                         [(50, 50, 'pending'), (51, 53, 'applied'), (54, 55, 'pending')])
        self.assertFalse(found['gate']['ok'])
        choice = dict(id=found['items'][2]['id'], kind='noface', start=54, end=55,
                      decision='complete', state='queued', fingerprint='feed')
        doc['assets'][0]['reviewDecisions'] = [choice]
        self.assertEqual([i['state'] for i in self.listing(doc, events)['items']], ['pending', 'applied', 'queued'])
        doc['assets'][0]['reviewDecisions'] = [dict(choice, id=review_items.item_id(asset(), 'noface', 50, 55), start=50)]
        self.assertEqual([(i['start'], i['end'], i['state']) for i in self.listing(doc, events)['items']],
                         [(50, 55, 'queued')])
        with Evidence('feed', self.root) as store:
            store.note(review_items.MOTION_BLUR_CACHE, '[[50, 55]]')
        item = self.listing(doc, events)['items'][0]
        self.assertEqual((item['reason'], item['state']), ('motion_blur', 'queued'))

    def test_a_face_seen_by_the_identity_analysis_splits_a_no_face_candidate(self):
        self.evidence(rows(100, none=range(20, 40)))
        events = [event(30, 34), event(22, 25, 'not_detected'), event(70, 74, 'not_detected'), event(80, 84, 'alignment_failed', 'resolved')]
        found = self.listing(document([asset()], [clip(0, 100)]), events)
        self.assertEqual([(item['kind'], item['start'], item['end']) for item in found['items']],
                         [('noface', 20, 29), ('identity', 30, 34), ('noface', 35, 39), ('identity', 70, 74)])
        self.assertTrue(all(item['suggestion'] == 'confirm' for item in found['items'] if item['kind'] == 'noface'))

    def test_flash_suggestion_requires_target_track_evidence(self):
        self.evidence(rows(100, none=[10]))
        events = [event(20, 20), dict(event(30, 30), flashPersonId='A', personIds=['A'])]
        found = self.listing(document([asset()], [clip(0, 100)]), events)
        self.assertEqual([(item['start'], item['suggestion']) for item in found['items']],
                         [(10, 'confirm'), (20, None), (30, 'complete')])

    def test_decisions_carry_their_state_and_a_moved_stretch_is_flagged(self):
        self.evidence(rows(100, none=[50, *range(60, 80)]))
        kept = dict(id=review_items.item_id(asset(), 'noface', 60, 79), kind='noface', start=60, end=79,
                    decision='original', state='applied', fingerprint='feed')
        queued = dict(id=review_items.item_id(asset(), 'noface', 50, 50), kind='noface', start=50, end=50,
                      decision='complete', state='queued', fingerprint='feed')
        found = self.listing(document([asset(reviewDecisions=[kept, queued])], [clip(0, 100)]))
        self.assertEqual([(item['start'], item['state']) for item in found['items']], [(50, 'queued'), (60, 'applied')])
        self.assertEqual([blocker['code'] for blocker in found['gate']['blockers']], ['queued'])
        moved = dict(queued, fingerprint='another-file')
        found = self.listing(document([asset(reviewDecisions=[kept, moved])], [clip(0, 100)]))
        self.assertEqual(found['items'][0]['state'], 'stale')
        self.assertTrue(found['items'][0]['decision']['stale'])
        shifted = dict(queued, id='moved', start=49, end=51)       # the stretch moved a little since
        found = self.listing(document([asset(reviewDecisions=[kept, shifted])], [clip(0, 100)]))
        self.assertEqual(found['items'][0]['state'], 'stale')

    def test_a_stretch_already_kept_as_original_and_a_marked_one(self):
        self.evidence(rows(100, none=range(60, 80)))
        marked = dict(id='m1', kind='manual', start=5, end=8, decision='complete', state='queued', fingerprint='feed', label='flash')
        doc = document([asset(originalRanges=[dict(start=60, end=79)], reviewDecisions=[marked])], [clip(0, 100)])
        found = self.listing(doc)
        self.assertEqual([(item['kind'], item['start'], item['state'], item.get('label')) for item in found['items']],
                         [('manual', 5, 'queued', 'flash'), ('noface', 60, 'applied', None)])
        self.assertTrue(found['gate']['ok'] is False)
        self.assertEqual([blocker['code'] for blocker in found['gate']['blockers']], ['queued'])

    def test_applied_repairs_update_the_list_and_export_gate_without_changing_decisions(self):
        self.evidence(rows(100, none=[50]))
        candidate = dict(id=review_items.item_id(asset(), 'noface', 50, 50), kind='noface', start=50, end=50,
                         decision='complete', state='failed', fingerprint='feed')
        manual = dict(id='m1', kind='manual', start=5, end=8, decision='complete', state='queued', fingerprint='feed')
        doc = document([asset(reviewDecisions=[manual, candidate])], [clip(0, 100)])
        with patch('MergeStudio.core.repair_store.read', return_value={'frames': {'5': [], '6': [], '50': []}}) as repairs:
            with patch('MergeStudio.core.alignment_corrections.read', return_value={'7': [], '8': []}):
                found = self.listing(doc, [event(7, 7, state='resolved')])
                self.assertEqual([item['state'] for item in found['items']], ['applied', 'applied'])
                self.assertTrue(found['gate']['ok'])
                blocked = self.listing(doc, [event(7, 7)])
                self.assertEqual(blocked['items'][0]['state'], 'queued')
                self.assertFalse(blocked['gate']['ok'])
                repairs.return_value = {'frames': {'5': [], '50': []}}
                self.assertEqual(self.listing(doc)['items'][0]['state'], 'queued')

        self.assertEqual(doc['assets'][0]['reviewDecisions'][0]['state'], 'queued')

    def test_the_gate_names_what_is_missing(self):
        doc = document([asset()], [clip(0, 100)])
        codes = lambda found: [blocker['code'] for blocker in found['gate']['blockers']]   # noqa: E731
        self.assertEqual(codes(self.listing(doc)), ['scan_absent'], '从来没扫过 = scan_absent')
        with Evidence('feed', self.root):
            self.assertEqual(self.listing(doc)['scans']['a1']['state'], 'absent')
        self.evidence(rows(100)[:40])
        partial = self.listing(doc)
        self.assertEqual(codes(partial), ['scan_running'])
        self.assertEqual(partial['scans']['a1']['done'], 40)
        original_only = document([asset()], [clip(0, 100, 'original')])
        self.assertTrue(self.listing(original_only)['gate']['ok'])
        self.assertFalse(self.listing(original_only)['scans']['a1']['needed'])

    def test_only_places_that_get_swapped_count(self):
        self.evidence(rows(100, none=[50, *range(80, 90)]))
        twice = document([asset()], [clip(0, 60), clip(40, 100)])
        found = self.listing(twice)
        by_start = {item['start']: item for item in found['items']}
        self.assertEqual((by_start[50]['places'], by_start[80]['places']), (2, 1))
        self.assertEqual(found['summary']['pending'], 2)
        partly = document([asset()], [clip(0, 60), clip(40, 100, 'original')])
        found = self.listing(partly)
        by_start = {item['start']: item for item in found['items']}
        self.assertEqual((by_start[50]['places'], by_start[80]['places']), (1, 0))
        self.assertEqual(found['summary']['pending'], 1)       # 80-89 only sits in the original clip
        self.assertEqual([item['start'] for item in found['items']], [50, 80])

    def test_an_unfinished_identity_result_is_a_notice_not_an_error(self):
        self.evidence(rows(100))
        found = self.listing(document([asset()], [clip(0, 100)]), notice='身份匹配还没有结果')
        self.assertEqual(found['items'], [])
        self.assertEqual(found['notices'], ['clip.mp4：身份匹配还没有结果'])
        self.assertTrue(found['gate']['ok'])

    def test_project_validation_keeps_decisions_well_formed(self):
        good = dict(id='d1', kind='noface', start=5, end=8, decision='complete', state='queued')
        self.assertEqual(projects.validate(document([asset(reviewDecisions=[good])], [clip(0, 100)]))['assets'][0]['reviewDecisions'], [good])
        for broken in [dict(good, kind='identity'), dict(good, end=100), dict(good, start=9), dict(good, decision='retry'),
                       dict(good, state='done'), dict(good, id=''), 'text']:
            with self.assertRaises(ValueError):
                projects.validate(document([asset(reviewDecisions=[good, broken])], [clip(0, 100)]))
        with self.assertRaises(ValueError):
            projects.validate(document([asset(reviewDecisions=[good, dict(good, start=1)])], [clip(0, 100)]))    # same id twice

    def test_the_endpoint_reports_state_and_rejects_a_broken_document(self):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        from MergeStudio.api import routes_sequence
        app = FastAPI()
        app.include_router(routes_sequence.router, prefix='/api')
        client = TestClient(app)
        self.evidence(rows(100, none=[50]))
        body = dict(document=document([asset()], [clip(0, 100)]))
        with patch.object(review_items, '_identity_events', lambda document, asset: ([], None)):
            response = client.post('/api/sequence/review/items', json=body)
            self.assertEqual(response.status_code, 200)
            self.assertEqual([(item['kind'], item['start'], item['end']) for item in response.json()['items']], [('noface', 50, 50)])
            self.assertEqual(response.json()['gate']['blockers'][0]['code'], 'undecided')
        broken = copy.deepcopy(body)
        broken['document']['assets'][0]['reviewDecisions'] = [dict(id='x', kind='noface', start=0, end=500, decision='original', state='applied')]
        self.assertEqual(client.post('/api/sequence/review/items', json=broken).status_code, 400)

    def test_queued_repair_becomes_applied_and_unblocks_export(self):
        from MergeStudio.core import repair_store
        self.evidence(rows(100, none=[50, 51]))
        base_asset = asset()
        item_key = review_items.item_id(base_asset, 'noface', 50, 51)
        decision = dict(id=item_key, kind='noface', start=50, end=51, decision='complete', state='queued',
                        fingerprint=base_asset['fingerprint'])
        doc = document([asset(reviewDecisions=[decision])], [clip(0, 100)])
        # 修复前：处于 queued，拦导出
        before = self.listing(doc)
        self.assertEqual(before['items'][0]['state'], 'queued')
        self.assertFalse(before['gate']['ok'])
        self.assertEqual(before['gate']['blockers'][0]['code'], 'queued')
        # 局部修复落盘后：自动转为 applied 并放行导出
        repaired_state = {'revision': 1, 'frames': {'50': [{'kind': 'redetect'}], '51': [{'kind': 'redetect'}]}}
        with patch.object(repair_store, 'read', return_value=repaired_state):
            after = self.listing(doc)
        self.assertEqual(after['items'][0]['state'], 'applied')
        self.assertTrue(after['gate']['ok'])


if __name__ == '__main__':
    unittest.main()
