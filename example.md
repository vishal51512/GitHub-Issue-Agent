# pallets/flask
The Python micro framework for building web applications.
Python · main · tree 49943b5a94
Directories by file count — docs (87), tests (61), examples (42), src (26), .github (9), .devcontainer (2)

## [#6146](https://github.com/pallets/flask/issues/6146) Add Cloudflare to Flask Hosting Platforms docs?
Estimated difficulty — **Easy** · Appears to be a focused documentation change

### Requirements from the issue
- Add Cloudflare to Flask Hosting Platforms docs?
- Cloudflare workers supports deploying Flask applications. We have the following short guide for deploying Flask workers:
- https://developers.cloudflare.com/workers/languages/python/packages/flask/
- Could we add a link to this page to the "Hosting Platforms" section of the docs?

### Candidate files
- `docs/deploying/index.rst` (docs) — deploying, docs
    - `57 | Hosting Platforms`
    - `24 | The primary goal of these docs is to familiarize you with the concepts`
    - `77 | You'll probably need to :doc:'proxy_fix' when using most hosting`

### Draft plan
1. Locate the requested section in `docs/deploying/index.rst` and check neighboring entries for formatting.
2. Update `docs/deploying/index.rst` to address “Add Cloudflare to Flask Hosting Platforms docs?” using the issue details above.
3. Build the documentation, inspect the rendered section and verify any links.
