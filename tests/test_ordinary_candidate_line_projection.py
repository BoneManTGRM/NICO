import hashlib,json,unittest
from nico.candidate_source_observations_v1 import observe_python_source,project_candidate_lines,investigate_candidate
A='a'*40
W=dict(observed_commit=A,expected_commit=A,expected_repository='test/owned')
def row(line,rule='B101'):
    return dict(line=line,rule_id=rule,source_path='sample.py',category='static',exact_commit_sha=A,evidence_quality='exact_source')
class TestProjection(unittest.TestCase):
    def setUp(self):
        source=('x = len([])\n'*2000+'assert True\nlen([]); str(0)\n').encode()
        oid=hashlib.sha1(b'blob '+str(len(source)).encode()+b'\0'+source,usedforsecurity=False).hexdigest()
        self.ob=observe_python_source(source,repository='test/owned',commit_sha=A,path='sample.py',blob_oid=oid)
        self.small=project_candidate_lines(self.ob,{2001,2002,2003})
    def test_parity_and_size(self):
        for x in (row(2001),row(2002,'B603'),row(2003),row(None),dict(row(2001),exact_commit_sha='b'*40)):
            a=investigate_candidate(x,self.ob,**W); b=investigate_candidate(x,self.small,**W)
            self.assertEqual(a,b);self.assertTrue(b['human_review_required']); self.assertFalse(b['client_delivery_allowed'])
        self.assertEqual(2,len(self.small['calls']['2002']))
        self.assertLess(len(json.dumps(self.small))+100000,len(json.dumps(self.ob)))
    def test_omission_and_malformed_marker(self):
        self.assertEqual('source_parse_unavailable',investigate_candidate(row(1999),self.small,**W)['reason'])
        broken=dict(self.small,retained_candidate_lines={'2001':1})
        self.assertEqual('source_parse_unavailable',investigate_candidate(row(2001),broken,**W)['reason'])
    def test_nonparsed_unchanged(self):
        broken={'status':'source_parse_unavailable','statements':{}}
        self.assertEqual(broken,project_candidate_lines(broken,{1}))
        incomplete = {'status': 'parsed', 'statements': {}}
        self.assertEqual(incomplete, project_candidate_lines(incomplete, {1}))


class CaptureAllocationTest(unittest.TestCase):
    def test_bounded_capture_retains_more_exact_candidate_lines_with_same_caps(self):
        from unittest.mock import patch
        from nico import candidate_workspace_capture_v1 as capture

        commit = "a" * 40
        scope = {"repository": "example/project", "commit_sha": commit,
                 "run_id": "synthetic-run"}
        # Keep scope values explicit where the pinned producer requires them.
        scope.update({key: scope.get(key, "synthetic") for key in capture.scope_of(scope)})
        data = b"assert True\n" + b"len([])\n" * 500
        import hashlib
        oid = hashlib.sha1(b"blob " + str(len(data)).encode() + b"\0" + data,
                           usedforsecurity=False).hexdigest()
        paths = ("one.py", "two.py")
        candidates = [{"candidate_id": name, "category": "static",
                       "evidence_quality": "exact_source", "exact_commit_sha": commit,
                       "source_path": name, "line": 1, "rule_id": "B101"} for name in paths]

        def call():
            return capture.capture_candidates(
                candidates, scope,
                lambda _deadline, _ordered: {name: (oid, len(data)) for name in paths},
                lambda _oid, _size, _deadline: data,
                clock=lambda: 0,
            )

        with patch.object(capture, "OUTPUT_LIMIT", 36_000):
            with patch.object(capture, "project_candidate_lines", side_effect=lambda obs, _lines: obs):
                unsliced = call()
            sliced = call()
        self.assertEqual(unsliced["observations"], {})
        self.assertEqual(set(sliced["observations"]), set(paths))
        self.assertEqual(sliced["source_bytes_read"], unsliced["source_bytes_read"])
        self.assertEqual(sliced["candidate_record_count"], unsliced["candidate_record_count"])
        self.assertLessEqual(len(capture.encoded(sliced)), 36_000)
