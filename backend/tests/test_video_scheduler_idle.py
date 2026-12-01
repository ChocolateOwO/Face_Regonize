"""Idle video-scheduler cost (Mice Hub request 18) and the summary cache that
replaced per-poll parsing of every state.json. Synthetic data only."""
import json
import os
import threading
import time
import unittest
from unittest.mock import patch

import test_drive_video_batch as fixture
from test_drive_video_batch import PARENT, ACCOUNT
from app.services import video_scheduler as scheduler
from app.services import local_video_experiment as video, drive_video_batch as batch, drive_video_source as drive
from app.services.scan_settings import ScanSettings


class CountingJson:
    """Stands in for the json module inside local_video_experiment."""
    def __init__(self):
        self.loads_calls = 0
    def loads(self, text, *args, **kwargs):
        self.loads_calls += 1
        return json.loads(text, *args, **kwargs)
    def __getattr__(self, name):
        return getattr(json, name)


class IdleSchedulerTests(unittest.TestCase):
    for _name, _method in fixture.DriveBatchTests.__dict__.items():
        if callable(_method) and not _name.startswith('test_'):
            locals()[_name] = _method

    def submit(self, name='Synthetic queue', keys=None):
        return batch.create(name, PARENT, keys or list(self.items), ACCOUNT['account_id'], ScanSettings())

    def wait_jobs(self, *jobs, timeout=20):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            states = [video.get(s['id']) for s in jobs]
            if all(s['status'] not in video.ACTIVE for s in states) and not scheduler._workers:
                return states
            time.sleep(.01)
        self.fail('Synthetic queue did not drain')

    def simple_download(self, item, parent, account, path, cancelled, progress):
        self.downloads.append(item['file_id'])
        data = self.payloads[item['file_id']]
        path.write_bytes(data); progress(len(data))
        return {'bytes': len(data), 'sha256': 'synthetic'}

    def big_completed_job(self, megabytes=6.4):
        """A finished scheduler job whose state.json is as large as the one measured on the Hub PC."""
        state = video.allocate('large.mp4')
        filler = 'x' * 1000
        state.update(status='completed', scheduler_version=1, queued_at=video.now(), last_dispatched=1,
                     samples=[{'i': i, 'pad': filler} for i in range(int(megabytes * 1000))])
        with video._lock:
            video._write(state)
        size = (video.directory(state['id']) / 'state.json').stat().st_size
        self.assertGreater(size, megabytes * 0.95 * 1e6)
        return state

    def test_idle_ticks_parse_no_state(self):
        self.big_completed_job()
        counter = CountingJson()
        with patch.object(video, 'json', counter), patch.object(scheduler, 'config', lambda: {'max_workers': 2}):
            began = time.perf_counter()
            for _ in range(40):           # 10 s of the old 0.25 s polling
                scheduler.tick()
            elapsed = time.perf_counter() - began
        self.assertEqual(counter.loads_calls, 0)
        self.assertLess(elapsed / 40, 0.02, f'{elapsed / 40 * 1000:.1f} ms per idle tick')

    def test_summary_follows_every_write_and_outside_change(self):
        job = self.big_completed_job(0.01)
        row = lambda: next(r for r in video.job_summaries() if r['id'] == job['id'])
        self.assertEqual(row()['status'], 'completed')
        # Written by this process (update).
        with video._lock:
            state = video._read(job['id']); state['status'] = 'queued'; video._write(state)
        self.assertEqual(row()['status'], 'queued')
        # Written behind the cache (another process, a restore): a new file.
        path = video.directory(job['id']) / 'state.json'
        state = json.loads(path.read_text('utf-8')); state['status'] = 'failed'
        temp = path.with_name('outside.json'); temp.write_text(json.dumps(state), 'utf-8'); os.replace(temp, path)
        self.assertEqual(row()['status'], 'failed')
        # Deleted.
        video.remove(job['id'])
        self.assertNotIn(job['id'], [r['id'] for r in video.job_summaries()])
        self.assertNotIn(job['id'], video._summaries)

    def test_enqueue_wakes_the_running_loop(self):
        self.big_completed_job()
        started = threading.Event()
        def download(*args):
            started.set()
            return self.simple_download(*args)
        with patch.object(drive, 'download', download):
            scheduler.launch()
            time.sleep(2.2)                # the loop is now in its long idle wait
            began = time.perf_counter()
            job = self.submit('Wake on enqueue', [next(iter(self.items))])
            self.assertTrue(started.wait(5))
            latency = time.perf_counter() - began
            self.wait_jobs(job)
        self.assertLess(latency, 0.5, f'enqueue to start {latency * 1000:.0f} ms')

    def test_finish_and_cancel_wake_the_next_batch(self):
        gate = threading.Event()
        started = []
        def download(item, *rest):
            started.append((item['file_id'], time.perf_counter()))
            if item['file_id'] == 'video_00001':
                self.assertTrue(gate.wait(5))
            return self.simple_download(item, *rest)
        keys = list(self.items)
        ended = {}
        real_run = scheduler.run_source
        def run_source(key, source, token):
            # The worker's own end (its finally sets _wake): the latency under
            # test is from here to the next start, not the worker's own work.
            try:
                return real_run(key, source, token)
            finally:
                ended.setdefault(key[0], time.perf_counter())
        with patch.object(drive, 'download', download), patch.object(scheduler, 'run_source', run_source):
            first = self.submit('Held', [keys[0]])
            second = self.submit('Next', [keys[1]])
            third = self.submit('Cancelled then next', [keys[2], keys[3]])
            deadline = time.monotonic() + 5
            while not started and time.monotonic() < deadline: time.sleep(.01)
            time.sleep(2.2)                # long idle wait while one worker holds the only slot
            scheduler.cancel(third['id'])
            gate.set()
            states = self.wait_jobs(first, second, third)
        later = [t for key, t in started if key == 'video_00002']
        self.assertEqual(len(later), 1)
        self.assertLess(later[0] - ended[first['id']], 0.5, f'finish to next start {(later[0] - ended[first["id"]]) * 1000:.0f} ms')
        self.assertEqual([s['status'] for s in states[:2]], ['completed', 'completed'])
        self.assertEqual(states[2]['status'], 'cancelled')
        self.assertNotIn('video_00003', [key for key, _ in started])   # never dispatched after cancel

    def test_concurrent_ticks_never_dispatch_a_source_twice(self):
        stop = threading.Event()
        def hammer():
            while not stop.is_set():
                scheduler.tick()
        with patch.object(scheduler, 'config', lambda: {'max_workers': 3}), \
             patch.object(drive, 'download', self.simple_download):
            threads = [threading.Thread(target=hammer, daemon=True) for _ in range(3)]
            for t in threads: t.start()
            try:
                jobs = [self.submit('A', list(self.items)[:4]), self.submit('B', list(self.items)[4:])]
                states = self.wait_jobs(*jobs)
            finally:
                stop.set()
                for t in threads: t.join(5)
        self.assertEqual(sorted(self.downloads), sorted(self.items))   # each source exactly once
        for state in states:
            self.assertEqual(state['status'], 'completed')
            self.assertTrue(all(s['status'] == 'completed' for s in state['videos']))


if __name__ == '__main__':
    unittest.main()
