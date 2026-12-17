"""A batch whose processed count differs from its accepted count is never ready and keeps its staging files."""

from datetime import datetime
from unittest.mock import patch
from tests.test_event_photo_completeness import CompletenessTestCase
import app.services.photo_processing_service as pps


class CompletionGuardTests(CompletenessTestCase):
    def test_missing_accepted_photo_never_becomes_ready_or_loses_staging(self):
        batch=self.batch(); batch.source_type='local'; batch.workflow_version=2
        batch.total_photos=4; batch.rejected_photos=1; batch.processed_photos=2; batch.failed_photos=0
        deadline=datetime(2030,1,1); batch.delete_at=deadline
        staging=self.storage/'synthetic-staging'; staging.mkdir(parents=True)
        (staging/'remaining.jpg').write_bytes(b'placeholder')
        with patch.object(pps,'upload_staging_dir',return_value=staging):
            pps._finalize_batch_status(batch)
        self.assertEqual(batch.status,'needs_retry')
        self.assertIn('1 accepted photo(s) unaccounted',batch.current_stage)
        self.assertTrue(staging.exists())
        self.assertEqual(batch.delete_at,deadline)

    def test_overcount_is_incomplete_too(self):
        batch=self.batch(); batch.total_photos=2; batch.processed_photos=3
        pps._finalize_batch_status(batch)
        self.assertEqual(batch.status,'needs_retry')
