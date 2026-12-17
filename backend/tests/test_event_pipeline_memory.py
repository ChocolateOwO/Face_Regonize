"""Bounded memory regression, independent of allocator/RSS noise."""
import unittest
from unittest.mock import patch
import cv2
import app.services.event_pipeline_service as eps
from tests.test_event_pipeline_service import PipelineTestCase, FakeSource, _image, _fake_source_item


class PipelineMemoryTests(PipelineTestCase):
    def test_completed_items_release_pixels_bytes_and_exception_frames(self):
        data = cv2.imencode('.png', _image(1))[1].tobytes()
        files = {f'{i}.png': data for i in range(30)}
        files['fetch.png'] = None
        files['decode.png'] = b'invalid synthetic media'
        source = FakeSource(files)
        pipe = self.make_pipeline(source, dict(fetch_workers=2, decode_workers=2, render_workers=2, max_inflight=3))
        items = []
        real_item = eps.PhotoWorkItem
        def track(**kwargs):
            obj = real_item(**kwargs)
            items.append(obj)  # Intentionally retain metadata like diagnostic tooling.
            return obj
        original_commit = pipe._commit_item
        live_at_commit = []
        def commit(*args):
            live_at_commit.append(sum(i.img is not None for i in items))
            return original_commit(*args)
        with patch.object(eps, 'PhotoWorkItem', side_effect=track), \
             patch.object(eps, 'detect_event_faces', return_value=[]), \
             patch.object(pipe, '_commit_item', side_effect=commit):
            pipe.run([(i, _fake_source_item(n), n) for i, n in enumerate(files)], self.batch_storage_dir, self.batch_id)
        self.assertLessEqual(max(live_at_commit), 3, 'Completed photos must not accumulate behind the admission cap')
        self.assertEqual(self.batch().processed_photos, 30)
        self.assertEqual(self.batch().rejected_photos, 2)
        for item in items:
            self.assertIsNone(item.img)
            self.assertIsNone(item.file_bytes)
            self.assertIsNone(item.finalized_bytes)
            self.assertIsNone(item.error, 'Tracebacks can retain full decoded images')
            self.assertEqual(item.faces, [])
            self.assertEqual(item.candidates, [])
        self.assertEqual(pipe._in_flight, 0)


if __name__ == '__main__':
    unittest.main()
