"""Offline v3 checks. Only synthetic credentials, temporary files and fixed test clocks."""
from contextlib import redirect_stdout
from dataclasses import replace
from datetime import datetime, timedelta, timezone
import io
import os
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import Mock, patch

import test_windows_pipeline as fixtures
import windows_credentials as wc
from affiliate_continuity import (DECEMBER_END, DECEMBER_MODE, DECEMBER_REQUEST, FIRST_APPROVAL,
                                  FOLLOWUP_END, FOLLOWUP_ORIGINAL_EXPIRY, SECOND_APPROVAL)
from check_affiliate_expiry import evaluate
from collection_pipeline import _affiliate_fields, collect_generation, recheck_december_consent
from pipeline_common import (COLLECTION_FILES, JST, PipelineError, digest, history_preserved,
                             load_json, write_json)
from publication_pipeline import validate_collection, validate_site_publication
from windows_editorial import daily

CREDS = replace(fixtures.CREDS, preexisting_at_v2=True)
NOW = datetime(2026, 12, 17, 13, 11, 15, 4832, tzinfo=JST)
COLLECT = datetime(2026, 12, 18, 6, 10, 5, tzinfo=JST)
DELTA = timedelta(microseconds=1)


class DecemberTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.proof = Path(temp.name).resolve() / 'affiliate-proof.json'
        self.first = wc.maintenance_path(self.proof)
        self.second = wc._followup_path(self.proof)
        self.marker, self.used = wc._december_files(self.proof)
        wc.record_affiliate_proof(self.proof, CREDS, CREDS.affiliate_id,
                                  FOLLOWUP_ORIGINAL_EXPIRY - timedelta(days=30))
        wc.authorize_maintenance_continuity(self.proof, CREDS, FIRST_APPROVAL)
        wc.authorize_maintenance_followup(self.proof, CREDS, SECOND_APPROVAL)
        self.old = {p: p.read_bytes() for p in (self.proof, self.first, self.second)}

    def approve(self, when=NOW, creds=CREDS):
        return wc._write_december_once(self.proof, creds, when)

    def test_legacy_does_not_cover_gap_or_new_period(self):
        self.assertEqual(wc.affiliate_proof(self.proof, CREDS, FOLLOWUP_END-DELTA)['mode'], wc.FOLLOWUP_MODE)
        for stamp in (FOLLOWUP_END, DECEMBER_REQUEST-DELTA, NOW, DECEMBER_END):
            with self.subTest(stamp=stamp), self.assertRaises(PipelineError):
                wc.affiliate_proof(self.proof, CREDS, stamp)
        for stamp in (FOLLOWUP_END, DECEMBER_REQUEST-DELTA, DECEMBER_END, DECEMBER_END+DELTA):
            with self.subTest(stamp=stamp), self.assertRaises(PipelineError):
                self.approve(stamp)
        self.assertFalse(self.marker.exists() or self.used.exists())

    def test_explicit_start_exclusive_cutoff_and_preservation(self):
        approval = self.approve()
        self.assertEqual(approval['mode'], DECEMBER_MODE)
        self.assertEqual(approval['authorizedAt'], NOW.isoformat())
        self.assertEqual(approval['expiresAt'], '2027-01-06T15:00:00+00:00')
        self.assertEqual(DECEMBER_END.astimezone(JST), datetime(2027, 1, 7, tzinfo=JST))
        self.assertEqual(wc.affiliate_proof(self.proof, CREDS, DECEMBER_END-DELTA), approval)
        for stamp in (NOW-DELTA, DECEMBER_END, DECEMBER_END+DELTA):
            with self.subTest(stamp=stamp), self.assertRaises(PipelineError):
                wc.affiliate_proof(self.proof, CREDS, stamp)
        self.assertEqual(self.old, {p: p.read_bytes() for p in self.old})
        for secret in CREDS.values():
            self.assertNotIn(secret, self.marker.read_text())
        self.assertEqual(load_json(self.marker)['priorMarkerSha256'], digest(self.second))

    def test_missing_reformatted_or_retimestamped_evidence_before_consent(self):
        for file, raw in self.old.items():
            for mutation in ('missing', 'whitespace', 'change'):
                with self.subTest(file=file.name, mutation=mutation):
                    if mutation == 'missing':
                        file.unlink()
                    elif mutation == 'whitespace':
                        file.write_bytes(raw+b' ')
                    else:
                        obj = load_json(file)
                        key = 'verifiedAt' if file == self.proof else 'authorizedAt'
                        obj[key] = (datetime.fromisoformat(obj[key])+DELTA).isoformat()
                        write_json(file, obj)
                    with self.assertRaises(PipelineError):
                        self.approve()
                    self.assertFalse(self.marker.exists() or self.used.exists())
                    file.write_bytes(raw)

    def test_historical_v2_cannot_replace_reference_to_v1(self):
        obj = load_json(self.second)
        write_json(self.second, {**obj, 'priorMarkerSha256': '1'*64})
        with self.assertRaises(PipelineError):
            self.approve()

    def test_changed_credentials_or_rewritten_entry(self):
        changed = [replace(CREDS, **{key: 'different'}) for key in
                   ('application_id', 'affiliate_id', 'access_key')]
        changed.append(replace(CREDS, preexisting_at_v2=False))
        for cred in (changed[0], changed[1], changed[3]):
            with self.assertRaises(PipelineError):
                self.approve(creds=cred)
        self.approve()
        for cred in changed:
            with self.assertRaises(PipelineError):
                wc.affiliate_proof(self.proof, cred, NOW)

    def test_marker_tamper_even_with_matching_used_hash(self):
        self.approve()
        original = load_json(self.marker)
        for key, value in (('seal', '0'*64), ('credentialBinding', '0'*64), ('priorMarkerSha256', '0'*64),
                           ('proofSha256', '0'*64), ('method', wc.FOLLOWUP_METHOD),
                           ('expiresAt', (DECEMBER_END+DELTA).isoformat()),
                           ('authorizedAt', (NOW-DELTA).isoformat()), ('extra', True)):
            with self.subTest(field=key):
                write_json(self.marker, {**original, key: value})
                self.used.write_bytes(digest(self.marker).encode('ascii'))
                with self.assertRaises(PipelineError):
                    wc.affiliate_proof(self.proof, CREDS, NOW)

    def test_reauthorization_and_partial_state_are_blocked(self):
        self.approve()
        for f in (self.marker, self.used, *self.old):
            with self.subTest(file=f.name):
                raw = f.read_bytes()
                with self.assertRaises(PipelineError):
                    self.approve(NOW+DELTA)
                self.assertEqual(f.read_bytes(), raw)
                f.unlink()
                try:
                    with self.assertRaises(PipelineError):
                        self.approve(NOW+DELTA)
                    with self.assertRaises(PipelineError):
                        wc.affiliate_proof(self.proof, CREDS, NOW+DELTA)
                finally:
                    f.write_bytes(raw)

    def test_interrupted_consent_does_not_allow_a_retry(self):
        with patch.object(wc.os, 'fsync', side_effect=OSError('simulated interruption')):
            with self.assertRaises(OSError):
                self.approve()
        self.assertTrue(self.used.is_file())
        self.assertFalse(self.marker.exists())
        with self.assertRaises(PipelineError):
            self.approve()

    def test_no_linked_inputs_or_overwrites(self):
        other = self.proof.with_name('alias')
        os.link(self.second, other)
        with self.assertRaises(PipelineError):
            self.approve()
        self.assertFalse(self.marker.exists() or self.used.exists())

    def test_regular_confirmation_supersedes_old_marker(self):
        self.approve()
        old = self.marker.read_bytes()
        wc.record_affiliate_proof(self.proof, CREDS, CREDS.affiliate_id, NOW+DELTA)
        self.assertEqual(wc.affiliate_proof(self.proof, CREDS, DECEMBER_END)['mode'], 'official')
        self.assertEqual(old, self.marker.read_bytes())

    def cli(self, flag, tty=False, answer='', after=CREDS, time=NOW, installed=True):
        output = io.StringIO()
        output.isatty = lambda: tty
        with (patch('sys.argv', ['credentials', flag, str(self.proof)]),
              patch('sys.stdin.isatty', return_value=tty),
              patch('builtins.input', return_value=answer) as ask, redirect_stdout(output),
              patch.object(wc, 'read_windows_credentials', side_effect=[CREDS, after]),
              patch.object(wc, '_require_installed_december',
                           side_effect=None if installed else PipelineError('INSTALL_REQUIRED')),
              patch.object(wc, 'datetime', wraps=datetime) as clock):
            clock.now.side_effect = [(NOW if 'authorize' in flag else time).astimezone(timezone.utc),
                                     time.astimezone(timezone.utc)]
            code = wc.main()
        log = output.getvalue()
        for secret in (*CREDS.values(), digest(self.second), wc.credential_binding(CREDS), str(self.proof)):
            self.assertNotIn(secret, log)
        return code, ask.call_count, log

    def test_read_only_preflight_and_console_gates(self):
        check = self.cli('--check-maintenance-20261215')
        self.assertEqual(check[:2], (0, 0))
        self.assertIn('PENDING_OPERATOR_APPROVAL', check[2])
        flag = '--authorize-maintenance-20261215'
        answer = 'MAINTENANCE-20261215'
        self.assertEqual(self.cli(flag, answer=answer)[:2], (1, 0))
        self.assertEqual(self.cli(flag, True, answer, installed=False)[:2], (1, 0))
        for invalid in ('', 'MAINTENANCE', 'MAINTENANCE-20261124', answer+' '):
            self.assertEqual(self.cli(flag, True, invalid)[:2], (1, 1))
        self.assertEqual(self.cli(flag, True, answer, replace(CREDS, access_key='changed'))[0], 1)
        self.assertEqual(self.cli(flag, True, answer, time=DECEMBER_END)[0], 1)
        self.assertFalse(self.marker.exists() or self.used.exists())
        self.assertEqual(self.cli(flag, True, answer, time=NOW+DELTA)[:2], (0, 1))
        self.assertEqual(load_json(self.marker)['authorizedAt'], (NOW+DELTA).astimezone(timezone.utc).isoformat())
        self.assertEqual(self.cli(flag, True, answer)[:2], (1, 0))
        self.assertIn(DECEMBER_MODE, self.cli('--check-affiliate-proof', time=NOW+DELTA)[2])

    def test_active_installation_check_rejects_development_checkout(self):
        with patch.object(Path, 'home', return_value=Path(self.proof.parent)):
            with self.assertRaises(PipelineError):
                wc._require_installed_december(self.proof)

    def test_revocation_and_mismatch_before_push_or_dispatch(self):
        status = _affiliate_fields(self.approve(), COLLECT)
        with patch('collection_pipeline.read_windows_credentials', return_value=CREDS) as read:
            recheck_december_consent(None, {}, COLLECT)
            read.assert_not_called()
            recheck_december_consent(self.proof, status, COLLECT)
            with self.assertRaises(PipelineError):
                recheck_december_consent(self.proof, {**status,
                    'affiliateContinuityAuthorizedAt': (NOW+DELTA).isoformat()}, COLLECT)
            self.marker.rename(self.marker.with_suffix('.revoked'))
            with self.assertRaises(PipelineError):
                recheck_december_consent(self.proof, status, COLLECT)

    def test_pre_request_stop_and_offline_collection_to_publication(self):
        self.approve()
        evidence = wc.affiliate_proof(self.proof, CREDS, COLLECT)
        fixture = fixtures.TemporarySource()
        fixture.setUp()
        self.addCleanup(fixture.tearDown)
        root, state = fixture.root, fixture.state
        queries = load_json(root/'config/queries.json')
        history = load_json(root/'data/history.json')
        requester = Mock(side_effect=[fixtures.response(category=q['id']) for q in queries for _ in range(2)])
        for changes in ({'authorizedAt': (COLLECT+DELTA).isoformat()}, {'verified': False},
                        {'expiresAt': (DECEMBER_END+DELTA).isoformat()}, {'mode': 'other'},
                        {'mode': 'official'}, {'priorAuthorizedAt': None}):
            with self.subTest(changes=changes), self.assertRaises(PipelineError):
                collect_generation(root, state, requester, {**evidence, **changes}, COLLECT, fixtures.SHA)
        requester.assert_not_called()
        result = collect_generation(root, state, requester, evidence, COLLECT, fixtures.SHA, CREDS.values())
        self.assertEqual(requester.call_count, 2*len(queries))
        for file in COLLECTION_FILES:
            shutil.copyfile(Path(result['generation'])/file, root/file)
        status = result['status']
        self.assertEqual(status['affiliateVerificationMode'], DECEMBER_MODE)
        for private in (*CREDS.values(), digest(self.second), wc.credential_binding(CREDS),
                        load_json(self.marker)['seal'], digest(self.proof)):
            self.assertNotIn(private, str(status))
        new_history = load_json(root/'data/history.json')
        self.assertGreater(history_preserved(history, new_history)['previousRecords'], 0)
        self.assertFalse(any(row['date']=='2026-12-16' for group in new_history.values() for row in group))
        write_json(root/'data/editorial.json', daily(root, COLLECT.replace(minute=30)))
        validate_site_publication(root, COLLECT.replace(minute=50))
        with self.assertRaisesRegex(PipelineError, 'STALE_OR_FUTURE'):
            validate_collection(root, COLLECT+timedelta(hours=3)+DELTA)
        with self.assertRaises(PipelineError):
            validate_collection(root, COLLECT-DELTA)
        with self.assertRaisesRegex(PipelineError, 'AFFILIATE_CONFIRMATION_REQUIRED'):
            validate_collection(root, DECEMBER_END)
        self.assertEqual(evaluate(status, COLLECT)['state'], 'OK')
        self.assertEqual(evaluate(status, DECEMBER_END-timedelta(hours=72))['state'], 'EXPIRING')
        self.assertEqual(evaluate(status, DECEMBER_END)['state'], 'EXPIRED')
        self.assertEqual(evaluate(status, COLLECT-DELTA)['state'], 'UNVERIFIABLE')
        for key in ('affiliatePriorContinuityAuthorizedAt', 'affiliateFirstContinuityAuthorizedAt',
                    'affiliateContinuityAuthorizedAt', 'affiliateOriginalProofExpiresAt',
                    'affiliatePriorContinuityExpiresAt', 'affiliateVerificationMode',
                    'affiliateVerificationExpiresAt'):
            bad = status.copy()
            del bad[key]
            replacement = 'invalid' if key.endswith('Mode') else (COLLECT+DELTA).isoformat()
            for mutant in (bad, {**status, key: replacement}):
                with self.subTest(key=key, missing=key not in mutant):
                    self.assertEqual(evaluate(mutant, COLLECT)['state'], 'UNVERIFIABLE')
                    write_json(root/'data/collection-status.json', mutant)
                    with self.assertRaises(PipelineError):
                        validate_collection(root, COLLECT)
        for patch_fields in ({'affiliateVerificationExpiresAt': (DECEMBER_END+DELTA).isoformat()},
                             {'affiliateContinuityAuthorizedAt': FOLLOWUP_END.isoformat()},
                             {'affiliateVerificationMode': wc.FOLLOWUP_MODE},
                             {'affiliateMarkerSha256': '0'*64}):
            bad = {**status, **patch_fields}
            self.assertEqual(evaluate(bad, COLLECT)['state'], 'UNVERIFIABLE')
            write_json(root/'data/collection-status.json', bad)
            with self.assertRaises(PipelineError):
                validate_collection(root, COLLECT)


if __name__ == '__main__':
    unittest.main()
