"""Cooperating sessions reload/merge shared files instead of stale overwrites."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from src.glossary import Glossary
from src.pipeline import ArcManager


class RepositorySessionTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.base = self.root / 'base.json'
        self.base.write_text('{"terms":{"Subaru":"Subaru","陽剣":"Yang Kılıcı"}}')

    def glossary(self):
        return Glossary(str(self.base), user_dir=self.root)

    def test_old_glossary_writer_merges_other_additions_and_does_not_restore_deletions(self):
        first, second = self.glossary(), self.glossary()
        self.assertTrue(first.add_user_term('Halibel', 'Halibel'))
        self.assertTrue(second.add_user_term('Volcanica', 'Volcanica'))
        self.assertTrue(first.has_term('Volcanica'))
        self.assertTrue(second.remove_user_term('Halibel'))
        self.assertTrue(first.add_user_term('Garfiel', 'Garfiel'))
        values = json.loads((self.root / 'user_glossary.json').read_text())
        self.assertEqual(values, {'Volcanica': 'Volcanica', 'Garfiel': 'Garfiel'})
        self.assertFalse(first.has_term('Halibel'))
        self.assertFalse(second.has_term('Halibel'))

    def test_auto_glossary_duplicate_uses_latest_disk_and_corrupt_file_is_preserved(self):
        first, second = self.glossary(), self.glossary()
        self.assertTrue(first.add_user_term('Halibel', 'Halibel'))
        self.assertEqual(second.add_auto_learned_terms([('HALIBEL', 'Changed')]), [])
        path = self.root / 'user_glossary.json'; path.write_text('{broken')
        self.assertFalse(second.add_user_term('Volcanica', 'Volcanica'))
        self.assertFalse(first.remove_user_term('Halibel'))
        self.assertEqual(path.read_text(), '{broken')

    def test_glossary_atomic_failure_keeps_both_writer_and_reader_generation(self):
        first, second = self.glossary(), self.glossary()
        first.add_user_term('陽剣', 'Changed')
        self.assertEqual(second.pre_process('陽剣'), '<<Changed>>')
        before = (self.root / 'user_glossary.json').read_bytes()
        with patch('src.glossary.os.replace', side_effect=OSError('fixture')):
            self.assertFalse(first.remove_user_term('陽剣'))
        self.assertEqual((self.root / 'user_glossary.json').read_bytes(), before)
        self.assertEqual(first.pre_process('陽剣'), '<<Changed>>')
        self.assertEqual(second.pre_process('陽剣'), '<<Changed>>')

    def test_old_arc_writer_merges_latest_and_reader_reloads(self):
        first, second = ArcManager(self.root), ArcManager(self.root)
        self.assertTrue(first.set_translated_title(7, 'Birinci'))
        self.assertTrue(second.set_translated_title(8, 'İkinci'))
        self.assertEqual(first.get_translated_title(8), 'İkinci')
        self.assertEqual(second.get_translated_title(7), 'Birinci')
        self.assertEqual(json.loads(first.cache_path.read_text()), {'7': 'Birinci', '8': 'İkinci'})

    def test_arc_write_failure_or_corrupt_cache_is_not_reported_as_saved(self):
        manager = ArcManager(self.root)
        self.assertTrue(manager.set_translated_title(7, 'Birinci'))
        before = manager.cache_path.read_bytes()
        with patch('src.pipeline.os.replace', side_effect=OSError('fixture')):
            self.assertFalse(manager.set_translated_title(8, 'İkinci'))
        self.assertIsNone(manager.get_translated_title(8))
        self.assertEqual(manager.cache_path.read_bytes(), before)
        manager.cache_path.write_text('{broken')
        self.assertFalse(manager.set_translated_title(8, 'İkinci'))
        self.assertEqual(manager.cache_path.read_text(), '{broken')

    def test_real_threads_merge_two_glossary_and_arc_writers(self):
        glossary = [self.glossary(), self.glossary()]
        arcs = [ArcManager(self.root), ArcManager(self.root)]
        barrier = threading.Barrier(2)
        outcomes = []
        def update(i):
            barrier.wait(timeout=3)
            name = ('Halibel', 'Volcanica')[i]
            outcomes.append(glossary[i].add_user_term(name, name))
            outcomes.append(arcs[i].set_translated_title(7 + i, name))
        threads = [threading.Thread(target=update, args=(i,)) for i in range(2)]
        for thread in threads: thread.start()
        for thread in threads:
            thread.join(timeout=5)
            self.assertFalse(thread.is_alive())
        self.assertEqual(outcomes, [True] * 4)
        self.assertTrue(glossary[0].has_term('Volcanica'))
        self.assertEqual(arcs[0].get_translated_title(8), 'Volcanica')

    def test_real_processes_merge_and_process_death_releases_glossary_lock(self):
        script = '''
from pathlib import Path
import os, sys, time
sys.path.insert(0, sys.argv[1])
from src.glossary import Glossary
from src.pipeline import ArcManager
root, mode = Path(sys.argv[2]), sys.argv[3]
glossary = Glossary(str(root/'base.json'), user_dir=root)
arc = ArcManager(root)
(root/(mode+'.ready')).touch()
sys.stdin.read(1)
if mode == 'die':
    with glossary._user_lock(): os._exit(19)
name = {'7':'Halibel','8':'Volcanica'}[mode]
write = glossary._save_user_glossary
def slow_write(*args):
    time.sleep(.1)
    return write(*args)
glossary._save_user_glossary = slow_write
assert glossary.add_user_term(name, name)
assert arc.set_translated_title(int(mode), name)
'''
        processes = []
        for mode in ('7', '8', 'die'):
            process = subprocess.Popen([sys.executable, '-c', script,
                str(Path(__file__).resolve().parents[1]), str(self.root), mode],
                cwd=self.root, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
            def cleanup(process=process):
                if process.poll() is None: process.kill()
                process.communicate(timeout=5)
            self.addCleanup(cleanup)
            deadline = time.monotonic() + 5
            while not (self.root / (mode + '.ready')).exists():
                if process.poll() is not None: self.fail(process.communicate()[1])
                if time.monotonic() > deadline: self.fail('Repository writer not ready')
                time.sleep(.01)
            processes.append(process)
        for process in processes[:2]: process.stdin.write('x'); process.stdin.flush()
        for process in processes[:2]:
            _, error = process.communicate(timeout=5)
            self.assertEqual(process.returncode, 0, error)
        processes[2].stdin.write('x'); processes[2].stdin.flush()
        _, error = processes[2].communicate(timeout=5)
        self.assertEqual(processes[2].returncode, 19, error)
        glossary = self.glossary()
        self.assertTrue(glossary.add_user_term('Garfiel', 'Garfiel'))
        self.assertTrue(glossary.has_term('Halibel')); self.assertTrue(glossary.has_term('Volcanica'))
        self.assertEqual(ArcManager(self.root).get_translated_title(8), 'Volcanica')
