"""
Regression tests for newly implemented EurekaX final-mission features:
  1. Persistent LangGraph SQLite checkpointer (restart recovery + owner/tenant scoping).
  2. CPU Cross-Encoder Reranker (lazy offline fallback, ordering, timeout safety).
  3. Five-role RBAC hierarchy & permission matrix (restricted..super_admin).
"""

import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from fastapi import HTTPException


class TestFinalEurekaXFeatures(unittest.TestCase):
    def test_persistent_sqlite_checkpointer_survives_restart_and_scopes_threads(self):
        from app.agents.graph import _build_checkpointer, _scoped_thread_id

        with tempfile.TemporaryDirectory() as tmp:
            cp_db = str(Path(tmp) / "checkpoints.db")
            saver1, conn1 = _build_checkpointer(cp_db)
            try:
                self.assertIsNotNone(conn1, "Expected persistent SqliteSaver connection")
                t_alice = _scoped_thread_id("thread-x", {"user_id": "alice", "tenant_id": "t1"})
                t_bob = _scoped_thread_id("thread-x", {"user_id": "bob", "tenant_id": "t1"})
                self.assertNotEqual(t_alice, t_bob)

                cfg = {"configurable": {"thread_id": t_alice, "checkpoint_ns": ""}}
                cp = {
                    "v": 1,
                    "id": "cp-001",
                    "ts": "2026-12-22T00:00:00+00:00",
                    "channel_values": {"user_query": "persisted question"},
                    "channel_versions": {"user_query": "1"},
                    "versions_seen": {},
                    "pending_sends": [],
                }
                saver1.put(cfg, cp, {"source": "input", "step": 1, "writes": {}, "parents": {}}, {"user_query": "1"})
            finally:
                if conn1 is not None:
                    conn1.close()

            # Simulate full process restart with fresh SqliteSaver against same file
            saver2, conn2 = _build_checkpointer(cp_db)
            try:
                tup = saver2.get_tuple({"configurable": {"thread_id": t_alice, "checkpoint_ns": ""}})
                self.assertIsNotNone(tup)
                self.assertEqual(tup.checkpoint["channel_values"]["user_query"], "persisted question")
                # Bob cannot see Alice's checkpoint
                bob_tup = saver2.get_tuple({"configurable": {"thread_id": t_bob, "checkpoint_ns": ""}})
                self.assertIsNone(bob_tup)
                # Different tenant with same user_id cannot see Alice's checkpoint
                t_other_tenant = _scoped_thread_id("thread-x", {"user_id": "alice", "tenant_id": "t2"})
                self.assertNotEqual(t_alice, t_other_tenant)
                self.assertIsNone(saver2.get_tuple({"configurable": {"thread_id": t_other_tenant, "checkpoint_ns": ""}}))
            finally:
                if conn2 is not None:
                    conn2.close()

    def test_langgraph_hitl_pause_restart_concurrency_and_cleanup(self):
        import concurrent.futures
        from unittest.mock import AsyncMock
        from app.agents import graph as graph_mod

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            cp_db = str(Path(tmp) / "lg_hitl.db")

            def _mock_sup(state):
                return {**state, "intent": "code", "active_agent": "code_agent", "agent_steps": ["sup"]}

            def _mock_plan(state):
                return {**state, "plan": ["run"], "agent_steps": list(state.get("agent_steps", [])) + ["plan"]}

            def _mock_code(state):
                return {**state, "final_answer": "executed", "agent_steps": list(state.get("agent_steps", [])) + ["code"]}

            with (
                patch.object(graph_mod, "supervisor_node", new=AsyncMock(side_effect=_mock_sup)),
                patch.object(graph_mod, "planner_node", new=AsyncMock(side_effect=_mock_plan)),
                patch.object(graph_mod, "code_agent_node", new=AsyncMock(side_effect=_mock_code)),
                patch.object(graph_mod, "route_to_agent", side_effect=lambda _s: "code_agent"),
            ):
                g1 = graph_mod._build_graph(checkpoint_db=cp_db)
                alice_tid = graph_mod._scoped_thread_id("hitl-1", {"user_id": "alice", "tenant_id": "acme"})
                bob_tid = graph_mod._scoped_thread_id("hitl-1", {"user_id": "bob", "tenant_id": "acme"})
                cfg_alice = {"configurable": {"thread_id": alice_tid}}
                cfg_bob = {"configurable": {"thread_id": bob_tid}}

                import asyncio
                asyncio.run(g1.ainvoke(graph_mod._initial_state("run script", None, metadata={"user_id": "alice", "tenant_id": "acme"}), config=cfg_alice))
                snap1 = g1.get_state(cfg_alice)
                self.assertEqual(snap1.next, ("code_agent",))
                self.assertEqual(g1.get_state(cfg_bob).next, ())

                # Concurrent checkpoints across 6 independent threads
                def _write_thread(idx: int) -> str:
                    tid = graph_mod._scoped_thread_id(f"c-{idx}", {"user_id": f"u{idx}", "tenant_id": "acme"})
                    asyncio.run(g1.ainvoke(graph_mod._initial_state(f"q-{idx}", None, metadata={"user_id": f"u{idx}", "tenant_id": "acme"}), config={"configurable": {"thread_id": tid}}))
                    return tid

                with concurrent.futures.ThreadPoolExecutor(max_workers=6) as ex:
                    tids = list(ex.map(_write_thread, range(6)))
                self.assertEqual(len(set(tids)), 6)

                # Simulate process restart with fresh compiled graph against same SQLite DB
                g2 = graph_mod._build_graph(checkpoint_db=cp_db)
                snap2 = g2.get_state(cfg_alice)
                self.assertEqual(snap2.next, ("code_agent",), "HITL pause must survive full restart")
                for idx, tid in enumerate(tids):
                    st = g2.get_state({"configurable": {"thread_id": tid}})
                    self.assertEqual(st.values.get("user_query"), f"q-{idx}")

                # Resume Alice's approved checkpoint after restart
                resumed = asyncio.run(g2.ainvoke(None, config=cfg_alice))
                self.assertEqual(resumed.get("final_answer"), "executed")
                self.assertEqual(g2.get_state(cfg_alice).next, ())

                # Checkpoint cleanup / DB growth check
                before_rows = g2.checkpointer.conn.execute("SELECT COUNT(*) FROM checkpoints").fetchone()[0]
                self.assertGreater(before_rows, 0)
                if hasattr(g2.checkpointer, "delete_thread"):
                    g2.checkpointer.delete_thread(alice_tid)
                else:
                    g2.checkpointer.conn.execute("DELETE FROM checkpoints WHERE thread_id = ?", (alice_tid,))
                    g2.checkpointer.conn.execute("DELETE FROM writes WHERE thread_id = ?", (alice_tid,))
                    g2.checkpointer.conn.commit()
                after_rows = g2.checkpointer.conn.execute("SELECT COUNT(*) FROM checkpoints WHERE thread_id = ?", (alice_tid,)).fetchone()[0]
                self.assertEqual(after_rows, 0)

                # Close connections cleanly for Windows temp-dir teardown
                g1.checkpointer.conn.close()
                g2.checkpointer.conn.close()

    def test_cpu_reranker_fallback_reorder_and_timeout(self):
        from app.config import get_settings
        from app.services.reranker_service import RerankerService

        settings = get_settings()
        orig_enabled = settings.RAG_RERANK_ENABLED
        chunks = [
            {"chunk_text": "first hybrid", "score": 0.9},
            {"chunk_text": "best semantic match", "score": 0.5},
            {"chunk_text": "weak chunk", "score": 0.4},
        ]
        try:
            # Disabled -> passthrough truncated to top_k
            settings.RAG_RERANK_ENABLED = False
            svc = RerankerService()
            out_off = svc.rerank("q", chunks, top_k=2)
            self.assertEqual([c["chunk_text"] for c in out_off], ["first hybrid", "best semantic match"])

            # Enabled without local weights -> graceful offline fallback
            settings.RAG_RERANK_ENABLED = True
            with patch("sentence_transformers.CrossEncoder", side_effect=OSError("not cached")):
                out_fb = svc.rerank("q", chunks, top_k=2)
            self.assertEqual([c["chunk_text"] for c in out_fb], ["first hybrid", "best semantic match"])
            self.assertIn("not cached", str(svc.status()["load_error"]))

            # Enabled with model -> reorders properly on CPU
            svc2 = RerankerService()
            svc2._model = MagicMock()
            svc2._model.predict.return_value = [0.1, 0.95, 0.2]
            out_re = svc2.rerank("q", chunks, top_k=2)
            self.assertEqual(out_re[0]["chunk_text"], "best semantic match")
            self.assertAlmostEqual(out_re[0]["rerank_score"], 0.95, places=4)

            # Timeout -> graceful fallback (never hangs or crashes)
            svc3 = RerankerService()
            slow_model = MagicMock()
            slow_model.predict.side_effect = lambda *_a, **_kw: (time.sleep(0.5), [0.1, 0.2, 0.3])[1]
            svc3._model = slow_model
            out_to = svc3.rerank("q", chunks, top_k=2, timeout_seconds=0.1)
            self.assertEqual([c["chunk_text"] for c in out_to], ["first hybrid", "best semantic match"])
        finally:
            settings.RAG_RERANK_ENABLED = orig_enabled

    def test_five_role_rbac_hierarchy_and_permissions(self):
        from app.auth.security import (
            ROLE_HIERARCHY,
            has_permission,
            has_role_at_least,
            require_admin,
            require_employee_or_above,
            require_permission,
            require_role,
        )

        self.assertEqual(list(ROLE_HIERARCHY.keys()), ["restricted", "employee", "manager", "admin", "super_admin"])
        self.assertTrue(has_role_at_least("super_admin", "admin"))
        self.assertTrue(has_role_at_least("manager", "employee"))
        self.assertFalse(has_role_at_least("employee", "manager"))
        self.assertFalse(has_role_at_least("restricted", "employee"))
        self.assertFalse(has_role_at_least("unknown_role", "restricted"))

        self.assertTrue(has_permission("restricted", "chat:use"))
        self.assertFalse(has_permission("restricted", "sql:read"))
        self.assertTrue(has_permission("manager", "pipelines:manage"))
        self.assertFalse(has_permission("manager", "users:manage"))
        self.assertTrue(has_permission("super_admin", "anything:wildcard"))

        fake_restricted = MagicMock(role="restricted")
        fake_employee = MagicMock(role="employee")
        fake_manager = MagicMock(role="manager")
        fake_admin = MagicMock(role="admin")
        fake_super = MagicMock(role="super_admin")

        with self.assertRaises(HTTPException) as ctx:
            require_employee_or_above(fake_restricted)
        self.assertEqual(ctx.exception.status_code, 403)
        self.assertIs(require_employee_or_above(fake_employee), fake_employee)
        self.assertIs(require_admin(fake_admin), fake_admin)
        self.assertIs(require_admin(fake_super), fake_super)

        with self.assertRaises(HTTPException):
            require_role("manager")(fake_employee)
        self.assertIs(require_role("manager")(fake_manager), fake_manager)

        with self.assertRaises(HTTPException):
            require_permission("users:manage")(fake_manager)
        self.assertIs(require_permission("users:manage")(fake_admin), fake_admin)


if __name__ == "__main__":
    unittest.main()
