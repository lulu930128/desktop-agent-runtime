"""Job-scoped grants and verifiable profile changes. No real actor or provider."""
import asyncio
import json

from test_agent_workspace import WorkFixture, author, change
from open_llm_vtuber.agent_workspace.runtime import Workspace


class GrowthStatus(WorkFixture):
    def test_optional_author_observation_publication_load_and_restore(self):
        desk = Workspace(None)
        desk.journal = self.db

        def status():
            return self.command(dict(action="profile", actor="a"))["growthStatus"]

        def next_context(actor="a"):
            return asyncio.run(desk.context(actor, "initial", "晚安"))

        def publish(growth, loaded):
            job = self.create(evolve=True)
            result = author.record(dict(text="result", growth=growth), "write", [], "zh", True)
            self.finish(job, selfVersion=loaded, **result)
            self.assertEqual(self.db.current("a")["version"], loaded)
            for _ in range(2):
                self.db.complete(self.db.job(job), [])
            return job

        self.create(mode="group", actors=["a", "b"])
        self.create(mode="research")
        self.assertEqual(status()["eligibleJobs"], 1)
        self.assertEqual(status()["enabledJobs"], 0)
        self.assertIsNone(status()["lastWrite"])
        publish(None, 0)
        self.assertEqual(status()["lastWrite"]["status"], "not_proposed")
        publish(dict(style="admin"), 0)
        self.assertEqual(status()["lastWrite"]["status"], "invalid")
        self.assertIsNone(next_context())
        proposal = dict(interest="night skies", view="provisional", style="example", reason="new result")
        job = publish(proposal, 0)
        self.assertEqual(status()["lastWrite"], dict(job=job, seq=0, loadedVersion=0,
                                                     publishedVersion=1, status="recorded"))
        self.assertEqual(status()["publishedWrites"], 3)
        self.assertIsNone(next_context("b"))
        body, style = next_context()
        self.assertEqual(json.loads(body)["self"]["sourceJob"], job)
        self.assertEqual(style, author.STYLES["example"])
        publish(proposal, 1)
        self.assertEqual(status()["lastWrite"]["status"], "unchanged")
        command = change("restore", actor="a", version=0, expected=1)
        self.command(command)
        self.assertTrue(self.command(command)["replay"])
        self.assertEqual(status()["version"], 2)
        self.assertIsNone(next_context())
        self.command(change("restore", actor="a", version=1, expected=2))
        self.assertEqual(status()["version"], 3)
        self.assertEqual(next_context()[1], style)
        self.assertEqual(self.db.growth_status("b")["version"], 0)

    def test_stale_draft_is_not_counted_as_new_growth(self):
        a, b = [self.create(evolve=True) for _ in range(2)]
        for job in (a, b):
            self.finish(job, text="work", growth=dict(reason="new result",
                        traits=dict(interest="sky", view="subjective", style="example")))
        for job in (a, b):
            self.db.complete(self.db.job(job), [])
        self.assertEqual(self.db.growth_status("a")["lastWrite"]["status"], "stale")
        self.assertEqual(self.db.current("a")["job"], a)
