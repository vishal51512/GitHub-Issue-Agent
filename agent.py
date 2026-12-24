"""Read-only GitHub issue discovery and planning."""
import argparse
from planner import refine
from digest import difficulty, send_report
import base64
import collections
import json
import math
import os
import re
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache
from pathlib import PurePosixPath
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode
from urllib.request import build_opener, HTTPRedirectHandler, Request


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


class GitHub:
    def __init__(self, repo):
        if not re.fullmatch(r'[\w-]+/[\w.-]+', repo, re.ASCII) or repo.split('/')[1] in ('.', '..'):
            raise ValueError("Use owner/repository")
        self.repo = repo
        self.client = build_opener(NoRedirect)

    def get(self, endpoint='', **params):
        url = 'https://api.github.com/repos/' + self.repo + endpoint
        if params:
            url += '?' + urlencode(params)
        req = Request(url, headers={'Accept': 'application/vnd.github+json'})
        token = os.getenv('GITHUB_TOKEN') or os.getenv('GH_TOKEN')
        if token:
            req.add_unredirected_header('Authorization', 'Bearer ' + token)
        try:
            with self.client.open(req, timeout=25) as response:
                return json.load(response)
        except HTTPError as err:
            hint = {301: 'Check the current repository name', 401: 'Check GITHUB_TOKEN',
                    404: 'Check repository, issue number and access',
                    403: 'Check permissions or API rate limit', 429: 'Retry later'}
            raise ValueError(f'GitHub HTTP {err.code} at {endpoint or self.repo}. '
                             + hint.get(err.code, err.reason)) from err

    @lru_cache(maxsize=64)
    def source(self, sha):
        blob = self.get('/git/blobs/' + sha)
        return base64.b64decode(blob['content']).decode('utf8').splitlines()

    def issues(self, limit, label=None):
        options = dict(state='open', per_page=100)
        if label:
            options['labels'] = label
        while True:
            page = self.get('/issues', **options)
            for item in page:
                if 'pull_request' not in item and item['state'] == 'open':
                    yield item
                    limit -= 1
                    if not limit:
                        return
            if len(page) < 100:
                return
            options['page'] = options.get('page', 1) + 1


STOP = set("""this that with from and for the when then not can have should would could
into are was been any but does add new issue request please using how use support
expected actual behavior error bug feature fix test tests src file files github com
https http www org python version code more like what which all only also need
there out get has its will see example""".split())
SOURCE = set("""py js jsx ts tsx mjs cjs vue svelte css scss html go rs java kt swift rb php
c cpp cc h hpp cs sh sql lua dart ex exs scala clj r zig yaml yml toml json md rst""".split())


def words(s):
    return set(re.findall(r'[a-z][a-z0-9]+', re.sub(r'([a-z])([A-Z])', r'\1 \2', s).lower())) - STOP


def requirements(issue):
    body = re.sub(r'<!--.*?-->|\x60\x60\x60.*?\x60\x60\x60', '', issue.get('body') or '', flags=re.S)
    lines = []
    for line in body.splitlines():
        if line.startswith('#'):
            continue
        task = bool(re.match(r'\s*[-*] \[ \]', line))
        line = re.sub(r'^\s*(?:[-*] )?(?:\[ \] )?', '', line).strip()
        if len(line) < 8 or line.lower() in ('_no response_', 'steps to reproduce'):
            continue
        priority = 2 if task else int(bool(re.search(
            r'\b(should|must|expected|instead|ensure|allow|want|needs?|avoid|support)\b', line, re.I)))
        lines.append((priority, line[:350]))
    selected = sorted(range(len(lines)), key=lambda i: -lines[i][0])[:4]
    return list(dict.fromkeys([issue['title']] + [lines[i][1] for i in sorted(selected)]))


def rank(tree, issue, repo):
    body = issue.get('body') or ''
    title = words(issue['title']) - words(repo)
    query = title | (words(re.sub(r'https?://\S+', '', body)) - words(repo))
    candidates = []
    counts = collections.Counter()
    for node in tree:
        p = PurePosixPath(node['path'])
        if (node['type'] != 'blob' or node.get('mode') == '120000'
                or node.get('size', 0) > 300000 or p.suffix.lower()[1:] not in SOURCE
                or set(p.parts) & {'vendor', 'dist', 'node_modules', 'build', '.venv'}
                or p.name.endswith(('.min.js', 'lock.json'))):
            continue
        match = words(str(p.with_suffix(''))) & query
        counts.update(match)
        candidates.append((node, match))
    result = []
    for node, match in candidates:
        path = node['path']
        basename = PurePosixPath(path).name
        direct = path in body or basename in body
        score = sum((3 if w in title else 1) * math.log(1 + len(candidates)/counts[w])
                    for w in sorted(match)) + 50 * direct
        if score:
            result.append(dict(path=path, sha=node['sha'], score=score, terms=sorted(match),
                               mentioned=direct))
    return sorted(result, key=lambda row: (-row['score'], row['path']))


def analyze(api, issue, tree):
    ranked = rank(tree, issue, api.repo)
    title = words(issue['title']) - words(api.repo)
    query = words(' '.join(requirements(issue))) - words(api.repo)
    phrases = re.findall(r'["`]([^"`\n]{4,80})["`]', issue.get('body') or '')
    docs = bool(title & {'docs', 'documentation', 'readme', 'typo'})
    warnings = []
    def inspect(row):
        try:
            lines = api.source(row['sha'])
        except (ValueError, URLError, TimeoutError) as err:
            return f"Could not read {row['path']} ({err})"
        hits = []
        for n, line in enumerate(lines, 1):
            overlap = words(line) & query
            if overlap:
                weight = len(overlap) + 2 * len(overlap & title)
                if any(line.strip().lower() == phrase.lower() for phrase in phrases):
                    weight += 40
                elif any(phrase.lower() in line.lower() for phrase in phrases):
                    weight += 12
                hits.append((weight, n, line.strip()[:200]))
        hits.sort(key=lambda h: -h[0])
        row['evidence'] = [f'{n} | {line}' for _, n, line in hits[:3]]
        row['score'] += sum(h[0] for h in hits[:3])
    with ThreadPoolExecutor(max_workers=4) as pool:
        warnings.extend(filter(None, pool.map(inspect, ranked[:8])))
    ranked.sort(key=lambda row: -row['score'])
    for row in ranked:
        path = row['path'].lower()
        row['role'] = ('test' if re.search(r'(^|[/_.-])(tests?|specs?)([/_.-]|$)', path)
                       else 'docs' if path.endswith(('.md', '.rst')) else 'implementation')
        del row['sha']
    if docs:
        ranked = [r for r in ranked if r['role'] == 'docs' or r['mentioned']]
    if ranked:
        ranked = [r for r in ranked if r['mentioned'] or r['score'] >= ranked[0]['score'] * (0.6 if docs else 0.25)]
    files = ranked[:4]
    for role in (() if docs else ('implementation', 'test')):
        if not any(f['role'] == role for f in files):
            files.extend([f for f in ranked if f['role'] == role][:1])
    req = requirements(issue)
    for row in files:
        del row['score']

    def first(role, fallback):
        return next((f"`{f['path']}`" for f in files if f['role'] == role), fallback)
    target = first('implementation', 'the responsible module identified by tracing the reported behavior')
    test = first('test', 'a focused test beside the responsible module')
    plan = [f"Capture the requested behavior in {test} and confirm it fails on the current branch. Goal — {req[0]}",
            f"Trace the relevant callers in {target} and confirm the match before editing.",
            f"Implement the smallest change for “{req[0]}” and check each requirement above.",
            f"Run {test} and the surrounding suite. Check existing behavior and document any public API changes."]
    if docs:
        page = first('docs', 'the relevant documentation page')
        plan = [f"Locate the requested section in {page} and check neighboring entries for formatting.",
                f"Update {page} to address “{req[0]}” using the issue details above.",
                "Build the documentation, inspect the rendered section and verify any links."]
    if len(req) == 1:
        warnings.append('Confirm acceptance criteria before implementing. Only the title was extracted.')
    if not files:
        warnings.append('No matching paths. Locate the entry point manually before editing.')
    return dict(number=issue['number'], url=issue['html_url'], requirements=req,
                files=files, plan=plan, warnings=warnings)


def run(api, args):
    if args.issue:
        issue = api.get(f'/issues/{args.issue}')
        if 'pull_request' in issue or issue['state'] != 'open':
            raise ValueError('Choose an open issue, excluding pull requests')
        issues = [issue]
    else:
        issues = list(api.issues(args.limit, args.label))
    result = dict(repository=api.repo, issues=[])
    if args.list or not issues:
        result['issues'] = [dict(number=i['number'], title=i['title'], url=i['html_url'])
                            for i in issues]
        return result
    meta = api.get()
    if not meta.get('size') and not meta.get('pushed_at'):
        snapshot = dict(tree=[], sha='empty')
    else:
        snapshot = None
    snapshot = snapshot or api.get('/git/trees/' + quote(meta['default_branch'], safe=''), recursive=1)
    tree = snapshot['tree']
    roots = collections.Counter(n['path'].split('/')[0] for n in tree
                                if '/' in n['path'] and n['type'] == 'blob')
    result.update(description=meta.get('description'), language=meta.get('language'),
                  branch=meta['default_branch'], tree=snapshot['sha'],
                  directories=dict(roots.most_common(10)), truncated=snapshot.get('truncated', False))
    for issue in issues:
        draft = analyze(api, issue, tree)
        if args.model:
            refine(api, result, issue, draft, args.model)
        draft['difficulty'], draft['reason'] = difficulty(issue)
        result['issues'].append(draft)
    result['issues'].sort(key=lambda i: ('Easy', 'Medium', 'Hard').index(i['difficulty']))
    return result


def markdown(result):
    yield '# ' + result['repository']
    if not result['issues']:
        yield 'No matching open issues.'
    if 'tree' in result:
        yield result['description'] or ''
        yield f"{result['language'] or 'Unknown language'} · {result['branch']} · tree {result['tree'][:10]}"
        yield 'Directories by file count — ' + ', '.join(f'{k} ({v})' for k, v in result['directories'].items())
        if result['truncated']:
            yield '**GitHub returned a partial tree. Suggestions may be incomplete.**'
    for item in result['issues']:
        link = f"[#{item['number']}]({item['url']})"
        if 'title' in item:
            yield f"- {link} {item['title']}"
            continue
        yield f"\n## {link} {item['requirements'][0]}"
        yield f"Estimated difficulty — **{item['difficulty']}** · {item['reason']}"
        yield '\n### Requirements from the issue'
        for req in item['requirements']:
            yield '- ' + req
        for warning in item['warnings']:
            yield '> ' + warning
        yield '\n### Candidate files'
        for f in item['files']:
            reason = 'filename in issue' if f['mentioned'] else ', '.join(f['terms'])
            yield f"- `{f['path']}` ({f['role']}) — {reason}"
            for line in f.get('evidence', []):
                yield '    - `' + line.replace('`', "'") + '`'
        yield '\n### Draft plan'
        for n, step in enumerate(item['plan'], 1):
            yield f'{n}. {step}'


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('repository', help='owner/repo')
    group = parser.add_mutually_exclusive_group()
    group.add_argument('--list', action='store_true', help='list issues without analysis')
    group.add_argument('--issue', type=int, help='plan a specific open issue')
    parser.add_argument('--limit', type=int, help='defaults to 10 for listing or email, 1 for planning')
    parser.add_argument('--model', help='send issue and repository excerpts to this OpenAI model')
    parser.add_argument('--email', action='store_true', help='email yourself a planning report')
    parser.add_argument('--label')
    parser.add_argument('--json', action='store_true')
    args = parser.parse_args()
    if args.email and args.list:
        parser.error('--email requires planning mode')
    if args.model and (args.list or not os.getenv('OPENAI_API_KEY')):
        parser.error('--model requires OPENAI_API_KEY and a planning command')
    if args.issue is not None and (args.issue < 1 or args.label or args.limit is not None):
        parser.error('--issue requires a positive number and excludes --label and --limit')
    if args.limit is None:
        args.limit = 10 if args.list or args.email else 1
    if args.limit < 1:
        parser.error('--limit must be positive')
    try:
        result = run(GitHub(args.repository), args)
    except (ValueError, URLError, TimeoutError) as err:
        parser.exit(1, f'Error — {err}\n')
    output = json.dumps(result, indent=2) if args.json else '\n'.join(markdown(result))
    if args.email:
        try:
            send_report(result, '\n'.join(markdown(result)))
        except (OSError, ValueError) as err:
            parser.exit(1, f'Email failed — {err}\n')
    print(re.sub(r'[\x00-\x08\x0b-\x1f\x7f-\x9f]', '', output))


if __name__ == '__main__':
    main()
