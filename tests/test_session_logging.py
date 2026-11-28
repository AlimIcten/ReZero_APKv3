import tempfile
from pathlib import Path
import unittest
from unittest.mock import Mock

from src.logger import EMTLogger, UICallbackRegistry, register_ui_callback, unregister_ui_callback


class SessionLoggingTests(unittest.TestCase):
    def test_log_files_and_callbacks_do_not_cross_session_or_legacy_pool(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            registries = [UICallbackRegistry(), UICallbackRegistry()]
            listeners = [Mock(), Mock()]
            logs = [EMTLogger(f'emt.session.{name}', str(root / name), callbacks=registry, isolated=True)
                    for name, registry in zip(('one', 'two'), registries)]
            legacy = Mock(); register_ui_callback(legacy)
            try:
                for registry, listener in zip(registries, listeners): registry.register(listener)
                logs[0].info('first-session-fixture')
                listeners[0].assert_called_once_with('first-session-fixture')
                listeners[1].assert_not_called(); legacy.assert_not_called()
                logs[0].close()
                logs[0].info('after-close-fixture')
                logs[1].info('second-session-fixture')
                listeners[0].assert_called_once()
                listeners[1].assert_called_once_with('second-session-fixture')
                first = ''.join(p.read_text() for p in (root / 'one').glob('*.log'))
                second = ''.join(p.read_text() for p in (root / 'two').glob('*.log'))
                self.assertIn('first-session-fixture', first)
                self.assertNotIn('second-session-fixture', first)
                self.assertNotIn('after-close-fixture', first)
                self.assertIn('second-session-fixture', second)
                self.assertNotIn('first-session-fixture', second)
            finally:
                unregister_ui_callback(legacy)
                for log in logs: log.close()

    def test_failing_callback_is_removed_only_from_its_registry(self):
        first, second = UICallbackRegistry(), UICallbackRegistry()
        failing, good = Mock(side_effect=RuntimeError('fixture')), Mock()
        first.register(failing); second.register(good)
        first.dispatch('first'); first.dispatch('again'); second.dispatch('second')
        failing.assert_called_once_with('first')
        good.assert_called_once_with('second')
