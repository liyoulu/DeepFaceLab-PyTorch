"""人工复核决定：忽略误检只影响选中的框，确认人物带模型，歧义不套用。"""
import unittest

from MergeStudio.core import identity_decisions as decisions


def face(rect, status='identity_unmatched', person='', model=''):
    return dict(face_rect=list(rect), landmarks=[], identity=dict(status=status, person_id=person, model=model))


class MatchTests(unittest.TestCase):
    def test_unique_overlap_matches(self):
        faces = [face([0, 0, 10, 10]), face([100, 100, 130, 130])]
        self.assertEqual(decisions.match([1, 1, 11, 11], faces), 0)
        self.assertEqual(decisions.match([101, 101, 129, 129], faces), 1)

    def test_no_overlap_and_bad_rect_never_match(self):
        faces = [face([0, 0, 10, 10])]
        self.assertIsNone(decisions.match([50, 50, 60, 60], faces))
        self.assertIsNone(decisions.match([1, 2, 3], faces))
        self.assertIsNone(decisions.match(['a', 'b', 'c', 'd'], faces))

    def test_two_equally_plausible_faces_are_left_alone(self):
        faces = [face([0, 0, 10, 10]), face([1, 0, 11, 10])]
        self.assertIsNone(decisions.match([0, 0, 10, 10], faces))


class NormalizeTests(unittest.TestCase):
    def test_invalid_rows_are_dropped_without_raising(self):
        asset = dict(identityIgnored=[
            dict(frame=3, rect=[1, 2, 3, 4]),
            dict(frame=-1, rect=[1, 2, 3, 4]),
            dict(frame='x', rect=[1, 2, 3, 4]),
            dict(frame=4, rect=[1, 2]),
        ], identityConfirms=[
            dict(frame=5, rect=[1, 2, 3, 4], personId='A', model='m'),
            dict(frame=6, rect=[1, 2, 3, 4], personId='', model='m'),
        ])
        rows = decisions.normalize(asset)
        self.assertEqual(list(rows), ['3', '5'])
        self.assertEqual(rows['3']['ignore'], [[1., 2., 3., 4.]])
        self.assertEqual(rows['5']['confirm'], [[[1., 2., 3., 4.], 'A', 'm']])

    def test_missing_new_fields_behave_like_an_empty_decision_set(self):
        self.assertEqual(decisions.normalize({}), {})
        self.assertEqual(decisions.normalize(None), {})

    def test_relinked_source_keeps_old_rows_but_only_applies_newly_reviewed_boxes(self):
        asset = dict(fingerprint='new-source', identityDecisionsStale=True, identityIgnored=[
            dict(frame=3, rect=[1, 2, 3, 4]),
            dict(frame=4, rect=[1, 2, 3, 4], fingerprint='old-source'),
            dict(frame=5, rect=[1, 2, 3, 4], fingerprint='new-source')])
        self.assertEqual(list(decisions.normalize(asset)), ['5'])
        self.assertEqual(len(asset['identityIgnored']), 3)


class ApplyTests(unittest.TestCase):
    def setUp(self):
        self.faces = [face([0, 0, 10, 10]), face([100, 100, 130, 130])]

    def test_no_decisions_leaves_faces_untouched(self):
        result, report = decisions.apply(self.faces, None, 7)
        self.assertEqual(result, self.faces)
        self.assertEqual(report, {'confirmed': 0, 'ignored': 0, 'unresolved': []})
        self.assertEqual(decisions.apply(self.faces, {}, 7)[0], self.faces)

    def test_ignore_only_touches_the_selected_box(self):
        rows = decisions.normalize(dict(identityIgnored=[dict(frame=7, rect=[0, 0, 10, 10])]))
        result, report = decisions.apply(self.faces, rows, 7)
        self.assertEqual(result[0]['identity']['status'], 'manual_ignored')
        self.assertEqual(result[0]['identity']['assignment_source'], 'manual')
        # 另一个真实人脸必须原样保留（不被当成"整帧没有人脸"）。
        self.assertEqual(result[1], self.faces[1])
        self.assertEqual(report['ignored'], 1)

    def test_ignore_is_frame_scoped(self):
        rows = decisions.normalize(dict(identityIgnored=[dict(frame=7, rect=[0, 0, 10, 10])]))
        result, report = decisions.apply(self.faces, rows, 8)
        self.assertEqual(result, self.faces)
        self.assertEqual(report['ignored'], 0)

    def test_confirm_assigns_person_and_model(self):
        rows = decisions.normalize(dict(identityConfirms=[
            dict(frame=7, rect=[100, 100, 130, 130], personId='A', model='model-A')]))
        result, report = decisions.apply(self.faces, rows, 7)
        self.assertEqual(result[1]['identity']['status'], 'matched')
        self.assertEqual(result[1]['identity']['person_id'], 'A')
        self.assertEqual(result[1]['identity']['model'], 'model-A')
        self.assertEqual(result[1]['identity']['assignment_source'], 'manual')
        self.assertEqual(result[0], self.faces[0])
        self.assertEqual(report['confirmed'], 1)

    def test_confirming_a_person_without_model_means_keep_original(self):
        rows = decisions.normalize(dict(identityConfirms=[
            dict(frame=7, rect=[0, 0, 10, 10], personId='B', model='')]))
        result, _ = decisions.apply(self.faces, rows, 7)
        self.assertEqual(result[0]['identity']['status'], 'original_person')
        self.assertEqual(result[0]['identity']['model'], '')

    def test_confirm_wins_when_the_same_box_is_also_ignored(self):
        rows = decisions.normalize(dict(
            identityIgnored=[dict(frame=7, rect=[0, 0, 10, 10])],
            identityConfirms=[dict(frame=7, rect=[0, 0, 10, 10], personId='A', model='model-A')]))
        result, report = decisions.apply(self.faces, rows, 7)
        self.assertEqual(result[0]['identity']['status'], 'matched')
        self.assertEqual(result[0]['identity']['person_id'], 'A')
        self.assertEqual((report['ignored'], report['confirmed']), (1, 1))

    def test_unmatched_decision_is_reported_instead_of_silently_dropped(self):
        rows = decisions.normalize(dict(identityIgnored=[dict(frame=7, rect=[500, 500, 520, 520])]))
        result, report = decisions.apply(self.faces, rows, 7)
        self.assertEqual(result, self.faces)
        self.assertEqual(report['unresolved'], [[7, [500., 500., 520., 520.], 'ignore']])

    def test_apply_does_not_mutate_the_caller_faces(self):
        rows = decisions.normalize(dict(identityIgnored=[dict(frame=7, rect=[0, 0, 10, 10])]))
        decisions.apply(self.faces, rows, 7)
        self.assertEqual(self.faces[0]['identity']['status'], 'identity_unmatched')


class DecideTests(unittest.TestCase):
    def test_decide_translates_person_and_model_into_export_status(self):
        self.assertEqual(decisions.decide('matched', 'model-A'), ('matched', 'model-A'))
        self.assertEqual(decisions.decide('manual_ignored', ''), ('manual_ignored', ''))
        self.assertEqual(decisions.decide('identity_unmatched', ''), ('original_person', ''))


if __name__ == '__main__':
    unittest.main()
