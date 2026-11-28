"""Poll, independent publication discovery, delivery and UI failure boundaries."""
import importlib.util
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch
from test_regressions import IsolatedFixtures
from src import config
from src.toc_manager import TOCEntry
from src.release_tracker import ReleaseTracker


class PublicationWorkflowTests(IsolatedFixtures):
    def poll(self, publications):
        from src.update_checker import check_for_new_chapters
        cfg=config.Config(output=config.OutputConfig(checkpoint_dir=str(self.cp.checkpoint_dir)))
        entries={s:[TOCEntry(arc,k,k,source_type=s) for k in keys] for s,(arc,keys) in publications.items()}
        with patch('src.update_checker.get_config',return_value=cfg), \
                patch('src.catalog_refresh.fetch_latest_catalogs',new=AsyncMock(return_value=entries)), \
                patch('src.update_checker.get_local_progress',side_effect=AssertionError('Publication must not read translation progress')):
            return check_for_new_chapters()

    def test_completed_new_release_is_detected_regardless_of_local_arc(self):
        self.poll({'wct':(10,['13']),'syosetu':(11,['0'])})
        st=self.cp.create_state('arc10_chapter14',['Source'],arc_number=10,source_type='wct')
        st.translated_paragraphs=['Çeviri'];st.current_index=1;self.cp.mark_completed(st)
        config.save_user_setting('last_active_arc',7)
        result=self.poll({'wct':(10,['13','14']),'syosetu':(11,['0'])})
        self.assertTrue(result.has_new_wct)
        self.assertEqual((result.wct_arc,result.syosetu_arc),(10,11))
        self.assertEqual((result.recommended_arc,result.recommended_chapter),(10,'14'))
        self.assertEqual(config.load_user_settings(),{'last_active_arc':7})

    def test_same_release_remains_pending_until_delivery_acknowledgement(self):
        self.poll({'wct':(10,['13'])})
        self.assertTrue(self.poll({'wct':(10,['13','14'])}).has_new_wct)
        self.assertTrue(self.poll({'wct':(10,['13','14'])}).has_new_wct)
        ReleaseTracker(self.root).deliver(lambda *args: True)
        self.assertFalse(self.poll({'wct':(10,['13','14'])}).has_new_wct)

    def test_failed_poll_preserves_success_time_and_existing_pending(self):
        self.poll({'wct':(10,['13']),'syosetu':(11,['0'])})
        tracker=ReleaseTracker(self.root);before=tracker.status()['last_success_ts']
        with patch('src.release_tracker.time.time',return_value=before+1000):
            result=self.poll({})
        self.assertEqual(result.catalog_warnings,('wct','syosetu'))
        self.assertEqual(tracker.status()['last_success_ts'],before)
        self.assertEqual(tracker.status()['last_attempt_ts'],before+1000)

    async def test_discovery_uses_source_links_and_full_syosetu_arc_context(self):
        from src.catalog_refresh import fetch_latest_catalogs
        from src.scraper import ChapterInfo
        chapters=[ChapterInfo(index=i,title=f'Chapter {i}',url=f'https://example/{i}',arc_number=a,chapter_key=k)
                  for i,(a,k) in enumerate([(7,'80'),(11,'0'),(11,'1')],1)]
        wct=ChapterInfo(index=1,title='Chapter 14',url='https://witchculttranslation.com/arc-10-chapter-14/',arc_number=10,chapter_key='14')
        page='<a href="/arc-7/">old</a><a href="/arc-10/">latest</a><a href="https://evil.invalid/arc-999/">external</a>'
        with patch('src.scraper.WCTScraper._fetch_html',new=AsyncMock(return_value=page)), \
                patch('src.scraper.WCTScraper.fetch_arc_toc_with_titles',new=AsyncMock(return_value=[wct])) as fetch, \
                patch('src.scraper.SyosetuScraper.get_chapter_list',new=AsyncMock(return_value=chapters)):
            result=await fetch_latest_catalogs(config.Config())
        fetch.assert_awaited_once_with(10)
        self.assertEqual({e.arc_number for e in result['syosetu']},{11})
        self.assertEqual([e.chapter_key for e in result['syosetu']],['0','1'])

    def test_real_notification_sender_reports_permission_channel_and_post_failure(self):
        from src.android_notify import AndroidBackgroundManager
        manager=AndroidBackgroundManager(log=Mock());manager.is_android=True
        manager._init_service_context=Mock(return_value=True)
        manager._notif_manager=Mock();manager._notif_manager.areNotificationsEnabled.return_value=False
        builder=Mock();classes={'android.os.Build$VERSION':SimpleNamespace(SDK_INT=36),
                              'android.app.Notification$Builder':Mock(return_value=builder),'java.lang.String':str}
        java=SimpleNamespace(autoclass=lambda name:classes[name])
        with patch.dict('sys.modules',{'jnius':java}):
            self.assertFalse(manager.send_new_chapter_notification('title','body'))
            manager._notif_manager.notify.assert_not_called()
            manager._notif_manager.areNotificationsEnabled.return_value=True
            manager._notif_manager.getNotificationChannel.return_value.getImportance.return_value=0
            self.assertFalse(manager.send_new_chapter_notification('title','body'))
            manager._notif_manager.getNotificationChannel.return_value.getImportance.return_value=3
            self.assertTrue(manager.send_new_chapter_notification('title','body'))
            manager._notif_manager.notify.side_effect=RuntimeError('fixture')
            self.assertFalse(manager.send_new_chapter_notification('title','body'))

    @unittest.skipUnless(importlib.util.find_spec('kivy'), 'Kivy runtime required')
    def test_interval_ui_reports_system_schedule_failure(self):
        from main import EMTAppLayout
        background=Mock();background.schedule_update_check_alarm.return_value=False
        owner=SimpleNamespace(check_interval_hours=0,btn_interval_cycle=SimpleNamespace(),append_log=Mock(),
                              services=SimpleNamespace(save_user_setting=Mock(return_value=True),get_background_manager=lambda:background))
        EMTAppLayout._cycle_update_check_interval(owner,None)
        self.assertIn('kurulamadı',owner.append_log.call_args.args[0])
        self.assertEqual(owner.check_interval_hours,6)
