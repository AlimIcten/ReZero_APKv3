"""Long-job ownership, real process death, cancellation and pipeline contention."""
import asyncio
import os
import select
from pathlib import Path
import subprocess
import sys
import tempfile
from threading import Event
import unittest
from unittest.mock import patch

from src.job_coordinator import JobCoordinator, owned_job
from src.exceptions import APIBudgetError, JobBusyError, TranslationCancelledError
import test_regressions as fixtures


class JobCoordinatorTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.jobs = JobCoordinator(self.root, timeout=0.05)

    async def test_same_resource_has_one_owner_and_other_resources_can_run(self):
        other = JobCoordinator(self.root, timeout=0.05)
        async with self.jobs.claim("translation"):
            with self.assertRaises(JobBusyError):
                async with other.claim("translation"):
                    self.fail("second owner entered")
            async with other.claim("toc"):
                pass
        async with other.claim("translation"):
            pass
        self.assertEqual(len(list(self.jobs.directory.glob("*.lock"))), 2)

    async def test_cancelled_waiter_does_not_take_or_release_another_owners_lock(self):
        cancel = Event()
        async with self.jobs.claim("translation"):
            cancel.set()
            with self.assertRaises(TranslationCancelledError):
                async with self.jobs.claim("translation", cancel):
                    self.fail("cancelled owner entered")
            with self.assertRaises(JobBusyError):
                async with self.jobs.claim("translation"):
                    self.fail("original owner's lock was released")

    async def test_task_cancellation_releases_owned_lock(self):
        entered = asyncio.Event()
        async def owner():
            async with self.jobs.claim("translation"):
                entered.set()
                await asyncio.Future()
        task = asyncio.create_task(owner())
        await asyncio.wait_for(entered.wait(), timeout=2)
        task.cancel()
        with self.assertRaises(asyncio.CancelledError): await task
        async with self.jobs.claim("translation"):
            pass

    async def test_waiting_task_cancellation_leaves_owner_unchanged(self):
        async with self.jobs.claim("translation"):
            async def waiter():
                async with self.jobs.claim("translation"):
                    self.fail("waiter entered")
            task = asyncio.create_task(waiter())
            await asyncio.sleep(0)
            task.cancel()
            with self.assertRaises(asyncio.CancelledError): await task
            with self.assertRaises(JobBusyError):
                async with self.jobs.claim("translation"):
                    self.fail("owner lost lock")

    async def test_exception_and_unsupported_locking_do_not_leak_ownership(self):
        with self.assertRaises(RuntimeError):
            async with self.jobs.claim("translation"):
                raise RuntimeError("worker failed")
        async with self.jobs.claim("translation"):
            pass
        with patch("src.job_coordinator.fcntl", None), self.assertRaises(JobBusyError):
            async with self.jobs.claim("translation"):
                self.fail("unsupported platform entered")

    async def test_owned_job_reentry_does_not_grant_ownership_to_child_tasks(self):
        root = self.root
        class Worker:
            @owned_job("translation", lambda self: root)
            async def work(self, kind="outer"):
                if kind == "outer":
                    nested = await self.work("nested")
                    child = asyncio.create_task(self.work("child"))
                    try:
                        await child
                    except JobBusyError:
                        return nested
                    raise AssertionError("child inherited the parent's ownership")
                return kind
        with patch("src.job_coordinator.JobCoordinator", side_effect=lambda d: JobCoordinator(d, timeout=0.05)):
            self.assertEqual(await Worker().work(), "nested")

    async def test_real_process_death_releases_job_ownership(self):
        script = """
import asyncio, sys
from src.job_coordinator import JobCoordinator
async def run():
    async with JobCoordinator(sys.argv[1]).claim('translation'):
        print('ready', flush=True)
        await asyncio.sleep(3600)
asyncio.run(run())
"""
        env = dict(os.environ, PYTHONPATH=str(Path(__file__).resolve().parents[1]))
        process = subprocess.Popen([sys.executable, "-c", script, str(self.root)], env=env,
                                   stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        try:
            # The child confirms ownership before the parent tries to enter.
            readable, _, _ = select.select([process.stdout], [], [], 5)
            self.assertTrue(readable, "child did not confirm ownership")
            ready = process.stdout.readline()
            self.assertEqual(ready.strip(), b"ready")
            with self.assertRaises(JobBusyError):
                async with self.jobs.claim("translation"):
                    self.fail("parent entered while child owned the job")
        finally:
            process.kill(); process.communicate(timeout=5)
        async with self.jobs.claim("translation"):
            pass


class PipelineOwnershipTests(fixtures.IsolatedFixtures):
    pipeline = fixtures.PipelineRegressions.pipeline

    async def test_second_pipeline_reads_completed_result_without_duplicate_api_work(self):
        state = self.state(); self.cp.save(state)
        first, second = self.pipeline(), self.pipeline()
        entered, finish = asyncio.Event(), asyncio.Event()
        batch = first.translator.translate_batch.side_effect
        async def controlled_batch(*args, **kwargs):
            entered.set()
            await finish.wait()
            return await batch(*args, **kwargs)
        first.translator.translate_batch.side_effect = controlled_batch
        one = asyncio.create_task(first.translate_chapter(arc_number=7, relative_index=1, source="wct"))
        try:
            await asyncio.wait_for(entered.wait(), timeout=2)
            two = asyncio.create_task(second.translate_chapter(arc_number=7, relative_index=1, source="wct"))
            await asyncio.sleep(0.01)
            self.assertFalse(two.done())
        finally:
            finish.set()
        results = await asyncio.wait_for(asyncio.gather(one, two), timeout=3)
        self.assertEqual(results, [True, True])
        self.assertEqual(first.translator.translate_batch.await_count, 1)
        second.translator.translate_batch.assert_not_awaited()
        second.translator.translate_title.assert_not_awaited()

    async def test_budget_storage_failure_stops_each_api_stage_and_releases_job(self):
        for stage in ("title", "text", "glossary"):
            with self.subTest(stage=stage):
                self.cp.delete_all()
                state = self.state()
                if stage == "title": state.chapter_title = "Chapter 1: Beginning"
                self.cp.save(state)
                pipeline = self.pipeline()
                method = {"title": "translate_title", "text": "translate_batch",
                          "glossary": "extract_new_glossary_terms"}[stage]
                getattr(pipeline.translator, method).side_effect = APIBudgetError("budget write failed")
                with patch("src.pipeline.build_epub_from_state") as epub:
                    with self.assertRaises(APIBudgetError):
                        await pipeline.translate_chapter(arc_number=7, relative_index=1, source="wct")
                    epub.assert_not_called()
                if stage == "title": pipeline.translator.translate_batch.assert_not_awaited()
                if stage == "text": pipeline.translator.extract_new_glossary_terms.assert_not_awaited()
                if stage == "glossary":
                    self.assertEqual(self.cp.load(state.chapter_id).translated_paragraphs, ["Çevrildi", "Çevrildi"])
                async with JobCoordinator(self.cp.checkpoint_dir, timeout=0.05).claim("chapter-translation"):
                    pass
