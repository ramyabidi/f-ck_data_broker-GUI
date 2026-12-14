"""The desktop integration uses the same local backend and never persists credentials."""

import json
import sys
import tempfile
from pathlib import Path
from unittest import mock

from fuck_data_brokers import gui_config, outbound, roster, storage, tracker
from fuck_data_brokers.gui import DesktopApp
from fuck_data_brokers.gui_backend import Backend, OperationCancelled

from .support import FdbCase


class GuiSettingsTests(FdbCase):
    def test_dark_mode_is_the_first_launch_default(self):
        self.assertEqual(gui_config.DEFAULTS['theme'], 'dark')

    def test_activity_log_expands_for_updates_and_can_be_collapsed(self):
        app = DesktopApp.__new__(DesktopApp)
        app._activity_expanded = False
        app.log_box = mock.Mock()
        app.activity_toggle = mock.Mock()

        app._log('Running', 'Refresh broker list')

        self.assertTrue(app._activity_expanded)
        app.log_box.pack.assert_called_once_with(fill='x', padx=4, pady=(0, 5))
        app.activity_toggle.configure.assert_called_once_with(text='Hide activity')

        app._toggle_activity()

        self.assertFalse(app._activity_expanded)
        app.log_box.pack_forget.assert_called_once_with()
        app.activity_toggle.configure.assert_called_with(text='Show activity')

    def test_settings_round_trip_and_unknown_credential_fields_are_not_saved(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        path = Path(folder.name, 'gui.json')
        settings = dict(gui_config.DEFAULTS, smtp_host='smtp.example.com',
                        app_credential='not-a-real-credential')

        saved = gui_config.save(settings, path)

        self.assertEqual(gui_config.load(path), dict(gui_config.DEFAULTS, smtp_host='smtp.example.com'))
        self.assertNotIn('app_credential', saved)
        self.assertNotIn('not-a-real-credential', path.read_text(encoding='utf-8'))

    def test_system_theme_is_a_persisted_supported_appearance(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        path = Path(folder.name, 'gui.json')

        saved = gui_config.save(dict(gui_config.DEFAULTS, theme='system'), path)

        self.assertEqual(saved['theme'], 'system')
        self.assertEqual(gui_config.load(path)['theme'], 'system')

    def test_windows_system_theme_reads_the_app_mode_preference(self):
        registry = mock.MagicMock()
        registry.HKEY_CURRENT_USER = object()
        registry.OpenKey.return_value.__enter__.return_value = object()
        registry.QueryValueEx.return_value = (0, 0)
        with mock.patch.object(gui_config.os, 'name', 'nt'), \
                mock.patch.dict(sys.modules, {'winreg': registry}):
            self.assertEqual(gui_config.system_theme(), 'dark')
        registry.QueryValueEx.assert_called_once_with(
            registry.OpenKey.return_value.__enter__.return_value, 'AppsUseLightTheme')

    def test_desktop_letter_action_writes_a_real_backend_draft(self):
        self.person()
        storage.save(self.state)
        backend = Backend()

        result = backend.write_letters(1, 'Example Broker 1')

        self.assertEqual(len(result['made']), 1)
        request = storage.load()['requests'][result['made'][0]['ref']]
        self.assertEqual(request['state'], 'draft')
        self.assertIn('Avery Exampleton', request['body'])
        self.assertTrue(Path(result['page']).is_file())

    def test_skip_action_only_changes_the_selected_broker(self):
        first = roster.add_broker(self.state, 'Northstar', 'privacy@northstar.example.com')
        roster.add_broker(self.state, 'Northstar Directory', 'privacy@directory.example.com')
        storage.save(self.state)

        Backend().toggle_skip(first)

        self.assertEqual(storage.load().get('skip'), [first])

    def test_cancel_after_an_accepted_message_keeps_its_record(self):
        self.person()
        request = tracker.prepare(self.state, 1)[0]
        storage.save(self.state)
        progress = mock.Mock(side_effect=OperationCancelled('Stopped safely.'))

        def fake_send(profile, items, password, sent):
            for item in items:
                sent(item)

        with mock.patch.object(outbound, 'smtp_send', side_effect=fake_send):
            with self.assertRaises(OperationCancelled):
                Backend().send(1, 'transient-value', progress)

        saved = storage.load()['requests'][request['ref']]
        self.assertEqual(saved['state'], 'sent')
        self.assertTrue(saved['sent_at'])
        self.assertNotIn('transient-value', json.dumps(saved))
