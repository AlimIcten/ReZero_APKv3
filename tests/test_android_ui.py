"""Permission adapter routing with fake Java; not Android device evidence."""
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from src.android_ui import configure_android_keyboard, request_android_permissions


class AndroidUITests(unittest.TestCase):
    def test_keyboard_resize_is_dispatched_to_android_ui_thread_and_reports_failure(self):
        window, log = Mock(), Mock()
        callbacks = []
        def dispatch(callback):
            callbacks.append(callback)
            return Mock()
        activity = SimpleNamespace(mActivity=SimpleNamespace(getWindow=lambda: window))
        params = SimpleNamespace(SOFT_INPUT_ADJUST_RESIZE=16)
        java = SimpleNamespace(autoclass=lambda name: activity if name.endswith('PythonActivity') else params)
        modules = {'android': SimpleNamespace(),
                   'android.runnable': SimpleNamespace(run_on_ui_thread=dispatch), 'jnius': java}
        with patch.dict('sys.modules', modules):
            configure_android_keyboard(log)
            window.setSoftInputMode.assert_not_called()
            callbacks[0]()
            window.setSoftInputMode.assert_called_once_with(16)
            log.assert_not_called()
            window.setSoftInputMode.side_effect = RuntimeError('fixture')
            callbacks[0]()
        log.assert_called_once_with('[Klavye]: Ekran boyutlandırması ayarlanamadı.')

    def test_api30_plus_uses_adjust_nothing_and_reads_ime_inset_overlap(self):
        window, log = Mock(), Mock()
        callbacks = []

        def dispatch(callback):
            callbacks.append(callback)
            return Mock()

        rect_holder = {}

        class FakeRect:
            def __init__(self):
                self.bottom = 0

        content_view = Mock()

        def fill_rect(rect):
            rect.bottom = rect_holder['content_bottom']
            return rect_holder['rect_ok']

        content_view.getGlobalVisibleRect.side_effect = fill_rect

        inset_values = {'ime': 900, 'nav': 126}
        insets = Mock()
        insets.getInsets.side_effect = lambda kind: SimpleNamespace(bottom=inset_values[kind])
        decor = Mock()
        decor.getRootWindowInsets.return_value = insets
        decor.getHeight.return_value = 2340
        window.getDecorView.return_value = decor

        activity_inst = SimpleNamespace(
            getWindow=lambda: window,
            findViewById=lambda vid: content_view if vid == 0x01020002 else None,
        )
        classes = {
            'org.kivy.android.PythonActivity': SimpleNamespace(mActivity=activity_inst),
            'android.view.WindowManager$LayoutParams': SimpleNamespace(
                SOFT_INPUT_ADJUST_RESIZE=16,
                SOFT_INPUT_ADJUST_NOTHING=48,
            ),
            'android.os.Build$VERSION': SimpleNamespace(SDK_INT=36),
            'android.view.WindowInsets$Type': SimpleNamespace(ime=lambda: 'ime', navigationBars=lambda: 'nav'),
            'android.graphics.Rect': FakeRect,
        }
        java = SimpleNamespace(autoclass=classes.__getitem__)
        modules = {
            'android': SimpleNamespace(),
            'android.runnable': SimpleNamespace(run_on_ui_thread=dispatch),
            'jnius': java,
        }
        with patch.dict('sys.modules', modules):
            monitor = configure_android_keyboard(log)
            callbacks.pop(0)()
            window.setSoftInputMode.assert_called_once_with(48)
            self.assertTrue(monitor.uses_insets)
            self.assertEqual(monitor.ime_height, 0)

            # Standard fullscreen=0 window above navigation bar: 900 - (2340 - 2214) = 774
            rect_holder['content_bottom'] = 2214
            rect_holder['rect_ok'] = True
            monitor.request_refresh()
            # Backpressure prevents duplicate queued reads while one is pending
            monitor.request_refresh()
            self.assertEqual(len(callbacks), 1)
            callbacks.pop(0)()
            self.assertEqual(monitor.ime_height, 774)

            # Edge-to-edge window (content fills entire decor height): full 900 px overlap
            rect_holder['content_bottom'] = 2340
            monitor.request_refresh()
            callbacks.pop(0)()
            self.assertEqual(monitor.ime_height, 900)

            # Keyboard dismissed
            inset_values['ime'] = 0
            monitor.request_refresh()
            callbacks.pop(0)()
            self.assertEqual(monitor.ime_height, 0)
        log.assert_not_called()

    def test_tracking_migrates_old_alarm_to_job_and_cancels_cleanly(self):
        from src.android_notify import AndroidBackgroundManager
        for hours in (0, 6):
            for accepted in (True, False):
                with self.subTest(hours=hours, accepted=accepted):
                    manager = AndroidBackgroundManager(log=Mock())
                    manager.is_android = True
                    manager._context = context = Mock()
                    context.getPackageName.return_value = 'fixture.package'
                    context.getSystemService.return_value = alarm = Mock()
                    service, pending, scheduler = Mock(), Mock(FLAG_UPDATE_CURRENT=1), Mock()
                    scheduler.schedule.return_value = accepted
                    classes = {
                        'android.content.Context': SimpleNamespace(ALARM_SERVICE='alarm'),
                        'android.app.PendingIntent': pending,
                        'android.os.Build$VERSION': SimpleNamespace(SDK_INT=36),
                        'fixture.package.ServiceEmtchecker': service,
                        'org.emt.background.UpdateCheckJobService': scheduler,
                    }
                    java = SimpleNamespace(autoclass=classes.__getitem__, cast=lambda kind, value: value)
                    with patch.dict('sys.modules', {'jnius': java}), \
                            patch.object(manager, '_init_service_context', return_value=True):
                        self.assertEqual(manager.schedule_update_check_alarm(hours), accepted)
                    self.assertIs(pending.getForegroundService.call_args.args[2], service.getDefaultIntent.return_value)
                    alarm.cancel.assert_called_once_with(pending.getForegroundService.return_value)
                    scheduler.schedule.assert_called_once_with(context, hours * 3600 * 1000)
                    alarm.setAndAllowWhileIdle.assert_not_called()

    def test_job_completion_uses_scheduler_without_stopping_foreground_service(self):
        from src.android_notify import AndroidBackgroundManager
        manager = AndroidBackgroundManager(log=Mock())
        manager.is_android = True
        service = Mock()
        job = Mock()
        java = SimpleNamespace(autoclass=lambda name: SimpleNamespace(mService=service),
                               cast=lambda kind, value: job)
        with patch.dict('sys.modules', {'jnius': java}):
            self.assertTrue(manager.is_scheduled_update_check())
            manager.stop_ephemeral_service()
        job.finishScheduledCheck.assert_called_once_with()
        service.stopSelf.assert_not_called()
        service.stopForeground.assert_not_called()

    def test_sdk_permission_matrix_and_result_callbacks(self):
        permission = SimpleNamespace(READ_EXTERNAL_STORAGE='read', WRITE_EXTERNAL_STORAGE='write', POST_NOTIFICATIONS='notify')
        for sdk, expected in ((26, ['read', 'write']), (29, []), (32, []), (33, ['notify']), (34, ['notify'])):
            with self.subTest(sdk=sdk):
                log, request = Mock(), Mock()
                modules = {'jnius': SimpleNamespace(autoclass=lambda name: SimpleNamespace(SDK_INT=sdk)),
                           'android': SimpleNamespace(),
                           'android.permissions': SimpleNamespace(Permission=permission, request_permissions=request)}
                with patch.dict('sys.modules', modules): request_android_permissions(log)
                if expected:
                    self.assertEqual(request.call_args.args[0], expected)
                    callback = request.call_args.args[1]
                    callback(expected, [False] * len(expected))
                    self.assertIn('reddedildi', log.call_args.args[0])
                    callback(expected, [True] * len(expected))
                    self.assertIn('onaylandı', log.call_args.args[0])
                else: request.assert_not_called()

    def test_java_failure_is_reported_through_injected_logger(self):
        log = Mock()
        with patch.dict('sys.modules', {'jnius': SimpleNamespace(autoclass=Mock(side_effect=RuntimeError('fixture'))),
                                      'android': SimpleNamespace(),
                                      'android.permissions': SimpleNamespace(Permission=Mock(), request_permissions=Mock())}):
            request_android_permissions(log)
        log.assert_called_once_with('[İzin Kontrolü]: fixture')
