"""Stable term matching, atomic batches and frozen legacy equivalence."""
import json
from pathlib import Path
import random
import tempfile
import unittest
from unittest.mock import patch

from src.glossary import Glossary
from tools.glossary_reference import ReferenceGlossary


class GlossaryIndexTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.path = self.root / 'base.json'
        terms = {'Subaru': 'Subaru', 'Subaru Natsuki': 'Natsuki Subaru',
                 'Rem': 'Rem', 'Ram': 'Ram', 'Yang Sword': 'Yang Kılıcı',
                 'Yang Spear': 'Yang Mızrağı', '...': 'Noktalar', "'": 'Tırnak',
                 '_': 'Alt', 'I': 'I', '75B': 'Ara Bölüm',
                 'ナツキ': 'Natsuki', 'ナツキ・スバル': 'Natsuki Subaru', '陽剣': 'Yang Kılıcı',
                 'たん': 'Tan', '剣': 'Kılıç'}
        terms.update({f'Name{i:04d} Family': f'Ad{i}' for i in range(400)})
        self.path.write_text(json.dumps({'terms': terms, 'honorifics': {'様': 'Sama'}}, ensure_ascii=False))
        for target in ('src.glossary.get_platform_paths', 'tools.glossary_reference.get_platform_paths'):
            mock = patch(target, return_value=(self.root,) * 5)
            mock.start(); self.addCleanup(mock.stop)
        self.glossary, self.reference = Glossary(str(self.path)), ReferenceGlossary(str(self.path))

    def test_explicit_priority_boundaries_and_empty_first_word_bucket(self):
        glossary = self.glossary
        self.assertEqual(glossary.pre_process('ナツキ・スバルと陽剣、たん様剣'),
                         '<<Natsuki Subaru>>と<<Yang Kılıcı>>、たん様剣')
        self.assertEqual(glossary.get_compact_context('Rem Subaru Natsuki Yang Sword', 2),
                         '[Terimler: Subaru Natsuki=Natsuki Subaru | Yang Sword=Yang Kılıcı]')
        self.assertEqual(glossary.get_compact_context('陽剣 Subaru Natsuki', 1), '[Terimler: 陽剣=Yang Kılıcı]')
        self.assertEqual(glossary.get_compact_context("a'a _"), "[Terimler: '=Tırnak | _=Alt]")
        self.assertEqual(glossary.get_compact_context('Remember caramel MySubaru'), '')

    def test_randomized_outputs_match_frozen_class_including_order_and_limits(self):
        rng = random.Random(219)
        tokens = list(self.glossary._jp_to_tr) + ['nothing', 'Remember', 'İ', 'ı', "a'a", 'MySubaru']
        for _ in range(120):
            text = ' / '.join(rng.choices(tokens, k=35))
            self.assertEqual(self.glossary.pre_process(text), self.reference.pre_process(text))
            for limit in (-1, 0, 1, 3, 30, 1000):
                self.assertEqual(self.glossary.get_compact_context(text, limit),
                                 self.reference.get_compact_context(text, limit))

    def test_manual_import_saves_and_rebuilds_once_with_last_exact_value(self):
        pairs = [('Halibel', 'Halibel'), ('陽剣', 'Yeni Yang'), ('Halibel', 'Yeni Halibel'), ('', '')]
        with patch.object(self.glossary, '_save_user_glossary', wraps=self.glossary._save_user_glossary) as save, \
                patch.object(self.glossary, '_rebuild_patterns', wraps=self.glossary._rebuild_patterns) as rebuild:
            added = self.glossary.add_user_terms(pairs)
        self.assertEqual(added, [('Halibel', 'Yeni Halibel'), ('陽剣', 'Yeni Yang')])
        save.assert_called_once(); rebuild.assert_called_once()
        self.assertEqual(json.loads(self.glossary.user_glossary_path.read_text()), dict(added))
        self.assertEqual(self.glossary.pre_process('陽剣'), '<<Yeni Yang>>')

    def test_auto_batch_still_uses_strict_filter_and_case_insensitive_duplicate_detection(self):
        pairs = [('Halibel', 'Halibel'), ('HALIBEL', 'Other'), ('Rem', 'Changed'), ('magic', 'Büyü'),
                 ('ハリベル', 'Halibel')]
        self.assertEqual(self.glossary.add_auto_learned_terms(pairs),
                         self.reference.add_auto_learned_terms(pairs))
        self.assertTrue(self.glossary.has_term(' halibel '))
        self.assertEqual(self.glossary.get_compact_context('Halibel ハリベル Rem'),
                         self.reference.get_compact_context('Halibel ハリベル Rem'))

    def test_disk_failure_does_not_publish_user_or_matching_indexes(self):
        self.assertTrue(self.glossary.add_user_term('Halibel', 'Halibel'))
        before = self.glossary.user_glossary_path.read_bytes()
        matching = self.glossary._matching
        with patch('src.glossary.os.replace', side_effect=OSError('disk full')):
            self.assertEqual(self.glossary.add_user_terms([('New Name', 'Yeni Ad'), ('陽剣', 'Changed')]), [])
        self.assertIs(self.glossary._matching, matching)
        self.assertEqual(self.glossary.user_glossary_path.read_bytes(), before)
        self.assertFalse(self.glossary.has_term('New Name'))
        self.assertEqual(self.glossary.pre_process('陽剣'), '<<Yang Kılıcı>>')

    def test_readers_use_previous_generation_until_new_index_is_published(self):
        previous = self.glossary.get_compact_context('陽剣 Halibel Yang Sword')
        rebuild = self.glossary._rebuild_patterns
        def inspect_before_publish():
            self.assertEqual(self.glossary.get_compact_context('陽剣 Halibel Yang Sword'), previous)
            self.assertEqual(self.glossary.pre_process('陽剣'), '<<Yang Kılıcı>>')
            self.assertFalse(self.glossary.has_term('Halibel'))
            rebuild()
        with patch.object(self.glossary, '_rebuild_patterns', side_effect=inspect_before_publish):
            self.glossary.add_user_terms([('Halibel', 'Halibel'), ('陽剣', 'Changed')])
        self.assertEqual(self.glossary.pre_process('陽剣'), '<<Changed>>')
        self.assertTrue(self.glossary.has_term('HALIBEL'))

    def test_remove_and_reload_drop_stale_candidate_and_known_term_indexes(self):
        self.glossary.add_user_terms([('Halibel', 'Halibel'), ('Yang Sword', 'Changed')])
        self.assertTrue(self.glossary.remove_user_term('Halibel'))
        self.assertFalse(self.glossary.has_term('HALIBEL'))
        self.assertEqual(self.glossary.get_compact_context('Halibel'), '')
        self.assertTrue(self.glossary.remove_user_term('Yang Sword'))
        self.assertEqual(self.glossary.get_compact_context('Yang Sword'), '[Terimler: Yang Sword=Yang Kılıcı]')
