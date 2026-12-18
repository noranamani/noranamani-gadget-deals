"""Public continuity windows shared by collection, publication and the expiry watch.

No credentials, marker hashes, or Windows access. Timestamps for the two earlier
consents are from the Dec 15 published collection-status at 24385d1, not from a
new clock or a new confirmation. They apply only to this v3 exception.
"""
from datetime import datetime, timedelta, timezone

if __package__:
    from .pipeline_common import PipelineError, timestamp
else:
    from pipeline_common import PipelineError, timestamp

MAINTENANCE_ABSOLUTE_END = datetime(2026, 11, 27, 5, 37, 21, 374999, tzinfo=timezone.utc)
FOLLOWUP_MODE = 'maintenance_continuity_20261124'
FOLLOWUP_START = datetime(2026, 11, 24, 15, 0, tzinfo=timezone.utc)
FOLLOWUP_END = datetime(2026, 12, 15, 15, 0, tzinfo=timezone.utc)
FOLLOWUP_ORIGINAL_EXPIRY = MAINTENANCE_ABSOLUTE_END - timedelta(days=7)

DECEMBER_MODE = 'maintenance_continuity_20261215'
FIRST_APPROVAL = datetime(2026, 11, 19, 6, 7, 0, 545452, tzinfo=timezone.utc)
SECOND_APPROVAL = datetime(2026, 11, 25, 0, 4, 15, 218688, tzinfo=timezone.utc)
# Issue 35, comment 7790143671. This is a lower bound, never the consent time.
DECEMBER_REQUEST = datetime(2026, 12, 17, 0, 12, 45, tzinfo=timezone.utc)
DECEMBER_END = datetime(2027, 1, 6, 15, 0, tzinfo=timezone.utc)
CONTINUITY_MODES = ('maintenance_continuity', FOLLOWUP_MODE, DECEMBER_MODE)


def validate_continuity(status: dict, collected: datetime, accepted_until: datetime) -> None:
    """Validate the public evidence at collection. The caller checks current expiry."""
    fields = {name for name in status if name.startswith('affiliate')}
    expected = {'affiliateVerified', 'affiliateVerificationExpiresAt'}
    if 'affiliateVerificationMode' not in status:
        if fields != expected:
            raise PipelineError('AFFILIATE_MAINTENANCE_MODE_INVALID')
        return  # Genuine proofs have no maintenance metadata.
    mode = status['affiliateVerificationMode']
    if mode not in CONTINUITY_MODES:
        raise PipelineError('AFFILIATE_MAINTENANCE_MODE_INVALID')
    expected.update(('affiliateVerificationMode', 'affiliateOriginalProofExpiresAt',
                     'affiliateContinuityAuthorizedAt'))
    original = timestamp(status.get('affiliateOriginalProofExpiresAt'))
    authorized = timestamp(status.get('affiliateContinuityAuthorizedAt'))
    valid = (status.get('affiliateVerified') is True and authorized <= collected < accepted_until)
    if mode == DECEMBER_MODE:
        expected.update(('affiliateFirstContinuityAuthorizedAt', 'affiliatePriorContinuityAuthorizedAt',
                         'affiliatePriorContinuityExpiresAt'))
        valid = (valid and original == FOLLOWUP_ORIGINAL_EXPIRY
                 and timestamp(status.get('affiliateFirstContinuityAuthorizedAt')) == FIRST_APPROVAL
                 and timestamp(status.get('affiliatePriorContinuityAuthorizedAt')) == SECOND_APPROVAL
                 and timestamp(status.get('affiliatePriorContinuityExpiresAt')) == FOLLOWUP_END
                 and DECEMBER_REQUEST <= authorized < DECEMBER_END and accepted_until == DECEMBER_END)
    elif mode == FOLLOWUP_MODE:
        expected.add('affiliatePriorContinuityAuthorizedAt')
        first = timestamp(status.get('affiliatePriorContinuityAuthorizedAt'))
        valid = (valid and original == FOLLOWUP_ORIGINAL_EXPIRY
                 and original - timedelta(days=30) <= first <= authorized
                 and FOLLOWUP_START <= authorized < MAINTENANCE_ABSOLUTE_END
                 and accepted_until == FOLLOWUP_END)
    else:
        valid = (valid and original - timedelta(days=30) <= authorized < original + timedelta(days=7)
                 and accepted_until == original + timedelta(days=7)
                 and accepted_until <= MAINTENANCE_ABSOLUTE_END and original <= collected)
    if fields != expected or not valid:
        raise PipelineError('AFFILIATE_MAINTENANCE_WINDOW_INVALID')
