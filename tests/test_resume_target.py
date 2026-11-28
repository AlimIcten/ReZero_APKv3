"""Continuation follows translation work in the selected source, across arcs."""
from unittest.mock import patch
from test_regressions import IsolatedFixtures
from src import config
from src.toc_manager import TOCManager


class ResumeTargetTests(IsolatedFixtures):
    def record(self, arc, key, source='wct', done=True):
        st=self.cp.create_state(f'arc{arc}_chapter{key}', ['Source'], arc_number=arc, source_type=source)
        if done:
            st.translated_paragraphs=['Çeviri'];st.current_index=1;self.cp.mark_completed(st)
        else:self.cp.save(st)
        return st

    def target(self, source='wct'):
        from src.resume import get_resume_target
        cfg=config.Config(output=config.OutputConfig(checkpoint_dir=str(self.cp.checkpoint_dir)))
        return get_resume_target(cfg, source=source)

    def catalog(self, arc, keys, source='wct'):
        toc=TOCManager(self.root)
        toc.data[source][str(arc)]={k:{'orig':k,'url':f'https://example/{k}'} for k in keys}
        toc.data.setdefault('catalogs',{}).setdefault(source,{})[str(arc)]={'complete':True,'keys':keys}
        self.assertTrue(toc.save())

    def test_selected_source_last_work_is_independent_of_other_source_and_arc(self):
        self.record(7,'1');self.record(10,'13');self.record(8,'50','syosetu')
        self.catalog(10,['1','13','14'])
        result=self.target()
        self.assertEqual((result.active_arc,result.next_chapter_to_translate),(10,'14'))

    def test_unfinished_last_work_resumes_same_exact_key(self):
        self.record(10,'13');self.record(10,'13A',done=False)
        self.catalog(10,['1','13','13A','14'])
        self.assertEqual(self.target().next_chapter_to_translate,'13A')

    def test_complete_catalog_does_not_invent_successor(self):
        self.record(10,'13');self.catalog(10,['1','13'])
        self.assertEqual(self.target().next_chapter_to_translate,'')

    def test_next_known_arc_can_start_at_prologue(self):
        self.record(10,'13');self.catalog(10,['13']);self.catalog(11,['0','1'])
        result=self.target()
        self.assertEqual((result.active_arc,result.next_chapter_to_translate),(11,'0'))

    def test_cursor_survives_old_checkpoint_maintenance_and_new_source(self):
        from src.resume import record_translation_work
        older=self.record(7,'1');latest=self.record(10,'13')
        record_translation_work(latest,self.root)
        self.cp.save(older)
        self.catalog(10,['13','13.5','14'])
        self.assertEqual((self.target().active_arc,self.target().next_chapter_to_translate),(10,'13.5'))

    def test_no_source_history_never_borrows_another_source(self):
        self.record(10,'13','syosetu')
        result=self.target('wct')
        self.assertFalse(result.has_local_progress)
        self.assertEqual(result.preferred_source,'wct')
