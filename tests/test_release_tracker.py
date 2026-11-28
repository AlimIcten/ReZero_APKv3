"""Publication history is independent of translation and browse caches."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch


class ReleaseTrackerTests(unittest.TestCase):
    def setUp(self):
        self.tmp=TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.root=Path(self.tmp.name)

    def tracker(self):
        from src.release_tracker import ReleaseTracker
        return ReleaseTracker(self.root)

    def test_fresh_baseline_is_silent_then_each_new_key_is_pending(self):
        tracker=self.tracker()
        tracker.observe({'syosetu':(10,['13'])},now=100)
        self.assertEqual(tracker.pending(),[])
        tracker.observe({'syosetu':(10,['13','14'])},now=200)
        self.assertEqual([(e['arc'],e['key']) for e in tracker.pending()],[(10,'14')])

    def test_completed_translation_and_toc_refresh_do_not_consume_release(self):
        tracker=self.tracker();tracker.observe({'wct':(10,['1','3'])},now=100)
        (self.root/'chapter_titles_cache.json').write_text('{}')
        (self.root/'user_settings.json').write_text(json.dumps({'seen_wct_arc10':'3'}))
        tracker.observe({'wct':(10,['1','1.5','3'])},now=200)
        self.assertEqual([e['key'] for e in tracker.pending()],['1.5'])

    def test_failed_notification_survives_reopen_and_no_new_remote_release(self):
        tracker=self.tracker();tracker.observe({'wct':(7,['1'])},now=100)
        tracker.observe({'wct':(7,['1','2'])},now=200)
        self.assertFalse(tracker.deliver(Mock(return_value=False)))
        tracker=self.tracker();tracker.observe({'wct':(7,['1','2'])},now=300)
        send=Mock(return_value=True)
        self.assertTrue(tracker.deliver(send));send.assert_called_once()
        self.assertEqual(self.tracker().pending(),[])

    def test_source_errors_never_advance_last_success(self):
        tracker=self.tracker();tracker.observe({'wct':(10,['1']),'syosetu':(11,['0'])},now=100)
        tracker.observe({'wct':(10,['1','2'])},now=200)
        state=tracker.status()
        self.assertEqual(state['sources']['wct']['last_success_ts'],200)
        self.assertEqual(state['sources']['syosetu']['last_success_ts'],100)
        self.assertEqual(state['last_success_ts'],100)
        self.assertEqual(state['last_attempt_ts'],200)

    def test_new_arc_prologue_and_sources_in_different_arcs(self):
        tracker=self.tracker();tracker.observe({'wct':(9,['75B']),'syosetu':(10,['13'])},now=100)
        tracker.observe({'wct':(9,['75B','76']),'syosetu':(11,['0'])},now=200)
        self.assertEqual({(e['source'],e['arc'],e['key']) for e in tracker.pending()},
                         {('wct',9,'76'),('syosetu',11,'0')})

    def test_snapshot_and_pending_are_not_committed_on_write_failure(self):
        tracker=self.tracker();tracker.observe({'wct':(7,['1'])},now=100)
        before=tracker.path.read_bytes()
        with patch('src.state_file.os.replace',side_effect=OSError('fixture disk error')):
            with self.assertRaises(OSError):tracker.observe({'wct':(7,['1','2'])},now=200)
        self.assertEqual(tracker.path.read_bytes(),before)
        self.assertFalse(list(self.root.glob('*.tmp')))
        tracker.observe({'wct':(7,['1','2'])},now=300)
        self.assertEqual([e['key'] for e in tracker.pending()],['2'])

    def test_legacy_seen_boundary_does_not_notify_entire_history(self):
        tracker=self.tracker()
        tracker.observe({'syosetu':(10,['0','1','38','39','40'])},now=100,legacy={'seen_syo_arc10':'39'})
        self.assertEqual([e['key'] for e in tracker.pending()],['40'])

    def test_corrupt_or_future_state_is_not_replaced(self):
        tracker=self.tracker()
        for text in ['broken','{"version":2,"sources":{},"pending":[]}']:
            tracker.path.write_text(text)
            with self.assertRaises(ValueError):tracker.observe({'wct':(7,['1'])},now=100)
            self.assertEqual(tracker.path.read_text(),text)

    def test_two_instances_merge_without_duplicate_events_and_keep_removed_keys_seen(self):
        a=self.tracker();b=self.tracker();a.observe({'wct':(7,['1'])},now=100)
        b.observe({'wct':(7,['1','2'])},now=200)
        a.observe({'wct':(7,['1'])},now=300)
        b.observe({'wct':(7,['1','2'])},now=400)
        self.assertEqual([e['key'] for e in b.pending()],['2'])

    def test_two_real_process_writers_preserve_both_pending_publications(self):
        import subprocess, sys
        tracker=self.tracker();tracker.observe({'wct':(7,['1'])},now=100)
        code='''import sys
from src.release_tracker import ReleaseTracker
ReleaseTracker(sys.argv[1]).observe({'wct':(7,['1',sys.argv[2]])},now=200)
'''
        processes=[]
        try:
            for key in ('2','3'):
                processes.append(subprocess.Popen([sys.executable,'-c',code,str(self.root),key],cwd=Path(__file__).resolve().parents[1],stdout=subprocess.PIPE,stderr=subprocess.PIPE))
            for process in processes:
                out,err=process.communicate(timeout=15)
                self.assertEqual(process.returncode,0,err.decode()[-500:])
        finally:
            for process in processes:
                if process.poll() is None:process.kill();process.wait(timeout=5)
        self.assertEqual({e['key'] for e in tracker.pending()},{'2','3'})

    def test_post_before_failed_ack_keeps_replay_with_the_same_notification_text(self):
        tracker=self.tracker();tracker.observe({'wct':(7,['1'])},now=100)
        tracker.observe({'wct':(7,['1','2'])},now=200)
        before=tracker.path.read_bytes();send=Mock(return_value=True)
        with patch('src.state_file.os.replace',side_effect=OSError('fixture crash before ack')):
            with self.assertRaises(OSError):tracker.deliver(send)
        self.assertEqual(tracker.path.read_bytes(),before)
        tracker.deliver(send)
        self.assertEqual(send.call_count,2)
        self.assertEqual(send.call_args_list[0],send.call_args_list[1])
        self.assertEqual(tracker.pending(),[])

    def test_cancel_before_commit_leaves_state_unchanged(self):
        import threading
        from src.exceptions import TranslationCancelledError
        tracker=self.tracker();tracker.observe({'wct':(7,['1'])},now=100)
        before=tracker.path.read_bytes();cancel=threading.Event();cancel.set()
        with self.assertRaises(TranslationCancelledError):
            tracker.observe({'wct':(7,['1','2'])},now=200,cancel_event=cancel)
        self.assertEqual(tracker.path.read_bytes(),before)
