import importlib.util
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest.mock import patch

from money_maker_3000 import autonomous_cli, feed_collection, research_cycle_cli


HELPER = Path(__file__).resolve().parents[1] / 'tools/money-maker-learn/scripts/learn.py'
SPEC = importlib.util.spec_from_file_location('money_maker_learn_helper', HELPER)
learn = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(learn)


class LearningHelperTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name).resolve()
        self.repo = root / 'develop-checkout'
        self.primary = root / 'primary-checkout'
        self.repo.mkdir()
        self.primary.mkdir()
        self.autonomous = self.primary / learn.AUTONOMOUS_CONFIG
        self.continuous = self.repo / learn.CONTINUOUS_CONFIG
        self.store = root / 'research'

    def write_config(self, path, version=learn.AUTONOMOUS_VERSION, **values):
        _, required, _ = learn.CONFIG_ROUTES[version]
        config = dict.fromkeys(required)
        config.update(version=version, **values)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(config))
        path.chmod(0o600)

    def invoke(self, *args):
        output, errors = io.StringIO(), io.StringIO()
        with patch.object(learn, 'ANCHOR', self.primary), \
             patch.object(learn, 'discover_repository', return_value=self.repo), \
             patch.object(sys, 'argv', [str(HELPER), *args]), \
             patch.object(sys, 'path', sys.path.copy()), \
             redirect_stdout(output), redirect_stderr(errors):
            code = learn.main()
        value = json.loads(output.getvalue()) if output.getvalue() else None
        return code, value, errors.getvalue().strip()

    def test_default_offline_cycle_status_and_replay(self):
        self.write_config(self.autonomous, source='synthetic',
                          retention={'policy': 'source-terms'}, storeRoot=str(self.store))
        with patch.object(research_cycle_cli, 'refresh_collection', side_effect=AssertionError), \
             patch.object(feed_collection, 'EtoroReader', side_effect=AssertionError):
            code, result, errors = self.invoke()
            self.assertEqual((code, result['status'], errors), (1, 'no-data', ''))
            code, result, errors = self.invoke('--status')
            self.assertEqual((code, result['researchEligibility'], errors), (1, 'ineligible', ''))
            code, result, errors = self.invoke('--replay')
            self.assertEqual((code, result['status'], result['eventsVerified'], errors),
                             (0, 'matched', 0, ''))
        self.assertFalse((self.repo / learn.AUTONOMOUS_CONFIG).exists())

    def test_explicit_then_continuous_then_autonomous(self):
        self.write_config(self.autonomous)
        self.write_config(self.continuous, learn.CONTINUOUS_VERSION)
        with patch.object(research_cycle_cli, 'coordinate', return_value={'status': 'complete'}) as continuous, \
             patch.object(autonomous_cli, 'coordinate', return_value={'status': 'matched'}) as autonomous:
            self.assertEqual(self.invoke('--status')[0], 0)
            continuous.assert_called_once_with(self.continuous, mode='status', allow_synthetic=False)
            self.assertEqual(self.invoke('--config', str(self.autonomous), '--replay')[0], 0)
            autonomous.assert_called_once_with(self.autonomous, mode='replay', allow_synthetic=False)
            self.continuous.unlink()
            autonomous.reset_mock()
            self.assertEqual(self.invoke('--replay')[0], 0)
            autonomous.assert_called_once_with(self.autonomous, mode='replay', allow_synthetic=False,
                                               offline_only=True)

    def test_legacy_only_when_selected_or_config_missing(self):
        with patch.object(learn, 'run_session', return_value={'status': 'completed'}) as legacy:
            self.assertEqual(self.invoke()[0], 0)
            legacy.assert_called_once()
            legacy.reset_mock()
            self.write_config(self.autonomous)
            self.assertEqual(self.invoke('--legacy')[0], 0)
            legacy.assert_called_once()
            self.assertEqual(self.invoke('--legacy', '--config', str(self.autonomous)),
                             (1, None, 'config-conflicts-with-legacy'))

    def test_malformed_defaults_do_not_fall_back(self):
        self.write_config(self.autonomous, collection={'enabled': True})
        with patch.object(autonomous_cli, 'coordinate') as autonomous, \
             patch.object(learn, 'run_session') as legacy:
            self.assertEqual(self.invoke(), (1, None, 'default-autonomous-config-must-be-offline'))
            self.write_config(self.continuous)
            self.assertEqual(self.invoke(), (1, None, 'learning-session-unavailable-or-invalid'))
            autonomous.assert_not_called()
            legacy.assert_not_called()

    def test_default_continuous_accepts_0644_and_preserves_native_results(self):
        self.write_config(self.continuous, learn.CONTINUOUS_VERSION, dataRoot=str(self.repo),
                          storeRoot=str(self.store), inventoryPath='inventory.json',
                          interpretations={})
        self.continuous.chmod(0o644)
        ready = {'source': 'synthetic', 'symbol': 'SPY', 'retention': {'policy': 'source-terms'},
                 'csvPath': 'unused.csv', 'manifestPath': 'unused.json'}
        inactive = {'source': 'fmp-eod', 'symbol': 'QQQ', 'retention': {
            'policy': 'fmp-active-subscription-delete-within-30-days',
            'subscriptionStatus': 'inactive', 'terminationDate': None},
                    'csvPath': 'unused.csv', 'manifestPath': 'unused.json'}
        for entries, status, exit_code in (([ready], 'complete', 0),
                                           ([inactive], 'blocked', 1),
                                           ([ready, inactive], 'partial', 1)):
            with self.subTest(status=status):
                (self.repo / 'inventory.json').write_text(json.dumps({
                    'version': 'money-maker-learning-inventory.v1', 'datasets': entries}))
                native = research_cycle_cli.coordinate(self.continuous, mode='status')
                self.assertEqual(native['status'], status)
                self.assertEqual(self.invoke('--status'), (exit_code, native, ''))
        self.assertEqual(self.invoke('--config', str(self.continuous), '--status'),
                         (1, None, 'unsafe-cycle-config-file'))
        self.assertFalse(self.store.exists())

    def test_default_candidate_must_be_private_and_have_no_symlinks(self):
        self.write_config(self.autonomous)
        with patch.object(autonomous_cli, 'coordinate') as autonomous:
            self.autonomous.chmod(0o644)
            self.assertEqual(self.invoke('--status'), (1, None, 'unsafe-cycle-config-file'))
            self.autonomous.unlink()
            self.autonomous.symlink_to('missing.json')
            self.assertEqual(self.invoke('--status'), (1, None, 'cycle-config-symlink-rejected'))
            autonomous.assert_not_called()

    def test_default_stays_offline_if_config_changes_before_dispatch(self):
        retention = {'source': 'etoro', 'status': 'approved', 'retentionAllowed': True,
                     'researchAllowed': True, 'evidence': 'test fixture only',
                     'authorizationBasis': 'customer-attestation', 'activeCustomer': True}
        values = {'source': 'etoro', 'storeRoot': str(self.store), 'retention': retention,
                  'collectorRoot': str(self.store.parent / 'collector')}
        self.write_config(self.autonomous, **values)
        coordinator = autonomous_cli.coordinate

        def replace_config(path, **options):
            self.write_config(path, **values, collection={'retention': retention,
                                                         'outputRoot': values['collectorRoot']})
            return coordinator(path, **options)

        with patch.object(autonomous_cli, 'coordinate', side_effect=replace_config), \
             patch.object(research_cycle_cli, 'refresh_collection') as refresh, \
             patch.object(feed_collection, 'EtoroReader') as reader:
            self.assertEqual(self.invoke(), (1, None, 'learning-session-unavailable-or-invalid'))
            refresh.assert_not_called()
            reader.assert_not_called()
        self.assertFalse(self.store.exists())
