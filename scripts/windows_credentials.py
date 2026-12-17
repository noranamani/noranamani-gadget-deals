"""Read exact Windows Generic Credential targets. No environment fallback or secret output."""
from __future__ import annotations

import argparse
import ctypes
import getpass
import hmac
import json
import os
import sys
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path

from affiliate_continuity import (CONTINUITY_MODES, DECEMBER_END, DECEMBER_MODE, DECEMBER_REQUEST,
                                  FIRST_APPROVAL, FOLLOWUP_END, FOLLOWUP_MODE, FOLLOWUP_ORIGINAL_EXPIRY,
                                  FOLLOWUP_START, MAINTENANCE_ABSOLUTE_END, SECOND_APPROVAL)
from pipeline_common import PipelineError, json_bytes, load_json, read_bytes, sha256, timestamp, write_json

NAMES = ('RAKUTEN_APP_ID', 'RAKUTEN_ACCESS_KEY', 'RAKUTEN_AFFILIATE_ID')
PROOF_METHOD = 'official-account-id-match-v1'
MAINTENANCE_METHOD = 'operator-approved-rakuten-ui-portal-maintenance-v1'
MAINTENANCE_DAYS = 7
MAINTENANCE_FILE = 'affiliate-maintenance.json'
FOLLOWUP_METHOD = 'operator-approved-rakuten-ui-portal-maintenance-20261124-v2'
FOLLOWUP_FILE = 'affiliate-maintenance-20261124.json'
DECEMBER_METHOD = 'operator-approved-rakuten-ui-portal-maintenance-20261215-v3'
DECEMBER_FILE = 'affiliate-maintenance-20261215.json'
DECEMBER_USED = 'affiliate-maintenance-20261215.used'


@dataclass(repr=False)
class Credentials:
    application_id: str = field(repr=False)
    access_key: str = field(repr=False)
    affiliate_id: str = field(repr=False)
    # Windows FILETIME. Do not expose these private metadata via values() or logs.
    preexisting_at_v2: bool = field(default=False, repr=False, compare=False)

    def values(self):
        return (self.application_id, self.access_key, self.affiliate_id)

    def __repr__(self):
        return 'Credentials([REDACTED])'


def read_windows_credentials() -> Credentials:
    if os.name != 'nt':
        raise PipelineError('WINDOWS_CREDENTIALS_REQUIRED')
    from ctypes import wintypes
    class Credential(ctypes.Structure):
        _fields_ = [('Flags', wintypes.DWORD), ('Type', wintypes.DWORD),
                    ('TargetName', wintypes.LPWSTR), ('Comment', wintypes.LPWSTR),
                    ('LastWritten', wintypes.FILETIME), ('CredentialBlobSize', wintypes.DWORD),
                    ('CredentialBlob', ctypes.POINTER(ctypes.c_ubyte)), ('Persist', wintypes.DWORD),
                    ('AttributeCount', wintypes.DWORD), ('Attributes', ctypes.c_void_p),
                    ('TargetAlias', wintypes.LPWSTR), ('UserName', wintypes.LPWSTR)]
    api = ctypes.WinDLL('Advapi32.dll', use_last_error=True)
    pointer = ctypes.POINTER(Credential)
    api.CredReadW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.POINTER(pointer)]
    api.CredReadW.restype = wintypes.BOOL
    api.CredFree.argtypes = [ctypes.c_void_p]
    api.CredFree.restype = None
    values = []
    # The old binding only covered the two IDs. Require that none of the three
    # credential records (including the access key) was rewritten since v2.
    elapsed = SECOND_APPROVAL - datetime(1601, 1, 1, tzinfo=timezone.utc)
    limit = ((elapsed.days * 86400 + elapsed.seconds) * 1000000 + elapsed.microseconds) * 10
    preexisting = True
    for name in NAMES:
        credential = pointer()
        if not api.CredReadW('noranamani-gadget-deals/' + name, 1, 0, ctypes.byref(credential)):
            raise PipelineError('CREDENTIAL_UNAVAILABLE')
        try:
            modified = credential.contents.LastWritten
            ticks = (modified.dwHighDateTime << 32) | modified.dwLowDateTime
            preexisting = preexisting and 0 < ticks <= limit
            raw = ctypes.string_at(credential.contents.CredentialBlob, credential.contents.CredentialBlobSize)
            try:
                value = raw.decode('utf-16-le').rstrip('\0').strip()
            except UnicodeError:
                raise PipelineError('CREDENTIAL_ENCODING_INVALID') from None
            if not value or any(ord(c) < 32 for c in value):
                raise PipelineError('CREDENTIAL_INVALID')
            values.append(value)
        finally:
            api.CredFree(credential)
    return Credentials(*values, preexisting_at_v2=preexisting)


def credential_binding(credentials: Credentials) -> str:
    # Stored only in the user's private proof file, never in collection-status or logs.
    return sha256((credentials.application_id + '\0' + credentials.affiliate_id).encode('utf-8'))


def record_affiliate_proof(path: Path, credentials: Credentials, pasted_id: str, now: datetime) -> None:
    if path.resolve().is_relative_to(Path(__file__).resolve().parents[1]):
        raise PipelineError('PROOF_MUST_BE_PRIVATE')
    if not hmac.compare_digest(pasted_id.strip(), credentials.affiliate_id):
        raise PipelineError('AFFILIATE_ACCOUNT_ID_MISMATCH')
    write_json(path, {'schemaVersion': 1, 'method': PROOF_METHOD,
                     'credentialBinding': credential_binding(credentials),
                     'verifiedAt': now.isoformat(), 'expiresAt': (now + timedelta(days=30)).isoformat()})


def _validated_proof(path: Path, credentials: Credentials, now: datetime) -> tuple[dict, datetime]:
    """Validate the unchanged original, even after it has expired."""
    proof = load_json(path)
    if (not isinstance(proof, dict) or proof.get('schemaVersion') != 1
            or proof.get('method') != PROOF_METHOD
            or not hmac.compare_digest(str(proof.get('credentialBinding', '')),
                                       credential_binding(credentials))):
        raise PipelineError('AFFILIATE_PROOF_INVALID')
    verified, expiry = timestamp(proof.get('verifiedAt')), timestamp(proof.get('expiresAt'))
    if verified > now or not verified < expiry <= verified + timedelta(days=30):
        raise PipelineError('AFFILIATE_PROOF_INVALID')
    return proof, expiry


def maintenance_path(proof_path: Path) -> Path:
    """Marker lives next to the private original proof; never in Git."""
    return proof_path.with_name(MAINTENANCE_FILE)


def authorize_maintenance_continuity(proof_path: Path, credentials: Credentials,
                                     now: datetime) -> dict:
    """Single-use, local human authorization. Does not edit the original proof."""
    proof_path = Path(proof_path)
    code_root = Path(__file__).resolve().parents[1]
    marker = maintenance_path(proof_path)
    if (proof_path.is_symlink() or marker.is_symlink()
            or proof_path.resolve().is_relative_to(code_root)
            or marker.resolve().is_relative_to(code_root)):
        raise PipelineError('MAINTENANCE_PATH_MUST_BE_PRIVATE')
    if not proof_path.is_file():
        raise PipelineError('AFFILIATE_PROOF_REQUIRED')
    proof, expiry = _validated_proof(proof_path, credentials, now)
    end = expiry + timedelta(days=MAINTENANCE_DAYS)
    if now < expiry - timedelta(days=30) or now >= end or end > MAINTENANCE_ABSOLUTE_END:
        raise PipelineError('MAINTENANCE_WINDOW_CLOSED')
    # Never overwrite, roll forward, or refresh a previous authorization.
    if marker.exists():
        raise PipelineError('MAINTENANCE_ALREADY_AUTHORIZED')
    record = {'schemaVersion': 1, 'method': MAINTENANCE_METHOD,
              'credentialBinding': credential_binding(credentials),
              'proofVerifiedAt': proof['verifiedAt'],
              'proofExpiresAt': proof['expiresAt'],
              'authorizedAt': now.isoformat(), 'expiresAt': end.isoformat()}
    try:
        with marker.open('xb') as handle:
            handle.write(json_bytes(record))
            handle.flush()
            os.fsync(handle.fileno())
    except FileExistsError:
        raise PipelineError('MAINTENANCE_ALREADY_AUTHORIZED') from None
    return record


def _maintenance_continuity(proof_path: Path, credentials: Credentials,
                            now: datetime, proof: dict, original_expiry: datetime) -> dict:
    marker_path = maintenance_path(proof_path)
    if marker_path.is_symlink() or not marker_path.is_file():
        raise PipelineError('AFFILIATE_PROOF_EXPIRED')
    marker = load_json(marker_path)
    if (not isinstance(marker, dict)
            or marker.get('schemaVersion') != 1
            or marker.get('method') != MAINTENANCE_METHOD
            or not hmac.compare_digest(str(marker.get('credentialBinding', '')),
                                       credential_binding(credentials))
            or marker.get('proofVerifiedAt') != proof.get('verifiedAt')
            or marker.get('proofExpiresAt') != proof.get('expiresAt')):
        raise PipelineError('MAINTENANCE_AUTHORIZATION_INVALID')
    authorized = timestamp(marker.get('authorizedAt'))
    end = timestamp(marker.get('expiresAt'))
    if not (original_expiry - timedelta(days=30) <= authorized
            < original_expiry + timedelta(days=MAINTENANCE_DAYS)
            and end == original_expiry + timedelta(days=MAINTENANCE_DAYS)
            and end <= MAINTENANCE_ABSOLUTE_END
            and now >= original_expiry and authorized <= now < end):
        raise PipelineError('MAINTENANCE_AUTHORIZATION_EXPIRED')
    return {'verified': True, 'mode': 'maintenance_continuity',
            'expiresAt': end.isoformat(),
            'originalProofExpiresAt': original_expiry.isoformat(),
            'authorizedAt': authorized.isoformat()}


def _followup_path(proof_path: Path) -> Path:
    return proof_path.with_name(FOLLOWUP_FILE)


def _followup_private_paths(proof_path: Path) -> tuple[Path, Path]:
    prior, marker = maintenance_path(proof_path), _followup_path(proof_path)
    code_root = Path(__file__).resolve().parents[1]
    if any(p.is_symlink() or p.resolve().is_relative_to(code_root)
           for p in (proof_path, prior, marker)):
        raise PipelineError('MAINTENANCE_FOLLOWUP_PATH_MUST_BE_PRIVATE')
    return prior, marker


def authorize_maintenance_followup(proof_path: Path, credentials: Credentials,
                                   now: datetime) -> dict:
    """Separate local authorization; never edit original proof or v1 marker."""
    proof_path = Path(proof_path)
    prior, marker = _followup_private_paths(proof_path)
    proof, expiry = _validated_proof(proof_path, credentials, now)
    if expiry != FOLLOWUP_ORIGINAL_EXPIRY or not FOLLOWUP_START <= now < MAINTENANCE_ABSOLUTE_END:
        raise PipelineError('MAINTENANCE_FOLLOWUP_AUTHORIZATION_WINDOW_CLOSED')
    if marker.exists():
        raise PipelineError('MAINTENANCE_FOLLOWUP_ALREADY_AUTHORIZED')
    old = _maintenance_continuity(proof_path, credentials, now, proof, expiry)
    record = {'schemaVersion': 1, 'method': FOLLOWUP_METHOD,
              'credentialBinding': credential_binding(credentials),
              'proofVerifiedAt': proof['verifiedAt'], 'proofExpiresAt': proof['expiresAt'],
              'priorMarkerSha256': sha256(prior.read_bytes()),
              'priorAuthorizedAt': old['authorizedAt'],
              'authorizedAt': now.isoformat(), 'expiresAt': FOLLOWUP_END.isoformat()}
    try:
        with marker.open('xb') as handle:
            handle.write(json_bytes(record))
            handle.flush()
            os.fsync(handle.fileno())
    except FileExistsError:
        raise PipelineError('MAINTENANCE_FOLLOWUP_ALREADY_AUTHORIZED') from None
    return record


def _maintenance_followup(proof_path: Path, credentials: Credentials, now: datetime,
                          proof: dict, expiry: datetime) -> dict:
    prior, marker_path = _followup_private_paths(proof_path)
    marker = load_json(marker_path)
    if (not isinstance(marker, dict) or marker.get('schemaVersion') != 1
            or marker.get('method') != FOLLOWUP_METHOD
            or not hmac.compare_digest(str(marker.get('credentialBinding', '')),
                                       credential_binding(credentials))
            or marker.get('proofVerifiedAt') != proof.get('verifiedAt')
            or marker.get('proofExpiresAt') != proof.get('expiresAt')
            or expiry != FOLLOWUP_ORIGINAL_EXPIRY):
        raise PipelineError('MAINTENANCE_FOLLOWUP_INVALID')
    authorized = timestamp(marker.get('authorizedAt'))
    end = timestamp(marker.get('expiresAt'))
    if not (FOLLOWUP_START <= authorized < MAINTENANCE_ABSOLUTE_END
            and authorized <= now < end and end == FOLLOWUP_END):
        raise PipelineError('MAINTENANCE_FOLLOWUP_EXPIRED_OR_INVALID')
    # Validate the v1 marker at the actual v2 authorization time.
    # This is historical evidence validation, not a runtime clock change.
    old = _maintenance_continuity(proof_path, credentials, authorized, proof, expiry)
    if (marker.get('priorAuthorizedAt') != old['authorizedAt']
            or not hmac.compare_digest(str(marker.get('priorMarkerSha256', '')),
                                       sha256(prior.read_bytes()))):
        raise PipelineError('MAINTENANCE_FOLLOWUP_PRIOR_MARKER_CHANGED')
    return {'verified': True, 'mode': FOLLOWUP_MODE, 'expiresAt': end.isoformat(),
            'originalProofExpiresAt': expiry.isoformat(),
            'priorAuthorizedAt': old['authorizedAt'], 'authorizedAt': authorized.isoformat()}


def _december_files(path: Path) -> tuple[Path, Path]:
    first, second = _followup_private_paths(path)
    third = path.with_name(DECEMBER_FILE)
    used = path.with_name(DECEMBER_USED)
    if (not path.is_absolute() or path.name != 'affiliate-proof.json'
            or any(p.is_symlink() or p.is_junction() for p in path.parents)):
        raise PipelineError('MAINTENANCE_DECEMBER_PRIVATE_PATH_REQUIRED')
    for p in (path, first, second, third, used):
        if p.is_symlink() or (p.exists() and (not p.is_file() or p.stat().st_nlink != 1)):
            raise PipelineError('MAINTENANCE_DECEMBER_PRIVATE_PATH_REQUIRED')
    return third, used


def _december_history(path: Path, credentials: Credentials, now: datetime) -> dict:
    """Audit the original evidence at the *recorded* v2 event, not at a fictitious renewal."""
    if not DECEMBER_REQUEST <= now < DECEMBER_END:
        raise PipelineError('MAINTENANCE_DECEMBER_WINDOW_CLOSED')
    if not credentials.preexisting_at_v2 or not all(credentials.values()):
        raise PipelineError('MAINTENANCE_DECEMBER_CREDENTIAL_CHANGE')
    first, second = maintenance_path(path), _followup_path(path)
    before = [read_bytes(p) for p in (path, first, second)]
    proof, expiry = _validated_proof(path, credentials, now)
    v1, v2 = load_json(first), load_json(second)
    if (not isinstance(v1, dict) or not isinstance(v2, dict)
            or any(type(d.get('schemaVersion')) is not int for d in (proof, v1, v2))
            or expiry != FOLLOWUP_ORIGINAL_EXPIRY
            or timestamp(proof['verifiedAt']) != expiry - timedelta(days=30)
            or timestamp(v1.get('authorizedAt')) != FIRST_APPROVAL
            or timestamp(v2.get('authorizedAt')) != SECOND_APPROVAL):
        raise PipelineError('MAINTENANCE_DECEMBER_HISTORY_INVALID')
    # v2 independently checks its proof binding, deadline, v1 SHA and v1 at
    # this exact timestamp. Its expiry remains in the past at runtime.
    previous = _maintenance_followup(path, credentials, timestamp(v2['authorizedAt']), proof, expiry)
    expected = ['schemaVersion', 'method', 'credentialBinding', 'proofVerifiedAt', 'proofExpiresAt']
    if (list(v1) != expected + ['authorizedAt', 'expiresAt']
            or list(v2) != expected + ['priorMarkerSha256', 'priorAuthorizedAt', 'authorizedAt', 'expiresAt']
            or v1['authorizedAt'] != FIRST_APPROVAL.isoformat()
            or v1['expiresAt'] != MAINTENANCE_ABSOLUTE_END.isoformat()
            or v2['authorizedAt'] != SECOND_APPROVAL.isoformat()
            or v2['expiresAt'] != FOLLOWUP_END.isoformat()
            or before != [json_bytes(d) for d in (proof, v1, v2)]
            or before != [read_bytes(p) for p in (path, first, second)]):
        raise PipelineError('MAINTENANCE_DECEMBER_HISTORY_CHANGED')
    return {'schemaVersion': 1, 'method': DECEMBER_METHOD,
            'credentialBinding': credential_binding(credentials),
            'proofSha256': sha256(before[0]), 'firstMarkerSha256': sha256(before[1]),
            'priorMarkerSha256': sha256(before[2]),
            'proofExpiresAt': previous['originalProofExpiresAt'],
            'firstAuthorizedAt': previous['priorAuthorizedAt'],
            'priorAuthorizedAt': previous['authorizedAt'], 'priorExpiresAt': previous['expiresAt']}


def _december_record(history: dict, credentials: Credentials, authorized: datetime) -> bytes:
    record = {**history, 'authorizedAt': authorized.isoformat(), 'expiresAt': DECEMBER_END.isoformat()}
    # Bind the consent time and all three private file hashes to the unchanged
    # credential set. Neither the tag nor a private hash leaves the state directory.
    record['seal'] = hmac.digest(credentials.access_key.encode('utf-8'), json_bytes(record), 'sha256').hex()
    return json_bytes(record)


def _december_evidence(path: Path, credentials: Credentials, now: datetime) -> dict:
    marker, used = _december_files(path)
    history = _december_history(path, credentials, now)
    data = load_json(marker)
    if not isinstance(data, dict):
        raise PipelineError('MAINTENANCE_DECEMBER_INVALID')
    authorized = timestamp(data.get('authorizedAt'))
    if not DECEMBER_REQUEST <= authorized <= now < DECEMBER_END:
        raise PipelineError('MAINTENANCE_DECEMBER_WINDOW_INVALID')
    expected = _december_record(history, credentials, authorized)
    if (not hmac.compare_digest(read_bytes(marker), expected)
            or not hmac.compare_digest(read_bytes(used), sha256(expected).encode('ascii'))):
        raise PipelineError('MAINTENANCE_DECEMBER_INVALID')
    return {'verified': True, 'mode': DECEMBER_MODE, 'expiresAt': DECEMBER_END.isoformat(),
            'originalProofExpiresAt': history['proofExpiresAt'],
            'firstAuthorizedAt': history['firstAuthorizedAt'],
            'priorAuthorizedAt': history['priorAuthorizedAt'], 'priorExpiresAt': history['priorExpiresAt'],
            'authorizedAt': authorized.isoformat()}


def _pending_december(path: Path, credentials: Credentials, now: datetime) -> dict:
    marker, used = _december_files(path)
    if used.exists() or marker.exists():
        raise PipelineError('MAINTENANCE_DECEMBER_ALREADY_USED')
    return _december_history(path, credentials, now)


def _write_december_once(path: Path, credentials: Credentials, now: datetime) -> dict:
    history = _pending_december(path, credentials, now)
    marker, used = _december_files(path)
    data = _december_record(history, credentials, now)
    # Reserve before writing. A crash, concurrent request, or removed marker
    # cannot silently trigger a second approval. Never clean up ambiguous state.
    try:
        for target, content in ((used, sha256(data).encode('ascii')), (marker, data)):
            with target.open('xb') as handle:
                handle.write(content)
                handle.flush()
                os.fsync(handle.fileno())
    except FileExistsError:
        raise PipelineError('MAINTENANCE_DECEMBER_ALREADY_USED') from None
    return _december_evidence(path, credentials, now)


def _require_installed_december(path: Path) -> None:
    """Never issue live consent from a review checkout or a different state directory."""
    root = Path.home() / 'GadgetPipeline' / 'windows-production'
    pinned = load_json(root / 'code-source.json')
    version = pinned.get('sourceCommit', '')
    folder = Path(__file__).resolve().parent
    files = pinned.get('filesSha256', {})
    if (os.name != 'nt' or len(version) != 40 or any(c not in '0123456789abcdef' for c in version)
            or folder != root / 'code' / version / 'scripts'
            or path != root / 'state' / 'affiliate-proof.json'
            or not isinstance(files, dict)):
        raise PipelineError('MAINTENANCE_DECEMBER_INSTALLATION_REQUIRED')
    for name in ('windows_credentials.py', 'affiliate_continuity.py', 'pipeline_common.py',
                 'collection_pipeline.py', 'publication_pipeline.py', 'run_windows_update.py',
                 'run_windows_daily.py'):
        if sha256(read_bytes(folder / name)) != str(files.get(name, '')).lower():
            raise PipelineError('MAINTENANCE_DECEMBER_INSTALLATION_MISMATCH')


def _authorize_december(path: Path, credentials: Credentials) -> dict:
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        raise PipelineError('INTERACTIVE_TERMINAL_REQUIRED')
    _require_installed_december(path)
    before = _pending_december(path, credentials, datetime.now(timezone.utc))
    print('Official notice 2026-12-15: https://affiliate.rakuten.co.jp/info/')
    print('If the portal has recovered, stop and use --verify-affiliate.')
    print('Confirm the portal is still unavailable and the same registered app, account,')
    print('IDs and credentials are unchanged. This does not renew the original proof.')
    print('Valid only after this consent, strictly before 2027-01-07 00:00 JST.')
    answer = input('Type MAINTENANCE-20261215 once to approve, or press Enter to cancel: ')
    if answer != 'MAINTENANCE-20261215':
        raise PipelineError('MAINTENANCE_NOT_CONFIRMED')
    _require_installed_december(path)
    current = read_windows_credentials()
    approved = datetime.now(timezone.utc)
    if credentials != current or _pending_december(path, current, approved) != before:
        raise PipelineError('MAINTENANCE_DECEMBER_INPUT_CHANGED')
    return _write_december_once(path, current, approved)


def affiliate_proof(path: Path | None, credentials: Credentials, now: datetime) -> dict:
    december = path is not None and any(
        p.exists() or p.is_symlink() for p in (path.with_name(DECEMBER_FILE), path.with_name(DECEMBER_USED)))
    if path is None or not path.is_file():
        if december:
            raise PipelineError('MAINTENANCE_DECEMBER_ORIGINAL_REQUIRED')
        return {'verified': False, 'expiresAt': None}
    proof, expiry = _validated_proof(path, credentials, now)
    if now < expiry:
        # A new genuine confirmation always takes precedence over any old marker.
        return {'verified': True, 'expiresAt': expiry.isoformat(), 'mode': 'official'}
    if december:
        return _december_evidence(path, credentials, now)
    followup = _followup_path(path)
    if followup.exists() or followup.is_symlink():
        return _maintenance_followup(path, credentials, now, proof, expiry)
    return _maintenance_continuity(path, credentials, now, proof, expiry)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    action = parser.add_mutually_exclusive_group()
    action.add_argument('--check', action='store_true')
    action.add_argument('--verify-affiliate', type=Path, metavar='PRIVATE_PROOF_FILE')
    action.add_argument('--check-affiliate-proof', type=Path, metavar='PRIVATE_PROOF_FILE',
                        help='Read-only expiry and credential binding check; no API calls')
    action.add_argument('--authorize-maintenance', type=Path, metavar='PRIVATE_PROOF_FILE',
                        help='One-time interactive 7-day maintenance authorization')
    action.add_argument('--authorize-maintenance-20261124', type=Path, metavar='PRIVATE_PROOF_FILE',
                        help='Separate one-time interactive authorization for the Nov 24 notice')
    action.add_argument('--check-maintenance-20261215', type=Path, metavar='PRIVATE_PROOF_FILE',
                        help='Read-only v3 eligibility check. Does not authorize or renew')
    action.add_argument('--authorize-maintenance-20261215', type=Path, metavar='PRIVATE_PROOF_FILE',
                        help='One-time installed Windows console consent for the Dec 15 notice')
    args = parser.parse_args()
    try:
        credentials = read_windows_credentials()
        if args.verify_affiliate:
            if not sys.stdin.isatty():
                raise PipelineError('INTERACTIVE_TERMINAL_REQUIRED')
            # The operator must check their signed-in official account confirmation page.
            pasted = getpass.getpass('Official account Affiliate ID (hidden; not a link ID): ')
            record_affiliate_proof(args.verify_affiliate, credentials, pasted, datetime.now(timezone.utc))
            print('AFFILIATE_ACCOUNT_CONFIRMATION_RECORDED')
        elif args.authorize_maintenance:
            if not sys.stdin.isatty():
                raise PipelineError('INTERACTIVE_TERMINAL_REQUIRED')
            print('Rakuten UI Portal maintenance only. The original proof will NOT be renewed.')
            print('This permits collection only until 7 days after the original proof expires.')
            answer = input('Type MAINTENANCE to approve this one-time exception: ')
            if not hmac.compare_digest(answer, 'MAINTENANCE'):
                raise PipelineError('MAINTENANCE_NOT_CONFIRMED')
            result = authorize_maintenance_continuity(
                args.authorize_maintenance, credentials, datetime.now(timezone.utc))
            print(json.dumps({'affiliateMaintenance': 'authorized',
                              'expiresAt': result['expiresAt']}))
        elif args.authorize_maintenance_20261124:
            if not sys.stdin.isatty():
                raise PipelineError('INTERACTIVE_TERMINAL_REQUIRED')
            print('Official notice 2026-11-24: https://affiliate.rakuten.co.jp/info/')
            print('Confirm the portal remains unavailable, the account/IDs are unchanged,')
            print('and approve continuity only through Dec 15 JST. No genuine proof is renewed.')
            answer = input('Type MAINTENANCE-20261124 to authorize once: ')
            if not hmac.compare_digest(answer, 'MAINTENANCE-20261124'):
                raise PipelineError('MAINTENANCE_NOT_CONFIRMED')
            result = authorize_maintenance_followup(
                args.authorize_maintenance_20261124, credentials, datetime.now(timezone.utc))
            print(json.dumps({'affiliateMaintenance': FOLLOWUP_MODE,
                              'expiresAt': result['expiresAt']}))
        elif args.check_maintenance_20261215:
            _pending_december(args.check_maintenance_20261215, credentials, datetime.now(timezone.utc))
            print('DECEMBER_HISTORY_MATCHED_PENDING_OPERATOR_APPROVAL')
        elif args.authorize_maintenance_20261215:
            result = _authorize_december(args.authorize_maintenance_20261215, credentials)
            print(json.dumps({'affiliateMaintenance': result['mode'], 'authorizedAt': result['authorizedAt'],
                              'expiresAt': result['expiresAt']}))
        elif args.check_affiliate_proof:
            result = affiliate_proof(args.check_affiliate_proof, credentials, datetime.now(timezone.utc))
            if not result['verified']:
                raise PipelineError('AFFILIATE_CONFIRMATION_REQUIRED')
            print(json.dumps({'affiliateProof': (result['mode']
                                               if result.get('mode') in CONTINUITY_MODES
                                               else 'valid'),
                              'expiresAt': result['expiresAt']}))
        else:
            print(json.dumps({'windowsCredentialsReadable': {name: True for name in NAMES}}))
        return 0
    except PipelineError as exc:
        print('CREDENTIAL_CHECK_STOPPED: ' + str(exc))
        return 1
    except Exception:
        print('CREDENTIAL_CHECK_STOPPED: INTERNAL_ERROR')
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
