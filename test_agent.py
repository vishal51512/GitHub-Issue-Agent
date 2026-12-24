import io
import json
import os
import unittest
from unittest.mock import Mock, patch

from agent import GitHub, analyze, requirements, run
from planner import refine


def ticket(title='Cache expires early', body='- [ ] Cache must honor expiry'):
    return dict(title=title, body=body, number=42, state='open', html_url='https://github.com/a/b/issues/42')


def tree(*paths):
    return [dict(path=p, sha=p, type='blob') for p in paths]


class Tests(unittest.TestCase):
    def setUp(self):
        self.api = GitHub('a/b')
        self.api.source = Mock(return_value=['def cache_expiry():'])

    def test_paging(self):
        self.api.get = Mock(side_effect=[[dict(ticket(), pull_request={})] * 100,
                                         [dict(ticket(), state='closed'), ticket()]])
        self.assertEqual(list(self.api.issues(1, 'bug')), [ticket()])
        self.api.get.assert_called_with('/issues', state='open', per_page=100, page=2, labels='bug')

    def test_repo(self):
        for repo in ('a/..', 'fake.com/x/y', 'a/b?x'):
            with self.assertRaises(ValueError):
                GitHub(repo)

    def test_closed_or_pr(self):
        for item in (dict(ticket(), state='closed'), dict(ticket(), pull_request={})):
            self.api.get = Mock(return_value=item)
            with self.assertRaises(ValueError):
                run(self.api, Mock(issue=42))

    def test_requirements(self):
        self.assertEqual(requirements(ticket()), ['Cache expires early', 'Cache must honor expiry'])
        self.assertEqual(requirements(ticket(body=None)), ['Cache expires early'])

    def test_source_and_tests(self):
        draft = analyze(self.api, ticket(), tree('src/cache.py', 'tests/test_cache.py', 'vendor/cache.py'))
        self.assertEqual({f['role'] for f in draft['files']}, {'implementation', 'test'})
        self.assertIn('cache_expiry', draft['files'][0]['evidence'][0])
        self.assertIn('tests/test_cache.py', draft['plan'][0])

    def test_docs(self):
        self.api.source.side_effect = lambda p: ['Hosting platforms'] if 'index' in p else []
        draft = analyze(self.api, ticket('Update hosting docs', 'Use "Hosting platforms"'),
                        tree('docs/index.rst', 'docs/other.rst', 'hosting.py'))
        self.assertEqual(draft['files'][0]['path'], 'docs/index.rst')
        self.assertIn('Build the documentation', draft['plan'][-1])

    def test_missing_source(self):
        self.api.source.side_effect = TimeoutError()
        draft = analyze(self.api, ticket(), tree('cache.py'))
        self.assertIn('Could not read', draft['warnings'][0])
        self.assertFalse(analyze(self.api, ticket(), tree('foo.py'))['files'])

    @patch.dict(os.environ, OPENAI_API_KEY='fake')
    def test_model(self):
        draft = analyze(self.api, ticket(), tree('cache.py'))
        for path in ('cache.py', 'invented.py'):
            answer = dict(requirements=['Honor expiry'], plan=['Check expiry'], paths=[path], questions=[])
            response = dict(output=[dict(content=[dict(type='output_text', text=json.dumps(answer))])])
            self.api.client.open = Mock(return_value=io.BytesIO(json.dumps(response).encode()))
            if path == 'cache.py':
                refine(self.api, {}, ticket(), draft, 'model')
                self.assertEqual(draft['plan'], ['Check expiry'])
            else:
                with self.assertRaises(ValueError):
                    refine(self.api, {}, ticket(), draft, 'model')


class DigestTests(unittest.TestCase):
    def test_difficulty(self):
        from digest import difficulty
        self.assertEqual(difficulty(ticket('Fix docs'))[0], 'Easy')
        self.assertEqual(difficulty(ticket())[0], 'Medium')
        self.assertEqual(difficulty(ticket('Fix race condition'))[0], 'Hard')
        item = dict(ticket('Fix docs'), labels=[{'name': 'difficulty: hard'}])
        self.assertEqual(difficulty(item)[0], 'Hard')

    @patch.dict(os.environ, GMAIL_ADDRESS='user@gmail.com', GMAIL_APP_PASSWORD='mock')
    @patch('digest.smtplib.SMTP_SSL')
    def test_self_delivery(self, smtp):
        from digest import send_report
        send_report(dict(repository='demo/project', issues=[]), 'No matching open issues.')
        server = smtp.return_value.__enter__.return_value
        msg = server.send_message.call_args.args[0]
        self.assertEqual(msg['To'], 'user@gmail.com')
        self.assertEqual(msg['To'], msg['From'])
        self.assertIn('No matching', msg.get_content())
