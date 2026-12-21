import unittest
import io
import json
from unittest.mock import patch
from delivery.policy import authorize, api


class PolicyTests(unittest.TestCase):
    def setUp(self):
        self.context = dict(repository='ioh-cloud/ranu', repository_id=1289736831,
                            owner_id=177597577, event='push', ref='refs/heads/main',
                            sha='a' * 40, actor_id=19740134)
        self.pr = dict(number=4, merged_at='now', merge_commit_sha='a'*40,
                       base={'ref':'main'}, head={'sha':'b'*40}, user={'id':19740134})
        self.review = dict(id=1, state='APPROVED', user={'id':19551404}, commit_id='b'*40)

    def test_approved_exact_head(self):
        self.assertEqual(authorize('ranu', self.context, [self.pr], {4:[self.review]})['kind'], 'lead-reviewed-pr')

    def test_member_direct_push_denied(self):
        with self.assertRaises(ValueError): authorize('ranu', self.context, [], {})

    def test_stale_approval_denied(self):
        self.review['commit_id']='c'*40
        with self.assertRaises(ValueError): authorize('ranu', self.context, [self.pr], {4:[self.review]})

    def test_dismissed_approval_denied(self):
        dismissed=dict(self.review, id=2, state='DISMISSED')
        with self.assertRaises(ValueError): authorize('ranu', self.context, [self.pr], {4:[self.review,dismissed]})

    def test_owner_exception_is_explicit(self):
        self.context['actor_id']=19551404
        self.assertEqual(authorize('ranu', self.context, [], {})['kind'], 'owner-change-exception')

    def test_owner_merge_does_not_bypass_review_of_member_change(self):
        self.context['actor_id']=19551404
        with self.assertRaises(ValueError): authorize('ranu', self.context, [self.pr], {})

    def test_identity_confusion_denied(self):
        self.context.update(actor_id=19551404, repository_id=1223047868)
        with self.assertRaises(ValueError): authorize('ranu', self.context, [], {})

    def test_pr_cannot_authorize_production(self):
        self.context.update(actor_id=19551404, event='pull_request')
        with self.assertRaises(ValueError): authorize('ranu', self.context, [], {})

    @patch.dict('os.environ',{'GH_TOKEN':'unit-test-only'})
    @patch('delivery.policy.urllib.request.urlopen')
    def test_api_reads_all_review_pages(self,open_url):
        first=io.StringIO(json.dumps([self.review]));first.headers={'Link':'<https://api.github.com/next?page=2>; rel="next"'}
        last=io.StringIO(json.dumps([dict(self.review,id=2,state='CHANGES_REQUESTED')]));last.headers={}
        open_url.side_effect=[first,last]
        reviews=api('first')
        with self.assertRaises(ValueError):authorize('ranu',self.context,[self.pr],{4:reviews})
        self.assertEqual(open_url.call_count,2)

    @patch.dict('os.environ',{'GH_TOKEN':'unit-test-only'})
    @patch('delivery.policy.urllib.request.urlopen')
    def test_api_does_not_send_token_to_other_pagination_origin(self,open_url):
        first=io.StringIO('[]');first.headers={'Link':'<https://example.invalid/next>; rel="next"'}
        open_url.return_value=first
        with self.assertRaises(ValueError):api('first')
        self.assertEqual(open_url.call_count,1)


if __name__=='__main__': unittest.main()
