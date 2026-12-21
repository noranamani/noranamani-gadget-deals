"""One owner-authorized, non-price addition to the verified Dec 21 release.

Use the existing serialized manual channel. No product acquisition, freshness
exception, changes to UTC collection times, or daily-success attestation.
"""
import os
from datetime import datetime
from pathlib import Path
from hashlib import sha256
import shutil
import subprocess
import sys
import tempfile

import cloudflare_preview as cf
import cloudflare_receipt as cr
import reviewed_guides as guides
from git_pipeline import GitRepository
from pipeline_common import JST, PipelineError, load_json, write_json

RELEASE = '1c7fc381c446a60cc19aff584733365bb17303a8'
ORIGINAL = '4e83f9199683b3344e0d1cd5362ab579e8c490fa'
BASE_RUN = 50684579248
# Only these exact independently reviewed output bytes are permitted.
ALLOWED = {
    'category-usb-c-hub.html': '055b48f0bf6f88904147de607c732141e164f1cff12e6206ea8666fe38f5345c',
    'comparison-mobile-router-simfree.html': '68dd890b7e830e099d43f64bd8522a045be5f2f37ba53fb33a6427daddd1b8ae',
    'guide-family-data.html': '90e0a1d63a332f55c4882839b9bb67cbce79a15cb5601dfa3781fcf250ba9f14',
    'guide-hub-display.html': 'da69ebeda2688362ce949cd41e7237ee5b25d098457cae1c6b24dfa7c7cef01f',
    'index.html': '03dc80c706f186d367a0fec077235fdb8a878e2f668224c1a038b0f14ff8f84d',
    'product-selector.html': '766bfe70072c289f6d0494c2c5aeb7d1d086c00e76b1e17289f750edcd2a8d34',
    'sim-optimizer.html': '471b90e4cbbf81ed75c302c0cae59d9d105f2dbace49d115f0ee37c214fe04a3',
    'sitemap.xml': '59be3c171a3a01daadeaf02624c1cac50b225c54e7ab2d5c0156efa6c945ccc7',
}


def require(condition, code):
    if not condition:
        raise PipelineError(code)


def check_scope(env, current, tip):
    require(env.get('GITHUB_EVENT_NAME') == 'workflow_dispatch'
            and env.get('GITHUB_RUN_ATTEMPT') == '1'
            and env.get('GITHUB_REF') == 'refs/heads/main'
            and env.get('GITHUB_REPOSITORY') == 'noranamani/noranamani-gadget-deals'
            and current.astimezone(JST).date().isoformat() == '2026-12-21'
            and tip == RELEASE, 'GUIDE_MAINTENANCE_NOT_AUTHORIZED')


def approved_files(site, docs):
    original = cf.paths_in(site)
    new = {g.filename for g in guides.GUIDES}
    require(not new & original and {p.name for p in docs.glob('*.html')} ==
            {n for n in original if n.endswith('.html')} | new, 'GUIDE_SET_CHANGED')
    changes = {}
    for name in sorted(original | new):
        if not name.endswith('.html') and name != 'sitemap.xml':
            continue
        if name in new:
            # There were no ad materials in the reviewed reader copies.
            data = (docs / name).read_bytes().replace(b'\r\n', b'\n')
            require(b'.afl.rakuten.co.jp/' not in data, 'GUIDE_AD_UNEXPECTED')
        else:
            old = (site / name).read_bytes()
            if name == 'sitemap.xml':
                addition = ''.join(f'<url><loc>{cf.canonical_url(g.filename)}</loc></url>'
                                   for g in guides.GUIDES)
                end = b'</urlset>'
            else:
                addition = guides.related(name)
                end = b'</main>'
            if not addition:
                continue
            require(old.count(end) == 1 and addition.encode() not in old, 'GUIDE_TARGET_CHANGED')
            data = old.replace(end, addition.encode() + end)
        require(sha256(data).hexdigest() == ALLOWED.get(name), 'GUIDE_BYTES_CHANGED')
        changes[name] = data
    require(changes.keys() == ALLOWED.keys(), 'GUIDE_TARGET_MISSING')
    return changes


def prepare(root, checkout):
    repo, branch = GitRepository(root), GitRepository(checkout)
    tip = branch.run('rev-parse', 'HEAD').decode().strip()
    check_scope(os.environ, datetime.now(JST), tip)
    source = repo.run('rev-parse', 'HEAD').decode().strip()
    require(source == os.environ['GITHUB_SHA'] and cr.official(root)
            and not branch.run('status', '--porcelain')
            and repo.run('merge-base', ORIGINAL, source).decode().strip() == ORIGINAL
            and not repo.run('diff', '--name-only', ORIGINAL, source, '--', 'data', 'config', 'note'),
            'GUIDE_SOURCE_CHANGED')
    site = checkout / 'site'
    status = load_json(site / 'release-status.json')
    provenance = checkout / cr.PROVENANCE
    require(status.get('sourceCommit') == ORIGINAL and load_json(provenance).get('runId') == BASE_RUN,
            'GUIDE_PARENT_INVALID')
    cr.audit_existing(root, checkout, repo, cr.live_fetcher())
    # Build only a reference in a disposable folder. The existing price-bearing
    # pages themselves are never replaced from this build.
    with tempfile.TemporaryDirectory() as tmp:
        copy = Path(tmp)
        for name in ('scripts', 'data', 'config', 'docs'):
            shutil.copytree(root / name, copy / name)
        for tool in ('build_site', 'validate'):
            subprocess.run([sys.executable, '-B', '-X', 'utf8', 'scripts/' + tool + '.py'],
                           check=True, cwd=copy, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        docs = copy / 'docs'
        cf.apply_production_seo(docs, {p.name for p in docs.glob('*.html')})
        changes = approved_files(site, docs)
    for name, content in changes.items():
        (site / name).write_bytes(content)
    # This writer is attested under its actual run ID. It cannot supply
    # the "Cloudflare bundle/live" steps required for a daily Windows receipt.
    write_json(site / 'release-status.json', {**status, 'sourceCommit': source})
    cr.write_provenance(site, source, os.environ['GITHUB_RUN_ID'], provenance)
    cr.validate_tree(root, cf.paths_in(site), checkout, source, repo)
    require(load_json(site / 'release-status.json') == {**status, 'sourceCommit': source},
            'GUIDE_METADATA_CHANGED')
    check_scope(os.environ, datetime.now(JST), tip)
    print('GUIDE_STATIC_ONLY: 5 related blocks, sitemap, 2 approved articles. No daily success claim.')


if __name__ == '__main__':
    prepare(Path.cwd(), Path(os.environ['RUNNER_TEMP']) / 'cf-release')
