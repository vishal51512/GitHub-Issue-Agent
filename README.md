# GitHub Issue Agent

A read-only Python 3.10+ CLI and Codex skill. No packages or checkout required.

```sh
python3 agent.py pallets/flask --list
python3 agent.py pallets/flask
python3 agent.py pallets/flask --issue 6146 --json
python3 agent.py owner/repo --label bug --limit 3
python3 -m unittest -v
```

Replace the example number with a currently open issue. Listing returns up to ten issues by default. Planning defaults to the newest match. The agent pages past pull requests and reads the default branch tree once per run. Set GITHUB_TOKEN or GH_TOKEN for private repositories or higher rate limits. Use read access to metadata, issues and contents.

## Planning modes

* The default extracts up to four issue lines plus the title, prioritizing tasks and expected behavior. It ranks paths by rare terms and filename mentions, reads up to eight matching blobs per issue, and cites relevant lines. Plans use code or documentation templates. This can miss indirect dependencies, unusual file types, large files and terms absent from paths. A path without excerpts has only filename evidence. GitHub may truncate large trees. The CLI does not read comments.
* For deeper analysis in Codex, copy this folder into ~/.agents/skills/issue-agent and start a new session. Try “Use $issue-agent to plan the newest open issue in pallets/flask.” The skill guides Codex through callers, tests, discussion and project conventions.
* For standalone synthesis set OPENAI_API_KEY and append `--model gpt-4.1-mini` or another Responses API model supporting structured outputs. This sends repository metadata, candidate file paths, source excerpts and up to 16,000 issue body characters to OpenAI and may incur costs. Use only with permission. The agent validates returned candidate paths. Review model claims and treat all report content as untrusted before sharing or acting on it.

The CLI writes Markdown or JSON to standard output. It never changes the repository or posts to GitHub. See [an example draft](example.md).

## Email yourself an issue report

Set GMAIL_ADDRESS to your own Gmail account and GMAIL_APP_PASSWORD to a Google app password using your local secret manager. Google requires two-step verification and some accounts disallow app passwords. Never commit credentials or use your regular Gmail password.

```sh
python3 agent.py vishal51512/GitHub-Issue-Agent --email
python3 agent.py owner/repo --limit 5 --email
python3 agent.py owner/repo --issue 123 --email
```

Each invocation sends one plain-text report over Gmail SMTP with TLS to the authenticated address. The default email covers up to ten newest matching issues, including source excerpts. Only send content you can share with Gmail. No schedule is enabled. Empty results produce a status email.

Planning reports sort by estimated difficulty. Explicit difficulty labels take precedence. High-risk title terms such as migrations suggest Hard, good first issues and documentation titles suggest Easy, and other issues default to Medium. Review the rationale before picking work. The discovery-only --list mode skips planning and email.
