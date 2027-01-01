"""Recovery under both clocks. No real network, Git push, or account."""
import json
import os
import shutil
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import Mock, patch

import editorial_push_wakeup as wake
import run_windows_daily as daily
import run_windows_update as update
import test_windows_pipeline as fx
from collection_pipeline import collect_generation
from pipeline_common import (COLLECTION_FILES, JST, PipelineError, digest, history_day,
                             history_preserved, load_json, timestamp, write_json)
from recovery_state import RecoveryState

FIRST = datetime(2027, 1, 1, 11, 31, tzinfo=JST)
DAY = timedelta(days=1)


class Days(fx.TemporarySource):
    def collect_at(self, when, requester):
        proof = {'verified': True, 'expiresAt': (when + DAY).isoformat()}
        result = collect_generation(self.root, self.state, requester, proof, when, fx.SHA, fx.CREDS.values())
        generation = Path(result['generation'])
        for name in COLLECTION_FILES:
            shutil.copyfile(generation/name, self.root/name)
        return load_json(self.root/'data/history.json')

    def test_history_keeps_past_utc_misses_and_two_real_days_in_one_utc_date(self):
        early = FIRST.replace(hour=6, minute=10) - DAY*2
        latest = FIRST.replace(hour=6, minute=10) + DAY
        self.assertEqual(latest.astimezone(timezone.utc).date(), FIRST.astimezone(timezone.utc).date())
        days = (early, FIRST, latest, FIRST.replace(month=1, day=31), FIRST.replace(month=2, day=1),
                FIRST.replace(year=2028, month=2, day=29), FIRST.replace(year=2028, month=3, day=1))
        before = load_json(self.root/'data/history.json')
        expected = ['2026-12-29','2027-01-01','2027-01-02','2027-01-31','2027-02-01','2028-02-29','2028-03-01']
        queries = load_json(self.root/'config/queries.json')
        for i, at in enumerate(days):
            payloads = [fx.response(category=q['id']) for q in queries for _ in range(2)]
            for data in payloads:
                data['items'][0]['itemPrice'] += i
            request = Mock(side_effect=payloads)
            after = self.collect_at(at, request)
            self.assertEqual(request.call_count, 2*len(queries))
            history_preserved(before, after)
            series = after[queries[0]['id']+':0']
            self.assertEqual([p['date'] for p in series[-i-1:]], expected[:i+1])
            self.assertEqual(series[-1]['price'], 1000+i)
            value = load_json(self.root/'data/products.json')
            self.assertEqual(timestamp(value['updatedAt']), at)
            if i:
                self.assertEqual(value['methodology']['historyDateBasis'], 'Asia/Tokyo')
            before = after
        request = Mock()
        with self.assertRaisesRegex(PipelineError, 'DAY_ALREADY_PRESENT'):
            self.collect_at(at + timedelta(hours=1), request)
        request.assert_not_called()

    def test_utc_local_date_and_leap_boundaries(self):
        for local in (FIRST, FIRST.replace(month=12,day=31), FIRST.replace(year=2028,month=2,day=29)):
            for h in (0, 6, 8, 9, 20, 23):
                at = local.replace(hour=h)
                self.assertEqual(history_day(at.astimezone(timezone.utc)), at.date())
        with self.assertRaises(PipelineError):
            history_day(FIRST.replace(tzinfo=None))

    def test_catch_up_is_not_regular_and_cannot_consume_next_day(self):
        self.assertFalse(update.catch_up_open(FIRST.replace(hour=6,minute=9)))
        self.assertTrue(update.catch_up_open(FIRST.replace(hour=23,minute=40)))
        self.assertFalse(update.catch_up_open(FIRST.replace(hour=23,minute=41)))
        with self.assertRaises(PipelineError):
            update.require_start_window(FIRST)
        with self.assertRaises(PipelineError):
            daily.require_recovery_window(FIRST)
        daily.require_recovery_window(FIRST, catch_up=True)

    def test_next_morning_consumes_a_different_bucket(self):
        at = FIRST + DAY
        request = Mock(side_effect=[fx.response(category=q['id']) for q in
                                     load_json(self.root/'config/queries.json') for _ in range(2)])
        self.collect_at(FIRST, request)
        at = at.replace(hour=8, minute=46)
        state = RecoveryState(self.base/'daily', str(at.date()), lambda: at)
        permit = update.MissedCollection(at, state, fx.SHA, self.root)
        permit.check(at, starting=True)
        with self.assertRaises(PipelineError):
            permit.check(at+DAY, starting=True)
        with self.assertRaises(PipelineError):
            update.MissedCollection(FIRST, RecoveryState(self.base/'daily', str(FIRST.date()), lambda: FIRST),
                                    fx.SHA, self.root)


class InterruptedGeneration(fx.TemporarySource):
    def setUp(self):
        super().setUp()
        from output_policy import OutputPolicy
        self.now = FIRST
        (self.root/'scripts').mkdir()
        shutil.copyfile(fx.ROOT/'scripts/build_site.py', self.root/'scripts/build_site.py')
        # Match load_config, which resolves short Windows temp path aliases
        # and the installation's runtime junction before checking descendants.
        self.runtime = self.base.resolve(strict=True) / 'isolated'
        self.cfg = {'enabled':True, 'runtime_dir':self.runtime, 'proxy_url':None,
                    'ca_bundle':None,'affiliate_proof':None}
        self.repository = Mock()
        self.repository.root = self.runtime/'repository.git'
        self.repository.root.mkdir(parents=True)
        self.base_commit = fx.SHA
        self.repository.remote_tip.side_effect = self.repository.fetch_main.side_effect = lambda: self.base_commit
        self.repository.archive.side_effect = lambda sha, dest: shutil.copytree(self.root,dest)
        def run(*cmd):
            if cmd[0] == 'rev-parse':
                return b'true' if cmd[1]=='--is-bare-repository' else b'e'*40
            if cmd[0] == 'show':
                return json.dumps({'collectedAt':(FIRST-2*DAY).isoformat()}).encode()
            if cmd[0] == 'ls-remote':
                return b'e'*40+b' refs/heads/cloudflare-release'
            if cmd[0] == 'fetch':
                return b''
            return update.REPOSITORY_URL.encode()
        self.repository.run.side_effect = run
        def prepare(base, files, kind):
            self.files = files
            return ('b' if kind=='collection' else 'c')*40
        def push(base, commit, before_push):
            self.assertEqual(base, self.base_commit)
            before_push()
            for k,v in self.files.items():
                (self.root/k).write_bytes(v)
            self.base_commit = commit
        self.prepare = prepare
        self.push = push
        self.repository.prepare_commit.side_effect = prepare
        self.repository.push_if_unchanged.side_effect = push
        self.api = Mock()
        self.client = Mock()
        self.client.events = []
        self.client.output_policy = OutputPolicy(fx.CREDS)
        queries = load_json(self.root/'config/queries.json')
        self.budget = 2*len(queries)
        def fetch(params):
            category = queries[len(self.client.events)//2]['id']
            self.client.events.append(True)
            data = fx.response(category=category)
            self.client.output_policy.check_api_items(data['items'])
            return data
        self.client.side_effect = fetch
        stamp=(FIRST-2*DAY).isoformat()
        write_json(self.root/'data/products.json', {'updatedAt':stamp, 'categories':[]})
        write_json(self.root/'data/collection-status.json', {
            'productsSha256': digest(self.root/'data/products.json'),
            'historySha256':digest(self.root/'data/history.json'),'collectedAt':stamp})
        write_json(self.root/'data/editorial.json',{'generatedAt':stamp,'sourceProductsSha256':'e'*64})
        # Build only a local stand-in. The normal suite covers the actual renderer.
        def prepare_bundle(source, output, base, now, *, purpose):
            write_json(output/'bundle'/'publication-manifest.json',{'sourceCommit':base})
        def observed(source, artifact, dest, *args):
            write_json(dest/'windows-release-receipt.json', {'fixture':True})
            return 92
        self.observed = Mock(side_effect=observed)
        self.proof = {'verified':True, 'expiresAt':(FIRST+DAY).isoformat()}
        mocks = [
            patch.object(daily, 'GitRepository', return_value=self.repository),
            patch.object(update, 'GitRepository', return_value=self.repository),
            patch.object(daily, 'read_windows_credentials', return_value=fx.CREDS),
            patch.object(update, 'read_windows_credentials', return_value=fx.CREDS),
            patch.object(update, 'affiliate_proof', return_value=self.proof),
            patch.object(update, 'RakutenClient', return_value=self.client),
            patch.object(daily, 'PublicationAPI', return_value=self.api),
            patch.object(daily, 'prepare_publication', side_effect=prepare_bundle),
            patch.object(daily, 'verify_bundle', return_value={'sourceCommit':'c'*40}),
            patch.object(daily.cloudflare_receipt, 'official', return_value=True),
            patch.object(daily.cloudflare_receipt, 'observe', self.observed),
        ]
        for mock in mocks:
            mock.start()
            self.addCleanup(mock.stop)

    def process(self):
        return daily.orchestrate(self.cfg, lambda:self.now, lambda _:None, recovering=True, catch_up=True)

    def resume(self):
        self.now += timedelta(minutes=20)
        return self.process()

    def abandon_before_send(self):
        self.repository.prepare_commit.side_effect=PipelineError('GIT_COMMAND_FAILED')
        with self.assertRaisesRegex(PipelineError, 'GIT_COMMAND_FAILED'):
            self.process()
        self.assertEqual(self.client.call_count, self.budget)
        self.repository.prepare_commit.side_effect=self.prepare
        run, = (self.runtime/'runs').iterdir()
        os.utime(run, (FIRST.timestamp(),FIRST.timestamp()))
        self.assertFalse(self.ledger()['collection']['writeIntent'])
        return run

    def ledger(self):
        return load_json(self.runtime/'daily/state/2027-01-01.json')['stages']

    def test_snapshot_after_power_loss_resumes_before_send_only(self):
        self.abandon_before_send()
        self.assertTrue(self.resume()['publicationVerified'])
        self.assertEqual(self.client.call_count, self.budget)
        self.assertEqual(self.repository.push_if_unchanged.call_count, 2)
        self.assertEqual(self.ledger()['collection']['attempts'], 1)
        self.assertEqual(self.ledger()['publication']['publicationRunId'], 92)
        self.api.dispatch.assert_not_called()

    def test_tampered_file_or_expired_owner_evidence_never_accepted(self):
        run = self.abandon_before_send()
        self.proof['verified'] = False
        with self.assertRaisesRegex(PipelineError,'AFFILIATE_CONFIRMATION_REQUIRED'):
            self.resume()
        self.proof['verified'] = True
        f, = (run/'store/generations').glob('*/data/products.json')
        f.write_bytes(f.read_bytes()+b' ')
        with self.assertRaisesRegex(PipelineError,'RECOVERY_GENERATION_CHANGED'):
            self.resume()
        self.repository.push_if_unchanged.assert_not_called()
        self.assertEqual(self.client.call_count, self.budget)

    def test_conflict_after_collection_never_overwrites_new_main(self):
        self.abandon_before_send()
        self.base_commit='7'*40
        with self.assertRaisesRegex(PipelineError,'UNCONFIRMED'):
            self.resume()
        self.repository.push_if_unchanged.assert_not_called()
        self.assertEqual(self.client.call_count,self.budget)

    def test_no_second_api_attempt_after_rate_limit(self):
        self.client.side_effect=PipelineError('RAKUTEN_HTTP_429')
        with self.assertRaisesRegex(PipelineError,'429'):
            self.process()
        with self.assertRaisesRegex(PipelineError,'UNCONFIRMED'):
            self.resume()
        self.client.assert_called_once()
        self.repository.push_if_unchanged.assert_not_called()

    def test_reconcile_lost_push_response_without_resend(self):
        def lost(*a,**kw):
            self.push(*a,**kw)
            raise PipelineError('PUSH_RESULT_UNCERTAIN')
        self.repository.push_if_unchanged.side_effect=lost
        with self.assertRaisesRegex(PipelineError,'PUSH_RESULT_UNCERTAIN'):
            self.process()
        self.repository.push_if_unchanged.side_effect=self.push
        self.assertTrue(self.resume()['publicationVerified'])
        self.assertEqual(self.repository.push_if_unchanged.call_count,2)
        self.assertEqual(self.client.call_count,self.budget)

    def test_lost_push_different_valid_remote_not_adopted(self):
        def lost(*a,**kw):
            self.push(*a,**kw)
            raise PipelineError('PUSH_RESULT_UNCERTAIN')
        self.repository.push_if_unchanged.side_effect = lost
        with self.assertRaisesRegex(PipelineError,'PUSH_RESULT_UNCERTAIN'):
            self.process()
        # Still validates as JSON, but it is not the sealed local receipt.
        stamp = self.root/'data/collection-status.json'
        stamp.write_bytes(stamp.read_bytes()+b' ')
        with self.assertRaisesRegex(PipelineError,'RECOVERY_GENERATION_CHANGED'):
            self.resume()
        self.repository.push_if_unchanged.assert_called_once()
        self.assertEqual(self.client.call_count,self.budget)
        self.observed.assert_not_called()

    def test_unconfirmed_write_not_resent(self):
        def lost(base,commit,before_push):
            before_push()
            raise PipelineError('PUSH_RESULT_UNCERTAIN')
        self.repository.push_if_unchanged.side_effect=lost
        with self.assertRaisesRegex(PipelineError,'PUSH_RESULT_UNCERTAIN'):
            self.process()
        with self.assertRaisesRegex(PipelineError,'UNCONFIRMED'):
            self.resume()
        self.repository.push_if_unchanged.assert_called_once()
        self.assertEqual(self.client.call_count,self.budget)

    def regular(self):
        self.now = FIRST.replace(hour=6, minute=10)
        return daily.orchestrate(self.cfg, lambda: self.now, lambda _: self.fail('unexpected wait'))

    def before_reservation(self, second, code):
        # Readiness succeeds. The second Git read under the collection lock fails.
        self.repository.fetch_main.side_effect = [self.base_commit, second]
        with self.assertRaisesRegex(PipelineError, code):
            self.regular()
        row = self.ledger()['collection']
        self.assertEqual(row['status'], 'failed')
        self.assertFalse(row['writeIntent'])
        self.assertEqual(row['attempts'], 0)
        self.assertIsNone(row['startedAt'])
        self.assertFalse((self.runtime/'runs').exists())
        self.client.assert_not_called()
        self.repository.push_if_unchanged.assert_not_called()
        self.repository.fetch_main.side_effect = lambda: self.base_commit

    def test_regular_git_disconnect_then_same_day_recovery(self):
        self.before_reservation(PipelineError('GIT_UNAVAILABLE_OR_TIMEOUT'), 'GIT_UNAVAILABLE_OR_TIMEOUT')
        self.now = FIRST
        self.assertTrue(self.process()['publicationVerified'])
        self.assertEqual(self.ledger()['collection']['attempts'], 1)
        self.assertEqual(self.client.call_count, self.budget)
        self.assertEqual(self.repository.push_if_unchanged.call_count, 2)
        self.api.dispatch.assert_not_called()

    def test_regular_git_disconnect_then_recovery_at_first_slot(self):
        self.before_reservation(PipelineError('GIT_COMMAND_FAILED'), 'GIT_COMMAND_FAILED')
        self.now += timedelta(minutes=5)
        def advance(seconds):
            self.now += timedelta(seconds=seconds)
        result = daily.orchestrate(self.cfg, lambda: self.now, advance, recovering=True, catch_up=True)
        self.assertTrue(result['publicationVerified'])
        self.assertEqual(self.client.call_count, self.budget)
        self.assertEqual(self.repository.push_if_unchanged.call_count, 2)

    def test_regular_git_throttle_waits_for_a_later_slot(self):
        self.before_reservation(PipelineError('GIT_RATE_LIMITED'), 'GIT_RATE_LIMITED')
        self.assertEqual(self.repository.fetch_main.call_count, 2)
        self.now = FIRST
        self.assertTrue(self.process()['publicationVerified'])
        self.assertEqual(self.client.call_count, self.budget)

    def test_regular_changed_input_is_rechecked_from_scratch(self):
        self.before_reservation('9'*40, 'PUBLICATION_SOURCE_CHANGED')
        self.base_commit = '9'*40
        self.now = FIRST
        self.assertTrue(self.process()['publicationVerified'])
        self.assertEqual(self.client.call_count, self.budget)

    def test_regular_uncertain_request_does_not_open_new_budget(self):
        def failed(_):
            row = self.ledger()['collection']
            self.assertTrue(row['writeIntent'])
            self.assertEqual(row['attempts'], 1)
            raise PipelineError('RAKUTEN_HTTP_429')
        self.client.side_effect = failed
        with self.assertRaisesRegex(PipelineError, '429'):
            self.regular()
        for when in (self.now + timedelta(minutes=5), FIRST):
            self.now = when
            with self.assertRaisesRegex(PipelineError, 'UNCONFIRMED|STAGE_RETRY_LIMIT'):
                self.process()
        self.client.assert_called_once()
        self.repository.push_if_unchanged.assert_not_called()

    def test_preflight_disconnect_does_not_consume_api_or_push(self):
        with patch.object(update,'confirm_prior_release', side_effect=PipelineError('GIT_COMMAND_FAILED')):
            with self.assertRaisesRegex(PipelineError,'GIT_COMMAND_FAILED'):
                self.process()
        self.client.assert_not_called()
        self.assertEqual(self.ledger()['collection']['attempts'],0)
        self.assertTrue(self.resume()['publicationVerified'])
        self.assertEqual(self.client.call_count,self.budget)
        self.assertEqual(self.repository.push_if_unchanged.call_count,2)

    def test_observation_timeout_reconciles_and_skips_completed_work(self):
        real = self.observed.side_effect
        self.observed.side_effect=PipelineError('CF_LIVE_TIMEOUT')
        with self.assertRaisesRegex(PipelineError,'CF_LIVE_TIMEOUT'):
            self.process()
        self.observed.side_effect=real
        self.assertTrue(self.resume()['publicationVerified'])
        self.assertEqual(self.repository.push_if_unchanged.call_count,2)
        self.assertEqual(self.client.call_count,self.budget)
        self.api.dispatch.assert_not_called()
        self.assertTrue(daily.inspect_recovery(self.runtime/'daily',self.now)['allCompleted'])


class ExistingCloudflare(unittest.TestCase):
    def setUp(self):
        self.pushed = FIRST
        self.now = FIRST+timedelta(seconds=18)
        self.row = dict(id=891, event='schedule', status='completed', conclusion='failure', head_branch='main',
                        run_attempt=1, path='.github/workflows/'+wake.CF_WORKFLOW,
                        created_at=(FIRST-timedelta(minutes=25)).isoformat())
        self.job = dict(name='release', run_id=891, status='completed', conclusion='failure', steps=[
            dict(name='Check delayed production schedule (read-only audit for an expired same-day snapshot)',
                 conclusion='failure'),
            dict(name='Prepare and publish current verified snapshot to release branch', conclusion='skipped')])

    def plan(self):
        def get(url):
            if '/jobs?' in url:
                return {'total_count':1, 'jobs':[self.job]}
            return {'workflow_runs':[self.row]}
        with patch.object(wake,'validate_site_publication'), patch.object(wake,'cloudflare_release_is_prior_day',return_value=True):
            return wake.run_plan(self.now,self.pushed,None,get,cloudflare=True)

    def test_only_prior_read_failure_is_eligible(self):
        self.assertTrue(self.plan())
        self.assertIsNone(wake.slot_delay(self.now, self.pushed))
        self.assertIsNone(wake.slot_delay(self.now+DAY,self.pushed,cloudflare=True))
        self.assertIsNone(wake.slot_delay(self.now.replace(hour=23,minute=46),
                                          self.pushed.replace(hour=23,minute=41),cloudflare=True))
        for key, val in (('conclusion','success'),('conclusion',None),('run_attempt',2),
                         ('status','queued'),('status','in_progress'),('event','workflow_dispatch'),
                         ('path','different'),('created_at',self.now.isoformat())):
            with self.subTest(key=key, val=val),patch.dict(self.row,{key:val}):
                self.assertFalse(self.plan())

    def test_unknown_or_started_write_is_never_repeated(self):
        for result in ('success','failure','cancelled',None):
            with patch.dict(self.job['steps'][1], conclusion=result):
                self.assertFalse(self.plan())
        for key,val in [('run_id',892),('steps',[]),('steps',self.job['steps']*2),
                        ('steps',self.job['steps']+[dict(name='Cloudflare live x',conclusion='success')])]:
            with patch.dict(self.job,{key:val}):
                self.assertFalse(self.plan())
        self.assertFalse(wake.dispatch_allowed([self.row], self.now, cloudflare=True))

    def test_already_released_or_unknown_inventory_blocks(self):
        with patch.object(wake,'validate_site_publication'), patch.object(wake,'cloudflare_release_is_prior_day',return_value=False):
            self.assertFalse(wake.run_plan(self.now,self.pushed,None,lambda _:self.fail(),cloudflare=True))
        with patch.object(wake,'validate_site_publication'), patch.object(wake,'cloudflare_release_is_prior_day',return_value=True):
            self.assertFalse(wake.run_plan(self.now,self.pushed,None,
                             lambda _:{'total_count':1,'workflow_runs':[]},cloudflare=True))
