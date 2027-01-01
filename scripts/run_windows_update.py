"""Task Scheduler entry point. Preview by default; --apply also requires local enabled=true."""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import uuid
from datetime import datetime, time, timezone, timedelta
from pathlib import Path

from collection_pipeline import collect_generation, recheck_december_consent, validate_queries
from git_pipeline import GitRepository, valid_sha
from pipeline_common import (COLLECTION_FILES, JST, PipelineError, load_json, digest, parse_json,
                             read_bytes, timestamp, history_day, HISTORY_JST_FROM, history_preserved, sha256)
from rakuten_client import RakutenClient, validate_proxy
from windows_credentials import affiliate_proof, read_windows_credentials
from output_policy import OutputPolicy
from recovery_lock import recoverable_lock

REPOSITORY_URL = 'https://github.com/noranamani/noranamani-gadget-deals.git'
CODE_ROOT = Path(__file__).resolve().parents[1]


def load_config(path: Path) -> dict:
    cfg = load_json(path)
    allowed = {'enabled', 'runtime_dir', 'proxy_url', 'ca_bundle', 'affiliate_proof'}
    if (not isinstance(cfg, dict) or set(cfg) - allowed or type(cfg.get('enabled')) is not bool
            or not isinstance(cfg.get('runtime_dir'), str) or not isinstance(cfg.get('proxy_url'), str)):
        raise PipelineError('LOCAL_CONFIGURATION_INVALID')
    validate_proxy(cfg['proxy_url'])
    runtime = Path(os.path.expandvars(cfg['runtime_dir'])).expanduser()
    if not runtime.is_absolute() or '%' in str(runtime) or '$' in str(runtime):
        raise PipelineError('RUNTIME_PATH_INVALID')
    runtime = runtime.resolve()
    if runtime.is_relative_to(CODE_ROOT) or CODE_ROOT.is_relative_to(runtime):
        raise PipelineError('RUNTIME_MUST_BE_SEPARATE')
    cfg['runtime_dir'] = runtime
    for name in ('ca_bundle', 'affiliate_proof'):
        value = cfg.get(name)
        cfg[name] = Path(os.path.expandvars(value)).expanduser().resolve() if value else None
    return cfg


def require_start_window(now: datetime) -> None:
    local = now.astimezone(JST).time().replace(tzinfo=None)
    if not time(6, 10) <= local <= time(6, 20):
        raise PipelineError('OUTSIDE_COLLECTION_START_WINDOW')


def require_finish_window(now: datetime, started: datetime) -> None:
    if (now.astimezone(JST).date() != started.astimezone(JST).date()
            or not time(6, 10) <= now.astimezone(JST).time().replace(tzinfo=None) <= time(6, 25)):
        raise PipelineError('COLLECTION_DEADLINE_EXCEEDED')


def require_push_window(now: datetime, started: datetime, expiry: str) -> None:
    require_finish_window(now, started)
    # Reserve the Git subprocess timeout before 06:25; never start a late push.
    if now.astimezone(JST).time().replace(tzinfo=None) > time(6, 23, 30):
        raise PipelineError('INSUFFICIENT_PUSH_TIME')
    if timestamp(expiry) <= now:
        raise PipelineError('AFFILIATE_PROOF_EXPIRED')


def catch_up_open(now):
    """Leave five minutes for collection and the existing publisher's 15-minute budget."""
    local = now.astimezone(JST)
    end = time(23, 40) if local.date() >= HISTORY_JST_FROM else time(9, 10)
    return time(6, 10) <= local.time() <= end


class MissedCollection:
    """One unstarted business day. The regular job keeps its original limits."""
    def __init__(self, now, state, base, source):
        self.base = base
        self.start = now
        local = now.astimezone(JST)
        row = state.row('collection')
        legacy = local.date() < HISTORY_JST_FROM
        if (local.time() <= time(6, 25) or not catch_up_open(now)
                or (legacy and local.time() > time(8, 59, 30))):
            raise PipelineError('MISSED_COLLECTION_WINDOW')
        if (state.value['date'] != local.date().isoformat() or state.value['generation']
                or row['attempts'] != 0 or row['writeIntent'] or row['startedAt']
                or row['status'] not in ('pending', 'failed')
                or row['lastFailureCode'] not in (None, 'MISSED_COLLECTION_WINDOW',
                    'GIT_COMMAND_FAILED', 'GIT_UNAVAILABLE_OR_TIMEOUT', 'RECOVERY_BACKOFF',
                    'PUBLICATION_SOURCE_CHANGED', 'GIT_RATE_LIMITED')
                or any(state.row(k)['status'] != 'pending'
                       for k in ('daily_editorial', 'site_build', 'publication'))
                or (state.root/'dispatch'/(state.value['date']+'.json')).exists()):
            raise PipelineError('STAGE_RESULT_UNCONFIRMED')
        status = load_json(source/'data/collection-status.json')
        product = load_json(source/'data/products.json')
        history = load_json(source/'data/history.json')
        today = history_day(now).isoformat()
        if (timestamp(status['collectedAt']).astimezone(JST).date() >= local.date()
                or product['updatedAt'] != status['collectedAt']
                or status.get('productsSha256') != digest(source/'data/products.json')
                or status.get('historySha256') != digest(source/'data/history.json')
                or any(point['date'] >= today for series in history.values() for point in series)):
            raise PipelineError('COLLECTION_GENERATION_MISMATCH')
        self.end = local + timedelta(minutes=5)
        if legacy:
            self.end = min(self.end, local.replace(hour=9, minute=3, second=0, microsecond=0))

    def verify_unreleased(self, repo, runtime):
        # Recheck under the collection lock, including a detached/partially
        # saved collection whose daily ledger might have been restored.
        runs = runtime / 'runs'
        day = self.start.astimezone(JST).date()
        if runs.exists() and any(datetime.fromtimestamp(p.stat().st_mtime, JST).date() >= day
                                 for p in runs.iterdir() if p.is_dir()):
            raise PipelineError('STAGE_RESULT_UNCONFIRMED')
        confirm_prior_release(repo, self.base, day)

    def check(self, now, *, starting=False, pushing=False):
        if now < self.start or now > self.end:
            raise PipelineError('COLLECTION_DEADLINE_EXCEEDED')
        local = now.astimezone(JST)
        if starting and local.date() < HISTORY_JST_FROM and local.time() > time(8, 59, 30):
            raise PipelineError('MISSED_COLLECTION_WINDOW')
        if pushing and now + timedelta(seconds=90) > self.end:
            raise PipelineError('INSUFFICIENT_PUSH_TIME')


def confirm_prior_release(repo, base, day):
    branch = 'refs/heads/cloudflare-release'
    repo.run('fetch', '--no-tags', 'origin', branch)
    tip = repo.run('rev-parse', 'FETCH_HEAD').decode('ascii').strip()
    if not valid_sha(tip):
        raise PipelineError('CF_SOURCE_MISMATCH')
    release = parse_json(repo.run('show', tip + ':site/release-status.json'))
    if (not isinstance(release, dict) or
            timestamp(release.get('collectedAt')).astimezone(JST).date() >= day
            or repo.run('ls-remote', 'origin', branch).decode('ascii').split() != [tip, branch]
            or repo.remote_tip() != base):
        raise PipelineError('PUBLICATION_SOURCE_CHANGED')


def sealed_generation(root):
    return {Path(f).stem.replace('-', '_'): digest(root / f) for f in COLLECTION_FILES}


def resume_staged(cfg, state, source, repo, base, clock):
    """Only complete, verified, locally staged files with no Git send intent.
    Once the write boundary was reached the only possible recovery is to
    compare the remote generation. Never repeat an API call or an uncertain push.
    """
    from publication_pipeline import validate_collection
    row = state.row('collection')
    now = clock()
    local = now.astimezone(JST)
    if (state.value['date'] != local.date().isoformat() or state.value['generation']
            or row['attempts'] != 1 or row['writeIntent'] or row['commit'] != base
            or row['status'] not in ('running', 'failed')
            or set(row['outputSha256']) != {'products', 'history', 'collection_status'}
            or any(state.row(k)['status'] != 'pending'
                   for k in ('daily_editorial', 'site_build', 'publication'))
            or (state.root / 'dispatch' / (state.value['date']+'.json')).exists()):
        raise PipelineError('STAGE_RESULT_UNCONFIRMED')
    if row['nextRetryAt'] is not None and now < timestamp(row['nextRetryAt']):
        raise PipelineError('RECOVERY_BACKOFF')
    root = cfg['runtime_dir']
    with recoverable_lock(root):
        candidates = [p for p in (root/'runs').iterdir() if p.is_dir() and
                      datetime.fromtimestamp(p.stat().st_mtime, JST).date() >= local.date()]
        if len(candidates) != 1 or not re.fullmatch('[a-f0-9]{32}', candidates[0].name):
            raise PipelineError('STAGE_RESULT_UNCONFIRMED')
        store = candidates[0] / 'store'
        pointer = load_json(store / 'CURRENT.json')
        selected = pointer.get('generation')
        if not isinstance(selected, str) or not re.fullmatch('generations/[a-f0-9]{32}', selected):
            raise PipelineError('RECOVERY_STATE_INVALID')
        saved = store / selected
        if (saved.resolve() != saved or sealed_generation(saved) != row['outputSha256']
                or pointer.get('sha256') != {f: digest(saved/f) for f in COLLECTION_FILES}):
            raise PipelineError('RECOVERY_GENERATION_CHANGED')
        # Use the already verified archive of this exact base for configuration.
        snapshot = source.parent / 'saved-collection'
        shutil.copytree(source/'config', snapshot/'config')
        (snapshot/'data').mkdir()
        for f in COLLECTION_FILES:
            shutil.copyfile(saved/f, snapshot/f)
        if sealed_generation(snapshot) != row['outputSha256']:
            raise PipelineError('RECOVERY_GENERATION_CHANGED')
        products, history, status, _ = validate_collection(snapshot, now)
        if (status['sourceCommit'] != base or
                status['historyPreservation'] != history_preserved(load_json(source/'data/history.json'), history)
                or timestamp(status['collectedAt']) < timestamp(row['startedAt']) - timedelta(minutes=5)):
            raise PipelineError('RECOVERY_GENERATION_CHANGED')
        credentials = read_windows_credentials()
        proof = affiliate_proof(cfg['affiliate_proof'], credentials, now)
        if (proof.get('verified') is not True or timestamp(proof['expiresAt']) !=
                timestamp(status['affiliateVerificationExpiresAt'])):
            raise PipelineError('AFFILIATE_CONFIRMATION_REQUIRED')
        policy = OutputPolicy(credentials)
        # The initial run already verified every URL against the live API
        # before sealing this exact triple. Do not create new API approval
        # from a local file or transfer trust to altered product bytes.
        for item in [item for group in products['categories'] for item in group['items']] + products['deals']:
            policy.check_tracking_url(item['url'])
        policy.reject(history, 'history')
        policy.reject(status, 'status')
        confirm_prior_release(repo, base, local.date())
        files = {f: read_bytes(snapshot/f) for f in COLLECTION_FILES}
        if any(sha256(data) != row['outputSha256'][Path(f).stem.replace('-', '_')]
               for f, data in files.items()):
            raise PipelineError('RECOVERY_GENERATION_CHANGED')
        commit = repo.prepare_commit(base, files, 'collection')

        def before_push():
            at = clock()
            validate_collection(snapshot, at)
            recheck_december_consent(cfg['affiliate_proof'], status, at)
            if (at < now or at.astimezone(JST).date() != local.date() or
                    at + timedelta(seconds=90) >= min(timestamp(proof['expiresAt']),
                                                      timestamp(status['collectedAt']) + timedelta(hours=3))):
                raise PipelineError('INSUFFICIENT_PUSH_TIME')
            state.checkpoint('collection', commit=commit, write_intent=True)

        repo.push_if_unchanged(base, commit, before_push=before_push)


def run_update(cfg: dict, apply: bool, clock=lambda: datetime.now(timezone.utc), *,
               missed=None, ledger=None, reserve=None) -> dict:
    if apply and not cfg['enabled']:
        raise PipelineError('PRODUCTION_DISABLED')
    started = clock()
    if apply:
        if missed is None:
            require_start_window(started)
        else:
            missed.check(started, starting=True)
    with recoverable_lock(cfg['runtime_dir']):
        credentials = read_windows_credentials()
        verification = affiliate_proof(cfg['affiliate_proof'], credentials, started)
        if apply and not verification['verified']:
            raise PipelineError('AFFILIATE_CONFIRMATION_REQUIRED')
        bare = cfg['runtime_dir'] / 'repository.git'
        created = not bare.exists()
        bare.mkdir(exist_ok=True)
        repo = GitRepository(bare, cfg['proxy_url'], cfg['ca_bundle'])
        if created:
            repo.run('init', '--bare')
            repo.run('remote', 'add', 'origin', REPOSITORY_URL)
        if (repo.run('rev-parse', '--is-bare-repository').strip() != b'true'
                or repo.run('remote', 'get-url', 'origin').decode().strip() != REPOSITORY_URL):
            raise PipelineError('RUNTIME_REPOSITORY_INVALID')
        base = repo.fetch_main()
        if missed is not None and (not apply or base != missed.base):
            raise PipelineError('PUBLICATION_SOURCE_CHANGED')
        if missed is not None:
            missed.verify_unreleased(repo, cfg['runtime_dir'])
            missed.check(clock(), starting=True)
        if reserve is not None:
            reserve(base)
        run = cfg['runtime_dir'] / 'runs' / uuid.uuid4().hex
        source = run / 'input'
        repo.archive(base, source)
        queries = load_json(source / 'config/queries.json')
        validate_queries(queries)
        client = RakutenClient(credentials, cfg['proxy_url'], 2 * len(queries), cfg['ca_bundle'])
        if apply:
            original_call = client.__call__
            def requester(params):
                if missed is None:
                    require_finish_window(clock(), started)
                else:
                    missed.check(clock(), starting=not client.events)
                return original_call(params)
        else:
            requester = client
        result = collect_generation(source, run / 'store', requester, verification, started,
                                    base, credentials.values(), output_policy=(client.output_policy
                                    if isinstance(client.output_policy, OutputPolicy) else None))
        result['pushed'] = False
        if apply:
            if missed is None:
                require_finish_window(clock(), started)
            else:
                missed.check(clock())
            if timestamp(verification['expiresAt']) <= clock():
                raise PipelineError('AFFILIATE_PROOF_EXPIRED')
            generation = Path(result['generation'])
            files = {name: read_bytes(generation / name) for name in COLLECTION_FILES}
            if ledger is not None:
                if not isinstance(client.output_policy, OutputPolicy):
                    raise PipelineError('UNVERIFIED_TRACKING_URL')
                # The API phase is complete. The push has not been attempted.
                ledger.checkpoint('collection', commit=base, outputs=sealed_generation(generation))
            commit = repo.prepare_commit(base, files, 'collection')
            def before_push():
                recheck_december_consent(cfg['affiliate_proof'], result['status'], clock())
                if missed is None:
                    require_push_window(clock(), started, verification['expiresAt'])
                else:
                    missed.check(clock(), pushing=True)
                    if timestamp(verification['expiresAt']) <= clock() + timedelta(seconds=90):
                        raise PipelineError('AFFILIATE_PROOF_EXPIRED')
                if ledger is not None:
                    ledger.checkpoint('collection', commit=commit, write_intent=True)
            repo.push_if_unchanged(base, commit, before_push=before_push)
            result.update(pushed=True, commit=commit)
        return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--config', type=Path, required=True)
    parser.add_argument('--apply', action='store_true')
    args = parser.parse_args()
    try:
        result = run_update(load_config(args.config), args.apply)
        print(json.dumps({'status': 'pushed' if result['pushed'] else 'prepared_only',
                          'categories': len(result['status']['categories'])}))
        return 0
    except PipelineError as exc:
        print('WINDOWS_UPDATE_STOPPED: ' + str(exc))
        return 1
    except Exception:
        print('WINDOWS_UPDATE_STOPPED: INTERNAL_ERROR')
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
